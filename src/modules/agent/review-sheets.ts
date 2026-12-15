import type { PDFDocumentProxy } from 'pdfjs-dist';
import { loadPdfjs } from '../ui/cw-form-pdf-import';

export interface SheetOptions {
  unit?: 'inch' | 'cm';
  quantities?: Record<string, number>;
  includeMeasurementNotes?: boolean;
}

// The PDF exporter drives the editor canvas and dialog. Give each export a
// disposable editor instance so it cannot switch views on the user's canvas.
async function exportSheets(
  project: Record<string, any>,
  options: SheetOptions,
  signal: AbortSignal
) {
  const frame = document.createElement('iframe');
  frame.inert = true;
  frame.setAttribute('aria-hidden', 'true');
  frame.style.cssText =
    'position:fixed;left:0;top:0;width:1280px;height:800px;opacity:0;pointer-events:none;border:0';
  frame.src = '/';
  let timeout: number | undefined;
  let poll: number | undefined;
  try {
    const ready = new Promise<Window>((resolve, reject) => {
      frame.onload = () => {
        poll = window.setInterval(() => {
          const child = frame.contentWindow as any;
          if (child?.sofapaint?.agent?.exportPdf && child.app?.projectManager) {
            clearInterval(poll);
            resolve(child);
          }
        }, 100);
      };
      frame.onerror = () => reject(new Error('Could not open the sheet renderer.'));
    });
    const stopped = new Promise<never>((_, reject) => {
      signal.addEventListener('abort', () => reject(new Error('Preview cancelled')), {
        once: true,
      });
      timeout = window.setTimeout(() => reject(new Error('Sheet preview timed out.')), 90000);
    });
    document.body.append(frame);
    const render = async () => {
      const child = (await ready) as any;
      const pm = child.app.projectManager;
      await pm.loadProjectFromData(structuredClone(project));
      await pm.whenIdle({ timeoutMs: 30000 });
      const agent = child.sofapaint.agent;
      const ids = new Set((await agent.listViews()).map((v: { viewId: string }) => v.viewId));
      if (!ids.size || Object.keys(project.views).some(id => !ids.has(id)))
        throw new Error('Some sheets failed to load.');
      child.document.getElementById('projectName').value =
        project.projectName || project.name || 'Review';
      const pdf = await agent.exportPdf({
        unit: options.unit ?? 'inch',
        quantities: options.quantities,
        includeMeasurementNotes: options.includeMeasurementNotes ?? true,
        renderer: 'modern',
        force: true,
      });
      return (await fetch(pdf.url)).arrayBuffer();
    };
    return await Promise.race([render(), stopped]);
  } finally {
    clearInterval(poll);
    clearTimeout(timeout);
    frame.remove();
  }
}

export async function showSheets(
  host: HTMLElement,
  projects: Record<string, any>[],
  options: SheetOptions,
  signal: AbortSignal
) {
  const documents: PDFDocumentProxy[] = [];
  const cleanup = () => documents.splice(0).forEach(doc => void doc.loadingTask.destroy());
  signal.addEventListener('abort', cleanup, { once: true });
  try {
    const pdfjs = await loadPdfjs();
    for (const [i, project] of projects.entries()) {
      signal.throwIfAborted();
      host.textContent = i ? 'Rendering selected changes…' : 'Rendering original sheets…';
      const data = await exportSheets(project, options, signal);
      signal.throwIfAborted();
      const doc = await pdfjs.getDocument({ data }).promise;
      documents.push(doc);
      signal.throwIfAborted();
    }
    host.innerHTML =
      '<div class="vr-tools"><label>Sheet <select aria-label="Sheet number"></select></label><button type="button" data-enlarge aria-pressed="false">Enlarge sheets</button></div><div class="vr-pair"></div>';
    const enlarge = host.querySelector<HTMLButtonElement>('[data-enlarge]')!;
    enlarge.onclick = () => {
      const expanded = host.classList.toggle('vr-expanded');
      enlarge.setAttribute('aria-pressed', String(expanded));
      enlarge.textContent = expanded ? 'Fit side by side' : 'Enlarge sheets';
    };
    host.classList.remove('vr-expanded');
    const select = host.querySelector('select')!;
    const count = Math.max(...documents.map(d => d.numPages));
    for (let i = 1; i <= count; i++) select.add(new Option(i + ' of ' + count, String(i)));
    const draw = async () => {
      const pair = host.querySelector('.vr-pair')!;
      const pageNumber = Number(select.value);
      pair.replaceChildren();
      await Promise.all(
        documents.map(async (doc, i) => {
          const section = document.createElement('section');
          const title = document.createElement('h3');
          title.textContent = i ? 'Selected changes' : 'Original';
          section.append(title);
          pair.append(section);
          if (pageNumber > doc.numPages) {
            section.append('No matching page');
            return;
          }
          const page = await doc.getPage(pageNumber);
          const viewport = page.getViewport({ scale: 1.8 });
          const canvas = document.createElement('canvas');
          canvas.width = viewport.width;
          canvas.height = viewport.height;
          canvas.setAttribute('aria-label', title.textContent + ' sheet ' + pageNumber);
          await page.render({ canvas, viewport }).promise;
          section.append(canvas);
        })
      );
    };
    select.onchange = () =>
      void draw().catch(() => {
        if (!signal.aborted) host.textContent = 'Could not display this sheet.';
      });
    await draw();
  } catch (error) {
    cleanup();
    if (!signal.aborted)
      host.textContent = error instanceof Error ? error.message : 'Sheet preview failed.';
  }
}
