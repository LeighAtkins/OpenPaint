import { PathUtils } from '../utils/PathUtils';
import { readProjectLines, type NormPoint } from './agent-geometry';
import { checkHealth, type ViewChecks } from './agent-health';

export interface Edit {
  viewId: string;
  label: string;
  action: 'add' | 'update';
  points?: NormPoint[];
  color?: string;
  tagOffset?: NormPoint;
  note?: string;
  tabId?: string;
}

const validPoint = (p: NormPoint, min = 0) =>
  [p.x, p.y].every(n => Number.isFinite(n) && n >= min && n <= 1);

function parseOverlay(svg: string) {
  const doc = new DOMParser().parseFromString(svg, 'image/svg+xml');
  const root = doc.documentElement;
  if (
    root?.localName !== 'svg' ||
    doc.querySelector('parsererror') ||
    root.getAttribute('viewBox') !== '0 0 1000 1000'
  )
    throw new Error('Expected a standard MOS overlay');
  return doc;
}

function changeShape(doc: Document, edit: Edit) {
  const root = doc.documentElement;
  const matches = Array.from(root.querySelectorAll('[id]')).filter(
    e => e.id.replace(/^(mos\d+_)*/, '') === 'm' + edit.label + 'cm'
  );
  if (matches.length !== (edit.action === 'add' ? 0 : 1))
    throw new Error('Missing or ambiguous overlay label ' + edit.label);
  const old = matches[0];
  if (old && (!['line', 'path', 'polyline'].includes(old.localName) || old.parentNode !== root))
    throw new Error('Unsupported measurement shape ' + edit.label);
  let shape = old;
  if (edit.points) {
    const pts = edit.points.map(p => ({ x: p.x * 1000, y: p.y * 1000 }));
    const first = pts[0],
      last = pts[pts.length - 1];
    if (
      pts.length < 2 ||
      !edit.points.every(p => validPoint(p)) ||
      Math.hypot(first.x - last.x, first.y - last.y) < 0.1
    )
      throw new Error('Invalid geometry ' + edit.label);
    shape = doc.createElementNS('http://www.w3.org/2000/svg', pts.length === 2 ? 'line' : 'path');
    shape.setAttribute('id', old?.id ?? 'm' + edit.label + 'cm');
    shape.setAttribute('fill', 'none');
    shape.setAttribute('stroke', old?.getAttribute('stroke') ?? '#1D4ED8');
    shape.setAttribute('stroke-width', old?.getAttribute('stroke-width') ?? '5');
    if (pts.length === 2) {
      for (const [i, p] of pts.entries()) {
        shape.setAttribute('x' + (i + 1), String(p.x));
        shape.setAttribute('y' + (i + 1), String(p.y));
      }
    } else {
      shape.setAttribute('d', PathUtils.createSmoothPath(pts));
      shape.setAttribute('data-curve-interpolation', 'smooth');
      shape.setAttribute('data-curve-anchors', pts.map(p => p.x + ',' + p.y).join(' '));
    }
    if (old) root.replaceChild(shape, old);
    else root.appendChild(shape);
  }
  if (edit.color !== undefined) {
    if (!/^#[a-f0-9]{6}$/i.test(edit.color)) throw new Error('Expected hex color');
    shape.setAttribute('stroke', edit.color);
  }
}

// A failed batch discards the private copy. No canvas, history or cloud writes.
export function editDraft(project: Record<string, any>, edits: Edit[], checks: ViewChecks[] = []) {
  const draft = structuredClone(project);
  const views = readProjectLines(draft);
  const touched = new Set<string>();
  const documents = new Map<{ svgText: string }, Document>();
  for (const edit of edits) {
    const { viewId, label, action, points, color, tagOffset, note, tabId } = edit;
    const view = views.find(v => v.viewId === viewId);
    const key = viewId + '|' + label;
    if (
      !view ||
      !/^[A-Z]+\d*$/.test(label) ||
      touched.has(key) ||
      !['add', 'update'].includes(action)
    )
      throw new Error('Invalid or repeated target ' + key);
    touched.add(key);
    const line = view.lines.find(l => l.label === label);
    const savedStrokes = draft.views[viewId].metadata?.vectorStrokesByImage ?? {};
    const hasStroke = Object.values(savedStrokes).some(
      bucket => bucket && Object.prototype.hasOwnProperty.call(bucket, label)
    );
    if (action === 'add' ? line || hasStroke || !points : !line)
      throw new Error('Check add/update target ' + key);
    if (note !== undefined) {
      if (typeof note !== 'string' || !note.trim() || note.length > 160)
        throw new Error('Invalid note');
      if (
        tabId !== undefined &&
        !draft.views[viewId].tabs?.tabs?.some((t: { id: string }) => t.id === tabId)
      )
        throw new Error('Unknown frame');
      draft.metadata ??= {};
      draft.metadata.measurementNotes ??= {};
      const scope = tabId === undefined ? viewId : viewId + '::tab:' + tabId;
      draft.metadata.measurementNotes[scope + '|' + label] = note.trim();
    }
    if (!points && color === undefined && tagOffset === undefined) {
      if (note === undefined) throw new Error('Empty edit');
      continue;
    }
    if (line?.source === 'stroke') throw new Error('Manual geometry is protected: ' + key);
    const store = (draft.mosOverlays ??= { overlays: [], nextOverlayIndex: 0 });
    const overlays = store.overlays.filter((o: { viewId: string }) => o.viewId === viewId);
    if (overlays.length > 1) throw new Error('Ambiguous overlay ' + viewId);
    let overlay = overlays[0];
    if (!overlay) {
      const overlayIndex = store.nextOverlayIndex ?? store.overlays.length;
      store.nextOverlayIndex = overlayIndex + 1;
      overlay = {
        viewId,
        overlayIndex,
        id: 'mos_overlay_' + overlayIndex,
        svgText: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1000 1000"></svg>',
      };
      store.overlays.push(overlay);
    }
    const doc = documents.get(overlay) ?? parseOverlay(overlay.svgText);
    documents.set(overlay, doc);
    changeShape(doc, edit);
    if (tagOffset !== undefined) {
      if (!validPoint(tagOffset, -1)) throw new Error('Invalid tag offset');
      overlay.tagOffsets ??= {};
      overlay.tagOffsets[label] = { ...tagOffset };
    }
  }
  for (const [overlay, doc] of documents)
    overlay.svgText = new XMLSerializer().serializeToString(doc.documentElement);
  return { draft, changes: [...touched], issues: checkHealth(draft, checks) };
}
