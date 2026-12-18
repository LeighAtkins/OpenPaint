// Tag Manager
/* eslint-disable @typescript-eslint/no-unused-vars, @typescript-eslint/no-misused-promises, @typescript-eslint/prefer-regexp-exec, prefer-rest-params */
/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
// Creates draggable, resizable tag objects that connect to strokes
import { StrokeMetadataManager } from './StrokeMetadataManager.js';
import { PathUtils } from './utils/PathUtils.js';
import { smoothAnnotation } from './utils/smoothAnnotations';
import { measurementTagShape } from './measurement-assistant/tag-presentation';
import { getNextTagValue } from './ui/next-tag-control.js';

// Use a radial coverage ramp instead of relying on the browser's path
// tessellation for small circles. Keep the transition in device pixels.
function paintTagCircle(ctx: CanvasRenderingContext2D, badge: fabric.Rect) {
  const { a, b } = ctx.getTransform();
  const scale = Math.hypot(a, b);
  const radius = badge.width / 2;
  if (!scale || radius * scale < 2) return false;

  const halfStroke = badge.strokeWidth / 2;
  const feather = 0.85 / scale;
  const transition = halfStroke ? Math.min(feather, halfStroke) : feather;
  const outer = radius + halfStroke;
  const extent = outer + feather;
  const gradient = ctx.createRadialGradient(0, 0, 0, 0, 0, extent);
  const fill = badge.fill || 'transparent';
  const border = halfStroke ? badge.stroke : fill;
  const transparent = new fabric.Color(border).setAlpha(0).toRgba();
  if (halfStroke) {
    const inner = radius - halfStroke;
    gradient.addColorStop(
      Math.max(0, inner - transition) / extent,
      fill === 'transparent' ? transparent : fill
    );
    gradient.addColorStop(Math.max(0, inner + transition) / extent, border);
  }
  gradient.addColorStop((outer - transition) / extent, border);
  gradient.addColorStop(1, transparent);
  ctx.save();
  ctx.fillStyle = gradient;
  ctx.fillRect(-extent, -extent, extent * 2, extent * 2);
  ctx.restore();
  return true;
}

export class TagManager {
  constructor(canvasManager, metadataManager) {
    this.canvasManager = canvasManager;
    this.metadataManager = metadataManager;
    this._renderTargetCanvas = null; // Override target for off-canvas rendering (e.g. compare)
    this.tagObjects = new Map(); // Map<viewId::strokeLabel, fabricObject>
    this.tagSize = 20;
    this.tagShape = 'square'; // 'square' or 'circle'
    this.tagMode = 'letters+numbers'; // 'letters' or 'letters+numbers'
    this.tagBackgroundStyle = 'solid'; // 'solid', 'no-fill', 'clear-black', 'clear-color', 'clear-white', 'frosted'
    this.tagDisplayMode = 'contextual'; // 'contextual', 'labels-only', 'measurements-only'
    this.savedTagBackgroundStyle = null; // Restored when leaving measurements-only mode
    this.strokeColor = '#3b82f6'; // Default stroke color for clear-color style
    this.connectorColor = '#ffffff';
    this.connectorMatchesLine = true;
    this.customTagColors = null;
    this.tagStyleConfig = this.createDefaultTagStyleConfig();
    this.selectedStyleTagKeys = new Set();
    this.isSyncingSelectedStyleTargetsToCanvas = false;
    this.tagSizeMin = 8;
    this.tagSizeMax = 72;

    this.syncTagStyleConfigFromMetadata();
    this.syncTagSizeFromMetadata();

    // Legacy compatibility flag. tagDisplayMode is the authoritative state.
    this.showMeasurements = true;

    // Initialize tag prediction system integration
    this.initTagPrediction();
  }

  normalizeImageLabel(imageLabel) {
    const baseLabel = imageLabel || window.app?.projectManager?.currentViewId || 'front';
    if (typeof baseLabel !== 'string') return baseLabel;
    if (baseLabel.includes('::tab:')) return baseLabel;
    if (typeof this.metadataManager?.resolveActiveImageLabel === 'function') {
      return this.metadataManager.resolveActiveImageLabel(baseLabel);
    }
    if (typeof this.metadataManager?.normalizeImageLabel === 'function') {
      return this.metadataManager.normalizeImageLabel(baseLabel);
    }
    if (typeof window.getCaptureTabScopedLabel === 'function') {
      return window.getCaptureTabScopedLabel(baseLabel) || baseLabel;
    }
    return baseLabel;
  }

  getTagKey(strokeLabel, imageLabel) {
    const viewId = this.normalizeImageLabel(imageLabel);
    return `${viewId}::${strokeLabel}`;
  }

  static baseScopeOf(scope) {
    const value = String(scope || '');
    return value.includes('::tab:') ? value.split('::tab:')[0] : value;
  }

  resolveTagKey(strokeLabel, imageLabel) {
    if (typeof strokeLabel === 'string' && strokeLabel.includes('::')) {
      return strokeLabel;
    }
    const preferredKey = this.getTagKey(strokeLabel, imageLabel);
    if (this.tagObjects.has(preferredKey)) return preferredKey;

    const viewId = this.normalizeImageLabel(imageLabel);
    const queryBase = TagManager.baseScopeOf(viewId);
    const queryHasTab = viewId.includes('::tab:');
    for (const [key, tagObj] of this.tagObjects.entries()) {
      if (!tagObj) continue;
      if (tagObj.strokeLabel !== strokeLabel) continue;
      const tagScope = tagObj.scopedLabel || tagObj.imageLabel;
      // Never match a tag from a different image, and never let another
      // capture-tab's tag satisfy a tab-scoped lookup: tabs share one canvas,
      // so a same-label tag from frame 1B would otherwise block frame 1A from
      // ever getting its own tag.
      if (queryBase && TagManager.baseScopeOf(tagScope) !== queryBase) continue;
      if (queryHasTab && tagScope.includes('::tab:') && tagScope !== viewId) continue;
      if (viewId && tagScope && tagScope !== viewId && tagObj.imageLabel !== viewId) continue;
      return key;
    }

    // Guide imports may create the visual tag against the base view just before
    // capture-tab scoping is established. Measurements are then saved against
    // the scoped label. Resolve that short-lived mismatch only when the tag is
    // actually on the current render canvas and belongs to the same image;
    // searching the full tag map here would risk matching the same label from
    // another image or capture frame.
    const liveObjects = new Set(this.canvas?.getObjects?.() || []);
    for (const [key, tagObj] of this.tagObjects.entries()) {
      if (!tagObj || tagObj.strokeLabel !== strokeLabel) continue;
      if (!liveObjects.has(tagObj)) continue;
      const tagScope = tagObj.scopedLabel || tagObj.imageLabel || '';
      if (queryBase && TagManager.baseScopeOf(tagScope) !== queryBase) continue;
      if (queryHasTab && tagScope.includes('::tab:') && tagScope !== viewId) continue;
      return key;
    }

    return null;
  }

  getTagObject(strokeLabel, imageLabel) {
    const key = this.resolveTagKey(strokeLabel, imageLabel);
    if (!key) return null;
    const tagObj = this.tagObjects.get(key);
    if (!tagObj) return null;
    return { key, tagObj };
  }

  // Get canvas reference dynamically (may not be available at construction time)
  get canvas() {
    if (this._renderTargetCanvas) return this._renderTargetCanvas;
    return this.canvasManager?.fabricCanvas || null;
  }

  // Temporarily retarget tag/connector rendering onto another canvas (e.g. a
  // read-only compare snapshot), running fn() with that canvas as `this.canvas`.
  withRenderTarget(canvas, fn) {
    const previous = this._renderTargetCanvas;
    this._renderTargetCanvas = canvas || null;
    try {
      return fn();
    } finally {
      this._renderTargetCanvas = previous;
    }
  }

  initTagPrediction() {
    // Get initial tag mode from UI
    const tagModeToggle = document.getElementById('tagModeToggle');
    if (tagModeToggle) {
      this.tagMode = tagModeToggle.textContent.includes('Letters Only')
        ? 'letters'
        : 'letters+numbers';
    }

    // Listen for tag mode changes
    if (tagModeToggle) {
      tagModeToggle.addEventListener('click', () => {
        this.tagMode = this.tagMode === 'letters' ? 'letters+numbers' : 'letters';
        this.updateAllTags();
      });
    }

    // Listen for tag size changes
    const increaseBtn = document.getElementById('increaseAllTagSize');
    const decreaseBtn = document.getElementById('decreaseAllTagSize');
    if (increaseBtn) {
      increaseBtn.addEventListener('click', () => {
        this.tagSize = this.normalizeTagSize(this.tagSize + 2);
        this.updateTagSize();
      });
    }
    if (decreaseBtn) {
      decreaseBtn.addEventListener('click', () => {
        this.tagSize = this.normalizeTagSize(this.tagSize - 2);
        this.updateTagSize();
      });
    }

    // Tag shape toggle is wired from toolbar UI modules.
    // Keep TagManager free of direct DOM listeners to avoid duplicate toggles.
  }

  getViewScopes(viewId) {
    const normalized = this.normalizeImageLabel(
      viewId || window.app?.projectManager?.currentViewId || 'front'
    );
    const base = this.getBaseScopeKey(normalized);
    const keys = Object.keys(this.metadataManager?.vectorStrokesByImage || {});
    const scopes = keys.filter(key => {
      if (key.startsWith('__guide__:')) return false;
      return key === base || key.startsWith(`${base}::tab:`);
    });
    return scopes.length ? scopes : [base];
  }

  getCurrentTagScopeKey() {
    return this.normalizeImageLabel(
      window.currentImageLabel || window.app?.projectManager?.currentViewId || 'front'
    );
  }

  setTagShape(shape, imageLabel) {
    const next = shape === 'circle' ? 'circle' : 'square';
    const currentViewId = this.normalizeImageLabel(imageLabel || this.getCurrentTagScopeKey());
    const currentShape = this.getResolvedTagStyle('', currentViewId, null).tagShape || 'square';
    this.tagShape = next;
    this.persistTagScopeStyle(currentViewId, { tagShape: next });
    if (currentShape === next) return;
    this.updateAllTags(currentViewId);
  }

  // Get next tag from prediction system
  getNextTag(imageLabel) {
    // This method is used while rendering guide previews. It must never consume
    // a label or advance prediction state: rendering can run many times per
    // frame and would otherwise turn one pending guide role into an event loop.
    const isPreviewTag = tag =>
      /^[A-Z](?:\d+)?$/.test(
        String(tag || '')
          .trim()
          .toUpperCase()
      );

    // Use the tag prediction system from index.html
    if (window.calculateNextTag) {
      const tag = window.calculateNextTag();
      if (isPreviewTag(tag)) {
        return String(tag).trim().toUpperCase();
      }
    }

    // Fallback: check nextTagDisplay directly
    const nextTagDisplay = document.getElementById('nextTagDisplay');
    if (nextTagDisplay) {
      const tag = getNextTagValue().toUpperCase();
      if (isPreviewTag(tag)) {
        return tag;
      }
    }

    // A preview fallback is deliberately static. getNextLabel() is a consuming
    // operation and must only be called by a real drawing commit.
    return this.tagMode === 'letters' ? 'A' : 'A1';
  }

  isValidTag(tag) {
    if (this.tagMode === 'letters') {
      return /^[A-Z]$/.test(tag);
    } else {
      return /^[A-Z]\d+$/.test(tag);
    }
  }

  createDefaultTagStyleConfig() {
    return {
      presets: {
        lettersOnly: null,
        lettersNumbers: null,
        highlight: null,
      },
      perTagThemes: {},
      highlightedTagKeys: new Set(),
    };
  }

  cloneTagTheme(theme) {
    if (!theme) return null;
    return {
      background: theme.background,
      border: theme.border,
      text: theme.text,
    };
  }

  getDefaultTagTheme() {
    return {
      background: '#ffffff',
      border: '#000000',
      text: '#000000',
    };
  }

  getDefaultHighlightTheme() {
    return {
      background: '#fef3c7',
      border: '#f59e0b',
      text: '#92400e',
    };
  }

  normalizeTagTheme(theme) {
    if (!theme || typeof theme !== 'object') return null;
    const background = this.normalizeThemeColor(theme.background);
    const border = this.normalizeThemeColor(theme.border);
    const text = this.normalizeThemeColor(theme.text);
    if (!background || !border || !text) return null;
    return { background, border, text };
  }

