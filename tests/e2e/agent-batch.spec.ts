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

test('visual review keeps only approved edits and supports cancellation', async ({ page }) => {
  await page.goto('/');
  await waitForApp(page);
  const spec = VIEW_SPECS[0];
  await seedView(page, spec);
  const start = () =>
    page.evaluate(async viewId => {
      const agent = (window as any).sofapaint.agent;
      const original = await agent.createDraft();
      const points = [
        { x: 0.1, y: 0.5 },
        { x: 0.4, y: 0.2 },
        { x: 0.8, y: 0.6 },
      ];
      const add = { action: 'add', viewId, label: 'A1', points, note: 'Old wording' };
      const { draft } = agent.editDraft(original, [add]);
      (window as any).reviewResult = agent.reviewChanges(
        draft,
        [
          { ...add, action: 'update', note: 'Follow the seam', points: points.slice(1) },
          { ...add, label: 'A2', points: points.slice(0, 2) },
        ],
        [{ viewId, required: ['A2'] }]
      );
    }, spec.id);
  await start();
  const dialog = page.getByRole('dialog', { name: 'Review measurement changes' });
  await expect(dialog).toBeVisible();
  await expect(dialog.locator('svg path')).toHaveCount(2);
  await dialog.getByLabel('Compare detail').selectOption('from');
  const transforms = await dialog
    .locator('.vr-layer')
    .evaluateAll(nodes =>
      nodes.map(node => [
        (node as HTMLElement).style.transform,
        (node as HTMLElement).style.transformOrigin,
      ])
    );
  expect(transforms[0][0]).toBe('scale(3)');
  expect(transforms[0]).toEqual(transforms[1]);
  await expect(dialog.getByText('Old wording')).toBeVisible();
  await expect(dialog.getByText('Follow the seam')).toBeVisible();
  await dialog.getByRole('checkbox', { name: 'Keep ' + spec.id + ' A2' }).uncheck();
  await expect(dialog.getByText('No measurement yet')).toBeVisible();
  await dialog.getByRole('button', { name: 'Keep selected in draft' }).click();
  const result = await page.evaluate(async () => {
    const { changes, issues } = await (window as any).reviewResult;
    return { changes, issues, live: await (window as any).sofapaint.agent.getMeasurements() };
  });
  expect(result.changes).toEqual([spec.id + '|A1']);
  expect(result.issues[0].code).toBe('missing');
  expect(result.live).toEqual([]);
  await page.setViewportSize({ width: 390, height: 760 });
  await start();
  await expect(dialog).toBeVisible();
  expect(await dialog.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
  await page.keyboard.press('Escape');
  expect(await page.evaluate(() => (window as any).reviewResult)).toBeNull();
});

test('compares real sheets and inserts only approved changes into a verified cloud copy', async ({
  page,
}) => {
  test.setTimeout(100000);
  await page.goto('/');
  await waitForApp(page);
  const spec = VIEW_SPECS[0];
  await seedView(page, spec);
  await seedView(page, VIEW_SPECS[1]);
  await page.evaluate(async viewId => {
    const agent = (window as any).sofapaint.agent;
    const base = await agent.createDraft();
    const points = [
      { x: 0.2, y: 0.2 },
      { x: 0.7, y: 0.6 },
    ];
    const add = { action: 'add', viewId, label: 'A1', points };
    const { draft } = agent.editDraft(base, [add]);
    (window as any).reviewResult = agent.reviewChanges(draft, [
      { ...add, action: 'update', note: 'Follow the seam' },
      {
        ...add,
        label: 'A2',
        points: [
          { x: 0.3, y: 0.4 },
          { x: 0.7, y: 0.4 },
        ],
      },
    ]);
  }, spec.id);
  const dialog = page.locator('dialog.visual-review');
  await dialog.getByRole('checkbox', { name: 'Keep ' + spec.id + ' A2' }).uncheck();
  await dialog.getByRole('button', { name: 'Full sheets' }).click();
  await expect(dialog.locator('[data-sheets] canvas')).toHaveCount(2, { timeout: 60000 });
  expect(
    await dialog
      .locator('canvas')
      .evaluateAll(nodes => nodes[0].toDataURL() !== nodes[1].toDataURL())
  ).toBe(true);
  await dialog.getByRole('button', { name: 'Enlarge sheets' }).click();
  await dialog.getByLabel('Sheet number').selectOption('2');
  await expect(dialog.locator('canvas[aria-label$="sheet 2"]')).toHaveCount(2);
  await dialog.getByRole('button', { name: 'Fit side by side' }).click();
  const methods: string[] = [];
  let saved: any;
  await page.route('**/rest/v1/projects?*', async route => {
    const req = route.request();
    methods.push(req.method());
    if (req.method() === 'POST') saved = req.postDataJSON();
    await route.fulfill({ json: [{ ...saved, id: 'copy-id' }] });
  });
  await page.evaluate(() =>
    localStorage.setItem(
      'sb-test-auth-token',
      JSON.stringify({ access_token: 'fake', user: { id: 'tester' } })
    )
  );
  await dialog.getByRole('button', { name: 'Save cloud copy…' }).click();
  await dialog.getByLabel('New project name').fill('Reviewed seat');
  await dialog.getByRole('button', { name: 'Save new project' }).click();
  await expect(dialog).toHaveCount(0);
  expect(methods).toEqual(['POST', 'GET']);
  expect(saved.data.projectName).toBe('Reviewed seat');
  expect(saved.data.metadata.measurementNotes[spec.id + '|A1']).toBe('Follow the seam');
  expect(saved.data.mosOverlays.overlays[0].svgText).not.toContain('mA2cm');
  expect(await page.evaluate(async () => (await (window as any).reviewResult).cloudCopy.id)).toBe(
    'copy-id'
  );
  expect(await page.evaluate(() => (window as any).sofapaint.agent.getMeasurements())).toEqual([]);
});
