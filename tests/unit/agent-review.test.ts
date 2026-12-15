import { describe, it, expect } from 'vitest';
import { reviewEnglishArm, uniqueProject } from '../../src/modules/agent/agent-review';
import { overlayLines } from '../../src/modules/agent/agent-geometry';

const roles = { front: 'a', upperSide: 'b', lowerSide: 'c', back: 'd' };
function fixture(x = 303) {
  return {
    views: { a: {}, b: {}, c: { tabs: { tabs: [{ id: 'frame' }] } }, d: {} },
    metadata: { measurementNotes: { 'd|other': 'keep' } },
    mosOverlays: {
      overlays: [
        {
          viewId: 'c',
          svgText: `<svg>
      <path id="mos1_mH1cm" data-curve-anchors="300,100 330,200 300,400"/>
      <line id="mos2_mH2cm" x1="${x}" y1="100" x2="300" y2="500" stroke="red"/>
    </svg>`,
        },
      ],
    },
  };
}
describe('detached English arm review', () => {
  it('requires a unique name and prefers an exact match', () => {
    const rows = [
      { id: '1', name: 'Sofa' },
      { id: '2', name: 'Sofa 2' },
    ];
    expect(uniqueProject('sofa', rows)).toBe('1');
    expect(() => uniqueProject('sof', rows)).toThrow(/Ambiguous/);
    expect(() => uniqueProject('sofa', [rows[0], rows[0]])).toThrow(/Ambiguous/);
    expect(() => uniqueProject('none', [])).toThrow(/No matching/);
  });
  it('reports gaps without editing by default and preserves the original when aligning', () => {
    const source = fixture();
    const original = structuredClone(source);
    expect(reviewEnglishArm(source, roles).warnings).toContain('c: H1/H2 check shared endpoint');
    const { draft, changes } = reviewEnglishArm(source, roles, {
      align: true,
      notes: { 'c::tab:frame|H2': 'Straight down' },
    });
    expect(source).toEqual(original);
    expect(changes).toHaveLength(2);
    const svg = draft.mosOverlays.overlays[0].svgText;
    const [curve, line] = overlayLines(svg);
    expect(curve.points).toHaveLength(3);
    expect(line.points[0]).toEqual(curve.points[0]);
    expect(svg).toContain('stroke="red"');
    expect(draft.metadata.measurementNotes).toEqual({
      'd|other': 'keep',
      'c::tab:frame|H2': 'Straight down',
    });
    expect(reviewEnglishArm(draft, roles, { align: true }).changes).toEqual([]);
  });
  it('leaves large gaps and ambiguous overlays for visual review', () => {
    expect(reviewEnglishArm(fixture(360), roles, { align: true }).changes).toEqual([]);
    const source = fixture();
    source.mosOverlays.overlays.push(source.mosOverlays.overlays[0]);
    expect(reviewEnglishArm(source, roles, { align: true }).changes).toEqual([]);
  });
  it('rejects unknown frames and labels', () => {
    for (const key of ['c::tab:wrong|H2', 'c|Z9'])
      expect(() => reviewEnglishArm(fixture(), roles, { notes: { [key]: 'check' } })).toThrow(
        /Invalid/
      );
  });
});