  normalizeTagStyleTarget(target) {
    return ['lettersOnly', 'lettersNumbers', 'highlight'].includes(target)
      ? target
      : 'lettersNumbers';
  }

  normalizeTagStyleConfig(config) {
    const source = config && typeof config === 'object' ? config : {};
    const presets = source.presets && typeof source.presets === 'object' ? source.presets : {};
    const highlightedTagKeys = Array.isArray(source.highlightedTagKeys)
      ? source.highlightedTagKeys.map(value => String(value || '').trim()).filter(Boolean)
      : source.highlightedTagKeys instanceof Set
        ? Array.from(source.highlightedTagKeys as Set<string>)
            .map(value => (value || '').trim())
            .filter(Boolean)
        : [];

    return {
      presets: {
        lettersOnly: this.normalizeTagTheme(presets.lettersOnly),
        lettersNumbers: this.normalizeTagTheme(presets.lettersNumbers),
        highlight: this.normalizeTagTheme(presets.highlight),
      },
      perTagThemes: Object.entries(
        source.perTagThemes && typeof source.perTagThemes === 'object' ? source.perTagThemes : {}
      ).reduce((acc, [key, value]) => {
        const normalizedKey = (key || '').trim();
        const normalizedTheme = this.normalizeTagTheme(value);
        if (normalizedKey && normalizedTheme) {
          acc[normalizedKey] = normalizedTheme;
        }
        return acc;
      }, {}),
      highlightedTagKeys: new Set(highlightedTagKeys),
    };
  }

  serializeTagStyleConfig() {
    const config = this.tagStyleConfig || this.createDefaultTagStyleConfig();
    return {
      presets: {
        lettersOnly: this.cloneTagTheme(config.presets?.lettersOnly),
        lettersNumbers: this.cloneTagTheme(config.presets?.lettersNumbers),
        highlight: this.cloneTagTheme(config.presets?.highlight),
      },
      perTagThemes: Object.keys(config.perTagThemes || {})
        .sort()
        .reduce((acc, key) => {
          const theme = this.cloneTagTheme(config.perTagThemes?.[key]);
          if (theme) {
            acc[key] = theme;
          }
          return acc;
        }, {}),
      highlightedTagKeys: Array.from(config.highlightedTagKeys || []).sort(),
    };
  }

  syncTagStyleConfigFromMetadata() {
    const metadata =
      window.app?.projectManager?.getProjectMetadata?.() || window.projectMetadata || {};
    const nextConfig =
      metadata?.tagStyleConfig && typeof metadata.tagStyleConfig === 'object'
        ? this.normalizeTagStyleConfig(metadata.tagStyleConfig)
        : null;
    const legacyTheme = this.normalizeTagTheme(metadata?.tagColorTheme);

    if (nextConfig) {
      this.tagStyleConfig = nextConfig;
    } else if (legacyTheme) {
      this.tagStyleConfig = {
        presets: {
          lettersOnly: this.cloneTagTheme(legacyTheme),
          lettersNumbers: this.cloneTagTheme(legacyTheme),
          highlight: null,
        },
        perTagThemes: {},
        highlightedTagKeys: new Set(),
      };
    } else {
      this.tagStyleConfig = this.createDefaultTagStyleConfig();
    }

    this.customTagColors =
      this.cloneTagTheme(this.tagStyleConfig.presets.lettersNumbers) ||
      this.cloneTagTheme(this.tagStyleConfig.presets.lettersOnly);
  }

  persistTagStyleConfigToMetadata() {
    const payload = this.serializeTagStyleConfig();
    if (window.app?.projectManager?.setProjectMetadata) {
      window.app.projectManager.setProjectMetadata({ tagStyleConfig: payload });
      return;
    }
    window.projectMetadata = {
      ...(window.projectMetadata || {}),
      tagStyleConfig: payload,
    };
  }

  hasCustomTagStyles() {
    const config = this.tagStyleConfig || this.createDefaultTagStyleConfig();
    return Boolean(
      config.presets?.lettersOnly ||
        config.presets?.lettersNumbers ||
        config.presets?.highlight ||
        Object.keys(config.perTagThemes || {}).length ||
        config.highlightedTagKeys?.size
    );
  }

  getTagStyleConfigSnapshot() {
    return this.serializeTagStyleConfig();
  }

  isLettersOnlyTag(strokeLabel) {
    return /^[A-Z]$/.test(
      String(strokeLabel || '')
        .trim()
        .toUpperCase()
    );
  }

  isLettersNumbersTag(strokeLabel) {
    return /^[A-Z]\d+$/.test(
      String(strokeLabel || '')
        .trim()
        .toUpperCase()
    );
  }

  isTagHighlighted(strokeLabel, imageLabel) {
    const tagKey = this.getTagKey(strokeLabel, imageLabel);
    return Boolean(this.tagStyleConfig?.highlightedTagKeys?.has(tagKey));
  }

  getTagThemeOverride(strokeLabel, imageLabel) {
    const tagKey = this.getTagKey(strokeLabel, imageLabel);
    const override = this.tagStyleConfig?.perTagThemes?.[tagKey];
    return override ? this.cloneTagTheme(override) : null;
  }

  hasTagThemeOverride(strokeLabel, imageLabel) {
    return Boolean(this.getTagThemeOverride(strokeLabel, imageLabel));
  }

  emitTagStyleStateChanged(imageLabel) {
    const viewId = this.normalizeImageLabel(imageLabel);
    if (typeof this.metadataManager?.updateStrokeVisibilityControls === 'function') {
      this.metadataManager.updateStrokeVisibilityControls();
    }
    if (typeof window?.dispatchEvent === 'function' && typeof window.CustomEvent === 'function') {
      window.dispatchEvent(
        new window.CustomEvent('openpaint:tag-style-state-changed', {
          detail: { imageLabel: viewId },
        })
      );
    }
  }

  getSelectedStyleTargetLabels(imageLabel) {
    const viewId = this.normalizeImageLabel(imageLabel);
    return Array.from(this.selectedStyleTagKeys || [])
      .filter(key => key.startsWith(`${viewId}::`))
      .map(key => key.slice(`${viewId}::`.length))
      .sort((left, right) =>
        String(left).localeCompare(String(right), undefined, {
          numeric: true,
          sensitivity: 'base',
        })
      );
  }

  getSelectedStyleTargetKeys(imageLabel) {
    const viewId = this.normalizeImageLabel(imageLabel);
    return Array.from(this.selectedStyleTagKeys || [])
      .filter(key => key.startsWith(`${viewId}::`))
      .sort((left, right) =>
        String(left).localeCompare(String(right), undefined, {
          numeric: true,
          sensitivity: 'base',
        })
      );
  }

  isSelectedStyleTarget(strokeLabel, imageLabel) {
    const tagKey = this.getTagKey(strokeLabel, imageLabel);
    return this.selectedStyleTagKeys.has(tagKey);
  }

  setSelectedStyleTarget(strokeLabel, imageLabel, selected = true, options = {}) {
    const normalizedLabel = String(strokeLabel || '').trim();
    if (!normalizedLabel) return false;
    const viewId = this.normalizeImageLabel(imageLabel);
    const tagKey = this.getTagKey(normalizedLabel, viewId);
    if (selected) {
      this.selectedStyleTagKeys.add(tagKey);
    } else {
      this.selectedStyleTagKeys.delete(tagKey);
    }
    if (options.syncCanvas === true) {
      this.syncSelectedStyleTargetsToCanvas(viewId);
    }
    if (options.emitChange !== false) {
      this.emitTagStyleStateChanged(viewId);
    }
    return selected;
  }

  toggleSelectedStyleTarget(strokeLabel, imageLabel, options = {}) {
    const nextSelected = !this.isSelectedStyleTarget(strokeLabel, imageLabel);
    this.setSelectedStyleTarget(strokeLabel, imageLabel, nextSelected, options);
    return nextSelected;
  }

  replaceSelectedStyleTargets(strokeLabels, imageLabel, options = {}) {
    const viewId = this.normalizeImageLabel(imageLabel);
    Array.from(this.selectedStyleTagKeys || []).forEach(key => {
      if (key.startsWith(`${viewId}::`)) {
        this.selectedStyleTagKeys.delete(key);
      }
    });

    (Array.isArray(strokeLabels) ? strokeLabels : []).forEach(strokeLabel => {
      this.setSelectedStyleTarget(strokeLabel, viewId, true, {
        syncCanvas: false,
        emitChange: false,
      });
    });

    const labels = this.getSelectedStyleTargetLabels(viewId);
    if (options.syncCanvas === true) {
      this.syncSelectedStyleTargetsToCanvas(viewId);
    }
    if (options.emitChange !== false) {
      this.emitTagStyleStateChanged(viewId);
    }
    return labels;
  }

  syncSelectedStyleTargetsToCanvas(imageLabel) {
    const canvas = this.canvas;
    const viewId = this.normalizeImageLabel(imageLabel);
    if (!canvas || !viewId || this.isSyncingSelectedStyleTargetsToCanvas) return [];

    const labels = this.getSelectedStyleTargetLabels(viewId);
    const strokesByImage = this.metadataManager?.vectorStrokesByImage?.[viewId] || {};
    const targetObjects = labels
      .map(label => strokesByImage?.[label])
      .filter(obj => obj && obj.canvas === canvas && obj.visible !== false);

    this.isSyncingSelectedStyleTargetsToCanvas = true;
    window.__openpaintSuppressMeasurementFocus = true;
    try {
      canvas.discardActiveObject();

      if (targetObjects.length === 1) {
        canvas.setActiveObject(targetObjects[0]);
      } else if (targetObjects.length > 1 && typeof fabric?.ActiveSelection === 'function') {
        const selection = new fabric.ActiveSelection(targetObjects, { canvas });
        canvas.setActiveObject(selection);
      }

      canvas.requestRenderAll();
    } finally {
      this.isSyncingSelectedStyleTargetsToCanvas = false;
      window.setTimeout(() => {
        window.__openpaintSuppressMeasurementFocus = false;
      }, 0);
    }
    return labels;
  }

  getTagStyleTheme(target) {
    const normalizedTarget = this.normalizeTagStyleTarget(target);
    const preset = this.tagStyleConfig?.presets?.[normalizedTarget];
    if (preset) {
      return this.cloneTagTheme(preset);
    }
    return normalizedTarget === 'highlight'
      ? this.getDefaultHighlightTheme()
      : this.getDefaultTagTheme();
  }

  getTagPalette(strokeLabel, orientation = 'horizontal', imageLabel) {
    if (!this.tagStyleConfig) {
      this.syncTagStyleConfigFromMetadata();
    }

    const overrideTheme = this.getTagThemeOverride(strokeLabel, imageLabel);
    if (overrideTheme) {
      return {
        bg: overrideTheme.background,
        stroke: overrideTheme.border,
        text: overrideTheme.text,
      };
    }

    if (this.isTagHighlighted(strokeLabel, imageLabel)) {
      const highlightTheme = this.getTagStyleTheme('highlight');
      return {
        bg: highlightTheme.background,
        stroke: highlightTheme.border,
        text: highlightTheme.text,
      };
    }

    let target = null;
    if (this.isLettersOnlyTag(strokeLabel)) {
      target = 'lettersOnly';
    } else if (this.isLettersNumbersTag(strokeLabel)) {
      target = 'lettersNumbers';
    }

    const theme = target ? this.getTagStyleTheme(target) : this.getDefaultTagTheme();
    return {
      bg: theme.background,
      stroke: theme.border,
      text: theme.text,
    };
  }

  getBaseScopeKey(scopeKey) {
    const raw = String(scopeKey || '').trim();
    if (!raw) return '';
    return raw.includes('::tab:') ? raw.split('::tab:')[0] || raw : raw;
  }

  getTagStyleScopeCandidates(imageLabel) {
    const exact = this.normalizeImageLabel(
      imageLabel || window.currentImageLabel || window.app?.projectManager?.currentViewId || 'front'
    );
    const base = this.getBaseScopeKey(exact);
    return Array.from(new Set([exact, base].filter(Boolean)));
  }

  normalizeStyleNumber(value, fallback, min, max) {
    const parsed = Number(value);
    if (!Number.isFinite(parsed)) return fallback;
    return Math.max(min, Math.min(max, parsed));
  }

