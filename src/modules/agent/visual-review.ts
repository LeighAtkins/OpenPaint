import { cloudSaveService } from '../../services/cloud/cloudSaveService';
import type { SheetOptions } from './review-sheets';
import { editDraft, type Edit } from './agent-batch';
import { readProjectLines, type AgentLine } from './agent-geometry';
import type { ViewChecks } from './agent-health';
import { PathUtils } from '../utils/PathUtils';
import '../../styles/visual-review.css';

type Snapshot = Record<string, any>;
type Result = ReturnType<typeof editDraft> & { cloudCopy?: { id: string; name: string } };

function describeEdit(edit: Edit) {
  return [
    edit.action === 'add' ? 'New line' : edit.points ? 'Geometry' : '',
    edit.color ? 'Colour' : '',
    edit.tagOffset ? 'Tag position' : '',
    edit.note ? 'Instruction' : '',
  ]
    .filter(Boolean)
    .join(' · ');
}

// Render only the selected measurement, with the same photo coordinates on both sides.
function comparison(project: Snapshot, edit: Edit, line: AgentLine | undefined, title: string) {
  const { viewId, label, tabId } = edit;
  const photo = project.views[viewId].imageDataURL;
  const panel = document.createElement('section');
  panel.innerHTML = '<h3></h3><div class="vr-photo"></div><p></p>';
  panel.querySelector('h3')!.textContent = title;
  const frame = panel.querySelector<HTMLElement>('.vr-photo')!;
  const caption = panel.querySelector('p')!;
  const notes = project.metadata?.measurementNotes;
  caption.textContent = !line
    ? 'No measurement yet'
    : (tabId && notes?.[viewId + '::tab:' + tabId + '|' + label]) ||
      notes?.[viewId + '|' + label] ||
      'No instruction';
  if (typeof photo !== 'string' || !photo.startsWith('data:image/')) {
    frame.textContent = 'Photo unavailable. Reopen the project and capture a fresh draft.';
    return panel;
  }
  const image = document.createElement('img');
  image.alt = viewId + ' · ' + title;
  image.onerror = () => {
    frame.textContent = 'Could not decode the photo.';
  };
  image.src = photo;
  const layer = document.createElement('div');
  layer.className = 'vr-layer';
  frame.append(layer);
  layer.append(image);
  if (!line) return panel;
  const overlay = project.mosOverlays?.overlays?.find(
    (o: { viewId: string }) => o.viewId === viewId
  );
  const doc = overlay && new DOMParser().parseFromString(overlay.svgText, 'image/svg+xml');
  const shape = Array.from<Element>(doc?.querySelectorAll('[id]') ?? []).find(
    e => e.id.replace(/^(mos\d+_)*/, '') === 'm' + label + 'cm'
  );
  const stroke = shape?.getAttribute('stroke');
  const color = stroke && /^#[a-f\d]{6}$/i.test(stroke) ? stroke : '#165bcc';
  const points = line.points.map(p => ({ x: p.x * 1000, y: p.y * 1000 }));
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 1000 1000');
  svg.setAttribute('preserveAspectRatio', 'none');
  const path = document.createElementNS(svg.namespaceURI, 'path');
  const d =
    shape?.localName === 'path'
      ? PathUtils.createSmoothPath(points)
      : 'M' + points.map(p => p.x + ',' + p.y).join(' L');
  path.setAttribute('d', d);
  path.setAttribute('stroke', color);
  path.setAttribute('stroke-width', '3');
  path.setAttribute('vector-effect', 'non-scaling-stroke');
  path.setAttribute('fill', 'none');
  svg.append(path);
  layer.append(svg);
  const offset = overlay?.tagOffsets?.[label] ?? { x: 0, y: 0 };
  const tag = document.createElement('b');
  tag.textContent = label;
  tag.style.borderColor = color;
  for (const axis of ['x', 'y'] as const) {
    const values = line.points.map(p => p[axis]);
    const middle = (Math.min(...values) + Math.max(...values)) / 2;
    tag.style[axis === 'x' ? 'left' : 'top'] = (middle + offset[axis]) * 100 + '%';
  }
  layer.append(tag);
  return panel;
}

