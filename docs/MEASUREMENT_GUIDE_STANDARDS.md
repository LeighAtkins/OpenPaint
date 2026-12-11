# SofaPaint Measurement Guide & PDF Standards

This guide codifies the upholstery patterning, line placement, framing, and PDF presentation standards for creating or revising customer measurement projects in SofaPaint.

---

## 1. Cross-Check Official Modular MT Diagrams First

Before placing a single line, inspect the matching official Comfort Works diagrams under `public/measurement-guides/Modular MT /` for **every** component on the sofa—not just the side view:

- **Arm & Side Profile:** e.g. `Arm Shape/English Rolled Arm/MT-English-Arm-L.pdf`, `Arm Shape/Round, high back, T-L seat variant/-RA-HB-L.pdf`, `Arm Shape/Round Arm, High Back/-RA-HB.pdf`.
- **Front & Back Frame:** e.g. `Back Shape/High Back, Round Arm/Back-RA-HB.pdf`, `Seat Shape/T-shaped (Recessed)/ST-CS3L(1).pdf`.
- **Cushions:** e.g. `Cushions/Boxed Edge/CC-BE_REV001.pdf`, `Cushions/Rounded L/CC-RL_REV001.pdf`, `Cushions/Boxed Edge, L-shape/CC-L_REV001.pdf`, `Cushions/Knife Edge/CC-KE_REV001.pdf`.

Never invent a letter's meaning when a Modular MT standard defines it:
- On high-back round/English arm sofas (`Back-RA-HB`), **`J2`** is the **outer side height on the back view from arm level down to the bottom upholstery edge** (not a top-crest stub).
- On English Rolled Arms (`MT-English-Arm-L`), **`F1`–`F7`**, **`G1`–`G5`**, **`H1`–`H5`**, and **`E1`–`E3`** have exact seam-anchored meanings (see Section 2).

---

## 2. Real 3D Upholstery Seam Rules (Not 2D Silhouettes)

Customers hold a tape measure against **physical seams, creases, and piping cords**, not 2D photo outlines.

1. **No seam-free silhouette endpoints:**
   - On a **rolled or curved backrest** with no top-front seam, do **not** draw `A3` as a flat straight vertical line stopping at the visual top edge of the front photo—where the customer stops depends on camera angle.
   - Instead, draw **`A3` on the side profile** as a smooth curve starting at the seat-deck crease, sweeping up the inner backrest, **over the rounded crown**, and terminating dead-on the physical rear piping seam (`L1`).
2. **Separate arm front cap (`C1`) from full arm wrap (`E1`):**
   - `C1` measures only the **front vertical rolled cap face** seam-to-seam—do not drag it past the cap seam onto the inner arm.
   - `E1` wraps smoothly over the curved arm roll (from the outside seam over/around the inside arm to the backrest/seat crease).
3. **Capture arm flare & recessed steps on English / T-recessed arms:**
   - Include **`A4`** (front width between the inner arms across the seat deck) alongside **`A2`** (rear width at backrest crease) whenever arms flare outward toward the front.
   - Include **`C4`** (short diagonal/step depth at the front corner where the seat rail projects forward of the recessed arm).
   - Anchor **`E2`** down along the true recessed lower crease where the arm tucks into the seat platform (not floating mid-belly).
   - Anchor **`E3`** across the protruding front seat-rail block forward of the arm's vertical seam.
   - Follow the actual angled outer arm contour for **`C3`** rather than a floating vertical line in mid-arm.