  getTagScopeStyle(imageLabel) {
    const metadata =
      window.app?.projectManager?.getProjectMetadata?.() || window.projectMetadata || {};
    const map =
      metadata?.tagStyleByScope && typeof metadata.tagStyleByScope === 'object'
        ? metadata.tagStyleByScope
        : {};
    for (const key of this.getTagStyleScopeCandidates(imageLabel)) {
      const style = map[key];
      if (style && typeof style === 'object') return style;
    }
    return {};
  }

  persistTagScopeStyle(imageLabel, patch = {}) {
    const scopeKey = this.normalizeImageLabel(
      imageLabel || window.currentImageLabel || window.app?.projectManager?.currentViewId || 'front'
    );
    if (!scopeKey) return;
    const metadata =
      window.app?.projectManager?.getProjectMetadata?.() || window.projectMetadata || {};
    const currentMap =
      metadata?.tagStyleByScope && typeof metadata.tagStyleByScope === 'object'
        ? { ...metadata.tagStyleByScope }
        : {};
    currentMap[scopeKey] = {
      ...(currentMap[scopeKey] || {}),
      ...patch,
    };
    if (window.app?.projectManager?.setProjectMetadata) {
      window.app.projectManager.setProjectMetadata({ tagStyleByScope: currentMap });
      return;
    }
    window.projectMetadata = {
      ...(window.projectMetadata || {}),
      tagStyleByScope: currentMap,
    };
  }

  getResolvedTagStyle(strokeLabel, imageLabel, strokeObject) {
    const scopeStyle = this.getTagScopeStyle(imageLabel);
    const orientation = this.getStrokeOrientation(strokeObject);
    const palette = this.getTagPalette(strokeLabel, orientation, imageLabel);
    const storedBackgroundStyle = String(scopeStyle.backgroundStyle || 'solid');
    const backgroundStyle =
      this.tagDisplayMode === 'measurements-only' ? 'frosted' : storedBackgroundStyle;
    const tagShape = measurementTagShape(
      this.metadataManager?.getMeasurementString?.(imageLabel, strokeLabel, { context: 'tag' })
    );
    const connectorColorMode = scopeStyle.connectorColorMode || 'same-as-line';
    const connectorDash = Array.isArray(scopeStyle.connectorDash)
      ? scopeStyle.connectorDash
      : [5, 4];
    return {
      tagSize: this.getTagSizeFromMetadata(),
      tagShape,
      backgroundStyle,
      palette: {
        bg: scopeStyle.fillColor || palette.bg,
        stroke: scopeStyle.outlineColor || palette.stroke,
        text: scopeStyle.textColor || palette.text,
      },
      outlineWidth: this.normalizeStyleNumber(scopeStyle.outlineWidth, 1.5, 0, 8),
      connectorWidth: this.normalizeStyleNumber(scopeStyle.connectorWidth, 1.25, 0.25, 12),
      connectorDash,
      connectorAvoidsTag: scopeStyle.connectorAvoidsTag !== false,
      connectorColorMode,
      connectorColor: scopeStyle.connectorColor || '#ffffff',
    };
  }

  getStrokeOrientation(strokeObject) {
    if (!strokeObject) return 'horizontal';

    if (
      typeof strokeObject.x1 === 'number' &&
      typeof strokeObject.x2 === 'number' &&
      typeof strokeObject.y1 === 'number' &&
      typeof strokeObject.y2 === 'number'
    ) {
      const dx = Math.abs(strokeObject.x2 - strokeObject.x1);
      const dy = Math.abs(strokeObject.y2 - strokeObject.y1);
      return dy > dx ? 'vertical' : 'horizontal';
    }

    if (typeof strokeObject.getBoundingRect === 'function') {
      const bounds = strokeObject.getBoundingRect();
      if (bounds && typeof bounds.width === 'number' && typeof bounds.height === 'number') {
        return bounds.height > bounds.width ? 'vertical' : 'horizontal';
      }
    }

    return 'horizontal';
  }

  isRenderableStrokeObject(strokeObject) {
    return Boolean(strokeObject && typeof strokeObject.getBoundingRect === 'function');
  }

  getCanvasObjectCenter(obj) {
    if (!obj) return null;
    try {
      if (obj.group && typeof obj.getCenterPoint === 'function' && fabric?.util?.transformPoint) {
        const centerRelative = obj.getCenterPoint();
        const groupMatrix = obj.group.calcTransformMatrix();
        return fabric.util.transformPoint(centerRelative, groupMatrix);
      }
      if (typeof obj.getCenterPoint === 'function') {
        return obj.getCenterPoint();
      }
      if (typeof obj.getBoundingRect === 'function') {
        const bounds = obj.getBoundingRect(true, true);
        return {
          x: bounds.left + bounds.width / 2,
          y: bounds.top + bounds.height / 2,
        };
      }
    } catch {
      return null;
    }
    return null;
  }

  getTagScopeLabel(tagObj) {
    return tagObj?.scopedLabel || tagObj?.imageLabel || null;
  }

  getTagVisibilityScope(imageLabel, strokeObject = null) {
    const ownerScope = String(strokeObject?.strokeMetadata?.imageLabel || '').trim();
    if (ownerScope) return ownerScope;
    return this.normalizeImageLabel(imageLabel);
  }

  getTagDisplayLabel(strokeLabel, imageLabel) {
    const scopedImageLabel = this.normalizeImageLabel(imageLabel);
    const strokeObject =
      this.metadataManager?.vectorStrokesByImage?.[scopedImageLabel]?.[strokeLabel] ||
      this.metadataManager?.vectorStrokesByImage?.[scopedImageLabel.split('::tab:')[0]]?.[
        strokeLabel
      ];
    return String(strokeObject?.strokeMetadata?.displayLabel || strokeLabel || '').trim();
  }

