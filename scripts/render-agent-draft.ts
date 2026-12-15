// Run against the trusted local editor in a fresh, unsigned browser context.
import { readFile, writeFile } from 'node:fs/promises';
import { chromium } from 'playwright';

const [input, output, settings] = process.argv.slice(2);
if (!input || !output || !settings)
  throw new Error('Usage: node scripts/render-agent-draft.ts draft.json output.pdf settings.json');
const draft = JSON.parse(await readFile(input, 'utf8'));
const { unit, quantities, noteKeys } = JSON.parse(await readFile(settings, 'utf8'));
if (!['inch', 'cm'].includes(unit)) throw new Error('Specify inch or cm');
if (!Array.isArray(noteKeys)) throw new Error('Specify the customer-facing noteKeys array');
const notes = draft.metadata?.measurementNotes ?? {};
draft.metadata ??= {};
draft.metadata.measurementNotes = Object.fromEntries(
  noteKeys.map((key: string) => {
    if (typeof notes[key] !== 'string') throw new Error('Missing note ' + key);
    return [key, notes[key]];
  })
);
for (const view of Object.values(draft.views) as { imageDataURL?: string }[]) {
  if (!view.imageDataURL?.startsWith('data:image/'))
    throw new Error('Embed all photos before rendering');
}
const browser = await chromium.launch({ channel: process.env.CHROME_CHANNEL || undefined });
try {
  const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
  page.setDefaultTimeout(60000);
  await page.goto('http://127.0.0.1:5173/');
  await page.waitForFunction(() =>
    Boolean((window as any).sofapaint?.agent?.exportPdf && (window as any).app?.projectManager)
  );
  await page.evaluate(async data => {
    const pm = (window as any).app.projectManager;
    await pm.loadProjectFromData(data);
    await pm.whenIdle({ timeoutMs: 30000 });
    const loaded = await (window as any).sofapaint.agent.listViews();
    const ids = new Set(loaded.map((v: { viewId: string }) => v.viewId));
    const expected = Object.keys(data.views);
    if (!expected.length || ids.size !== expected.length || expected.some(id => !ids.has(id)))
      throw new Error('Draft did not load all expected views');
    (document.getElementById('projectName') as HTMLInputElement).value =
      data.projectName || data.name;
  }, draft);
  const bytes = await page.evaluate(
    async options => {
      const result = await (window as any).sofapaint.agent.exportPdf(options);
      const blob = await (await fetch(result.url)).blob();
      return new Promise<string>((resolve, reject) => {
        const reader = new FileReader();
        reader.onerror = () => reject(reader.error);
        reader.onload = () => resolve(String(reader.result).split(',')[1]);
        reader.readAsDataURL(blob);
      });
    },
    {
      unit,
      quantities,
      renderer: 'modern',
      quality: 'high',
      includeMeasurementNotes: noteKeys.length > 0,
    }
  );
  await writeFile(output, Buffer.from(bytes, 'base64'), { flag: 'wx' });
} finally {
  await browser.close();
}
