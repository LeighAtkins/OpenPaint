import { editDraft, type Edit } from './agent-batch';
import { readProjectLines, type AgentLine } from './agent-geometry';
import type { ViewChecks } from './agent-health';
import { PathUtils } from '../utils/PathUtils';
import '../../styles/visual-review.css';

type Snapshot = Record<string, any>;
type Result = ReturnType<typeof editDraft>;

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
  checks: ViewChecks[] = []
): Promise<Result | null> {
  if (!edits.length) throw new Error('Provide at least one change');
  if (document.querySelector('dialog.visual-review')) throw new Error('A review is already open');
  // Freeze the proposal for the duration of the human review.
  const [original, batch, rules] = structuredClone([source, edits, checks] as const);
  const proposal = editDraft(original, batch, rules);
  const versions = [original, proposal.draft].map(project => ({
    project,
    views: readProjectLines(project),
  }));
  const selected = batch.map(() => true);
  const dialog = document.createElement('dialog');
  dialog.className = 'visual-review';
  dialog.setAttribute('aria-label', 'Review measurement changes');
  dialog.innerHTML = `<header><h2>Review changes</h2><button type="button" data-cancel>Cancel</button></header>
  <div class="vr-body"><nav aria-label="Proposed edits"></nav><main>
  <div class="vr-tools"><h2></h2><select aria-label="Compare detail">
  <option value="all">Full photo</option><option value="from">Start point · 3×</option>
  <option value="to">End point · 3×</option></select></div><div class="vr-pair"></div>
  <small>Selected measurement only. Tag positions are approximate. Check the final PDF for layout.</small>
  </main></div><footer><output aria-live="polite"></output><button type="button" data-keep>Keep selected in draft</button></footer>`;
  const nav = dialog.querySelector('nav')!;
  const buttons: HTMLButtonElement[] = [];
  const keep = dialog.querySelector<HTMLButtonElement>('[data-keep]')!;
  function count() {
    const n = selected.filter(Boolean).length;
    dialog.querySelector('output')!.textContent = n + ' of ' + batch.length + ' selected';
    keep.disabled = !n;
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
    button.onclick = () => focusEdit(i);
    buttons.push(button);
    row.append(box, button);
    nav.append(row);
  });
  count();
  focusEdit(0);
  return new Promise((resolve, reject) => {
    dialog.querySelector<HTMLButtonElement>('[data-cancel]')!.onclick = () => dialog.close();
    keep.onclick = () => dialog.close('keep');
    dialog.onclose = () => {
      dialog.remove();
      try {
        resolve(
          dialog.returnValue === 'keep'
            ? editDraft(
                original,
                batch.filter((_, i) => selected[i]),
                rules
              )
            : null
        );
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