  // Create a draggable, resizable tag object
  createTag(strokeLabel, imageLabel, strokeObject) {
    imageLabel = this.normalizeImageLabel(imageLabel);
    this.syncTagSizeFromMetadata(imageLabel);
    // Use render target canvas if set (for multiview snapshots), otherwise primary
    const isRenderTarget = !!this._renderTargetCanvas;
    const canvas = this._renderTargetCanvas || this.canvas;
    if (!canvas) {
      console.warn('TagManager: Canvas not available, cannot create tag');
      return null;
    }

    if (!this.isRenderableStrokeObject(strokeObject)) {
      console.warn('[TagManager] Skipping tag creation for non-renderable stroke object', {
        strokeLabel,
        imageLabel,
      });
      return null;
    }
    const resolvedStyle = this.getResolvedTagStyle(strokeLabel, imageLabel, strokeObject);
    const displayLabel = this.getTagDisplayLabel(strokeLabel, imageLabel);
    const tagSize = resolvedStyle.tagSize;
    const tagShape = measurementTagShape(
      this.metadataManager?.getMeasurementString?.(imageLabel, strokeLabel, { context: 'tag' })
    );
    this.tagSize = tagSize;

    // Snapshot canvases deliberately do not own the primary tag registry. They
    // render cloned tags only, so never remove the corresponding live-canvas
    // tag while preparing a multiview pane.
    if (!isRenderTarget) {
      this.removeTag(strokeLabel, imageLabel, { preserveStyleState: true });
    }

    // Get tag position in canvas/world coordinates. Avoid viewport-sensitive
    // bounding boxes here; tags are rebuilt during view switches before the
    // final viewport/frame restore has always settled.
    const strokeCenter = this.getCanvasObjectCenter(strokeObject);
    if (!strokeCenter) {
      console.warn('[TagManager] Skipping tag creation because stroke center could not resolve', {
        strokeLabel,
        imageLabel,
      });
      return null;
    }
    const centerX = strokeCenter.x;
    const centerY = strokeCenter.y;

    // Create tag text (editable IText)
    let tagText;
    try {
      // Text positioned at (0, 0) relative to group center
      tagText = new fabric.IText(displayLabel, {
        left: 0,
        top: 0,
        fontSize: tagSize,
        fill: '#000000',
        fontFamily: 'Arial',
        textAlign: 'center',
        originX: 'center',
        originY: 'center',
        // Centered tags render cleanly with a middle baseline and avoid canvas warnings.
        textBaseline: 'middle',
        selectable: false, // Will be controlled by group
        evented: true, // Allow editing
        hasControls: false, // Controlled by group
        hasBorders: false, // Controlled by group
        excludeFromExport: true, // Don't save tags to canvas JSON
        isTagText: true,
      });
    } catch (e) {
      console.error('TagManager: Error creating text object', e);
      // Fallback to the same centered baseline used by the primary tag text.
      tagText = new fabric.Text(displayLabel, {
        fontSize: tagSize,
        textBaseline: 'middle',
      });
    }
    tagText.styles = {};
    smoothAnnotation(tagText);

    // Allow editing tag text (double-click to edit)
    tagText.on('editing:entered', () => {
      // When editing starts, select all text
      tagText.selectAll();
    });

    tagText.on('editing:exited', () => {
      const newLabel = tagText.text.trim().toUpperCase();
      if (newLabel && this.isValidTag(newLabel)) {
        // Update stroke label if valid
        // Note: This would require updating metadata, which is complex
        // For now, just update the display
        console.log(`Tag text changed to: ${newLabel}`);
      } else {
        // Restore original if invalid
        tagText.set('text', displayLabel);
      }
    });

    // Create background shape
    // Re-measure synchronously: a freshly constructed IText can still carry a
    // lazy/stale width, and the old character-count heuristic overestimated
    // wide glyphs — both left large blank margins inside the pill until the
    // next full re-render.
    try {
      if (typeof tagText.initDimensions === 'function') tagText.initDimensions();
    } catch {
      // Measurement is best-effort; the fallback below covers failures.
    }
    const padding = 4;
    const measuredTextWidth = Number(tagText.width) || 0;
    const heuristicTextWidth = displayLabel.length * (tagSize * 0.6);
    const textWidth = measuredTextWidth > 0 ? measuredTextWidth : heuristicTextWidth;
    const textHeight = tagText.height || tagSize;

    let background;
    let width = textWidth + padding * 2;
    let height = textHeight + padding * 2;

    // Square mode keeps a rounded-rectangle profile.
    // Circle mode uses full rounding.
    if (tagShape === 'square') {
      width = Math.max(width, height);
    }

    let radius;
    if (tagShape === 'circle') {
      width = height = Math.max(width, height);
      radius = height / 2;
    } else {
      radius = 4;
    }

    // Determine background style properties
    let bgFill = resolvedStyle.palette.bg;
    let bgStroke = resolvedStyle.palette.stroke;
    let bgStrokeWidth = resolvedStyle.outlineWidth;
    let textFill = resolvedStyle.palette.text;

    if (resolvedStyle.backgroundStyle === 'no-fill') {
      bgFill = 'transparent';
      bgStroke = 'transparent';
      bgStrokeWidth = 0;
      textFill = this.strokeColor || '#3b82f6';
    } else if (resolvedStyle.backgroundStyle === 'clear-black') {
      bgFill = 'transparent';
      bgStroke = '#000000';
      bgStrokeWidth = resolvedStyle.outlineWidth;
      textFill = '#000000';
    } else if (resolvedStyle.backgroundStyle === 'clear-color') {
      bgFill = 'transparent';
      bgStroke = this.strokeColor || '#3b82f6';
      bgStrokeWidth = resolvedStyle.outlineWidth;
      textFill = this.strokeColor || '#3b82f6';
    } else if (resolvedStyle.backgroundStyle === 'clear-white') {
      bgFill = 'transparent';
      bgStroke = '#ffffff';
      bgStrokeWidth = resolvedStyle.outlineWidth;
      textFill = '#ffffff';
    } else if (resolvedStyle.backgroundStyle === 'frosted') {
      bgFill = 'rgba(255,255,255,0.55)';
      bgStroke = resolvedStyle.palette.stroke;
      bgStrokeWidth = resolvedStyle.outlineWidth;
      textFill = resolvedStyle.palette.text;
    }
    // 'solid' style uses defaults

    background = new fabric.Rect({
      left: 0,
      top: 0,
      width: width,
      height: height,
      rx: radius, // Horizontal radius for rounded corners
      ry: radius, // Vertical radius for rounded corners
      fill: bgFill,
      stroke: bgStroke,
      strokeWidth: bgStrokeWidth,
      originX: 'center',
      originY: 'center',
      selectable: false,
      evented: true,
      excludeFromExport: true, // Don't save tag backgrounds to canvas JSON
      objectCaching: false,
      isTagBackground: true,
      isFrostedTagBackground: resolvedStyle.backgroundStyle === 'frosted',
    });

    // Keep the Rect for layout and transitions to measured labels, but use
    // a continuous arc instead of four rounded corners for circular badges.
    const renderRect = background._render;
    background._render = function (ctx, noTransform) {
      if (this.width !== this.height || this.rx !== this.width / 2) {
        return renderRect.call(this, ctx, noTransform);
      }
      if (paintTagCircle(ctx, this)) return;
      ctx.beginPath();
      ctx.arc(0, 0, this.rx, 0, Math.PI * 2);
      ctx.closePath();
      this._renderPaintInOrder(ctx);
    };

    // Frosted-glass effect: override the background rect's render to blur the
    // canvas content behind the tag before drawing the semi-opaque fill on top.
    if (resolvedStyle.backgroundStyle === 'frosted') {
      const canvasRef = canvas;
      const frostedFill = bgFill;
      const originalRectRender = background._render;
      background._render = function (ctx, noTransform) {
        // Get this rect's absolute position on the main canvas element
        const canvasEl = canvasRef?.getElement?.();
        const fabricCanvas = canvasRef;
        if (canvasEl && fabricCanvas) {
          // Compute the screen-space rect of this tag background by reading
          // the tag group's transform. The background is centered at (0,0)
          // within the group; the group's position + viewportTransform gives
          // us the screen position.
          const parentGroup = this.group;
          if (parentGroup) {
            const matrix = parentGroup.calcTransformMatrix();
            const fabricApi = typeof fabric !== 'undefined' ? fabric : null;
            if (fabricApi?.util?.multiplyTransformMatrices && fabricApi?.Point) {
              const center = fabricApi.util.transformPoint(new fabricApi.Point(0, 0), matrix);
              const halfW = (this.width || 0) / 2;
              const halfH = (this.height || 0) / 2;
              const vpt = fabricCanvas.viewportTransform || [1, 0, 0, 1, 0, 0];
              const tlScreen = fabricApi.util.transformPoint(
                new fabricApi.Point(center.x - halfW, center.y - halfH),
                vpt
              );
              const brScreen = fabricApi.util.transformPoint(
                new fabricApi.Point(center.x + halfW, center.y + halfH),
                vpt
              );
              const retinaScale = fabricCanvas.getRetinaScaling?.() || 1;
              const sx = Math.round(tlScreen.x * retinaScale);
              const sy = Math.round(tlScreen.y * retinaScale);
              const sw = Math.max(1, Math.round((brScreen.x - tlScreen.x) * retinaScale));
              const sh = Math.max(1, Math.round((brScreen.y - tlScreen.y) * retinaScale));
              // Draw blurred backdrop from the main canvas element
              ctx.save();
              try {
                ctx.filter = 'blur(7px)';
                // Offset from the rect's local origin (it's drawn centered)
                ctx.drawImage(
                  canvasEl,
                  sx,
                  sy,
                  sw,
                  sh,
                  -this.width / 2,
                  -this.height / 2,
                  this.width,
                  this.height
                );
              } catch {
                // drawImage can fail if out of bounds; silently ignore
              }
              ctx.restore();
            }
          }
        }
        // Draw the semi-opaque tint fill on top of the blurred backdrop
        this.__frostedFill = frostedFill;
        const savedFill = this.fill;
        this.fill = frostedFill;
        originalRectRender.call(this, ctx, noTransform);
        this.fill = savedFill;
      };
    }

    // Update text color based on background style
    tagText.set('fill', textFill);

    // Group tag text and background
    // Position group at stroke center + offset
    const initialOffset = strokeObject?.tagOffset || { x: 20, y: -10 };

    // For multi-frame support: set both imageLabel (base) and scopedLabel (with ::tab:)
    const baseImageLabel = imageLabel.includes('::tab:')
      ? imageLabel.split('::tab:')[0]
      : imageLabel;
    const scopedLabel = imageLabel; // Full scope (includes ::tab: if present)

    const tagGroup = new fabric.Group([background, tagText], {
      left: centerX + initialOffset.x,
      top: centerY + initialOffset.y,
      originX: 'center',
      originY: 'center',
      selectable: true,
      evented: true,
      hasControls: false,
      hasBorders: false,
      lockRotation: true,
      hoverCursor: 'move',
      perPixelTargetFind: false,
      excludeFromExport: true, // Don't serialize tags - they're recreated from stroke metadata
      // Rasterize both children at the final zoom and pixel position. A cached
      // bitmap resamples the thin outline and freezes frosted backgrounds.
      objectCaching: false,
      // Custom properties
      isTag: true,
      isTagGroup: true, // Mark as a tag group for filtering
      strokeLabel: strokeLabel,
      imageLabel: baseImageLabel, // Base view label (e.g., "cushion")
      scopedLabel: scopedLabel, // Full scope including tab (e.g., "cushion::tab:abc123")
      connectedStroke: strokeObject,
      tagOffset: { x: initialOffset.x, y: initialOffset.y }, // Default offset
      resolvedTagStyle: resolvedStyle,
    });

    if (strokeObject) {
      strokeObject.tagOffset = { x: initialOffset.x, y: initialOffset.y };
    }

    const scopedImageLabel = this.normalizeImageLabel(imageLabel);
    const visibilityScope = this.getTagVisibilityScope(imageLabel, strokeObject);
    const scopedStrokeVisibility =
      this.metadataManager?.strokeVisibilityByImage?.[visibilityScope] || {};
    const scopedLabelVisibility =
      this.metadataManager?.strokeLabelVisibility?.[visibilityScope] || {};
    const tagVisible =
      scopedStrokeVisibility[strokeLabel] !== false && scopedLabelVisibility[strokeLabel] !== false;
    tagGroup.set({
      visible: tagVisible,
      evented: tagVisible,
      selectable: tagVisible,
    });

    // Update connector line when tag moves
    tagGroup.on('moving', () => {
      // Update offset based on new position
      const strokeCenter = this.getCanvasObjectCenter(strokeObject);
      if (!strokeCenter) return;

      tagGroup.tagOffset = {
        x: tagGroup.left - strokeCenter.x,
        y: tagGroup.top - strokeCenter.y,
      };

      if (strokeObject) {
        strokeObject.tagOffset = {
          x: tagGroup.tagOffset.x,
          y: tagGroup.tagOffset.y,
        };
      }

      this.updateConnector(strokeLabel, scopedImageLabel);
    });

    tagGroup.on('modified', () => {
      this.updateConnector(strokeLabel, scopedImageLabel);
      if (window.app?.historyManager?.saveState) {
        window.app.historyManager.saveState({ force: true, reason: 'tag:modified' });
      }
    });

    // Update connector when connected stroke moves
    if (strokeObject) {
      strokeObject.on('moving', () => {
        this.updateConnector(strokeLabel, scopedImageLabel, { repositionTag: true });
      });
      strokeObject.on('modified', () => {
        this.updateConnector(strokeLabel, scopedImageLabel, { repositionTag: true });
      });
      strokeObject.on('scaling', () => {
        this.updateConnector(strokeLabel, scopedImageLabel, { repositionTag: true });
      });
      strokeObject.on('rotating', () => {
        this.updateConnector(strokeLabel, scopedImageLabel, { repositionTag: true });
      });
    }

    // Click on tag to focus measurement input in sidebar
    // Use both fabric mouse:down and native mousedown for better compatibility
    tagGroup.on('mouse:down', e => {
      // Only if not already editing the text
      if (!tagText.isEditing) {
        // Select the connected stroke
        if (strokeObject && canvas) {
          canvas.setActiveObject(strokeObject);
          canvas.requestRenderAll();
        }

        if (this.metadataManager && this.metadataManager.focusMeasurementInput) {
          this.metadataManager.focusMeasurementInput(strokeLabel);
        }
      }
    });

    canvas.add(tagGroup);
    tagGroup.strokeLabel = strokeLabel;
    tagGroup.imageLabel = baseImageLabel;
    tagGroup.scopedLabel = scopedLabel;
    // Don't modify tagObjects map when rendering to a snapshot canvas
    if (!isRenderTarget) {
      this.tagObjects.set(this.getTagKey(strokeLabel, imageLabel), tagGroup);
    }

    // Update tag text to include measurement if showMeasurements is enabled
    // Snapshot canvases intentionally do not register temporary tags in the live
    // tag map. Update the group we just created directly in that case.
    this.updateTagText(strokeLabel, scopedImageLabel, tagGroup);

    // Self-correct the pill width one frame after mount: the text object's
    // width can settle after the first layout pass (font readiness, text
    // update from showMeasurements), and a stale width is what leaves blank
    // space at the sides of the tag until a full re-render happened.
    if (
      !isRenderTarget &&
      typeof window !== 'undefined' &&
      typeof window.requestAnimationFrame === 'function'
    ) {
      window.requestAnimationFrame(() => {
        try {
          if (typeof tagText.initDimensions === 'function') tagText.initDimensions();
          const liveTextWidth = Number(tagText.width) || 0;
          if (liveTextWidth <= 0) return;
          const nextWidth = Math.max(liveTextWidth + padding * 2, height, displayLabel.length * 10);
          if (Math.abs(nextWidth - Number(background.width || 0)) > 1) {
            background.set({ width: nextWidth });
            tagGroup.dirty = true;
            if (typeof tagGroup.setCoords === 'function') tagGroup.setCoords();
            canvas.requestRenderAll();
          }
        } catch {
          // Cosmetic correction only — never fail tag creation for it.
        }
      });
    }

    // Register global click handler for tags (fallback if object events don't fire)
    // This ensures clicks work even when drawing tools are active
    if (!this._globalTagClickHandlerRegistered) {
      canvas.on('mouse:down', options => {
        const target = options.target;
        if (target && target.isTag) {
          const strokeLabel = target.strokeLabel;
          const textObj = target.getObjects().find(obj => obj.isTagText);

          // Select the connected stroke
          if (target.connectedStroke) {
            canvas.setActiveObject(target.connectedStroke);
            canvas.requestRenderAll();
          }

          // Only focus if not editing the text inline
          if (textObj && !textObj.isEditing) {
            if (this.metadataManager?.focusMeasurementInput) {
              this.metadataManager.focusMeasurementInput(strokeLabel);
            }
          }
        }
      });
      this._globalTagClickHandlerRegistered = true;
    }

    // Create connector line
    this.updateConnector(strokeLabel, scopedImageLabel);

    return tagGroup;
  }