export async function reviewChanges(
  source: Snapshot,
  edits: Edit[],
  checks: ViewChecks[] = [],
  sheetOptions: SheetOptions = {}
): Promise<Result | null> {
  if (!edits.length) throw new Error('Provide at least one change');
  if (document.querySelector('dialog.visual-review')) throw new Error('A review is already open');
  // Freeze the proposal for the duration of the human review.
  const [original, batch, rules, settings] = structuredClone([
    source,
    edits,
    checks,
    sheetOptions,
  ] as const);
  const proposal = editDraft(original, batch, rules);
  const versions = [original, proposal.draft].map(project => ({
    project,
    views: readProjectLines(project),
  }));
  const selected = batch.map(() => true);
  const dialog = document.createElement('dialog');
  dialog.className = 'visual-review';
  dialog.setAttribute('aria-label', 'Review measurement changes');
  dialog.innerHTML = `<header><h2>Review changes</h2><button type="button" data-mode aria-pressed="false">Full sheets</button><button type="button" data-cancel>Cancel</button></header>
  <div class="vr-body"><nav aria-label="Proposed edits"></nav><main>
  <div data-sheets hidden></div><div data-detail><div class="vr-tools"><h2></h2><select aria-label="Compare detail">
  <option value="all">Full photo</option><option value="from">Start point · 3×</option>
  <option value="to">End point · 3×</option></select></div><div class="vr-pair"></div>
  <small>Selected measurement only. Tag positions are approximate. Check the final PDF for layout.</small>
  </div></main></div>
  <div data-copy hidden><label>New project name <input maxlength="150" type="text"></label>
  <button type="button" data-save>Save new project</button><span role="alert"></span></div>
  <footer><output aria-live="polite"></output><button type="button" data-name>Save cloud copy…</button><button type="button" data-keep>Keep selected in draft</button></footer>`;
  const nav = dialog.querySelector('nav')!;
  const buttons: HTMLButtonElement[] = [];
  const keep = dialog.querySelector<HTMLButtonElement>('[data-keep]')!;
  const nameButton = dialog.querySelector<HTMLButtonElement>('[data-name]')!;
  const form = dialog.querySelector<HTMLElement>('[data-copy]')!;
  const input = form.querySelector('input')!;
  const save = form.querySelector('button')!;
  const message = form.querySelector('span')!;
  const mode = dialog.querySelector<HTMLButtonElement>('[data-mode]')!;
  const sheets = dialog.querySelector<HTMLElement>('[data-sheets]')!;
  const detail = dialog.querySelector<HTMLElement>('[data-detail]')!;
  const chosen = () =>
    editDraft(
      original,
      batch.filter((_, i) => selected[i]),
      rules
    );
  let preview: AbortController | undefined;
  function updateSheets() {
    preview?.abort();
    if (sheets.hidden) {
      sheets.replaceChildren();
      return;
    }
    const controller = (preview = new AbortController());
    sheets.textContent = 'Preparing sheets…';
    import('./review-sheets')
      .then(({ showSheets }) => {
        if (!controller.signal.aborted)
          return showSheets(sheets, [original, chosen().draft], settings, controller.signal);
      })
      .catch(() => {
        if (!controller.signal.aborted) sheets.textContent = 'Could not load sheet renderer.';
      });
  }
  mode.onclick = () => {
    sheets.hidden = !sheets.hidden;
    detail.hidden = !sheets.hidden;
    mode.setAttribute('aria-pressed', String(!sheets.hidden));
    mode.textContent = sheets.hidden ? 'Full sheets' : 'Single measurement';
    updateSheets();
  };
  nameButton.onclick = () => {
    form.hidden = !form.hidden;
    if (!form.hidden) {
      input.value ||= (original.projectName || original.name || 'Project') + ' — Reviewed';
      input.focus();
      input.select();
    }
  };
  function count() {
    const n = selected.filter(Boolean).length;
    dialog.querySelector('output')!.textContent = n + ' of ' + batch.length + ' selected';
    keep.disabled = nameButton.disabled = save.disabled = !n;
    message.textContent = '';
    updateSheets();
  }
  const zoom = dialog.querySelector('select')!;
  let active = 0;
  function applyZoom() {
    const edit = batch[active];
    const target = versions[1].views
      .find(v => v.viewId === edit.viewId)
      ?.lines.find(l => l.label === edit.label);
    const point = zoom.value === 'from' ? target?.from : target?.to;
    const origin = (n: number) => Math.min(100, Math.max(0, (3 * n - 0.5) * 50)) + '%';
    for (const layer of dialog.querySelectorAll<HTMLElement>('.vr-layer')) {
      layer.style.transform = zoom.value === 'all' ? 'none' : 'scale(3)';
      if (point) layer.style.transformOrigin = origin(point.x) + ' ' + origin(point.y);
    }
  }
  zoom.onchange = applyZoom;
  dialog.onkeydown = event => event.stopPropagation();
  function focusEdit(index: number) {
    active = index;
    const edit = batch[index];
    buttons.forEach((button, i) => button.setAttribute('aria-current', String(i === index)));
    const view = versions[0].views.find(v => v.viewId === edit.viewId)!;
    dialog.querySelector('main h2')!.textContent = view.title + ' / ' + edit.label;
    dialog.querySelector('.vr-pair')!.replaceChildren(
      ...versions.map(({ project, views }, i) => {
        const line = views
          .find(v => v.viewId === edit.viewId)
          ?.lines.find(l => l.label === edit.label);
        return comparison(project, edit, line, i ? 'Proposed' : 'Original');
      })
    );
    applyZoom();
  }
  batch.forEach((edit, i) => {
    const row = document.createElement('div');
    const box = document.createElement('input');
    box.type = 'checkbox';
    box.checked = true;
    box.setAttribute('aria-label', 'Keep ' + edit.viewId + ' ' + edit.label);
    box.onchange = () => {
      selected[i] = box.checked;
      count();
      focusEdit(i);
    };
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = edit.viewId + ' / ' + edit.label;
    const detail = document.createElement('small');
    detail.textContent = describeEdit(edit);
    button.append(detail);
    button.onclick = () => {
      if (!sheets.hidden) mode.click();
      focusEdit(i);
    };
    buttons.push(button);
    row.append(box, button);
    nav.append(row);
  });
  count();
  focusEdit(0);
  return new Promise((resolve, reject) => {
    dialog.querySelector<HTMLButtonElement>('[data-cancel]')!.onclick = () => dialog.close();
    keep.onclick = () => dialog.close('keep');
    let saved: Result | undefined;
    let saving = false;
    dialog.oncancel = event => {
      if (saving) event.preventDefault();
    };
    save.onclick = async () => {
      if (saving) return;
      saving = true;
      message.textContent = 'Saving and verifying copy…';
      const controls = dialog.querySelectorAll<
        HTMLInputElement | HTMLButtonElement | HTMLSelectElement
      >('button,input,select');
      controls.forEach(el => (el.disabled = true));
      try {
        const result = chosen();
        const copy = await cloudSaveService.saveCopy(input.value, result.draft);
        if (!copy.success) throw copy.error;
        saved = { ...result, cloudCopy: { id: copy.data.id, name: copy.data.name } };
        dialog.close('saved');
        (window as any).showStatusMessage?.(
          'Verified cloud copy saved in My Projects. The original is still open.',
          'success'
        );
      } catch (error) {
        message.textContent =
          error instanceof Error
            ? error.message
            : 'Could not verify the copy. Check My Projects before retrying.';
        controls.forEach(el => (el.disabled = false));
      } finally {
        saving = false;
      }
    };
    dialog.onclose = () => {
      preview?.abort();
      dialog.remove();
      try {
        resolve(saved ?? (dialog.returnValue === 'keep' ? chosen() : null));
      } catch (error) {
        reject(error instanceof Error ? error : new Error(String(error)));
      }
    };
    document.body.append(dialog);
    try {
      dialog.showModal();
    } catch (error) {
      dialog.remove();
      reject(error instanceof Error ? error : new Error(String(error)));
    }
  });
}
