import { test, expect, waitForApp } from './fixtures';
import { seedView, VIEW_SPECS } from './helpers/stability-workflow';

test('agent batches stay detached and reload through the MOS importer', async ({ page }) => {
  await page.goto('/');
  await waitForApp(page);
  const spec = VIEW_SPECS[0];
  await seedView(page, spec);
  const result = await page.evaluate(async viewId => {
    const agent = (window as any).sofapaint.agent;
    const original = await agent.createDraft();
    const points = [
      { x: 0.1, y: 0.5 },
      { x: 0.4, y: 0.2 },
      { x: 0.8, y: 0.6 },
    ];
    const { draft } = agent.editDraft(original, [
      { action: 'add', viewId, label: 'A1', points, color: '#123456', note: 'Follow the seam' },
      { action: 'add', viewId, label: 'A2', points: points.slice(1) },
    ]);
    const live = await agent.getMeasurements(viewId);
    const pm = window.app!.projectManager;
    await pm.loadProjectFromData(draft);
    await pm.whenIdle();
    const after = await agent.createDraft();
    return {
      live,
      lines: await agent.getMeasurements(viewId),
      note: after.metadata.measurementNotes?.[viewId + '|A1'],
    };
  }, spec.id);
  expect(result.live).toEqual([]);
  expect(result.lines.map(l => l.label)).toEqual(['A1', 'A2']);
  expect(result.lines[0].points).toHaveLength(3);
  expect(result.note).toBe('Follow the seam');
});