  // Get the closest point on the actual stroke geometry to a given point
  getClosestStrokeEndpoint(strokeObj, targetPoint) {
    const isFinitePoint = point => point && Number.isFinite(point.x) && Number.isFinite(point.y);
    const projectPointToSegment = (p, a, b) => {
      if (!isFinitePoint(p) || !isFinitePoint(a) || !isFinitePoint(b)) return null;
      const abx = b.x - a.x;
      const aby = b.y - a.y;
      const ab2 = abx * abx + aby * aby;
      if (ab2 <= 0) return { x: a.x, y: a.y };
      const apx = p.x - a.x;
      const apy = p.y - a.y;
      let t = (apx * abx + apy * aby) / ab2;
      t = Math.max(0, Math.min(1, t));
      return {
        x: a.x + abx * t,
        y: a.y + aby * t,
      };
    };

    // Arrow groups from MOS import can yield double-transformed points in generic helpers.
    // Resolve from child-line geometry first, with a dual-matrix sanity check.
    if (
      strokeObj?.type === 'group' &&
      strokeObj?.isArrow &&
      typeof strokeObj.getObjects === 'function'
    ) {
      const lineObj = strokeObj.getObjects().find(obj => obj?.type === 'line');
      if (lineObj && typeof lineObj.calcLinePoints === 'function' && fabric?.util?.transformPoint) {
        try {
          const pts = lineObj.calcLinePoints();
          const lineMatrix = lineObj.calcTransformMatrix();
          const groupMatrix = strokeObj.calcTransformMatrix?.();

          // Candidate A: line local -> line matrix
          const a1 = fabric.util.transformPoint({ x: pts.x1, y: pts.y1 }, lineMatrix);
          const a2 = fabric.util.transformPoint({ x: pts.x2, y: pts.y2 }, lineMatrix);

          // Candidate B: line local -> line matrix -> group matrix
          const b1 = groupMatrix ? fabric.util.transformPoint(a1, groupMatrix) : null;
          const b2 = groupMatrix ? fabric.util.transformPoint(a2, groupMatrix) : null;

          const pickClosestProjection = (p1, p2) => {
            if (!isFinitePoint(p1) || !isFinitePoint(p2)) return null;
            return projectPointToSegment(targetPoint, p1, p2);
          };

          const nearA = pickClosestProjection(a1, a2);
          const nearB = pickClosestProjection(b1, b2);

          if (nearA && nearB) {
            const dA = this.calculateDistance(targetPoint, nearA);
            const dB = this.calculateDistance(targetPoint, nearB);
            return dA <= dB ? nearA : nearB;
          }
          if (nearA) return nearA;
          if (nearB) return nearB;
        } catch {
          // continue to generic path below
        }
      }
    }

    try {
      const point = PathUtils.getClosestStrokeEndpoint(strokeObj, targetPoint);
      if (isFinitePoint(point)) {
        return point;
      }
    } catch {
      // Fall through to robust local fallbacks below.
    }

    // Fallback for arrow groups: derive endpoint from child line geometry.
    if (strokeObj?.type === 'group' && typeof strokeObj.getObjects === 'function') {
      const lineObj = strokeObj.getObjects().find(obj => obj?.type === 'line');
      if (lineObj && typeof lineObj.calcLinePoints === 'function' && fabric?.util?.transformPoint) {
        try {
          const pts = lineObj.calcLinePoints();
          const lineMatrix = lineObj.calcTransformMatrix();
          const groupMatrix = strokeObj.calcTransformMatrix();
          const p1Local = fabric.util.transformPoint({ x: pts.x1, y: pts.y1 }, lineMatrix);
          const p2Local = fabric.util.transformPoint({ x: pts.x2, y: pts.y2 }, lineMatrix);
          const p1 = fabric.util.transformPoint(p1Local, groupMatrix);
          const p2 = fabric.util.transformPoint(p2Local, groupMatrix);
          if (isFinitePoint(p1) && isFinitePoint(p2)) {
            const d1 = this.calculateDistance(targetPoint, p1);
            const d2 = this.calculateDistance(targetPoint, p2);
            return d1 <= d2 ? p1 : p2;
          }
        } catch {
          // continue to center fallback
        }
      }
    }

    const center =
      typeof strokeObj?.getCenterPoint === 'function' ? strokeObj.getCenterPoint() : null;
    if (isFinitePoint(center)) {
      return center;
    }

    return {
      x: Number.isFinite(targetPoint?.x) ? targetPoint.x : 0,
      y: Number.isFinite(targetPoint?.y) ? targetPoint.y : 0,
    };
  }

  // Find closest point on a line to target point
  getClosestPointOnLine(lineObj, targetPoint) {
    return PathUtils.getClosestPointOnLine(lineObj, targetPoint);
  }

  // Find closest point on a line within a group (for arrows)
  getClosestPointOnGroupLine(groupObj, lineObj, targetPoint) {
    return PathUtils.getClosestPointOnGroupLine(groupObj, lineObj, targetPoint);
  }

  // Find closest point on a path (curves, freehand drawings)
  getClosestPointOnPath(pathObj, targetPoint) {
    return PathUtils.getClosestPointOnPath(pathObj, targetPoint);
  }

  // Find closest point from an array of points
  getClosestPointFromArray(points, targetPoint) {
    return PathUtils.getClosestPointFromArray(points, targetPoint);
  }

  // Sample points along an SVG path
  samplePathPoints(pathObj, numSamples = 30) {
    return PathUtils.samplePathPoints(pathObj, numSamples);
  }

  // Sample points along a line
  sampleLine(p0, p1, numSamples = 5) {
    return PathUtils.sampleLine(p0, p1, numSamples);
  }

  // Sample points along a cubic Bezier curve
  sampleCubicBezier(p0, cp1, cp2, p1, numSamples = 10) {
    return PathUtils.sampleCubicBezier(p0, cp1, cp2, p1, numSamples);
  }

  // Calculate point on cubic Bezier curve at parameter t (0 to 1)
  cubicBezierPoint(p0, cp1, cp2, p1, t) {
    return PathUtils.cubicBezierPoint(p0, cp1, cp2, p1, t);
  }

  // Sample points along a quadratic Bezier curve
  sampleQuadraticBezier(p0, cp, p1, numSamples = 10) {
    return PathUtils.sampleQuadraticBezier(p0, cp, p1, numSamples);
  }

  // Calculate point on quadratic Bezier curve at parameter t (0 to 1)
  quadraticBezierPoint(p0, cp, p1, t) {
    return PathUtils.quadraticBezierPoint(p0, cp, p1, t);
  }

  // Get closest point on bounding box (fallback)
  getClosestPointOnBoundingBox(pathObj, targetPoint) {
    return PathUtils.getClosestPointOnBoundingBox(pathObj, targetPoint);
  }

  // Calculate distance between two points
  calculateDistance(p1, p2) {
    return PathUtils.calculateDistance(p1, p2);
  }

  getConnectorStrokeColor(strokeObj, tagObj = null) {
    const style =
      tagObj?.resolvedTagStyle ||
      this.getResolvedTagStyle(
        tagObj?.strokeLabel,
        tagObj?.scopedLabel || tagObj?.imageLabel,
        strokeObj
      );
    if (style.connectorColorMode === 'same-as-line') {
      const derivedLineColor = this.getStrokeColorFromObject(strokeObj);
      if (derivedLineColor) return derivedLineColor;
      return (
        String(
          strokeObj?.stroke || strokeObj?.fill || this.strokeColor || style.connectorColor
        ).trim() || '#3b82f6'
      );
    }
    return String(style.connectorColor || '#ffffff').trim() || '#ffffff';
  }

  getStrokeColorFromObject(strokeObj) {
    if (!strokeObj) return null;

    if (strokeObj.type === 'group' && typeof strokeObj.getObjects === 'function') {
      const children = strokeObj.getObjects() || [];
      const lineChild = children.find(child => child?.type === 'line' && child?.stroke);
      if (lineChild?.stroke) {
        const value = String(lineChild.stroke).trim();
        if (value) return value;
      }

      const anyStrokeChild = children.find(child => child?.stroke);
      if (anyStrokeChild?.stroke) {
        const value = String(anyStrokeChild.stroke).trim();
        if (value) return value;
      }
    }

    const fromSelf = String(strokeObj.stroke || strokeObj.fill || '').trim();
    if (fromSelf) return fromSelf;

    return null;
  }

  // Create a manipulatable connector line
  createConnectorObject(x1, y1, x2, y2, tagObj, strokeObj, strokeLabel) {
    const resolvedStyle =
      tagObj?.resolvedTagStyle ||
      this.getResolvedTagStyle(strokeLabel, tagObj?.scopedLabel || tagObj?.imageLabel, strokeObj);
    const strokeWidth = resolvedStyle.connectorWidth;
    const scopedLabel =
      tagObj?.scopedLabel ||
      tagObj?.imageLabel ||
      strokeObj?.strokeMetadata?.imageLabel ||
      strokeObj?.imageLabel ||
      null;
    const baseImageLabel =
      typeof scopedLabel === 'string' && scopedLabel.includes('::tab:')
        ? scopedLabel.split('::tab:')[0]
        : scopedLabel;
    return new fabric.Line([x1, y1, x2, y2], {
      stroke: this.getConnectorStrokeColor(strokeObj, tagObj),
      strokeWidth,
      strokeDashArray: resolvedStyle.connectorDash,
      opacity: 1,
      objectCaching: false,
      strokeLineCap: 'butt',
      strokeUniform: true,
      selectable: false,
      evented: false,
      hasControls: false,
      hasBorders: false,
      lockRotation: true,
      lockScalingFlip: true,
      excludeFromExport: true,
      isConnectorLine: true,
      connectedTag: tagObj,
      connectedStroke: strokeObj,
      strokeLabel: strokeLabel,
      imageLabel: baseImageLabel,
      scopedLabel,
    });
  }

  createManipulatableConnector(tagObj, strokeObj, strokeLabel) {
    const canvas = this.canvas;
    if (!canvas) return null;

    // Get tag center
    const tagCenter = this.getCanvasObjectCenter(tagObj);
    if (!tagCenter) return null;

    // Get closest stroke endpoint
    const strokeEndpoint = this.getClosestStrokeEndpoint(strokeObj, tagCenter);
    const tagAnchor = this.getTagConnectorAnchor(tagObj, strokeEndpoint);

    const connector = this.createConnectorObject(
      tagAnchor.x,
      tagAnchor.y,
      strokeEndpoint.x,
      strokeEndpoint.y,
      tagObj,
      strokeObj,
      strokeLabel
    );

    return connector;
  }

  getTagConnectorAnchor(tagObj, targetPoint) {
    const center = this.getCanvasObjectCenter(tagObj);
    if (!center || !targetPoint) return center || { x: 0, y: 0 };
    const style = tagObj?.resolvedTagStyle || {};
    if (style.connectorAvoidsTag === false) return center;

    try {
      // Start the first dash on the painted rim. Intersect in the background's
      // local coordinates so scaling and rotation don't distort the anchor.
      const bg = tagObj.getObjects?.().find(child => child.isTagBackground);
      if (bg && bg.width === bg.height && bg.rx === bg.width / 2) {
        const matrix = bg.calcTransformMatrix();
        const local = fabric.util.transformPoint(targetPoint, fabric.util.invertTransform(matrix));
        const distance = Math.hypot(local.x, local.y);
        if (distance <= bg.rx) return targetPoint;
        const ratio = bg.rx / distance;
        return fabric.util.transformPoint({ x: local.x * ratio, y: local.y * ratio }, matrix);
      }

      const bounds =
        typeof tagObj.getBoundingRect === 'function' ? tagObj.getBoundingRect(true, true) : null;
      if (!bounds || !Number.isFinite(bounds.width) || !Number.isFinite(bounds.height)) {
        return center;
      }
      const halfW = Math.max(1, bounds.width / 2 + 1);
      const halfH = Math.max(1, bounds.height / 2 + 1);
      const dx = targetPoint.x - center.x;
      const dy = targetPoint.y - center.y;
      if (!dx && !dy) return center;
      const scale = Math.min(
        1,
        Math.abs(dx) > 0 ? halfW / Math.abs(dx) : Number.POSITIVE_INFINITY,
        Math.abs(dy) > 0 ? halfH / Math.abs(dy) : Number.POSITIVE_INFINITY
      );
      if (!Number.isFinite(scale)) return center;
      return {
        x: center.x + dx * scale,
        y: center.y + dy * scale,
      };
    } catch {
      return center;
    }
  }

