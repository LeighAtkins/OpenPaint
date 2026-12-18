# Reviewing a detached English arm draft

Use the signed-in editor's `window.sofapaint.agent.help()` to discover operations. Finish any unsaved work before opening a different project. Use `listProjects(search)` and confirm the customer, model and ID. Name lookup rejects ties.

```ts
const agent = window.sofapaint.agent;
const { views } = await agent.openProject(projectId);
const roles = { front: 'front', upperSide: 'side', lowerSide: 'side-1', back: 'back' };
const review = await agent.reviewEnglishArm(roles);
console.log(review.warnings);
```

Check the returned view IDs and photos before assigning roles. This template covers an upright recessed English arm frame with two side sheets. It flags missing or hidden labels and checks curves and two joins. It cannot judge physical seam placement. Compare the pictures, cushions and notes to [the guide standards](MEASUREMENT_GUIDE_STANDARDS.md).

After visual review, request a fresh copy with optional corrections. Use the actual tab IDs from the draft. Multi-frame notes use `view::tab:tabId|label`.

```ts
const scope = roles.back + '::tab:' + review.draft.views[roles.back].tabs.activeTabId;
const key = scope + '|J2';
const { draft, changes, warnings } = await agent.reviewEnglishArm(roles, {
  align: true,
  notes: { [key]: 'Measure from arm level down the outer edge to the bottom of the upholstery.' },
});
```

Alignment only moves the straight D2 or H2 endpoint within 6 units on a 1000-unit photo grid. Check changes and resolve warnings before delivery. Save the returned draft as local JSON with embedded photos. Keep customer files outside Git. Neither review call writes back. Calling `agent.exportPdf()` in the original tab would export the original.

## Render the detached copy

With the trusted local editor running on port 5173 via `npm run dev`, run the following on Node 24 with Playwright Chromium installed. Set `CHROME_CHANNEL=chrome` to use local Chrome.

```sh
node scripts/render-agent-draft.ts draft.json review.pdf settings.json
```

Use a new output path. The renderer launches a fresh browser context and prints only notes listed in the settings file. Use actual keys from the draft and quantities from the order.

```json
{"unit":"inch","quantities":{"cushion":1},"noteKeys":["back::tab:example|J2"]}
```

Inspect every exported page for clipping, duplicate fields, units and legibility. Retain the original cloud revision until the customer-facing copy is approved.

## Batch edits for any furniture type

Use the browser API on a project snapshot. The example assumes an existing T5 and a new T6. Replace the sample coordinates with verified seam anchors from the actual photo.

```ts
const agent = window.sofapaint.agent;
const source = await agent.createDraft();
const checks = [{
  viewId: 'seat',
  required: ['T5', 'T6'],
  joins: [{ a: 'T5', endA: 'to', b: 'T6', endB: 'from' }],
}];
const before = agent.checkHealth(source, checks);
const corner = { x: 0.6, y: 0.3 };
const result = agent.editDraft(source, [
  { action: 'update', viewId: 'seat', label: 'T5',
    points: [{ x: 0.4, y: 0.2 }, corner] },
  { action: 'add', viewId: 'seat', label: 'T6',
    points: [corner, { x: 0.65, y: 0.5 }, { x: 0.8, y: 0.6 }],
    color: '#1D4ED8', tagOffset: { x: 0.03, y: -0.05 },
    note: 'Follow the curved piping around the arm cutout.' },
], checks);
console.log(before, result.changes, result.issues);
```

Pass `result.draft` into the next batch or isolated renderer. Each target may appear once per call. An invalid edit throws and leaves the input intact. To reject changes, omit those edits and reapply the remaining batch to the source. Never log the full snapshot, which contains customer photos.

- Use uppercase labels and normalized photo coordinates. Two points give a straight line. More points give a smooth curve. Tag offsets are signed fractions of photo width and height.
- Geometry, colour and offset updates require a single standard MOS overlay. Manual strokes support notes only. Provide `tabId` for a frame-specific note, which takes precedence over a view note on export.
- Findings include the view and affected labels. A blank view ID means the whole project has no readable measurements. Gaps are normalized distances between explicitly requested endpoints. Overlap means identical anchor arrays in either direction. Bounds refer to the photo, not a cropped PDF frame.
- Findings are review prompts. Hidden measurements may be intentional. Check the actual PDF for label collisions, clipping and instruction accuracy. No findings cannot establish that the physical seams are correct.

## Review a proposed batch with the user

In the editor, call `const reviewed = await agent.reviewChanges(source, edits, checks)` with the same arguments as `editDraft`. Let the user choose edits in the dialog. Each checkbox covers one measurement and all its proposed changes. Selecting a row shows the original and proposal, even when unchecked. Both close-ups centre on the proposed endpoint so a move remains visible.

Cancel or Escape returns `null`. Stop there on cancellation. Otherwise inspect `reviewed.issues`, recalculated for only the selected changes, and render `reviewed.draft` separately. Nothing is saved or loaded into the live editor. Single measurement mode isolates one measurement on the embedded photo. It approximates tag placement and hand-drawn paths, and excludes other lines and capture-frame cropping.

## Full sheets and cloud copies

Choose **Full sheets** to compare the original PDF with the currently checked changes. Selecting a different checkbox rebuilds the preview. Use the sheet number to navigate both PDFs together or enlarge them for reading. The production PDF exporter runs in disposable editor frames. The preview defaults to inches with measurement notes enabled. Set the fourth argument to match the intended delivery settings, for example `{ unit: 'cm', quantities: { cushion: 2 }, includeMeasurementNotes: false }`. The preview permits unresolved measurement conflicts, so check the returned issues before delivery.

**Keep selected in draft** stays local. **Save cloud copy…** asks the signed-in user for a distinct name. Only **Save new project** inserts a project and verifies it by reading back its save proof. The original stays active. The returned result includes `cloudCopy.id` and `cloudCopy.name` on success. The copy uses the draft's embedded photos and the standard 50 MB cloud payload limit. If verification fails, check My Projects before retrying because the insert may have succeeded.
