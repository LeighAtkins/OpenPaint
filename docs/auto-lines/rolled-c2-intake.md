# Held-out rolled-arm C2 intake

Copy [the empty manifest](rolled-c2-intake.json) to a private working folder. Fill three to five slots, one original front photograph per distinct household. Keep customer photos, populated manifests and review notes in that folder.

1. Inspect the clean photograph and the rolled-front SofaPaint guide. The ordinary rolled arm must show the guide-side front cap, its waist seam and both tape contacts. Record the source project or order, other known aliases and a nonpersonal household key. Group alternate covers, cropped exports, companion views and repeat orders for the same sofa.
2. Check the original and its available companions against both training inventories and previous development cases. Check byte matches, resized/cropped matches, and project or household aliases. Inspect plausible visual matches side by side. Record the search method, closest matches and reviewer decision in a private evidence file. An uncertain match leaves the slot pending. The known Hyde family (g_92) and the previously studied cream sofa are development cases.
3. Record the exact SHA-256 of each manifest reviewed and of the original photo. A new filename or missing project key alone cannot clear a household. The checker verifies the photo bytes, source identities, distinct slots, review records and manifest versions. A reviewer decides visual correspondence and seam visibility.
4. Once the user approves the cohort and the check passes, freeze the worker and input hashes before opening any independent endpoint or route marks. Store reference marks separately. Leave C2 inference paused until intake is approved.

Replace a null slot with a record of this form. Paths are relative to the private intake file.

```json
{
  "original": "front.jpg",
  "sha256": "<original SHA-256>",
  "household": "<private household key>",
  "sourceKeys": ["<source order or project key>"],
  "approvedBy": "<reviewer>",
  "ordinaryRolledFrontVisible": true,
  "priorDevelopmentExposure": "clear",
  "exposureReview": {
    "v2_pipeline/unified_manifest.json": {
      "manifestSha256": "<reviewed v2 SHA-256>",
      "evidenceFile": "v2-review.md"
    },
    "v3_pipeline/v3_manifest.json": {
      "manifestSha256": "<reviewed v3 SHA-256>",
      "evidenceFile": "v3-review.md"
    }
  }
}
```

Run from the repository with Node 24. A pending or rejected intake exits with status 1.

```sh
node scripts/check-rolled-c2-intake.ts /path/to/private/intake.json /path/to/line_pipeline
```