  // Update connector line between tag and stroke
  updateConnector(strokeLabel, imageLabel, options = {}) {
    const canvas = this.canvas;
    if (!canvas) return;

    const found = this.getTagObject(strokeLabel, imageLabel);
    if (!found) return;
    const tagObj = found.tagObj;
    const displayLabel = tagObj.strokeLabel || strokeLabel;
    let connectedStrokeObj = tagObj.connectedStroke;

    // Rebind to the live stroke object if the current reference is stale/off-canvas.
    const isLiveStroke =
      connectedStrokeObj &&
      (typeof canvas.contains !== 'function' || canvas.contains(connectedStrokeObj));
    if (!isLiveStroke && this.metadataManager) {
      const scopedImageLabel =
        tagObj.scopedLabel ||
        this.normalizeImageLabel(imageLabel || tagObj.imageLabel || window.currentImageLabel);
      const candidate =
        this.metadataManager.vectorStrokesByImage?.[scopedImageLabel]?.[displayLabel];
      if (candidate) {
        connectedStrokeObj = candidate;
        tagObj.connectedStroke = candidate;
      }
    }

    if (!connectedStrokeObj) return;

    const scopedImageLabel =
      tagObj.scopedLabel ||
      this.normalizeImageLabel(imageLabel || tagObj.imageLabel || window.currentImageLabel);
    tagObj.resolvedTagStyle = this.getResolvedTagStyle(
      displayLabel,
      scopedImageLabel,
      connectedStrokeObj
    );

    // Only move the tag when the connected stroke itself moved. Measurement edits,
    // tag drags, and style refreshes should only redraw the connector line.
    const activeObject = canvas.getActiveObject();
    const isTagInSelection =
      activeObject &&
      activeObject.type === 'activeSelection' &&
      activeObject.getObjects().includes(tagObj);

    if (options?.repositionTag === true && !isTagInSelection) {
      const strokeCenter = this.getCanvasObjectCenter(connectedStrokeObj);

      if (strokeCenter) {
        // Use stored offset or default
        const tagOffset = tagObj.tagOffset || connectedStrokeObj.tagOffset || { x: 20, y: -10 };
        tagObj.tagOffset = { x: tagOffset.x, y: tagOffset.y };
        connectedStrokeObj.tagOffset = { x: tagOffset.x, y: tagOffset.y };
        const newTagLeft = strokeCenter.x + tagOffset.x;
        const newTagTop = strokeCenter.y + tagOffset.y;

        // Update tag position to maintain offset from stroke
        tagObj.set({
          left: newTagLeft,
          top: newTagTop,
        });
        tagObj.setCoords();
      }
    }

    // Get tag center in canvas space
    const tagCenter = this.getCanvasObjectCenter(tagObj);
    if (!tagCenter) return;

    // Get closest stroke endpoint
    const strokeEndpoint = this.getClosestStrokeEndpoint(connectedStrokeObj, tagCenter);
    const tagAnchor = this.getTagConnectorAnchor(tagObj, strokeEndpoint);

    // console.log(`[ConnectorDebug] ${strokeLabel} Tag: (${tagCenter.x.toFixed(0)}, ${tagCenter.y.toFixed(0)}) Stroke: (${strokeEndpoint.x.toFixed(0)}, ${strokeEndpoint.y.toFixed(0)})`);

    // Check if connector already exists
    let connector = tagObj.connectorLine;

    if (connector && canvas.contains(connector)) {
      // For fabric.Line objects, updating endpoints requires proper recreation
      // Just setting x1,y1,x2,y2 doesn't update the line's visual position correctly

      // Remove the old connector and create a new one
      canvas.remove(connector);

      // Create new connector with updated endpoints
      connector = this.createConnectorObject(
        tagAnchor.x,
        tagAnchor.y,
        strokeEndpoint.x,
        strokeEndpoint.y,
        tagObj,
        connectedStrokeObj,
        displayLabel
      );

      canvas.add(connector);
      connector.sendToBack();
      tagObj.connectorLine = connector;
    } else {
      // Create new connector
      connector = this.createManipulatableConnector(tagObj, connectedStrokeObj, displayLabel);
      if (connector) {
        canvas.add(connector);
        connector.sendToBack();
        tagObj.connectorLine = connector;
      }
    }

    const connectorVisible =
      tagObj.visible !== false &&
      connectedStrokeObj.visible !== false &&
      connectedStrokeObj?.strokeMetadata?.visible !== false &&
      connectedStrokeObj?.strokeMetadata?.labelVisible !== false;
    if (connector) {
      connector.set({
        visible: connectorVisible,
        evented: false,
        selectable: false,
      });
    }

    // Request render (debounced by Fabric)
    canvas.requestRenderAll();
  }

  // Remove a tag
  removeTag(strokeLabel, imageLabel, options = {}) {
    const canvas = this._renderTargetCanvas || this.canvas;
    if (!canvas) return;

    const key = this.resolveTagKey(strokeLabel, imageLabel);
    const scopedLabel = this.normalizeImageLabel(imageLabel);
    const matchingTags = new Set();
    if (key) {
      const registered = this.tagObjects.get(key);
      if (registered) matchingTags.add(registered);
    }
    for (const object of canvas.getObjects()) {
      if (!object?.isTag || object.strokeLabel !== strokeLabel) continue;
      const objectScope = object.scopedLabel || this.normalizeImageLabel(object.imageLabel);
      if (objectScope === scopedLabel) matchingTags.add(object);
    }
    for (const tagObj of matchingTags) {
      if (tagObj.connectorLine) canvas.remove(tagObj.connectorLine);
      canvas.remove(tagObj);
      for (const [registeredKey, registeredTag] of this.tagObjects.entries()) {
        if (registeredTag === tagObj) this.tagObjects.delete(registeredKey);
      }
    }
    if (!options.preserveStyleState) {
      if (key && this.tagStyleConfig?.perTagThemes?.[key]) {
        delete this.tagStyleConfig.perTagThemes[key];
        this.persistTagStyleConfigToMetadata();
      }
      if (key && this.tagStyleConfig?.highlightedTagKeys?.has(key)) {
        this.tagStyleConfig.highlightedTagKeys.delete(key);
        this.persistTagStyleConfigToMetadata();
      }
    }
  }

  // Clear all tags (useful when switching views with shared labels like A1)
  clearAllTags() {
    const canvas = this.canvas;
    if (!canvas) return;

    // Remove tracked tags
    for (const tagObj of this.tagObjects.values()) {
      if (!tagObj) continue;
      if (tagObj.connectorLine) {
        canvas.remove(tagObj.connectorLine);
      }
      canvas.remove(tagObj);
    }
    this.tagObjects.clear();

    // Sweep for orphan tags/connectors that aren't tracked in the Map
    // (e.g. from stale loadFromJSON, race conditions, or async listeners)
    const orphans = canvas.getObjects().filter(obj => obj.isTag || obj.isConnectorLine);
    if (orphans.length > 0) {
      for (const obj of orphans) {
        canvas.remove(obj);
      }
    }

    canvas.requestRenderAll();
  }

  /**
   * Remove any tags whose imageLabel doesn't match the current scope.
   * Catches tags that leaked from a previous view during async view switching.
   */
  removeStaleTagsForScope(currentScope: string) {
    const canvas = this.canvas;
    if (!canvas || !currentScope) return;

    let removed = 0;
    const normalizedScope = this.normalizeImageLabel(currentScope);
    const baseScope =
      typeof normalizedScope === 'string' && normalizedScope.includes('::tab:')
        ? normalizedScope.split('::tab:')[0]
        : normalizedScope;
    const belongsToScope = obj => {
      const objectScope = obj?.scopedLabel || obj?.imageLabel || '';
      if (!objectScope || objectScope.startsWith('__guide__')) return true;
      // Same-image tags (any capture-tab of this view) are legitimate canvas
      // residents: tabs share one canvas per view, so switching frames must
      // never sweep them. Only tags leaked from a *different* image are
      // stale.
      const objectBase =
        typeof objectScope === 'string' && objectScope.includes('::tab:')
          ? objectScope.split('::tab:')[0]
          : objectScope;
      return objectBase === baseScope;
    };

    // Remove tracked tags from wrong scope
    for (const [key, tagObj] of this.tagObjects.entries()) {
      if (!tagObj) continue;
      if (!belongsToScope(tagObj)) {
        if (tagObj.connectorLine) canvas.remove(tagObj.connectorLine);
        canvas.remove(tagObj);
        this.tagObjects.delete(key);
        removed++;
      }
    }

    // Also sweep for untracked orphans from wrong scope
    const orphans = canvas.getObjects().filter(obj => {
      if (!obj.isTag && !obj.isConnectorLine) return false;
      return !belongsToScope(obj);
    });
    for (const obj of orphans) {
      canvas.remove(obj);
      removed++;
    }

    if (removed > 0) {
      console.log(
        `[TagManager] Removed ${removed} stale tags not matching scope "${currentScope}"`
      );
      canvas.requestRenderAll();
    }
  }

  renameTagLabel(oldLabel, newLabel, imageLabel) {
    const found = this.getTagObject(oldLabel, imageLabel);
    if (!found) return false;

    const { key, tagObj } = found;
    tagObj.strokeLabel = newLabel;
    const resolvedImageLabel =
      this.getTagScopeLabel(tagObj) || this.normalizeImageLabel(imageLabel);
    const newKey = this.getTagKey(newLabel, resolvedImageLabel);

    this.tagObjects.delete(key);
    this.tagObjects.set(newKey, tagObj);

    if (this.tagStyleConfig?.highlightedTagKeys?.has(key)) {
      this.tagStyleConfig.highlightedTagKeys.delete(key);
      this.tagStyleConfig.highlightedTagKeys.add(newKey);
    }
    if (this.tagStyleConfig?.perTagThemes?.[key]) {
      this.tagStyleConfig.perTagThemes[newKey] = this.tagStyleConfig.perTagThemes[key];
      delete this.tagStyleConfig.perTagThemes[key];
    }
    this.persistTagStyleConfigToMetadata();

    this.updateTagText(newLabel, resolvedImageLabel);
    return true;
  }

  // Update tag text when measurement changes
  updateTagText(strokeLabel, imageLabel, tagOverride = null) {
    const found = tagOverride
      ? { tagObj: tagOverride }
      : this.getTagObject(strokeLabel, imageLabel);
    if (!found?.tagObj) {
      console.warn(`[TagManager] No tag found for ${strokeLabel}`);
      return;
    }
    const tagObj = found.tagObj;

    // Get the text object from the tag group
    const textObj = tagObj.getObjects().find(obj => obj.isTagText);
    if (!textObj) {
      console.warn(`[TagManager] No text object found in tag for ${strokeLabel}`);
      return;
    }

    // Get the updated measurement
    const measurementString = this.metadataManager.getMeasurementString(imageLabel, strokeLabel, {
      context: 'tag',
    });
    const displayLabel = this.getTagDisplayLabel(strokeLabel, imageLabel);

    // Build tag text based on the current display mode:
    //   contextual:       "A1 = 24.5cm" (label + measurement)
    //   labels-only:      "A1"         (label only)
    //   measurements-only: "24.5cm"    (measurement only, falls back to label)
    let fullText;
    const mode = this.tagDisplayMode || 'contextual';
    switch (mode) {
      case 'measurements-only':
        fullText = measurementString || displayLabel;
        break;
      case 'labels-only':
        fullText = displayLabel;
        break;
      case 'contextual':
      default:
        fullText = measurementString ? `${displayLabel} = ${measurementString}` : displayLabel;
        break;
    }

    // Update the text
    textObj.set('text', fullText);
    textObj.set('textBaseline', 'middle');
    textObj.styles = {};

    // Force text to recalculate dimensions
    textObj.initDimensions();
    textObj.setCoords();

    // Update background size to match new text
    const bgObj = tagObj.getObjects().find(obj => !obj.isTagText);
    if (bgObj) {
      const padding = 4;
      const textWidth = textObj.width || 30;
      const textHeight = textObj.height || this.tagSize;
      let width = textWidth + padding * 2;
      let height = textHeight + padding * 2;
      const resolvedStyle =
        tagObj?.resolvedTagStyle ||
        this.getResolvedTagStyle(
          tagObj?.strokeLabel,
          tagObj?.scopedLabel || tagObj?.imageLabel,
          null
        );
      const tagShape = measurementTagShape(
        this.metadataManager?.getMeasurementString?.(
          this.getTagScopeLabel(tagObj) || '',
          tagObj?.strokeLabel || '',
          { context: 'tag' }
        )
      );
      if (tagShape === 'square') width = Math.max(width, height);

      let radius;
      if (tagShape === 'circle') {
        width = height = Math.max(width, height);
        radius = height / 2;
      } else {
        radius = 4;
      }

      bgObj.set({
        width: width,
        height: height,
        rx: radius,
        ry: radius,
      });
    }

    // Recalculate group bounds to fit resized background
    // Must preserve the tag's position on canvas while resizing internal bounds
    const savedLeft = tagObj.left;
    const savedTop = tagObj.top;

    tagObj._restoreObjectsState();
    tagObj._calcBounds();
    tagObj._updateObjectsCoords();

    // Restore position
    tagObj.set({
      left: savedLeft,
      top: savedTop,
    });
    tagObj.setCoords();

    // Update connector line if needed
    this.updateConnector(strokeLabel, tagObj.scopedLabel || tagObj.imageLabel);

    // Force canvas re-render
    if (this.canvas) {
      this.canvas.requestRenderAll();
    }
  }

  // Update all tags (e.g., when tag mode or shape changes)
  updateAllTags(imageLabel) {
    const currentViewId = this.normalizeImageLabel(
      imageLabel || window.app?.projectManager?.currentViewId || 'front'
    );

    this.getViewScopes(currentViewId).forEach(scope => {
      const strokes = this.metadataManager.vectorStrokesByImage[scope] || {};
      Object.entries(strokes).forEach(([strokeLabel, strokeObj]) => {
        const found = this.getTagObject(strokeLabel, scope);
        if (found && this.isRenderableStrokeObject(strokeObj)) {
          // Recreate tag with new settings
          this.createTag(strokeLabel, scope, strokeObj);
        }
      });
    });
  }

