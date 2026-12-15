import { readProjectLines } from './agent-geometry.ts';

export function uniqueProject(query: string, projects: { id: string; name: string }[]) {
  const exact = projects.filter(p => p.name.toLowerCase() === query.toLowerCase());
  const matches = exact.length ? exact : projects;
  if (!matches.length) throw new Error('No matching project');
  if (matches.length > 1) throw new Error('Ambiguous project. Use listProjects and open by ID.');
  return matches[0].id;
}

interface Roles {
  front: string;
  upperSide: string;
  lowerSide: string;
  back: string;
}

interface ReviewOptions {
  align?: boolean;
  /** Explicit scope|label keys, so multi-frame notes never leak between frames. */
  notes?: Record<string, string>;
}

const required = {
  front: 'A1 A2 A4 B1 C1 C2 C3 C4 D1 D2',
  upperSide: 'A3 E1 E2 E3 F1 F2 F3 F4 F5 F6 F7 G1',
  lowerSide: 'G2 G3 G4 G5 H1 H2 H3 H4 H5',
  back: 'J1 J2 L1 L2 L3',
};

// English rolled arm with a recessed seat and split side sheets. This checks
// geometry, not whether a point actually lands on piping in the photograph.
export function reviewEnglishArm(
  project: Record<string, any>,
  roles: Roles,
  options: ReviewOptions = {}
) {
  const draft = structuredClone(project);
  const views = readProjectLines(draft);
  const changes: string[] = [];
  const warnings: string[] = [];
  if (new Set(Object.values(roles)).size !== 4) throw new Error('Use four distinct frame views');
  for (const role of Object.keys(required) as (keyof Roles)[]) {
    const view = views.find(v => v.viewId === roles[role]);
    if (!view) throw new Error('Unknown view for ' + role);
    for (const label of required[role].split(' ')) {
      const line = view.lines.find(l => l.label === label);
      if (!line?.visible) warnings.push(view.viewId + ': missing or hidden ' + label);
      else if (['A3', 'E1', 'H1', 'F3', 'F4', 'F6', 'G1'].includes(label) && line.points.length < 3)
        warnings.push(view.viewId + ': check curve ' + label);
    }
  }

  for (const [viewId, fixed, moving] of [
    [roles.front, 'B1', 'D2'],
    [roles.lowerSide, 'H1', 'H2'],
  ]) {
    const lines = views.find(v => v.viewId === viewId)!.lines;
    const a = lines.find(l => l.label === fixed);
    const b = lines.find(l => l.label === moving);
    if (!a?.visible || !b?.visible) continue;
    const pairs = [a.from, a.to]
      .flatMap(point =>
        [b.from, b.to].map((p, i) => ({
          point,
          end: i + 1,
          gap: Math.hypot(point.x - p.x, point.y - p.y),
        }))
      )
      .sort((x, y) => x.gap - y.gap);
    const { point, end, gap } = pairs[0];
    // On these upright frame views H1/H2 share the shoulder, not the hem.
    // B1 reaches the lower (front) seat edge where D2 begins.
    const expectedY = fixed === 'H1' ? Math.min(a.from.y, a.to.y) : Math.max(a.from.y, a.to.y);
    const target = end === 1 ? b.from : b.to;
    if (point.y !== expectedY || target.y !== Math.min(b.from.y, b.to.y)) {
      warnings.push(viewId + ': check orientation of ' + fixed + '/' + moving);
      continue;
    }
    if (gap < 1e-8) continue;
    const issue = viewId + ': ' + fixed + '/' + moving;
    // Only snap a unique near miss within six units on the 1000-unit MOS grid.
    const overlays = (draft.mosOverlays?.overlays ?? []).filter(
      (o: { viewId: string }) => o.viewId === viewId
    );
    const pattern = new RegExp('<line\\b[^>]*\\sid="(?:mos[0-9]+_)*m' + moving + 'cm"[^>]*>', 'g');
    const matches = overlays.length === 1 ? overlays[0].svgText.match(pattern) : null;
    if (
      !options.align ||
      gap > 0.006 ||
      pairs[1].gap <= 0.006 ||
      matches?.length !== 1 ||
      a.source !== 'overlay' ||
      b.source !== 'overlay' ||
      b.points.length !== 2
    ) {
      warnings.push(issue + ' check shared endpoint');
      continue;
    }
    const updated = matches[0].replace(
      new RegExp('([xy])' + end + '="[^"]+"', 'g'),
      (_: string, axis: 'x' | 'y') => axis + end + '="' + point[axis] * 1000 + '"'
    );
    overlays[0].svgText = overlays[0].svgText.replace(matches[0], updated);
    changes.push(issue + ' aligned ' + moving);
  }

  for (const [key, note] of Object.entries(options.notes ?? {})) {
    const [scope, label, ...extra] = key.split('|');
    const [id, tab] = scope.split('::tab:');
    const view = views.find(v => v.viewId === id);
    if (
      extra.length ||
      !view?.lines.some(l => l.label === label) ||
      (scope !== id &&
        !draft.views[id].tabs?.tabs?.some(
          (t: { id: string }) => scope === id + '::tab:' + t.id && tab === t.id
        )) ||
      !note.trim() ||
      note.length > 160
    )
      throw new Error('Invalid measurement note ' + key);
    draft.metadata ??= {};
    draft.metadata.measurementNotes ??= {};
    if (draft.metadata.measurementNotes[key] !== note) {
      draft.metadata.measurementNotes[key] = note;
      changes.push('Updated ' + key);
    }
  }
  return { draft, changes, warnings };
}
