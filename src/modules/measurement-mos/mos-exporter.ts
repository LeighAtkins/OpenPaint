// @ts-nocheck
/**
 * MOS SVG Exporter — converts Fabric overlay objects back to MOS SVG.
 *
 * Reads current Fabric object positions, converts to MOS coordinates (0–1000),
 * and serialises to a valid SVG string with the MOS v1 viewBox.
 */

import type { MeasurementOverlay, MeasurementOverlayElement, ImageRect, MosPoint } from './types';
import { mosScaleFactor } from './mos-transform';
import { PathUtils } from '../utils/PathUtils';

const MOS_RANGE = 1000;

// ---------------------------------------------------------------------------
// Public API
// ---------------------------------------------------------------------------

/**
 * Export an overlay to an MOS SVG string.
 * Reads live Fabric object positions from the canvas.
 */
export function exportMosSvg(overlay: MeasurementOverlay, imageRect: ImageRect): string {
  const scale = mosScaleFactor(imageRect);
  const lines: string[] = [];

  lines.push(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${MOS_RANGE} ${MOS_RANGE}">`);

  // Style block for default MOS fill/font; individual elements carry their own stroke attribute
  // so class specificity never overrides per-line colors in browsers or re-imports.
  lines.push('  <style>');
  lines.push('    .mos-line { fill: none; }');
  lines.push('    .mos-label { fill: #DF6868; font-family: Arial, sans-serif; }');
  lines.push('  </style>');

  for (const element of overlay.elements.values()) {
    const svgFragment = exportElement(element, imageRect, scale);
    if (svgFragment) {
      lines.push(svgFragment);
    }
  }

  lines.push('</svg>');
  return lines.join('\n');
}

// ---------------------------------------------------------------------------
// Element export
// ---------------------------------------------------------------------------

function exportElement(
  element: MeasurementOverlayElement,
  _imageRect: ImageRect,
  _scale: number
): string | null {
  const id = element.opId;
  const strokeWidth = element.style?.strokeWidth || 1.5;
  const strokeColor = element.style?.strokeColor || '#DF6868';

  switch (element.kind) {
    case 'measureLine': {
      if (element.endpoints.length < 2) return null;
      const p1 = element.endpoints[0].point;
      const p2 = element.endpoints[1].point;

      if (element.ellipse) {
        const cx = (p1.x + p2.x) / 2,
          cy = (p1.y + p2.y) / 2;
        const dash = element.style?.strokeDashArray || [];
        const split = element.style?.splitRatio;
        return `<g id="m${escapeAttr(element.roleToken || 'D')}cm"><ellipse cx="${round(cx)}" cy="${round(cy)}" rx="${round(Math.abs(p2.x - p1.x) / 2)}" ry="${round(Math.abs(p2.y - p1.y) / 2)}" fill="none" stroke="${escapeAttr(strokeColor)}" stroke-width="${round(strokeWidth)}" stroke-dasharray="${dash.join(' ')}" data-ellipse-angle="${element.ellipseAngle || 0}" ${split !== undefined ? `data-split-ratio="${split}" data-dash-first="${element.style?.dashFirst !== false}"` : ''}/></g>`;
      }

      // Validate coordinates are in range
      if (!isValidMosPoint(p1) || !isValidMosPoint(p2)) return null;

      // Skip zero-length lines
      const dx = p2.x - p1.x;
      const dy = p2.y - p1.y;
      if (Math.abs(dx) < 0.1 && Math.abs(dy) < 0.1) return null;

      if (Array.isArray(element.curvePoints) && element.curvePoints.length >= 2) {
        if (!element.curvePoints.every(isValidMosPoint)) return null;
        if (element.curveInterpolation !== 'linear') {
          const anchors = element.curvePoints.map(p => `${p.x},${p.y}`).join(' ');
          return `<path id="${escapeAttr(id)}" d="${escapeAttr(PathUtils.createSmoothPath(element.curvePoints))}" fill="none" stroke="${escapeAttr(strokeColor)}" stroke-width="${round(strokeWidth)}" data-curve-interpolation="smooth" data-curve-anchors="${escapeAttr(anchors)}"/>`;
        }
        const points = element.curvePoints
          .map(point => `${round(point.x)},${round(point.y)}`)
          .join(' ');
        return `<polyline id="${escapeAttr(id)}" points="${points}" fill="none" stroke="${escapeAttr(strokeColor)}" stroke-width="${round(strokeWidth)}" data-curve-interpolation="${element.curveInterpolation || 'smooth'}"/>`;
      }

      let fragment = `  <line id="${escapeAttr(id)}" class="mos-line"`;
      fragment += ` x1="${round(p1.x)}" y1="${round(p1.y)}"`;
      fragment += ` x2="${round(p2.x)}" y2="${round(p2.y)}"`;
      fragment += ` stroke="${escapeAttr(strokeColor)}" stroke-width="${round(strokeWidth)}"`;
      fragment += ' />';

      return fragment;
    }

    case 'leader': {
      if (element.endpoints.length < 1) return null;
      const p = element.endpoints[0].point;
      if (!isValidMosPoint(p)) return null;

      let fragment = `  <circle id="${escapeAttr(id)}" class="mos-line"`;
      fragment += ` cx="${round(p.x)}" cy="${round(p.y)}" r="3"`;
      fragment += ` fill="${escapeAttr(strokeColor)}"`;
      fragment += ' />';
      return fragment;
    }

    case 'shapeHint': {
      if (element.endpoints.length < 1) return null;
      const p = element.endpoints[0].point;
      if (!isValidMosPoint(p)) return null;

      let fragment = `  <circle id="${escapeAttr(id)}"`;
      fragment += ` cx="${round(p.x)}" cy="${round(p.y)}" r="4"`;
      fragment += ` fill="${escapeAttr(strokeColor)}" opacity="0.5"`;
      fragment += ' />';
      return fragment;
    }

    default:
      return null;
  }
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function isValidMosPoint(p: MosPoint): boolean {
  return (
    typeof p.x === 'number' &&
    typeof p.y === 'number' &&
    !isNaN(p.x) &&
    !isNaN(p.y) &&
    p.x >= 0 &&
    p.x <= MOS_RANGE &&
    p.y >= 0 &&
    p.y <= MOS_RANGE
  );
}

function round(n: number): string {
  return (Math.round(n * 100) / 100).toString();
}

function escapeAttr(s: string): string {
  return s
    .replace(/&/g, '&amp;')
    .replace(/"/g, '&quot;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
}