  updateAllTagTexts() {
    for (const tagObj of this.tagObjects.values()) {
      if (!tagObj || !tagObj.strokeLabel) continue;
      this.updateTagText(tagObj.strokeLabel, this.getTagScopeLabel(tagObj));
    }
  }

  // Update tag size for all tags
  updateTagSize() {
    const canvas = this.canvas;
    if (!canvas) return;

    const currentViewId = this.getCurrentTagScopeKey();
    const requestedSize = this.tagSize;
    const strokes = this.metadataManager.vectorStrokesByImage[currentViewId] || {};

    Object.entries(strokes).forEach(([strokeLabel, strokeObj]) => {
      const found = this.getTagObject(strokeLabel, currentViewId);
      if (found && this.isRenderableStrokeObject(strokeObj)) {
        const tagObj = found.tagObj;
        // Update both text and background size
        const textObj = tagObj
          .getObjects()
          .find(obj => obj.type === 'i-text' || obj.type === 'text');
        const bgObj = tagObj.getObjects().find(obj => !obj.isTagText);

        if (textObj && bgObj) {
          // Update font size
          textObj.set('fontSize', requestedSize);

          // Recalculate text dimensions (Fabric.js needs a render cycle to measure text)
          setTimeout(() => {
            if (!canvas.contains?.(tagObj) || this.getTagScopeLabel(tagObj) !== currentViewId) {
              return;
            }
            const padding = 4;
            const textWidth = Math.max(
              textObj.width || 30,
              textObj.text.length * (requestedSize * 0.6)
            );
            const textHeight = textObj.height || requestedSize;
            let width = textWidth + padding * 2;
            let height = textHeight + padding * 2;
            const resolvedStyle =
              tagObj?.resolvedTagStyle ||
              this.getResolvedTagStyle(
                tagObj?.strokeLabel,
                tagObj?.scopedLabel || tagObj?.imageLabel,
                strokeObj
              );
            const tagShape = measurementTagShape(
              this.metadataManager?.getMeasurementString?.(
                this.getTagScopeLabel(tagObj) || '',
                tagObj?.strokeLabel || '',
                { context: 'tag' }
              )
            );
            if (tagShape === 'square') width = Math.max(width, height);

            let radius;
            if (tagShape === 'circle') {
              width = height = Math.max(width, height);
              radius = height / 2;
            } else {
              radius = 4;
            }

            // Update background dimensions
            bgObj.set({
              width: width,
              height: height,
              rx: radius,
              ry: radius,
            });

            // Update group coordinates and render
            tagObj.setCoords();
            this.updateConnector(strokeLabel, this.getTagScopeLabel(tagObj) || currentViewId);
            canvas.renderAll();
          }, 10); // Small delay to allow text measurement
        }
      }
    });

    // Update UI display
    const currentTagSizeEl = document.getElementById('currentTagSize');
    if (currentTagSizeEl) {
      currentTagSizeEl.textContent = requestedSize;
    }

    this.persistTagSizeToMetadata(requestedSize);

    canvas.renderAll();
  }

  normalizeTagSize(value) {
    const num = Number(value);
    if (!Number.isFinite(num)) return 20;
    return Math.max(this.tagSizeMin, Math.min(this.tagSizeMax, Math.round(num)));
  }

  getTagSizeFromMetadata() {
    const metadata =
      window.app?.projectManager?.getProjectMetadata?.() || window.projectMetadata || {};
    const saved = window.localStorage.getItem('openpaint.tagSize');
    // Older projects recorded edits by view without a modification timestamp.
    const legacySize = Object.values(metadata.tagSizeByView || {}).at(-1);
    return this.normalizeTagSize(saved ?? legacySize ?? metadata.tagSize ?? 20);
  }

  syncTagSizeFromMetadata(imageLabel) {
    this.tagSize = this.getTagSizeFromMetadata();
    const scopeStyle = this.getTagScopeStyle(imageLabel);
    this.tagShape = scopeStyle.tagShape === 'circle' ? 'circle' : 'square';
    this.tagBackgroundStyle =
      typeof scopeStyle.backgroundStyle === 'string' ? scopeStyle.backgroundStyle : 'solid';
    this.connectorMatchesLine = (scopeStyle.connectorColorMode || 'same-as-line') !== 'custom';
    this.connectorColor =
      typeof scopeStyle.connectorColor === 'string' && scopeStyle.connectorColor.trim()
        ? scopeStyle.connectorColor.trim()
        : '#ffffff';
    const currentTagSizeEl = document.getElementById('currentTagSize');
    if (currentTagSizeEl) {
      currentTagSizeEl.textContent = this.tagSize;
    }
  }

  persistTagSizeToMetadata(size) {
    const tagSize = this.normalizeTagSize(size);
    window.localStorage.setItem('openpaint.tagSize', String(tagSize));
    const update = { tagSize, tagSizeByView: {} };
    if (window.app?.projectManager?.setProjectMetadata) {
      window.app.projectManager.setProjectMetadata(update);
    } else {
      window.projectMetadata = { ...window.projectMetadata, ...update };
    }
  }

  // Set the background style for all tags
  setBackgroundStyle(style) {
    this.tagBackgroundStyle = style;

    const currentScope = this.getCurrentTagScopeKey();
    const baseScope = this.getBaseScopeKey(currentScope);
    const targetScopes = new Set([baseScope, currentScope, ...this.getViewScopes(baseScope)]);
    targetScopes.forEach(scope => {
      if (scope) {
        this.persistTagScopeStyle(scope, {
          backgroundStyle: style,
          connectorAvoidsTag: true,
        });
      }
    });
    // Tags can be registered under either the base view or its active frame
    // scope. Recreate the live registry instead of assuming one bucket.
    this.refreshAllTagStyles();
  }

  // Set the stroke color for clear-color style
  setStrokeColor(color) {
    this.strokeColor = color;

    if (this.connectorMatchesLine) {
      this.connectorColor = String(color || this.connectorColor || '#3b82f6').trim() || '#3b82f6';
      this.refreshAllConnectors();
    }

    // If using clear-color style, update all tags
    if (this.tagBackgroundStyle === 'clear-color') {
      const currentViewId = this.getCurrentTagScopeKey();
      const strokes = this.metadataManager.vectorStrokesByImage[currentViewId] || {};

      Object.entries(strokes).forEach(([strokeLabel, strokeObj]) => {
        const found = this.getTagObject(strokeLabel, currentViewId);
        if (found && this.isRenderableStrokeObject(strokeObj)) {
          this.createTag(strokeLabel, currentViewId, strokeObj);
        }
      });
    }
  }

  // Create tag for a stroke when metadata is attached
  createTagForStroke(strokeLabel, imageLabel, strokeObject) {
    imageLabel = this.normalizeImageLabel(imageLabel);
    const visibilityScope = this.getTagVisibilityScope(imageLabel, strokeObject);
    // Check if label should be visible
    const isLabelVisible =
      this.metadataManager.strokeLabelVisibility[visibilityScope]?.[strokeLabel] !== false;
    if (!isLabelVisible) return;

    this.createTag(strokeLabel, imageLabel, strokeObject);

    // Update stroke visibility controls to show the new stroke
    if (this.metadataManager.updateStrokeVisibilityControls) {
      setTimeout(() => {
        this.metadataManager.updateStrokeVisibilityControls();

        // Focus the measurement input after controls are updated (skip during paste).
        // Clear the flag afterwards so only the first eligible tag triggers focus and
        // a later tag created during a bulk gallery load can't steal focus/selection.
        if (this.metadataManager._shouldAutoFocus && this.metadataManager.focusMeasurementInput) {
          this.metadataManager.focusMeasurementInput(strokeLabel);
          this.metadataManager._shouldAutoFocus = false;
        }
      }, 100); // Small delay to ensure all metadata is properly set
    }
  }

  // Clear all tags for an image
  clearTagsForImage(imageLabel) {
    imageLabel = this.normalizeImageLabel(imageLabel);
    const strokes = this.metadataManager.vectorStrokesByImage[imageLabel] || {};
    Object.keys(strokes).forEach(strokeLabel => {
      this.removeTag(strokeLabel, imageLabel);
    });
  }

  // Recreate all tags for an image after loading from JSON
  // This is needed because tags are not serialized (they have excludeFromExport)
  recreateTagsForImage(imageLabel) {
    imageLabel = this.normalizeImageLabel(imageLabel);
    console.log(`[TagManager] Recreating tags for image: ${imageLabel}`);

    // First clear any existing tags for this image
    this.clearTagsForImage(imageLabel);

    // Get all strokes for this image
    const strokes = this.metadataManager.vectorStrokesByImage[imageLabel] || {};
    const strokeLabels = Object.keys(strokes);

    console.log(`[TagManager] Found ${strokeLabels.length} strokes to create tags for`);

    // Recreate tag for each stroke
    strokeLabels.forEach(strokeLabel => {
      const strokeObject = strokes[strokeLabel];
      if (this.isRenderableStrokeObject(strokeObject)) {
        // Check if label should be visible
        const isLabelVisible =
          this.metadataManager.strokeLabelVisibility[imageLabel]?.[strokeLabel] !== false;
        if (isLabelVisible) {
          this.createTag(strokeLabel, imageLabel, strokeObject);
        }
      }
    });

    // Request render
    if (this.canvas) {
      this.canvas.requestRenderAll();
    }
  }

  // Toggle showing measurements on all tags
  setShowMeasurements(show) {
    this.setTagDisplayMode(show ? 'contextual' : 'labels-only');
  }

  /**
   * Set the tag display mode — controls what text appears on tags and whether
   * the frosted-glass background is applied.
   *   'contextual':       "A1 = 24.5cm" (label + measurement)
   *   'labels-only':      "A1"          (label only)
   *   'measurements-only': "24.5cm"     (measurement only + frosted background)
   */
  setTagDisplayMode(mode) {
    const validModes = ['contextual', 'labels-only', 'measurements-only'];
    if (!validModes.includes(mode)) return;
    const prevMode = this.tagDisplayMode || 'contextual';
    this.tagDisplayMode = mode;
    this.showMeasurements = mode === 'contextual';

    // Automatic frost is a display override, not a persisted image style. This
    // preserves each image's manual background choice while switching views.
    if (mode === 'measurements-only' && prevMode !== 'measurements-only') {
      this.savedTagBackgroundStyle = this.tagBackgroundStyle;
      this.tagBackgroundStyle = 'frosted';
    } else if (mode !== 'measurements-only' && prevMode === 'measurements-only') {
      const currentScopeStyle = this.getTagScopeStyle(this.getCurrentTagScopeKey());
      this.tagBackgroundStyle =
        currentScopeStyle?.backgroundStyle || this.savedTagBackgroundStyle || 'solid';
      this.savedTagBackgroundStyle = null;
    }

    // Recreate registered tags so text, bounds and frosted backgrounds change
    // together without touching stroke/image coordinates.
    this.refreshAllTagStyles();
    window.dispatchEvent(
      new CustomEvent('tag-display-mode-change', {
        detail: { mode },
      })
    );
  }

  // Update tags when stroke visibility changes
  updateTagVisibility(strokeLabel, imageLabel, visible) {
    imageLabel = this.normalizeImageLabel(imageLabel);
    const strokeObj =
      this.metadataManager?.vectorStrokesByImage?.[imageLabel]?.[strokeLabel] ||
      this.getTagObject(strokeLabel, imageLabel)?.tagObj?.connectedStroke;
    const visibilityScope = this.getTagVisibilityScope(imageLabel, strokeObj);
    const strokeVisible =
      this.metadataManager?.strokeVisibilityByImage?.[visibilityScope]?.[strokeLabel] !== false;
    const labelVisible =
      this.metadataManager?.strokeLabelVisibility?.[visibilityScope]?.[strokeLabel] !== false;
    const effectiveVisible = visible !== false && strokeVisible && labelVisible;

    let found = this.getTagObject(strokeLabel, imageLabel);
    if (!found && effectiveVisible) {
      if (this.isRenderableStrokeObject(strokeObj)) {
        this.createTag(strokeLabel, imageLabel, strokeObj);
        found = this.getTagObject(strokeLabel, imageLabel);
      }
    }
    if (!found) return;

    const tagObj = found.tagObj;
    tagObj.set({
      visible: effectiveVisible,
      evented: effectiveVisible,
      selectable: effectiveVisible,
    });
    if (tagObj.connectorLine) {
      tagObj.connectorLine.set({
        visible: effectiveVisible,
        evented: false,
        selectable: false,
      });
    }
    this.canvas?.requestRenderAll();
  }

