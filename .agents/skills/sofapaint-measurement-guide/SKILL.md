---
name: sofapaint-measurement-guide
description: Standards and step-by-step workflow for creating, auditing, or redoing SofaPaint customer measurement projects and fillable PDFs with accurate 3D upholstery seam placement, Modular MT cross-checks, tight framing, and clear customer callouts.
---

# SofaPaint Measurement Guide Skill

Use this skill whenever asked to create, audit, benchmark, or redo a SofaPaint measurement project or customer measurement PDF.

## Authoritative Reference

Read [`docs/MEASUREMENT_GUIDE_STANDARDS.md`](../../../docs/MEASUREMENT_GUIDE_STANDARDS.md) for the complete specification.

## Required Workflow

1. **Identify the sofa architecture & cross-check Modular MT PDFs first**
   - Inspect every customer photo cleanly before placing lines.
   - Check matching diagrams in `public/measurement-guides/Modular MT /` for **all** views (side arm profile, front/back frame, recessed/square seat, and every cushion shape).
   - Never guess a letter's definition if a Modular MT guide already defines it (e.g., `J2` on `Back-RA-HB` is outer back side height from arm level to bottom edge; `H1`/`H2` on `MT-English-Arm-L` share the same top shoulder point).

2. **Frame cleanly (4:3 tight crops & split dense sheets)**
   - Crop clutter out of wide photos using clean 4:3 crops so the sofa/cushion fills the PDF frame.
   - Split dense side guides (15+ lines like `MT-English-Arm-L`) across two identically framed sheets (Part 1: Backrest & Arm Roll; Part 2: Lower Side Panel & Heights).
   - Give each distinct cushion shape its own zoomed sheet with explicit `QTY`.

3. **Place lines on real 3D physical seams (using a 0..1000 grid)**
   - Generate a 0..1000 coordinate grid over each cropped photo before choosing coordinates—never eyeball blindly.
   - **No seam-free silhouette endpoints:** On rolled/curved backs with no front top seam, draw `A3` in profile on the side view curving over the crest to the physical rear piping seam (`L1`).
   - **Separate front cap (`C1`) from full arm wrap (`E1`)** and include inner-arm front width (`A4`) and recessed front corner (`C4`) when applicable.
   - **Chain connected lines head-to-tail at one shared vertex:** `B1`+`D2` at the front seat-rail edge, `H1`+`H2` at the exact under-roll shoulder, `F1`+`F2`+`F4` at backrest joins, `T2`+`T6`+`T5` at cushion corners.
   - **Use smooth curves** (`data-curve-interpolation="smooth"`) wherever fabric curves (`A3`, `E1`, `F3`, `F4`, `F6`, `G1`, `H1`, `T6`, `K1`).

4. **Style for print legibility & add explicit callout notes**
   - High-contrast distinct colors (`#1D4ED8`, `#DC2626`, `#059669`, `#EA580C`, `#7C3AED`, `#0F766E`, `#BE185D`), `stroke-width="5"`, `tagSize: 22`, dark text `#111827`, matching colored tag borders, and `.mos-line { fill: none; }` (no hardcoded `#DF6868` override).
   - Offset tags off short seams (`S4`, `T4`, `K4`, `H3`, `G4`, `E2`) so arrowheads stay uncovered.
   - Add concise **on-canvas text callouts** (white fill, dark text, placed in open background space) for any line that wraps out of view or terminates at a seam on another sheet (e.g., `A3` to `L1`, `E1` around inside arm). Also populate `metadata.measurementNotes` cleanly.
   - Keep customer-facing PDF titles free of internal order numbers unless requested.

5. **Render and visually verify the real PDF**
   - Render the project through SofaPaint's real Fabric.js canvas + PDF pipeline and inspect every page visually before saving or sharing.
   - Check: seam accuracy, shared vertices, zero overlapping tags, clear callout readability, and no unintended duplicate letters across tables.
