import { describe, it, expect } from 'vitest';
import { editDraft } from '../../src/modules/agent/agent-batch';
import { checkHealth } from '../../src/modules/agent/agent-health';
import { readProjectLines } from '../../src/modules/agent/agent-geometry';

const base = { views: { seat: { tabs: { tabs: [{ id: 'one' }] } }, arm: {} } };
const points = [
  { x: 0, y: 0 },
  { x: 0.5, y: 0.25 },
  { x: 1, y: 0.5 },
];
const add = { action: 'add' as const, viewId: 'seat', label: 'T6', points };
const update = { ...add, action: 'update' as const };
describe('batch review', () => {
  it('flags a deleted frame even when its label remains on the view', () => {
    const { draft } = editDraft(base, [{ ...add, tabId: 'one', note: 'Follow piping' }]);
    draft.views.seat.tabs.tabs = [];
    expect(checkHealth(draft)).toEqual([{ code: 'orphan-note', viewId: 'seat', labels: ['T6'] }]);
  });
  it('flags empty snapshots and protects strokes without a readable background', () => {
    const project = {
      views: { seat: { metadata: { vectorStrokesByImage: { seat: { T6: { type: 'line' } } } } } },
    };
    expect(checkHealth(project)[0].code).toBe('no-measurements');
    expect(() => editDraft(project, [add])).toThrow(/target/);
  });
  it('checks bounds, duplicate overlay labels and conflicting frame values', () => {
    const { draft } = editDraft(base, [add]);
    const overlays = draft.mosOverlays.overlays;
    overlays[0].svgText = overlays[0].svgText.replace('0,0 500,250', '-10,0 500,250');
    overlays.push(structuredClone(overlays[0]));
    draft.views.seat.metadata = {
      strokeMeasurements: { seat: { T6: { inch: 1 } }, 'seat::tab:one': { T6: { inch: 2 } } },
    };
    expect(checkHealth(draft).map(i => i.code)).toEqual(['duplicate', 'conflict', 'outside-photo']);
    expect(() => editDraft(draft, [update])).toThrow(/Ambiguous/);
  });
  it('round trips curves, straight lines, tags, notes and style without touching the source', () => {
    const { draft, issues } = editDraft(base, [
      {
        ...add,
        tagOffset: { x: -0.1, y: 0.05 },
        note: 'Follow piping',
        tabId: 'one',
        color: '#123456',
      },
      { ...add, label: 'T5', points: points.slice(1) },
    ]);
    expect(issues).toEqual([]);
    expect(base).not.toHaveProperty('mosOverlays');
    expect(draft.metadata.measurementNotes['seat::tab:one|T6']).toBe('Follow piping');
    expect(readProjectLines(draft)[0].lines.map(l => l.points)).toEqual([points.slice(1), points]);
    const next = editDraft(draft, [{ ...update, points: points.slice(0, 2) }]).draft;
    expect(readProjectLines(next)[0].lines[1].points).toHaveLength(2);
    expect(next.mosOverlays.overlays[0].svgText).toContain('#123456');
    expect(next.mosOverlays.overlays[0].tagOffsets.T6.x).toBe(-0.1);
    expect(readProjectLines(draft)[0].lines[1].points).toHaveLength(3);
  });
  it('fails the whole batch for invalid coordinates, collisions, missing frames or ambiguous edits', () => {
    const source = editDraft(base, [add]).draft;
    const original = structuredClone(source);
    for (const invalid of [
      add,
      { ...update, points: [points[0], { x: NaN, y: 1 }] },
      { ...update, color: 'invalid' },
      { ...update, note: 'x', tabId: 'wrong' },
    ])
      expect(() => editDraft(source, [{ ...add, viewId: 'arm' }, invalid])).toThrow();
    expect(source).toEqual(original);
  });
  it('reports exact reverse overlap, explicit gaps, missing lines and stale notes', () => {
    const { draft } = editDraft(base, [
      add,
      { ...add, label: 'T5', points: [...points].reverse() },
    ]);
    draft.metadata = { measurementNotes: { 'seat|Z9': 'old' } };
    const issues = checkHealth(draft, [
      {
        viewId: 'seat',
        required: ['K1'],
        joins: [{ a: 'T5', endA: 'from', b: 'T6', endB: 'from' }],
      },
    ]);
    expect(issues.map(i => i.code)).toEqual(['overlap', 'orphan-note', 'missing', 'gap']);
  });
  it('does not treat blank measurements as zero', () => {
    const { draft } = editDraft(base, [add]);
    draft.views.seat.metadata = {
      strokeMeasurements: { seat: { T6: { inch: null, cm: '' } } },
      strokeVisibilityByImage: { seat: { T6: false } },
    };
    expect(checkHealth(draft)).toEqual([]);
    draft.views.seat.metadata.strokeMeasurements.seat.T6.cm = 25.4;
    expect(checkHealth(draft)[0].code).toBe('hidden');
  });
});