  refreshAllConnectors(imageLabel) {
    const normalized = imageLabel ? this.normalizeImageLabel(imageLabel) : null;
    for (const tagObj of this.tagObjects.values()) {
      if (!tagObj || !tagObj.strokeLabel) continue;
      const tagScope = tagObj.scopedLabel || tagObj.imageLabel;
      if (normalized && tagScope !== normalized && tagObj.imageLabel !== normalized) continue;
      this.updateConnector(tagObj.strokeLabel, tagScope);
    }
  }

  setConnectorColor(color) {
    if (!color) return;
    this.connectorColor = String(color).trim().toLowerCase();
    const currentViewId = this.getCurrentTagScopeKey();
    this.persistTagScopeStyle(currentViewId, {
      connectorColor: this.connectorColor,
      connectorColorMode: this.connectorMatchesLine ? 'same-as-line' : 'custom',
    });
    this.refreshAllConnectors();
  }

  setConnectorMatchesLine(matches) {
    this.connectorMatchesLine = matches !== false;
    const currentViewId = this.getCurrentTagScopeKey();
    this.persistTagScopeStyle(currentViewId, {
      connectorColorMode: this.connectorMatchesLine ? 'same-as-line' : 'custom',
      connectorColor: this.connectorColor,
    });
    this.refreshAllConnectors(currentViewId);
  }

  normalizeThemeColor(value) {
    const raw = String(value || '')
      .trim()
      .toLowerCase();
    return /^#[0-9a-f]{6}$/.test(raw) ? raw : null;
  }

  syncCustomTagColorsFromMetadata() {
    this.syncTagStyleConfigFromMetadata();
  }

  persistCustomTagColorsToMetadata(theme) {
    const payload = theme || null;
    if (window.app?.projectManager?.setProjectMetadata) {
      window.app.projectManager.setProjectMetadata({ tagColorTheme: payload });
      return;
    }
    window.projectMetadata = {
      ...(window.projectMetadata || {}),
      tagColorTheme: payload,
    };
  }

  refreshAllTagStyles() {
    const tags = Array.from(this.tagObjects.values());
    tags.forEach(tagObj => {
      if (!tagObj?.strokeLabel || !tagObj?.connectedStroke) return;
      this.createTag(tagObj.strokeLabel, this.getTagScopeLabel(tagObj), tagObj.connectedStroke);
    });
    this.canvas?.requestRenderAll();
  }

  refreshTagStylesForKeys(keys) {
    const uniqueKeys = Array.from(new Set(Array.isArray(keys) ? keys : []));
    uniqueKeys.forEach(key => {
      const tagObj = this.tagObjects.get(key);
      if (!tagObj?.strokeLabel || !tagObj?.connectedStroke) return;
      this.createTag(tagObj.strokeLabel, this.getTagScopeLabel(tagObj), tagObj.connectedStroke);
    });
    this.canvas?.requestRenderAll();
  }

  setTagStyleTheme(target, colors) {
    const normalizedTarget = this.normalizeTagStyleTarget(target);
    const normalizedTheme = this.normalizeTagTheme(colors);
    if (!normalizedTheme) return;

    if (!this.tagStyleConfig) {
      this.tagStyleConfig = this.createDefaultTagStyleConfig();
    }

    this.tagStyleConfig.presets[normalizedTarget] = normalizedTheme;
    this.customTagColors =
      this.cloneTagTheme(this.tagStyleConfig.presets.lettersNumbers) ||
      this.cloneTagTheme(this.tagStyleConfig.presets.lettersOnly);
    // Clear per-tag theme overrides for tags that now match this preset target,
    // so an explicit preset wins over the import-time per-tag themes that were
    // set to make tag borders match line colors. Without this, the per-tag
    // overrides (which take priority in getTagPalette) block every preset.
    this._clearPerTagThemesForTarget(normalizedTarget);
    this.persistTagStyleConfigToMetadata();
    this.tagBackgroundStyle = 'solid';
    this.refreshAllTagStyles();
  }

  clearTagStyleTheme(target) {
    const normalizedTarget = this.normalizeTagStyleTarget(target);
    if (!this.tagStyleConfig) {
      this.tagStyleConfig = this.createDefaultTagStyleConfig();
    }

    this.tagStyleConfig.presets[normalizedTarget] = null;
    this.customTagColors =
      this.cloneTagTheme(this.tagStyleConfig.presets.lettersNumbers) ||
      this.cloneTagTheme(this.tagStyleConfig.presets.lettersOnly);
    this.persistTagStyleConfigToMetadata();
    this.refreshAllTagStyles();
  }

  /**
   * Remove per-tag theme overrides whose label matches the given style target
   * (lettersOnly / lettersNumbers). Used when a user applies a preset so the
   * preset isn't blocked by import-time per-tag themes (which exist to make tag
   * borders match line colors). "selected" is handled separately.
   */
  _clearPerTagThemesForTarget(target) {
    if (!this.tagStyleConfig?.perTagThemes) return;
    const keys = Object.keys(this.tagStyleConfig.perTagThemes);
    if (!keys.length) return;
    let cleared = false;
    for (const tagKey of keys) {
      // tagKey format: "<imageLabel>::<strokeLabel>"
      const strokeLabel = tagKey.split('::').pop() || '';
      const matches =
        (target === 'lettersOnly' && this.isLettersOnlyTag(strokeLabel)) ||
        (target === 'lettersNumbers' && this.isLettersNumbersTag(strokeLabel));
      if (matches) {
        delete this.tagStyleConfig.perTagThemes[tagKey];
        cleared = true;
      }
    }
    if (cleared) this.emitTagStyleStateChanged();
  }

  getSelectedTagKeys() {
    const canvas = this.canvas;
    if (!canvas) return [];

    const activeObject = canvas.getActiveObject();
    if (!activeObject) return [];

    const selected =
      activeObject.type === 'activeSelection' ? activeObject.getObjects?.() || [] : [activeObject];
    const keys = new Set();

    selected.forEach(obj => {
      if (!obj) return;

      const strokeLabel =
        obj.strokeLabel ||
        obj.strokeMetadata?.strokeLabel ||
        obj.strokeMetadata?.label ||
        obj.customData?.strokeLabel ||
        obj.customData?.label ||
        obj.connectedStroke?.strokeMetadata?.strokeLabel ||
        obj.connectedStroke?.strokeMetadata?.label ||
        obj.connectedStroke?.strokeLabel ||
        obj.connectedStroke?.customData?.strokeLabel ||
        obj.connectedStroke?.customData?.label;
      const imageLabel =
        obj.scopedLabel ||
        obj.imageLabel ||
        obj.strokeMetadata?.imageLabel ||
        obj.customData?.imageLabel ||
        obj.connectedTag?.scopedLabel ||
        obj.connectedStroke?.strokeMetadata?.imageLabel ||
        obj.connectedStroke?.scopedLabel ||
        obj.connectedStroke?.imageLabel ||
        obj.connectedStroke?.customData?.imageLabel;

      if (!strokeLabel) return;
      keys.add(this.getTagKey(strokeLabel, imageLabel));
    });

    return Array.from(keys);
  }

  setHighlightForSelectedTags(highlighted = true) {
    const selectedKeys = this.getSelectedTagKeys();
    if (!selectedKeys.length) return 0;

    if (!this.tagStyleConfig) {
      this.tagStyleConfig = this.createDefaultTagStyleConfig();
    }

    if (highlighted && !this.tagStyleConfig.presets.highlight) {
      this.tagStyleConfig.presets.highlight = this.getDefaultHighlightTheme();
    }

    selectedKeys.forEach(key => {
      if (highlighted) {
        this.tagStyleConfig.highlightedTagKeys.add(key);
      } else {
        this.tagStyleConfig.highlightedTagKeys.delete(key);
      }
    });

    this.persistTagStyleConfigToMetadata();
    this.refreshTagStylesForKeys(selectedKeys);
    return selectedKeys.length;
  }

  setTagTheme(strokeLabel, imageLabel, colors) {
    const normalizedLabel = String(strokeLabel || '').trim();
    if (!normalizedLabel) return false;

    if (!this.tagStyleConfig) {
      this.tagStyleConfig = this.createDefaultTagStyleConfig();
    }

    const tagKey = this.getTagKey(normalizedLabel, imageLabel);
    const normalizedTheme = this.normalizeTagTheme(colors);

    if (normalizedTheme) {
      this.tagStyleConfig.perTagThemes[tagKey] = normalizedTheme;
    } else if (this.tagStyleConfig.perTagThemes?.[tagKey]) {
      delete this.tagStyleConfig.perTagThemes[tagKey];
    }

    this.persistTagStyleConfigToMetadata();
    this.refreshTagStylesForKeys([tagKey]);
    this.emitTagStyleStateChanged(imageLabel);
    return true;
  }

  setTagThemeForStyleTargets(imageLabel, colors) {
    const viewId = this.normalizeImageLabel(imageLabel);
    const selectedKeys = this.getSelectedStyleTargetKeys(viewId);
    if (!selectedKeys.length) return 0;

    if (!this.tagStyleConfig) {
      this.tagStyleConfig = this.createDefaultTagStyleConfig();
    }

    const normalizedTheme = this.normalizeTagTheme(colors);
    selectedKeys.forEach(key => {
      if (normalizedTheme) {
        this.tagStyleConfig.perTagThemes[key] = normalizedTheme;
      } else {
        delete this.tagStyleConfig.perTagThemes[key];
      }
    });

    this.persistTagStyleConfigToMetadata();
    this.refreshTagStylesForKeys(selectedKeys);
    this.emitTagStyleStateChanged(viewId);
    return selectedKeys.length;
  }

  setTagThemeForSelectedTags(colors) {
    const selectedKeys = this.getSelectedTagKeys();
    if (!selectedKeys.length) return 0;

    if (!this.tagStyleConfig) {
      this.tagStyleConfig = this.createDefaultTagStyleConfig();
    }

    const normalizedTheme = this.normalizeTagTheme(colors);
    selectedKeys.forEach(key => {
      if (normalizedTheme) {
        this.tagStyleConfig.perTagThemes[key] = normalizedTheme;
      } else {
        delete this.tagStyleConfig.perTagThemes[key];
      }
    });

    this.persistTagStyleConfigToMetadata();
    this.refreshTagStylesForKeys(selectedKeys);
    return selectedKeys.length;
  }

  setTagHighlighted(strokeLabel, imageLabel, highlighted = true) {
    const normalizedLabel = String(strokeLabel || '').trim();
    if (!normalizedLabel) return false;

    if (!this.tagStyleConfig) {
      this.tagStyleConfig = this.createDefaultTagStyleConfig();
    }

    if (highlighted && !this.tagStyleConfig.presets.highlight) {
      this.tagStyleConfig.presets.highlight = this.getDefaultHighlightTheme();
    }

    const tagKey = this.getTagKey(normalizedLabel, imageLabel);
    if (highlighted) {
      this.tagStyleConfig.highlightedTagKeys.add(tagKey);
    } else {
      this.tagStyleConfig.highlightedTagKeys.delete(tagKey);
    }

    this.persistTagStyleConfigToMetadata();
    this.refreshTagStylesForKeys([tagKey]);
    return highlighted;
  }

  toggleTagHighlight(strokeLabel, imageLabel) {
    const nextHighlighted = !this.isTagHighlighted(strokeLabel, imageLabel);
    this.setTagHighlighted(strokeLabel, imageLabel, nextHighlighted);
    return nextHighlighted;
  }

  setTagCustomColors(colors) {
    const normalizedTheme = this.normalizeTagTheme(colors);
    if (!normalizedTheme) return;

    this.setTagStyleTheme('lettersOnly', normalizedTheme);
    this.setTagStyleTheme('lettersNumbers', normalizedTheme);
    this.persistCustomTagColorsToMetadata(normalizedTheme);
  }

  clearTagCustomColors() {
    this.customTagColors = null;
    this.persistCustomTagColorsToMetadata(null);
    this.clearTagStyleTheme('lettersOnly');
    this.clearTagStyleTheme('lettersNumbers');
  }
}
