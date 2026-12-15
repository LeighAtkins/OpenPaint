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