4. **Chain touching dimensions head-to-tail at the exact same vertex:**
   - Connected measurements must meet at one unmistakable corner so there is zero gap or ambiguity:
     - **`B1` + `D2`** share the exact front-top roll/edge of the seat rail (place `D2` directly below `B1`'s front tip).
     - **`H1` + `H2`** share the **exact same top shoulder origin** on the under-roll seam so the straight drop (`H2`) and curved seam (`H1`) are directly comparable.
     - **`F1`, `F2`, `F4`, `F6`** meet cleanly at the backrest-to-arm join seams.
     - **`T2` + `T6`** and **`T6` + `T5`** join at the exact back-arm corner and outer L-wing corner on Rounded-L cushions.
5. **Trace curves with smooth Bezier polylines (`data-curve-interpolation="smooth"`):**
   - Use curved lines for rolled backrest tops (`F3`, `A3`), piped curved seams (`F4`, `G1`, `H1`, `F6`), arm wraps (`E1`), rounded cushion cutouts (`T6`), and curved cushion piping (`K1`).
6. **Separate collinear lines & cluster one arm cleanly:**
   - Never stack two collinear lines on top of each other (e.g., on track arms, place `G1` along the inner arm-top edge and `G2` slightly below on the outer side face so both read clearly).
   - On symmetric front views, cluster arm/depth/rail lines (`E1`, `B1`, `C1`, `C3`, `D2`) cleanly on one side rather than scattering fragments across both arms.
7. **Keep on-canvas notes short, concrete, and cross-referenced:**
   - Use brief seam-anchor notes (*"A3 goes from seat base to back seam at L1"*) and, when frame dimensions are already known, frame-to-cushion sanity checks (*"A2 = 67""*, *"B1 + C4 = 19" + 8" = 27""*) rather than verbose paragraphs.

---

## 3. Framing, Sheet Splitting & Cushions

1. **Tight 4:3 framing on every sheet:**
   - Crop out living-room background clutter (stairs, fireplaces, coffee tables) while keeping exact **4:3 aspect ratio** (`bgWorldRect` / `captureFrame` alignment) so the measured sofa/cushion fills the PDF image frame cleanly.
2. **Split dense side views across two identically framed sheets:**
   - When a side view has 15–20 measurements (such as `MT-English-Arm-L`), split it into two views using the **exact same crop/framing**:
     - **Part 1:** Upper backrest & rolled arm (`F1–F7`, `G1`, `E1–E3`, plus curved `A3`).
     - **Part 2:** Lower side panel, heights & legs (`G2–G5`, `H1–H5`).
   - Identical framing prevents visual disorientation as the customer flips pages.
3. **One sheet per cushion type with explicit `QTY`:**
   - Separate rectangular center seat cushions (`QTY: 1`), mirrored Rounded-L / T-shaped outer seat cushions (`QTY: 2`), and back cushions (`QTY: 3`) onto dedicated tightly zoomed sheets so each sheet has an unambiguous `QTY` box and large, readable boxing thickness arrows (`S4`, `T4`, `K4`).
4. **Clean customer-facing titles:**
   - Omit internal order numbers (`#129357`) from the customer-facing PDF header when exporting for the customer (e.g. `Claire Lafond - RH Classic English Arm Sofa`).

---

## 4. Visual Legibility & Customer Notes

1. **High-contrast lines & tags:**
   - Use saturated, distinct colors across adjacent/crossing lines (e.g. Cobalt Blue `#1D4ED8`, Crimson Red `#DC2626`, Emerald Green `#059669`, Burnt Orange `#EA580C`, Royal Purple `#7C3AED`, Deep Teal `#0F766E`, Berry `#BE185D`).
   - Use `stroke-width="5"` in `0..1000` SVG coordinates and `tagSize: 22` with dark text (`#111827`) and matching tag borders.
   - Never hardcode `stroke: #DF6868` in `.mos-line` `<style>` rules (keep `.mos-line { fill: none; }`).
2. **Custom non-overlapping `tagOffsets`:**
   - Pull tags cleanly off short vertical seams (`S4`, `T4`, `K4`, `H3`, `G4`, `E2`) so arrowheads remain 100% visible.
   - Verify zero tag-to-tag or tag-to-arrow collisions on the rendered PDF.
3. **Make critical measurement instructions visible on the PDF:**
   - Whenever a line wraps out of sight or terminates at a seam shown on another sheet (e.g., *"A3 goes from the base of the seat to the back seam at L1"*, *"E1 goes from the outside seam all the way around the inside arm to the backrest"*), place a concise **on-canvas text callout** (`i-text` with opaque white background, dark text) in empty background space on the photo **and/or** enable **Include measurement notes** in the PDF export dialog so `metadata.measurementNotes` render directly in the table.
4. **Always inspect the actual rendered PDF:**
   - Never trust coordinate math alone—render the real SofaPaint PDF and visually check every sheet for seam accuracy, shared vertices, tag collisions, and legibility before delivering.
