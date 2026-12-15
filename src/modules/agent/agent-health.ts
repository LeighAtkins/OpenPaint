import { overlayLines, readProjectLines, type AgentLine } from './agent-geometry.ts';

export interface ViewChecks {
  viewId: string;
  required?: string[];
  // Declare physical joins explicitly. Nearby independent seams are common.
  joins?: { a: string; endA: 'from' | 'to'; b: string; endB: 'from' | 'to' }[];
}

export interface Finding {
  viewId: string;
  labels: string[];
  code:
    | 'no-measurements'
    | 'missing'
    | 'hidden'
    | 'conflict'
    | 'outside-photo'
    | 'zero-length'
    | 'duplicate'
    | 'orphan-note'
    | 'gap'
    | 'unknown-view'
    | 'overlap';
  gap?: number;
}

export function checkHealth(project: Record<string, any>, checks: ViewChecks[] = []): Finding[] {
  const views = readProjectLines(project);
  const issues: Finding[] = [];
  if (!views.some(view => view.lines.length))
    issues.push({ viewId: '', labels: [], code: 'no-measurements' });
  for (const { viewId, lines } of views) {
    const seen = new Set<string>();
    const paths = new Map<string, string>();
    for (const overlay of project.mosOverlays?.overlays ?? []) {
      if (overlay.viewId !== viewId) continue;
      for (const { label } of overlayLines(overlay.svgText)) {
        if (seen.has(label)) issues.push({ viewId, labels: [label], code: 'duplicate' });
        seen.add(label);
      }
    }
    for (const line of lines) {
      const labels = [line.label];
      if (!line.visible && line.inch !== null) issues.push({ viewId, labels, code: 'hidden' });
      if (line.valueConflict) issues.push({ viewId, labels, code: 'conflict' });
      if (line.points.some(({ x, y }) => x < 0 || y < 0 || x > 1 || y > 1))
        issues.push({ viewId, labels, code: 'outside-photo' });
      if (line.points.every(({ x, y }) => x === line.from.x && y === line.from.y))
        issues.push({ viewId, labels, code: 'zero-length' });
      if (!line.visible) continue;
      const key = JSON.stringify(line.points);
      const other = paths.get(key) ?? paths.get(JSON.stringify([...line.points].reverse()));
      if (other) issues.push({ viewId, labels: [other, line.label], code: 'overlap' });
      paths.set(key, line.label);
    }
  }
  for (const key of Object.keys(project.metadata?.measurementNotes ?? {})) {
    const [scope, label] = key.split('|');
    if (!label) continue;
    const [viewId, tabId] = scope.split('::tab:');
    const missingFrame =
      tabId !== undefined &&
      !project.views?.[viewId]?.tabs?.tabs?.some((tab: { id: string }) => tab.id === tabId);
    if (missingFrame || !views.find(v => v.viewId === viewId)?.lines.some(l => l.label === label))
      issues.push({ viewId, labels: [label], code: 'orphan-note' });
  }
  for (const { viewId, required = [], joins = [] } of checks) {
    const view = views.find(v => v.viewId === viewId);
    if (!view) {
      issues.push({ viewId, labels: [], code: 'unknown-view' });
      continue;
    }
    const lookup = new Map<string, AgentLine>(view.lines.map(l => [l.label, l]));
    for (const label of new Set([...required, ...joins.flatMap(j => [j.a, j.b])])) {
      const line = lookup.get(label);
      if (!line) issues.push({ viewId, labels: [label], code: 'missing' });
      else if (!line.visible && line.inch === null)
        issues.push({ viewId, labels: [label], code: 'hidden' });
    }
    for (const { a, b, endA, endB } of joins) {
      const start = lookup.get(a)?.[endA],
        end = lookup.get(b)?.[endB];
      if (!start || !end) continue;
      const gap = Math.hypot(start.x - end.x, start.y - end.y);
      if (gap > 1e-8) issues.push({ viewId, labels: [a, b], code: 'gap', gap });
    }
  }
  return issues;
}
