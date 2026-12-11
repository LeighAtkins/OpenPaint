// PDF export utilities (inline version)
/* eslint-disable @typescript-eslint/no-unused-vars, @typescript-eslint/no-misused-promises, @typescript-eslint/prefer-regexp-exec, @typescript-eslint/unbound-method, prefer-rest-params */
/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
// Extracted from index.html inline scripts
import { PDFDocument, StandardFonts, rgb } from 'pdf-lib';
import { getStoredAuthHeaders } from '@/services/auth/storedAuth';
import { mountFloorChecks } from './long-skirt-floor-checks';
import JSZip from 'jszip';
import { buildImageExportFilename, sanitizeFilenamePart } from '../utils/naming-utils.js';
import {
  buildCheckContextFromApp,
  buildCheckReviewManifest,
  getCheckObjectStrokeLabel,
  mergePdfValuesIntoContext,
  parseCheckRequest,
  resolveCheckRequest,
  withOnlyLabelsVisible,
} from './measurement-check-request';
import { cloudSaveService } from '@/services/cloud/cloudSaveService';
import { walletService } from '@/services/wallet/walletService';
import { getNoRewardMessage, showRewardAchievement } from './reward-achievement';
import {
  applyTemporaryDisplayUnit,
  buildPdfExportFilename,
  canChooseSaveLocation,
  defaultExportUnit,
  downloadBlob,
  formatCmForExport,
  getProjectViewOrder,
  orderByViewOrder,
  orderViewIdsForExport,
  pickPdfSaveTarget,
  readLastExportUnit,
  rememberExportUnit,
  writePdfToTarget,
} from './export-utils';

async function rewardPdfExport(projectName) {
  try {
    const cloudProjectId = cloudSaveService.getCurrentProjectId();
    const fallbackId = `pdf:${sanitizeFilenamePart(projectName, 'OpenPaint Project')}`;
    const reward = await walletService.earnCoins(
      cloudProjectId || fallbackId,
      new Date().toISOString(),
      undefined,
      'pdf_export'
    );
    if (!reward.success) return;
    if (reward.data.earned > 0) {
      showRewardAchievement(`PDF exported. ${reward.data.earned} gems awarded.`);
    } else {
      showRewardAchievement(getNoRewardMessage(reward.data.reason));
    }
  } catch {
    // non-critical
  }
}

async function rewardImageExport(projectName) {
  try {
    const projectManager = window.app?.projectManager;
    if (!projectManager?.getProjectData) return;

    const projectData = await Promise.race([
      projectManager.getProjectData({ embedImages: false }),
      new Promise((_, reject) =>
        setTimeout(() => reject(new Error('Image reward project snapshot timed out')), 15000)
      ),
    ]);

    const cloudProjectId = cloudSaveService.getCurrentProjectId();
    const fallbackId = `image:${sanitizeFilenamePart(projectName, 'OpenPaint Project')}`;
    const reward = await walletService.earnCoins(
      cloudProjectId || fallbackId,
      new Date().toISOString(),
      projectData,
      'cloud_save'
    );

    if (!reward.success) return;
    if (reward.data.earned > 0) {
      showRewardAchievement(`Images saved. ${reward.data.earned} gems awarded.`);
    } else {
      showRewardAchievement(getNoRewardMessage(reward.data.reason));
    }
  } catch {
    // non-critical
  }
}

function toBaseViewId(scopeOrViewId) {
  const raw = String(scopeOrViewId || '');
  return raw.split('::tab:')[0] || raw;
}

function getTabIdFromScopedLabel(scopeOrViewId) {
  const raw = String(scopeOrViewId || '');
  const marker = '::tab:';
  const idx = raw.indexOf(marker);
  if (idx < 0) return null;
  const tabId = raw.slice(idx + marker.length).trim();
  return tabId || null;
}

function enforceScopedTabContext(viewId, scopedLabel) {
  const scopedTabId = getTabIdFromScopedLabel(scopedLabel || '');
  if (!viewId || !scopedTabId) {
    return { enforced: false, reason: 'missing-view-or-tab' };
  }

  if (typeof window.setActiveCaptureTab === 'function') {
    try {
      window.setActiveCaptureTab(viewId, scopedTabId, { skipSave: true });
    } catch (error) {
      return {
        enforced: false,
        reason: 'set-active-tab-failed',
        error: String(error?.message || error),
      };
    }
  }

  if (typeof window.syncCaptureTabCanvasVisibility === 'function') {
    try {
      window.syncCaptureTabCanvasVisibility(viewId);
    } catch (error) {
      return {
        enforced: false,
        reason: 'sync-visibility-failed',
        error: String(error?.message || error),
      };
    }
  }

  window.currentImageLabel = scopedLabel;
  window.app?.metadataManager?.updateStrokeVisibilityControls?.();
  window.app?.canvasManager?.fabricCanvas?.requestRenderAll?.();

  return { enforced: true, scopedTabId };
}

function sleep(ms) {
  return new Promise(resolve => setTimeout(resolve, Math.max(0, Number(ms) || 0)));
}

function formatExportMeasurement(measurement, unit) {
  if (!measurement) return '';

  if (unit === 'inch') {
    const whole = Number(measurement.inchWhole || 0);
    const fraction = Number(measurement.inchFraction || 0);
    if (whole === 0 && fraction === 0) return '';

    const inchFormatter =
      window.app?.measurementSystem?.formatInchValue ||
      window.app?.measurementSystem?.formatMeasurement;
    if (typeof inchFormatter === 'function') {
      return inchFormatter.call(window.app.measurementSystem, whole, fraction, {
        inchValue: measurement.inch,
        decimalPlaces:
          measurement.inputUnit === 'cm' ? 1 : measurement.inputUnit === 'inches' ? 3 : undefined,
      });
    }

    const exactInch = Number.isFinite(Number(measurement.inch))
      ? Number(measurement.inch)
      : whole + fraction;
    const total = Number(exactInch.toFixed(4));
    return `${total.toFixed(4).replace(/\.?0+$/, '')}"`;
  }

  // Same half-up helper as the canvas labels (MeasurementSystem), so 6.35
  // prints 6.4 cm in the table and on the image.
  return formatCmForExport(Number(measurement.cm || 0), 1);
}

async function waitForCanvasRenderStability(canvas, options = {}) {
  if (!canvas) return;
  const visiblePasses = Math.max(1, Number(options.visiblePasses) || 2);
  const hiddenPasses = Math.max(visiblePasses, Number(options.hiddenPasses) || 5);
  const timeoutVisibleMs = Math.max(40, Number(options.timeoutVisibleMs) || 120);
  const timeoutHiddenMs = Math.max(timeoutVisibleMs, Number(options.timeoutHiddenMs) || 800);

  const runPass = async hiddenMode => {
    canvas.requestRenderAll?.();
    await new Promise(resolve => {
      let done = false;
      const finish = () => {
        if (done) return;
        done = true;
        resolve();
      };

      const timeoutMs = hiddenMode ? timeoutHiddenMs : timeoutVisibleMs;
      setTimeout(finish, timeoutMs);

      if (!hiddenMode && typeof requestAnimationFrame === 'function') {
        requestAnimationFrame(() => {
          requestAnimationFrame(finish);
        });
      }
    });
  };

  const hiddenMode = document.visibilityState !== 'visible';
  const passes = hiddenMode ? hiddenPasses : visiblePasses;
  for (let i = 0; i < passes; i++) {
    await runPass(hiddenMode);
  }

  if (document.visibilityState !== 'visible') {
    await sleep(160);
  }
}

function isRenderableTagStrokeObject(strokeObject) {
  return Boolean(strokeObject && typeof strokeObject.getBoundingRect === 'function');
}

function getCanvasObjectScopeLabel(obj) {
  return (
    obj?.imageLabel ||
    obj?.strokeMetadata?.imageLabel ||
    obj?.customData?.imageLabel ||
    obj?.imageLabelNormalized ||
    ''
  );
}

function getCaptureTargetScopes(viewId, tabId) {
  const scopedLabel =
    tabId && typeof window.getCaptureTabScopeForTab === 'function'
      ? window.getCaptureTabScopeForTab(viewId, tabId)
      : viewId;
  const scopes = new Set([scopedLabel]);

  if (viewId && tabId) {
    const state = window.captureTabsByLabel?.[viewId];
    const primaryTab = (state?.tabs || []).find(tab => tab?.type !== 'master');
    if (primaryTab?.id === tabId) {
      scopes.add(viewId);
    }
  }

  return Array.from(scopes).filter(Boolean);
}

function getExpectedVisibleTagCountForScopes(scopes) {
  const metadataManager = window.app?.metadataManager;
  if (!metadataManager) return 0;

  let count = 0;
  scopes.forEach(scope => {
    const strokes = metadataManager.vectorStrokesByImage?.[scope] || {};
    const labelVisibility = metadataManager.strokeLabelVisibility?.[scope] || {};
    Object.entries(strokes).forEach(([strokeLabel, strokeObj]) => {
      if (labelVisibility?.[strokeLabel] === false) return;
      if (!isRenderableTagStrokeObject(strokeObj)) return;
      count += 1;
    });
  });

  return count;
}

function countVisibleCanvasTagsForScopes(canvas, scopes) {
  if (!canvas?.getObjects) return 0;
  const allowedScopes = new Set(scopes);
  return canvas
    .getObjects()
    .filter(
      obj =>
        obj?.isTag === true &&
        obj?.visible !== false &&
        allowedScopes.has(getCanvasObjectScopeLabel(obj))
    ).length;
}

function recreateMissingScopedTags(scopes) {
  const tagManager = window.app?.tagManager;
  const metadataManager = window.app?.metadataManager;
  if (!tagManager || !metadataManager || typeof tagManager.createTag !== 'function') {
    return 0;
  }

  let created = 0;
  scopes.forEach(scope => {
    const strokes = metadataManager.vectorStrokesByImage?.[scope] || {};
    const labelVisibility = metadataManager.strokeLabelVisibility?.[scope] || {};
    Object.entries(strokes).forEach(([strokeLabel, strokeObj]) => {
      if (labelVisibility?.[strokeLabel] === false) return;
      if (!isRenderableTagStrokeObject(strokeObj)) return;
      const existing =
        typeof tagManager.getTagObject === 'function'
          ? tagManager.getTagObject(strokeLabel, scope)
          : null;
      if (!existing) {
        const createdTag = tagManager.createTag(strokeLabel, scope, strokeObj);
        if (createdTag) {
          created += 1;
        }
      }
    });
  });

  return created;
}

async function ensureCaptureTargetTagsVisible(viewId, tabId, canvas) {
  if (!canvas) return;

  const scopes = getCaptureTargetScopes(viewId, tabId);
  const expectedVisibleTagCount = getExpectedVisibleTagCountForScopes(scopes);
  if (expectedVisibleTagCount <= 0) {
    return;
  }

  const maxAttempts = 6;
  for (let attempt = 1; attempt <= maxAttempts; attempt += 1) {
    recreateMissingScopedTags(scopes);

    if (typeof window.syncCaptureTabCanvasVisibility === 'function') {
      try {
        window.syncCaptureTabCanvasVisibility(viewId);
      } catch (error) {
        logVectorDebugSnapshot('ensureCaptureTargetTagsVisible:sync-visibility-error', {
          viewId,
          tabId: tabId || null,
          attempt,
          error: String(error?.message || error),
        });
      }
    }

    window.currentImageLabel = scopes[0] || viewId;
    canvas.requestRenderAll?.();
    await waitForCanvasRenderStability(canvas, {
      visiblePasses: 2 + Math.min(attempt, 2),
      hiddenPasses: 5 + attempt,
      timeoutVisibleMs: 120 + attempt * 30,
      timeoutHiddenMs: 800 + attempt * 80,
    });

    const visibleTagCount = countVisibleCanvasTagsForScopes(canvas, scopes);
    if (visibleTagCount >= expectedVisibleTagCount) {
      logVectorDebugSnapshot('ensureCaptureTargetTagsVisible:ready', {
        viewId,
        tabId: tabId || null,
        scopes,
        attempt,
        expectedVisibleTagCount,
        visibleTagCount,
      });
      return;
    }

    logVectorDebugSnapshot('ensureCaptureTargetTagsVisible:retry', {
      viewId,
      tabId: tabId || null,
      scopes,
      attempt,
      expectedVisibleTagCount,
      visibleTagCount,
    });

    await sleep(60 + attempt * 40);
  }

  logVectorDebugSnapshot('ensureCaptureTargetTagsVisible:timeout', {
    viewId,
    tabId: tabId || null,
    scopes,
    expectedVisibleTagCount,
    visibleTagCount: countVisibleCanvasTagsForScopes(canvas, scopes),
  });
}

async function settleCaptureContext(viewId, tabId) {
  const canvas = window.app?.canvasManager?.fabricCanvas;
  if (!canvas) return;

  const scopedLabel =
    tabId && typeof window.getCaptureTabScopeForTab === 'function'
      ? window.getCaptureTabScopeForTab(viewId, tabId)
      : viewId;

  console.log(
    `[PDF settleCaptureContext] Syncing visibility for viewId=${viewId}, tabId=${tabId}, scopedLabel=${scopedLabel}`
  );

  if (typeof window.syncCaptureTabCanvasVisibility === 'function') {
    try {
      window.syncCaptureTabCanvasVisibility(viewId);

      // Log tag visibility after sync
      const tagManager = window.app?.tagManager;
      if (tagManager) {
        const canvas = window.app?.canvasManager?.fabricCanvas;
        const tags = canvas
          ?.getObjects()
          ?.filter(obj => obj.isTagText || obj.isTagBackground || obj.isTagGroup);
        console.log(
          `[PDF] After syncVisibility: ${tags?.length || 0} tag objects on canvas`,
          tags?.map(t => ({
            visible: t.visible,
            scopedLabel: t.scopedLabel,
            imageLabel: t.imageLabel,
          }))
        );
      }
    } catch (error) {
      logVectorDebugSnapshot('settleCaptureContext:sync-visibility-error', {
        viewId,
        tabId: tabId || null,
        error: String(error?.message || error),
      });
    }
  }

  if (typeof window.app?.metadataManager?.updateStrokeVisibilityControls === 'function') {
    try {
      window.app.metadataManager.updateStrokeVisibilityControls();
    } catch (error) {
      logVectorDebugSnapshot('settleCaptureContext:update-controls-error', {
        viewId,
        tabId: tabId || null,
        error: String(error?.message || error),
      });
    }
  }

  if (scopedLabel) {
    window.currentImageLabel = scopedLabel;
  }

  await waitForCanvasRenderStability(canvas);
  await ensureCaptureTargetTagsVisible(viewId, tabId, canvas);
}

function getScopedMeasurements(scopeKey, options = {}) {
  const includeBase = options.includeBase === true;
  const allMeasurements = window.app?.metadataManager?.strokeMeasurements || {};
  const merged = {};
  const baseViewId = toBaseViewId(scopeKey);
  Object.entries(allMeasurements).forEach(([entryKey, bucket]) => {
    const inScope = entryKey === scopeKey;
    const isBase = includeBase && entryKey === baseViewId;
    if (!inScope && !isBase) {
      return;
    }
    Object.entries(bucket || {}).forEach(([strokeLabel, measurement]) => {
      if (!measurement || typeof measurement !== 'object') return;
      merged[strokeLabel] = measurement;
    });
  });
  return merged;
}

function getScopedStrokeLabels(scopeKey, options = {}) {
  const includeBase = options.includeBase === true;
  const strokeMap = window.app?.metadataManager?.vectorStrokesByImage || {};
  const baseViewId = toBaseViewId(scopeKey);
  const labels = new Set();
  Object.entries(strokeMap).forEach(([entryKey, bucket]) => {
    const inScope = entryKey === scopeKey;
    const isBase = includeBase && entryKey === baseViewId;
    if (!inScope && !isBase) {
      return;
    }
    Object.keys(bucket || {}).forEach(strokeLabel => labels.add(strokeLabel));
  });
  return Array.from(labels).sort((a, b) => a.localeCompare(b));
}

function getPdfNamingValues() {
  const metadata =
    window.app?.projectManager?.getProjectMetadata?.() || window.projectMetadata || {};
  const naming = metadata.naming || {};
  const readValue = selectors => {
    for (const selector of selectors) {
      const el = document.querySelector(selector);
      if (!el) continue;
      const value = typeof el.value === 'string' ? el.value.trim() : '';
      if (value) return value;
    }
    return '';
  };

  const customerName =
    readValue([
      '#projectNamingCustomer',
      '#customerName',
      '#pdfCustomerName',
      '[name="customerName"]',
    ]) || String(naming.customerName || '').trim();
  const sofaTypeLabel =
    readValue([
      '#projectNamingSofaType',
      '#sofaType',
      '#sofaTypeLabel',
      '#pdfSofaType',
      '[name="sofaTypeLabel"]',
    ]) || String(naming.sofaTypeLabel || '').trim();
  const jobDate =
    readValue(['#projectNamingDate', '#jobDate', '#pdfJobDate', '[name="jobDate"]']) ||
    String(naming.jobDate || '').trim();

  return { customerName, sofaTypeLabel, jobDate };
}

function buildPdfNamingLine() {
  const { customerName, sofaTypeLabel, jobDate } = getPdfNamingValues();
  return [customerName, sofaTypeLabel, jobDate].filter(Boolean).join('  |  ');
}

function getPdfPageTargets(viewIds) {
  const ensureTabs =
    typeof window.ensureCaptureTabsForLabel === 'function'
      ? window.ensureCaptureTabsForLabel
      : null;
  const states = window.captureTabsByLabel || {};
  const targets = [];

  viewIds.forEach((viewId, viewIndex) => {
    const state = ensureTabs ? ensureTabs(viewId) : states[viewId];
    const normalTabs = (state?.tabs || []).filter(tab => tab.type !== 'master');

    console.log(`[PDF Export] View ${viewId}:`, {
      hasState: !!state,
      totalTabs: state?.tabs?.length || 0,
      normalTabs: normalTabs.length,
      tabNames: normalTabs.map(t => t.name || t.id),
    });

    if (!normalTabs.length) {
      console.log(`[PDF Export] No tabs found for ${viewId}, using default Frame 1`);
      targets.push({
        viewId,
        viewIndex,
        tabId: null,
        tabName: 'Frame 1',
        scopeKey: viewId,
        includeBase: true,
      });
      return;
    }

    const primaryTabId = normalTabs[0].id;
    normalTabs.forEach((tab, tabIndex) => {
      const scopeKey =
        typeof window.getCaptureTabScopeForTab === 'function'
          ? window.getCaptureTabScopeForTab(viewId, tab.id)
          : `${viewId}::tab:${tab.id}`;
      targets.push({
        viewId,
        viewIndex,
        tabId: tab.id,
        tabName: tab.name || `Frame ${tabIndex + 1}`,
        scopeKey,
        includeBase: tab.id === primaryTabId,
      });
    });
  });

  console.log(
    `[PDF Export] Total targets created: ${targets.length}`,
    targets.map(t => ({
      viewId: t.viewId,
      tabName: t.tabName,
      scopeKey: t.scopeKey,
    }))
  );

  return targets;
}

export function getGroupedPdfPageTargets(pageTargets, pieceGroups, partLabels) {
  // Build a map: viewId -> array of targets for that view
  const targetsByView = {};
  pageTargets.forEach(target => {
    if (!targetsByView[target.viewId]) targetsByView[target.viewId] = [];
    targetsByView[target.viewId].push(target);
  });

  const consumed = new Set(); // viewId values consumed into grouped entries
  const grouped = [];
  const groupByView = new Map(); // member viewId -> its grouped entry

  // For each piece group, render one grouped page with:
  // - main view hero frame (first tab)
  // - all frames from each related view
  (pieceGroups || []).forEach(group => {
    const mainId = group.mainViewId;
    const relatedIds = Array.isArray(group.relatedViewIds) ? group.relatedViewIds : [];
    if (!mainId || consumed.has(mainId)) return;

    const mainTargets = targetsByView[mainId];
    if (!mainTargets?.length) return;

    const validRelatedIds = relatedIds.filter(
      id => id && id !== mainId && !consumed.has(id) && targetsByView[id]?.length
    );
    if (!validRelatedIds.length) {
      return;
    }

    const mainTarget = mainTargets[0];
    const relatedTargets = validRelatedIds.flatMap(id => targetsByView[id] || []);

    consumed.add(mainId);
    validRelatedIds.forEach(id => consumed.add(id));

    const entry = {
      type: 'grouped',
      mainTarget,
      relatedTargets,
      note: group.label || '',
      partLabels: [
        partLabels[mainId] || `view-${String((mainTarget?.viewIndex || 0) + 1).padStart(2, '0')}`,
        ...validRelatedIds.map(id => {
          const firstTarget = (targetsByView[id] || [])[0];
          return (
            partLabels[id] || `view-${String((firstTarget?.viewIndex || 0) + 1).padStart(2, '0')}`
          );
        }),
      ],
    };
    [mainId, ...validRelatedIds].forEach(id => groupByView.set(id, entry));
  });

  // Keep the project's page order: a group sits where its first view sits,
  // and the remaining views stay singles in place.
  const emitted = new Set();
  pageTargets.forEach(target => {
    const entry = groupByView.get(target.viewId);
    if (entry) {
      if (!emitted.has(entry)) {
        emitted.add(entry);
        grouped.push(entry);
      }
      return;
    }
    grouped.push({ type: 'single', target });
  });

  return grouped;
}

function isCushionDescriptor(...values) {
  return values.some(value => /\bcushion(?:s)?\b/i.test(String(value || '')));
}

export function getPdfQuantityOptions(groupedTargets, partLabels) {
  const options = (groupedTargets || [])
    .map((entry, optionIndex) => {
      const mainTarget = entry.type === 'grouped' ? entry.mainTarget : entry.target;
      if (!mainTarget?.viewId) return null;

      const relatedTargets = entry.type === 'grouped' ? entry.relatedTargets || [] : [];
      const labels = [
        entry.note,
        partLabels[mainTarget.viewId],
        mainTarget.viewId,
        ...relatedTargets.flatMap(target => [partLabels[target.viewId], target.viewId]),
      ];

      const explicitLabel = String(entry.note || partLabels[mainTarget.viewId] || '').trim();
      const viewIndex = Number(mainTarget.viewIndex);
      const displayIndex =
        Number.isInteger(viewIndex) && viewIndex >= 0 ? viewIndex + 1 : optionIndex + 1;

      return {
        key: mainTarget.viewId,
        label: explicitLabel || `Image ${displayIndex}`,
        checked: isCushionDescriptor(...labels),
      };
    })
    .filter(Boolean);
  return Array.from(new Map(options.map(option => [option.key, option])).values());
}

function getRepeatedLabelComparisonTargets(pageTargets, maxGroups = 12) {
  const byLabel = new Map();
  (pageTargets || []).forEach(target => {
    if (!target?.scopeKey) return;
    const labels = getScopedStrokeLabels(target.scopeKey, {
      scopeKey: target.scopeKey,
      includeBase: target.includeBase,
    });
    labels.forEach(label => {
      const cleanLabel = typeof label === 'string' ? label.trim() : '';
      if (!cleanLabel) return;
      if (!byLabel.has(cleanLabel)) {
        byLabel.set(cleanLabel, []);
      }
      byLabel.get(cleanLabel).push(target);
    });
  });

  return Array.from(byLabel.entries())
    .map(([label, targets]) => {
      const seenKeys = new Set();
      const uniqueTargets = targets.filter(target => {
        const key = `${target.viewId || ''}::${target.tabId || ''}::${target.scopeKey || ''}`;
        if (seenKeys.has(key)) return false;
        seenKeys.add(key);
        return true;
      });
      return { label, targets: uniqueTargets };
    })
    .filter(group => {
      const distinctViews = new Set(group.targets.map(target => target.viewId).filter(Boolean));
      return group.targets.length >= 2 && distinctViews.size >= 2;
    })
    .sort((a, b) => a.label.localeCompare(b.label, undefined, { numeric: true }))
    .slice(0, maxGroups)
    .map(group => ({
      label: group.label,
      targets: group.targets.slice(0, 4),
    }));
}

function showRepeatedComparisonApprovalDialog(comparisonGroups) {
  const groups = Array.isArray(comparisonGroups) ? comparisonGroups : [];
  if (!groups.length) return Promise.resolve([]);

  return new Promise(resolve => {
    const overlay = document.createElement('div');
    overlay.style.cssText =
      'position:fixed;inset:0;z-index:10020;background:rgba(11,13,16,0.58);display:flex;align-items:center;justify-content:center;padding:18px;';
    overlay.innerHTML = `
      <div style="background:#fff;border-radius:18px;box-shadow:0 24px 70px rgba(11,13,16,0.28);width:min(980px,100%);max-height:min(860px,92vh);display:flex;flex-direction:column;font-family:'Instrument Sans','Inter',sans-serif;color:#0B0D10;overflow:hidden;">
        <div style="padding:22px 24px 16px;border-bottom:1px solid #E7EAEE;display:flex;gap:16px;align-items:flex-start;justify-content:space-between;">
          <div>
            <h2 style="margin:0 0 6px;font-size:22px;font-weight:750;">Approve Repeated-Label Comparisons</h2>
            <p style="margin:0;color:#667085;font-size:13px;line-height:1.4;">Uncheck any comparison groups that are not useful. Only approved groups will be added to the PDF.</p>
          </div>
          <div style="display:flex;gap:8px;flex-shrink:0;">
            <button id="pdfComparisonSelectAll" type="button" style="padding:8px 10px;border:1px solid #D0D5DD;background:#fff;border-radius:10px;font-size:12px;font-weight:650;cursor:pointer;">All</button>
            <button id="pdfComparisonSelectNone" type="button" style="padding:8px 10px;border:1px solid #D0D5DD;background:#fff;border-radius:10px;font-size:12px;font-weight:650;cursor:pointer;">None</button>
          </div>
        </div>
        <div id="pdfComparisonApprovalList" style="padding:18px 24px;overflow:auto;display:grid;gap:14px;">
          ${groups
            .map(
              (group, index) => `
                <label style="display:block;border:1px solid #E7EAEE;border-radius:16px;padding:14px;background:#F8FAFC;cursor:pointer;">
                  <div style="display:flex;align-items:center;gap:10px;margin-bottom:12px;">
                    <input type="checkbox" class="pdfComparisonApprovalCheckbox" data-index="${index}" checked style="transform:scale(1.25);accent-color:#0B0D10;">
                    <strong style="font-size:15px;">Label ${escapeHtml(group.label)}</strong>
                    <span style="color:#667085;font-size:12px;">${group.items.length} views</span>
                  </div>
                  <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;">
                    ${group.items
                      .map(
                        item => `
                          <figure style="margin:0;background:#fff;border:1px solid #E7EAEE;border-radius:12px;overflow:hidden;">
                            <img src="${escapeHtml(item.src)}" alt="${escapeHtml(item.title || '')}" style="display:block;width:100%;height:110px;object-fit:contain;background:#F1F5F9;">
                            <figcaption style="padding:7px 9px;color:#344054;font-size:12px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${escapeHtml(item.title || '')}</figcaption>
                          </figure>
                        `
                      )
                      .join('')}
                  </div>
                </label>
              `
            )
            .join('')}
        </div>
        <div style="padding:16px 24px;border-top:1px solid #E7EAEE;display:flex;gap:10px;justify-content:flex-end;background:#fff;">
          <button id="pdfComparisonSkip" type="button" style="padding:11px 14px;border:1px solid #D0D5DD;background:#fff;border-radius:12px;font-weight:650;cursor:pointer;">Skip comparisons</button>
          <button id="pdfComparisonContinue" type="button" style="padding:11px 16px;border:0;background:#0B0D10;color:#fff;border-radius:12px;font-weight:700;cursor:pointer;">Continue with selected</button>
        </div>
      </div>
    `;
    document.body.appendChild(overlay);
    const dialog = overlay.firstElementChild;
    if (dialog instanceof HTMLElement) {
      dialog.style.maxHeight = 'calc(100vh - 32px)';
      dialog.style.overflowY = 'auto';
    }

    const getSelectedGroups = () => {
      const checked = Array.from(
        overlay.querySelectorAll('.pdfComparisonApprovalCheckbox:checked')
      );
      return checked
        .map(input => groups[Number((input as HTMLInputElement).dataset.index)])
        .filter(Boolean);
    };

    overlay.querySelector('#pdfComparisonSelectAll')?.addEventListener('click', () => {
      overlay.querySelectorAll('.pdfComparisonApprovalCheckbox').forEach(input => {
        (input as HTMLInputElement).checked = true;
      });
    });
    overlay.querySelector('#pdfComparisonSelectNone')?.addEventListener('click', () => {
      overlay.querySelectorAll('.pdfComparisonApprovalCheckbox').forEach(input => {
        (input as HTMLInputElement).checked = false;
      });
    });
    overlay.querySelector('#pdfComparisonSkip')?.addEventListener('click', () => {
      overlay.remove();
      resolve([]);
    });
    overlay.querySelector('#pdfComparisonContinue')?.addEventListener('click', () => {
      const selected = getSelectedGroups();
      overlay.remove();
      resolve(selected);
    });
  });
}

function getPdfObjectStrokeLabel(obj) {
  return getCheckObjectStrokeLabel(obj);
}

// Single-source implementation lives in measurement-check-request.ts and is
// unit-tested there; this wrapper keeps single-label call sites working and
// also accepts a Set/array of labels.
async function withOnlyPdfLabelVisible(canvas, strokeLabel, callback) {
  return withOnlyLabelsVisible(canvas, strokeLabel, callback);
}

function sanitizePdfFieldPart(value, fallback) {
  const cleaned = String(value || '')
    .trim()
    .replace(/[^A-Za-z0-9_-]+/g, '_')
    .replace(/^_+|_+$/g, '');
  return cleaned || fallback;
}

// Measurement guide gallery diagrams printed on the cushions worksheet page.
const CUSHION_WORKSHEET_GUIDES = [
  { shape: 'T', guideCode: 'CC-BK-T' },
  { shape: 'L', guideCode: 'CC-BK-L' },
  { shape: 'B', guideCode: 'CC-ST-BE' },
  { shape: 'W', guideCode: 'CC-BK-W' },
];

// The gallery diagrams mark each measurement with a circled letter; the
// worksheet tables get one row per letter so they match the printed diagram.
function parseGuideDiagramLetters(svgDoc: Document) {
  const letters = new Set();
  svgDoc.querySelectorAll('text').forEach(textEl => {
    const value = (textEl.textContent || '').trim();
    if (/^[A-Z]\*?$/.test(value)) letters.add(value);
  });
  return Array.from(letters).sort((a, b) => a.localeCompare(b, undefined, { numeric: true }));
}

async function fetchCushionWorksheetDiagrams() {
  const diagrams = {};
  await Promise.all(
    CUSHION_WORKSHEET_GUIDES.map(async guide => {
      try {
        const response = await fetch(
          `/api/measurement-guides/svg?code=${encodeURIComponent(guide.guideCode)}&view=front`
        );
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const svgText = await response.text();
        if (!svgText.trim().startsWith('<')) throw new Error('Response was not an SVG document');
        const svgDoc = new DOMParser().parseFromString(svgText, 'image/svg+xml');
        if (svgDoc.querySelector('parsererror')) throw new Error('SVG could not be parsed');
        // Raw gallery SVGs carry both the square 0000.00 measurement boxes and
        // the circled letters; the worksheet only prints the circles. Same
        // groups the gallery hideBoxes option hides (g[id^="b"]).
        svgDoc.querySelectorAll('g[id^="b"]').forEach(el => el.remove());
        // CC-BK-W has a larger artboard margin than the other gallery cushions.
        // Frame its existing artwork and circled letters at the same visual size.
        if (guide.guideCode === 'CC-BK-W') {
          svgDoc.documentElement.setAttribute('viewBox', '34 43 292 282');
        }
        const serialized = new XMLSerializer().serializeToString(svgDoc.documentElement);
        diagrams[guide.shape] = {
          src: `data:image/svg+xml;charset=utf-8,${encodeURIComponent(serialized)}`,
          labels: parseGuideDiagramLetters(svgDoc),
        };
      } catch (error) {
        console.warn(`[PDF] Cushion diagram ${guide.guideCode} unavailable:`, error);
      }
    })
  );
  return diagrams;
}

function createUniquePdfFieldName(baseName, usedNames) {
  let candidate = baseName;
  let suffix = 1;
  while (usedNames.has(candidate)) {
    suffix += 1;
    candidate = `${baseName}_${suffix}`;
  }
  usedNames.add(candidate);
  return candidate;
}

function safePdfText(value) {
  return String(value || '').replace(/[^\x20-\x7E]/g, ' ');
}

function getGuideModelLinkStateForExport(metadata) {
  const source = metadata && typeof metadata === 'object' ? metadata : {};
  const selections = Array.isArray(source.measurementGuideModelSelections)
    ? source.measurementGuideModelSelections
        .map(item => {
          const code = String(item?.code || '')
            .trim()
            .toUpperCase();
          const variant = String(item?.variant || 'front')
            .trim()
            .toLowerCase();
          if (!code) return null;
          return {
            id:
              typeof item?.id === 'string' && item.id.trim()
                ? item.id.trim()
                : `${code}::${variant}`,
            code,
            variant: variant === 'back' || variant === 'side' ? variant : 'front',
          };
        })
        .filter(Boolean)
    : [];
  const selectionMap = new Map(selections.map(item => [item.id, item]));
  const linksByScope =
    source.measurementGuideModelLinksByScope &&
    typeof source.measurementGuideModelLinksByScope === 'object'
      ? source.measurementGuideModelLinksByScope
      : {};
  const linksByImage =
    source.measurementGuideModelLinksByImage &&
    typeof source.measurementGuideModelLinksByImage === 'object'
      ? source.measurementGuideModelLinksByImage
      : {};

  return { selectionMap, linksByScope, linksByImage };
}

function resolveGuideSelectionForTarget(target, guideState) {
  if (!target || !guideState) return null;
  const scopeCandidates = [
    String(target.scopeKey || '').trim(),
    String(target.viewId || '').trim(),
  ].filter(Boolean);

  const selectionId = scopeCandidates
    .map(scope => guideState.linksByScope?.[scope] || guideState.linksByImage?.[scope] || '')
    .find(Boolean);
  if (!selectionId) return null;
  return guideState.selectionMap.get(String(selectionId).trim()) || null;
}

function formatGuideHint(value) {
  const text = String(value || '')
    .replace(/\s+/g, ' ')
    .trim();
  if (!text) return '';
  return text.length > 140 ? `${text.slice(0, 137).trimEnd()}...` : text;
}

async function fetchGuideModelCards(selections) {
  if (!Array.isArray(selections) || selections.length === 0) return new Map();
  const response = await fetch('/api/integrations/cw/guide-models', {
    method: 'POST',
    headers: { ...getStoredAuthHeaders(), 'Content-Type': 'application/json' },
    body: JSON.stringify({ selections }),
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok || !payload?.success) {
    throw new Error(payload?.message || `Guide model lookup failed (${response.status})`);
  }

  const models = Array.isArray(payload.models) ? payload.models : [];
  return new Map(
    models.map(model => {
      const key = `${String(model?.code || '').toUpperCase()}::${String(model?.variant || 'front').toLowerCase()}`;
      const rows = Array.isArray(model?.measurements)
        ? model.measurements
            .map(item => ({
              label: item?.unit ? `${item.key} (${item.unit})` : String(item?.key || ''),
              value: formatGuideHint(item?.hint || ''),
            }))
            .filter(row => row.label && row.value)
        : [];
      return [
        key,
        {
          title: `${model?.name || model?.code || 'Guide'} - ${model?.viewLabel || 'Guide Checks'}`,
          rows,
          description: String(model?.description || '').trim(),
        },
      ];
    })
  );
}

function ensurePdfDebugSurface() {
  if (!Array.isArray(window.__pdfVectorDebugLog)) {
    window.__pdfVectorDebugLog = [];
  }
  window.__pdfVectorDebugReady = true;
  if (typeof window.dumpPdfVectorDebug !== 'function') {
    window.dumpPdfVectorDebug = function (count = 12) {
      const size = Number.isFinite(count) ? Math.max(1, count) : 12;
      return (window.__pdfVectorDebugLog || []).slice(-size);
    };
  }
}

ensurePdfDebugSurface();

function cloneSerializable(value, fallback = null) {
  try {
    return JSON.parse(JSON.stringify(value));
  } catch {
    return fallback;
  }
}

function safelyDiscardActiveObject(canvas) {
  if (!canvas?.getActiveObject || !canvas?.discardActiveObject) {
    return;
  }
  try {
    if (canvas.getActiveObject()) {
      canvas.discardActiveObject();
    }
  } catch (error) {
    console.warn('[PDF] Failed to discard active object safely:', error);
  }
}

function buildVectorDebugSnapshot(label, extra = {}) {
  const canvas = window.app?.canvasManager?.fabricCanvas;
  const objects = canvas?.getObjects?.() || [];
  const vectorObjects = objects.filter(obj => {
    const type = String(obj?.type || '');
    return (
      type === 'line' ||
      type === 'path' ||
      type === 'polyline' ||
      type === 'polygon' ||
      obj?.strokeMetadata?.isVector === true ||
      obj?.customData?.isVectorStroke === true ||
      obj?.customData?.type === 'vector-stroke'
    );
  });

  const summarizeObj = obj => {
    const bbox =
      typeof obj?.getBoundingRect === 'function' ? obj.getBoundingRect(true, true) : null;
    return {
      id: obj?.id || obj?.strokeMetadata?.id || obj?.customData?.id || null,
      type: obj?.type || null,
      label: obj?.strokeMetadata?.label || obj?.customData?.label || null,
      imageLabel: obj?.strokeMetadata?.imageLabel || obj?.customData?.imageLabel || null,
      visible: obj?.visible !== false,
      opacity: typeof obj?.opacity === 'number' ? Number(obj.opacity.toFixed(3)) : null,
      left: typeof obj?.left === 'number' ? Number(obj.left.toFixed(2)) : null,
      top: typeof obj?.top === 'number' ? Number(obj.top.toFixed(2)) : null,
      angle: typeof obj?.angle === 'number' ? Number(obj.angle.toFixed(2)) : null,
      scaleX: typeof obj?.scaleX === 'number' ? Number(obj.scaleX.toFixed(4)) : null,
      scaleY: typeof obj?.scaleY === 'number' ? Number(obj.scaleY.toFixed(4)) : null,
      width: bbox?.width ? Number(bbox.width.toFixed(2)) : null,
      height: bbox?.height ? Number(bbox.height.toFixed(2)) : null,
    };
  };

  const viewport = window.app?.canvasManager?.getViewportState?.() || null;
  const rotation = window.app?.canvasManager?.getRotationDegrees?.();
  const activeObj = canvas?.getActiveObject?.() || null;

  return {
    label,
    timestamp: new Date().toISOString(),
    currentViewId: window.app?.projectManager?.currentViewId || null,
    currentImageLabel: window.currentImageLabel || null,
    objectCount: objects.length,
    vectorCount: vectorObjects.length,
    activeObjectType: activeObj?.type || null,
    viewport,
    rotation: typeof rotation === 'number' ? rotation : null,
    viewportTransform: Array.isArray(canvas?.viewportTransform)
      ? canvas.viewportTransform.map(value =>
          typeof value === 'number' ? Number(value.toFixed(5)) : value
        )
      : null,
    sampleVectors: vectorObjects.slice(0, 12).map(summarizeObj),
    extra,
  };
}

function logVectorDebugSnapshot(label, extra = {}) {
  try {
    const snapshot = buildVectorDebugSnapshot(label, extra);
    const existing = Array.isArray(window.__pdfVectorDebugLog) ? window.__pdfVectorDebugLog : [];
    existing.push(snapshot);
    if (existing.length > 240) {
      existing.shift();
    }
    window.__pdfVectorDebugLog = existing;
    window.dispatchEvent(
      new CustomEvent('openpaint:pdf-vector-debug', {
        detail: snapshot,
      })
    );
    console.groupCollapsed(
      `[PDF Vector Debug] ${label} | view=${snapshot.currentViewId || '-'} | vectors=${snapshot.vectorCount}`
    );
    console.log(snapshot);
    console.groupEnd();
  } catch (error) {
    console.warn('[PDF Vector Debug] Failed to capture snapshot:', error);
  }
}

function getObjectRestoreKey(obj, index = 0) {
  const imageLabel =
    obj?.strokeMetadata?.imageLabel || obj?.customData?.imageLabel || obj?.imageLabel || '';
  const strokeLabel = obj?.strokeMetadata?.label || obj?.customData?.label || obj?.id || '';
  const type = String(obj?.type || 'unknown');
  return `${imageLabel}|${strokeLabel}|${type}|${index}`;
}

function captureObjectDisplayState(canvas) {
  const objects = canvas?.getObjects?.() || [];
  return objects.map((obj, index) => ({
    key: getObjectRestoreKey(obj, index),
    visible: obj?.visible !== false,
    evented: obj?.evented !== false,
    selectable: obj?.selectable !== false,
    opacity: typeof obj?.opacity === 'number' ? obj.opacity : 1,
  }));
}

function restoreObjectDisplayState(canvas, snapshot) {
  const objects = canvas?.getObjects?.() || [];
  const snapshotByKey = new Map((snapshot || []).map(entry => [entry.key, entry]));
  let restored = 0;
  objects.forEach((obj, index) => {
    const key = getObjectRestoreKey(obj, index);
    const state = snapshotByKey.get(key);
    if (!state) return;
    obj.visible = state.visible;
    obj.evented = state.evented;
    obj.selectable = state.selectable;
    obj.opacity = typeof state.opacity === 'number' ? state.opacity : obj.opacity;
    restored += 1;
  });
  return { restored, total: objects.length, snapshotSize: snapshotByKey.size };
}

function beginPdfExportSession() {
  const projectManager = window.app?.projectManager;
  const canvasManager = window.app?.canvasManager;
  const captureFrame = document.getElementById('captureFrame');
  const state = {
    previousWindowSuspendSave: Boolean(window.__suspendSaveCurrentView),
    previousProjectSuspendSave: Boolean(projectManager?.suspendSave),
    previousIsPdfExporting: Boolean(window.__isPdfExporting),
    previousViewId: projectManager?.currentViewId || '',
    previousScopedLabel: window.currentImageLabel || '',
    previousCaptureTabsByLabel: cloneSerializable(window.captureTabsByLabel || {}, {}),
    previousCaptureMasterTargets: cloneSerializable(
      window.captureMasterDrawTargetByLabel || {},
      {}
    ),
    previousViewportState: cloneSerializable(canvasManager?.getViewportState?.() || null, null),
    previousViewportTransform: cloneSerializable(
      canvasManager?.fabricCanvas?.viewportTransform || null,
      null
    ),
    previousRotationDegrees:
      typeof canvasManager?.getRotationDegrees === 'function'
        ? canvasManager.getRotationDegrees()
        : null,
    previousCanvasSelection: canvasManager?.fabricCanvas?.selection,
    previousCanvasSkipTargetFind: canvasManager?.fabricCanvas?.skipTargetFind,
    previousObjectDisplayState: captureObjectDisplayState(canvasManager?.fabricCanvas),
    previousCaptureFrameStyle: captureFrame
      ? {
          left: captureFrame.style.left,
          top: captureFrame.style.top,
          width: captureFrame.style.width,
          height: captureFrame.style.height,
          borderColor: captureFrame.style.borderColor,
        }
      : null,
  };

  // Persist the currently edited frame/view once before suspending autosave.
  // Without this, switching views for export can reload stale canvasData and drop recent edits.
  if (projectManager && !window.__isLoadingProject) {
    try {
      if (typeof window.captureTabsSyncActive === 'function') {
        window.captureTabsSyncActive(projectManager.currentViewId);
      }
      if (typeof projectManager.saveCurrentViewState === 'function') {
        projectManager.saveCurrentViewState();
      }
      logVectorDebugSnapshot('beginPdfExportSession:pre-save-current-view', {
        viewId: projectManager.currentViewId || null,
      });
    } catch (saveError) {
      logVectorDebugSnapshot('beginPdfExportSession:pre-save-error', {
        error: String(saveError?.message || saveError),
      });
    }
  }

  window.__suspendSaveCurrentView = true;
  logVectorDebugSnapshot('beginPdfExportSession:before-lock');
  if (canvasManager?.fabricCanvas) {
    safelyDiscardActiveObject(canvasManager.fabricCanvas);
    canvasManager.fabricCanvas.selection = false;
    canvasManager.fabricCanvas.skipTargetFind = true;
  }
  if (projectManager) {
    projectManager.suspendSave = true;
  }
  window.__isPdfExporting = true;

  // Suppress openpaint:view-switched handlers during export to prevent
  // event-driven code from triggering concurrent view switches that steal
  // the canvas out from under the capture pipeline.
  const suppressViewSwitch = event => {
    if (window.__isPdfExporting) {
      event.stopImmediatePropagation();
    }
  };
  window.addEventListener('openpaint:view-switched', suppressViewSwitch, true);
  state._suppressViewSwitchHandler = suppressViewSwitch;

  return state;
}

async function restorePdfExportSession(state) {
  const projectManager = window.app?.projectManager;
  const canvasManager = window.app?.canvasManager;
  const captureFrame = document.getElementById('captureFrame');

  try {
    logVectorDebugSnapshot('restorePdfExportSession:start');
    // Remove the view-switch suppression handler first so the final restore
    // switchView can dispatch events normally.
    if (state?._suppressViewSwitchHandler) {
      window.removeEventListener('openpaint:view-switched', state._suppressViewSwitchHandler, true);
    }
    window.__isPdfExporting = false;
    if (state?.previousCaptureTabsByLabel) {
      window.captureTabsByLabel = cloneSerializable(state.previousCaptureTabsByLabel, {});
    }
    if (state?.previousCaptureMasterTargets) {
      window.captureMasterDrawTargetByLabel = cloneSerializable(
        state.previousCaptureMasterTargets,
        {}
      );
    }

    const restoreViewId = state?.previousViewId || projectManager?.currentViewId || '';
    if (
      restoreViewId &&
      projectManager?.views?.[restoreViewId] &&
      projectManager?.switchView &&
      projectManager.currentViewId !== restoreViewId
    ) {
      await switchPdfCaptureView(projectManager, restoreViewId, { force: true });
    }

    const scopedTabId = getTabIdFromScopedLabel(state?.previousScopedLabel || '');
    const restoreTabId =
      scopedTabId || window.captureTabsByLabel?.[restoreViewId]?.activeTabId || null;
    if (restoreViewId && restoreTabId && typeof window.setActiveCaptureTab === 'function') {
      try {
        window.setActiveCaptureTab(restoreViewId, restoreTabId, { skipSave: true });
      } catch (tabError) {
        logVectorDebugSnapshot('restorePdfExportSession:set-tab-error', {
          restoreViewId,
          restoreTabId,
          error: String(tabError?.message || tabError),
        });
      }
    }

    if (state?.previousCaptureFrameStyle && captureFrame) {
      captureFrame.style.left = state.previousCaptureFrameStyle.left;
      captureFrame.style.top = state.previousCaptureFrameStyle.top;
      captureFrame.style.width = state.previousCaptureFrameStyle.width;
      captureFrame.style.height = state.previousCaptureFrameStyle.height;
      captureFrame.style.borderColor = state.previousCaptureFrameStyle.borderColor;
    }

    if (state?.previousScopedLabel) {
      window.currentImageLabel = state.previousScopedLabel;
    }

    if (typeof state?.previousRotationDegrees === 'number' && canvasManager?.setRotationDegrees) {
      canvasManager.setRotationDegrees(state.previousRotationDegrees);
    }

    if (
      Array.isArray(state?.previousViewportTransform) &&
      state.previousViewportTransform.length === 6 &&
      canvasManager?.fabricCanvas?.setViewportTransform
    ) {
      canvasManager.fabricCanvas.setViewportTransform(state.previousViewportTransform);
      canvasManager.fabricCanvas.requestRenderAll?.();
    } else if (state?.previousViewportState && canvasManager?.setViewportState) {
      canvasManager.setViewportState(state.previousViewportState);
    }
    if (canvasManager?.fabricCanvas) {
      canvasManager.fabricCanvas.selection =
        typeof state?.previousCanvasSelection === 'boolean' ? state.previousCanvasSelection : true;
      canvasManager.fabricCanvas.skipTargetFind = Boolean(state?.previousCanvasSkipTargetFind);
    }

    if (restoreViewId && typeof window.renderCaptureTabUI === 'function') {
      try {
        window.renderCaptureTabUI(restoreViewId);
      } catch (renderError) {
        logVectorDebugSnapshot('restorePdfExportSession:render-ui-error', {
          restoreViewId,
          error: String(renderError?.message || renderError),
        });
      }
    }
    if (restoreViewId && typeof window.syncCaptureTabCanvasVisibility === 'function') {
      try {
        window.syncCaptureTabCanvasVisibility(restoreViewId);
      } catch (syncError) {
        logVectorDebugSnapshot('restorePdfExportSession:sync-visibility-error', {
          restoreViewId,
          error: String(syncError?.message || syncError),
        });
      }
    }

    const enforceResult = enforceScopedTabContext(restoreViewId, state?.previousScopedLabel || '');
    logVectorDebugSnapshot('restorePdfExportSession:enforce-scoped-context', enforceResult);

    setTimeout(() => {
      const delayedResult = enforceScopedTabContext(
        restoreViewId,
        state?.previousScopedLabel || ''
      );
      logVectorDebugSnapshot(
        'restorePdfExportSession:enforce-scoped-context-delayed',
        delayedResult
      );
    }, 0);

    if (canvasManager?.fabricCanvas) {
      const restoreStats = restoreObjectDisplayState(
        canvasManager.fabricCanvas,
        state?.previousObjectDisplayState || []
      );
      logVectorDebugSnapshot('restorePdfExportSession:display-state-restored', restoreStats);
    }

    canvasManager?.fabricCanvas?.requestRenderAll?.();
    logVectorDebugSnapshot('restorePdfExportSession:after-restore', {
      restoredViewId: restoreViewId,
      restoredTabId: window.captureTabsByLabel?.[restoreViewId]?.activeTabId || null,
      scopedTabId,
    });
  } catch (restoreError) {
    console.warn('[PDF] Failed to fully restore editor state after export:', restoreError);
    logVectorDebugSnapshot('restorePdfExportSession:error', {
      error: String(restoreError?.message || restoreError),
    });
  } finally {
    window.__suspendSaveCurrentView = Boolean(state?.previousWindowSuspendSave);
    if (projectManager) {
      projectManager.suspendSave = Boolean(state?.previousProjectSuspendSave);
    }
    window.__isPdfExporting = Boolean(state?.previousIsPdfExporting);
  }
}

export async function waitForPdfProjectIdle(projectManager, timeoutMs = 20000) {
  if (!projectManager) return;
  if (typeof projectManager.whenIdle === 'function') {
    await projectManager.whenIdle({ timeoutMs });
    return;
  }

  const startedAt = Date.now();
  while (projectManager.isSwitchingView || projectManager.pendingSwitchViewId) {
    if (Date.now() - startedAt > timeoutMs) {
      throw new Error('PDF export timed out waiting for the active image switch');
    }
    await sleep(25);
  }
}

export async function switchPdfCaptureView(projectManager, viewId, { force = false } = {}) {
  if (!projectManager?.switchView || !viewId) return;
  if (!projectManager.views?.[viewId]) {
    throw new Error(`Target view is missing: ${viewId}`);
  }

  await waitForPdfProjectIdle(projectManager);
  if (projectManager.currentViewId !== viewId || force) {
    await projectManager.switchView(viewId, force);
    await waitForPdfProjectIdle(projectManager);
  }

  // Sidebar observers or scroll-driven selectors can steal focus to a
  // neighbouring image between our switch and this check. Re-assert the
  // capture target a couple of times before giving up.
  for (let attempt = 0; attempt < 3; attempt += 1) {
    if (projectManager.currentViewId === viewId) return;
    await sleep(120);
    await projectManager.switchView(viewId, true);
    await waitForPdfProjectIdle(projectManager);
  }

  if (projectManager.currentViewId !== viewId) {
    throw new Error(
      `PDF export could not activate ${viewId}; active view is ${projectManager.currentViewId || 'unknown'}`
    );
  }
}

function normalizeCaptureSource(value) {
  const source = String(value || '').trim();
  if (!source) return '';
  try {
    return new URL(source, window.location.href).href;
  } catch {
    return source;
  }
}

export async function ensurePdfCaptureBackground(projectManager, viewId) {
  const expected = normalizeCaptureSource(projectManager?.views?.[viewId]?.image);
  if (!expected) return;

  const readActual = () => {
    const background = projectManager?.canvasManager?.fabricCanvas?.backgroundImage;
    return normalizeCaptureSource(
      background?.getSrc?.() ||
        background?._element?.currentSrc ||
        background?._element?.src ||
        background?.src
    );
  };

  if (readActual() === expected) return;
  await switchPdfCaptureView(projectManager, viewId, { force: true });
  await waitForCanvasRenderStability(projectManager?.canvasManager?.fabricCanvas);
  if (readActual() !== expected) {
    throw new Error(`PDF export image mismatch for ${viewId}`);
  }
}

async function withTemporaryCaptureTarget(viewId, tabId, callback) {
  const projectManager = window.app?.projectManager;
  const canvas = window.app?.canvasManager?.fabricCanvas;
  const captureFrame = document.getElementById('captureFrame');
  const previousViewId = projectManager?.currentViewId || '';
  const previousScopedLabel = window.currentImageLabel || '';
  const previousBaseLabel = toBaseViewId(previousScopedLabel || previousViewId);
  const previousState =
    previousBaseLabel && window.captureTabsByLabel
      ? window.captureTabsByLabel[previousBaseLabel] || null
      : null;
  const previousTabId =
    getTabIdFromScopedLabel(previousScopedLabel) || previousState?.activeTabId || null;
  const frameStyle = captureFrame
    ? {
        left: captureFrame.style.left,
        top: captureFrame.style.top,
        width: captureFrame.style.width,
        height: captureFrame.style.height,
        borderColor: captureFrame.style.borderColor,
      }
    : null;

  const restoreTargetViewId = previousViewId || viewId || '';
  const restoreTabId = previousTabId;
  const previousViewportTransform = cloneSerializable(canvas?.viewportTransform || null, null);

  try {
    logVectorDebugSnapshot('withTemporaryCaptureTarget:before-switch', {
      targetViewId: viewId,
      targetTabId: tabId || null,
    });
    safelyDiscardActiveObject(canvas);
    canvas?.requestRenderAll?.();
    await switchPdfCaptureView(projectManager, viewId);
    if (tabId && typeof window.setActiveCaptureTab === 'function') {
      try {
        // Export should not mutate persisted tab/frame state while switching tabs.
        window.setActiveCaptureTab(viewId, tabId, { skipSave: true });
      } catch (setTabError) {
        logVectorDebugSnapshot('withTemporaryCaptureTarget:set-tab-error', {
          targetViewId: viewId,
          targetTabId: tabId,
          error: String(setTabError?.message || setTabError),
        });
      }
    }
    await settleCaptureContext(viewId, tabId);

    // Final guard: verify the correct view is still active before capturing.
    // Event handlers can trigger a concurrent switchView that lands after
    // our awaited one, swapping the canvas content out from under us.
    if (projectManager && projectManager.currentViewId !== viewId) {
      await switchPdfCaptureView(projectManager, viewId, { force: true });
      await settleCaptureContext(viewId, tabId);
    }
    await ensurePdfCaptureBackground(projectManager, viewId);

    logVectorDebugSnapshot('withTemporaryCaptureTarget:after-switch', {
      targetViewId: viewId,
      targetTabId: tabId || null,
    });
    return await callback();
  } finally {
    try {
      if (window.__isPdfExporting) {
        // The export session owns the final editor restore. Staying on the
        // current capture target avoids a second switch for every PDF page.
        safelyDiscardActiveObject(canvas);
        logVectorDebugSnapshot('withTemporaryCaptureTarget:capture-complete', {
          capturedViewId: viewId,
          capturedTabId: tabId || null,
        });
      } else {
        if (
          projectManager?.switchView &&
          restoreTargetViewId &&
          projectManager?.views?.[restoreTargetViewId] &&
          projectManager.currentViewId !== restoreTargetViewId
        ) {
          await switchPdfCaptureView(projectManager, restoreTargetViewId);
        }
        if (
          restoreTargetViewId &&
          restoreTabId &&
          window.captureTabsByLabel?.[restoreTargetViewId] &&
          typeof window.setActiveCaptureTab === 'function'
        ) {
          try {
            window.setActiveCaptureTab(restoreTargetViewId, restoreTabId, { skipSave: true });
          } catch (restoreTabError) {
            logVectorDebugSnapshot('withTemporaryCaptureTarget:restore-tab-error', {
              restoredViewId: restoreTargetViewId,
              restoredTabId: restoreTabId,
              error: String(restoreTabError?.message || restoreTabError),
            });
          }
        }
        if (captureFrame && frameStyle) {
          captureFrame.style.left = frameStyle.left;
          captureFrame.style.top = frameStyle.top;
          captureFrame.style.width = frameStyle.width;
          captureFrame.style.height = frameStyle.height;
          captureFrame.style.borderColor = frameStyle.borderColor;
        }
        if (previousScopedLabel) {
          window.currentImageLabel = previousScopedLabel;
        }
        if (
          Array.isArray(previousViewportTransform) &&
          previousViewportTransform.length === 6 &&
          canvas?.setViewportTransform
        ) {
          canvas.setViewportTransform(previousViewportTransform);
        }
        safelyDiscardActiveObject(canvas);
        await waitForCanvasRenderStability(window.app?.canvasManager?.fabricCanvas);
        logVectorDebugSnapshot('withTemporaryCaptureTarget:after-restore', {
          restoredViewId: restoreTargetViewId,
          restoredTabId: restoreTabId,
        });
      }
    } catch (restoreError) {
      console.warn(
        '[PDF] Failed to fully restore capture target state after export step:',
        restoreError
      );
      logVectorDebugSnapshot('withTemporaryCaptureTarget:restore-error', {
        error: String(restoreError?.message || restoreError),
      });
    }
  }
}

async function requestServerRenderedPdf(payload) {
  const endpoints = ['/api/pdf/render', '/pdf/render'];
  let lastError = null;

  for (const endpoint of endpoints) {
    try {
      const response = await fetch(endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });

      if (!response.ok) {
        const errText = await response.text();
        const looksLikeNotFound =
          response.status === 404 ||
          errText.includes('NOT_FOUND') ||
          errText.includes('The page could not be found');
        if (looksLikeNotFound) {
          lastError = new Error(`Endpoint not found at ${endpoint}`);
          continue;
        }
        throw new Error(`Server PDF render failed (${response.status}) at ${endpoint}: ${errText}`);
      }

      return response;
    } catch (error) {
      if (String(error?.message || '').includes('Server PDF render failed')) {
        throw error;
      }
      lastError = error;
    }
  }

  const unavailableError =
    lastError ||
    new Error('Server PDF render endpoint is unavailable. Check API deployment configuration.');
  unavailableError.name = 'PdfRenderEndpointUnavailableError';
  throw unavailableError;
}

function triggerPdfDownload(blob, filename) {
  downloadBlob(blob, filename);
}

// Where the main PDF export writes its file: set by the export dialog (file
// name with the unit, and a save-picker handle when Leigh chose a folder).
let activePdfExportTarget = null;

// Set by exportPdfForAgent: the next Generate click uses these options and
// hands the PDF back to the caller instead of saving it.
let pendingAgentExport = null;

async function deliverExportPdf(blob, fallbackName) {
  const target = activePdfExportTarget;
  if (target?.capture) {
    target.delivered = true;
    target.capture({ blob, filename: target.filename || fallbackName });
    return;
  }
  await writePdfToTarget(blob, target?.filename || fallbackName, target?.handle);
}

export function resolvePdfMeasurementNote(
  measurementNotes: Record<string, unknown> | null | undefined,
  scopeKey: string,
  viewId: string,
  strokeLabel: string
): string {
  if (!measurementNotes || typeof measurementNotes !== 'object' || !strokeLabel) return '';
  const candidates = [`${scopeKey}|${strokeLabel}`, `${viewId}|${strokeLabel}`];
  for (const key of candidates) {
    const raw = measurementNotes[key];
    if (typeof raw === 'string' && raw.trim()) {
      return raw
        .replace(/[\r\n]+/g, ' ')
        .trim()
        .slice(0, 160);
    }
  }
  return '';
}

/**
 * Run the normal PDF export without the dialog prompts and return the file.
 * quantities: { viewId: number } fills each page's QTY box.
 */
export function exportPdfForAgent(
  options: {
    unit?: 'cm' | 'inch';
    quality?: 'high' | 'medium' | 'low';
    renderer?: 'modern' | 'classic';
    quantities?: Record<string, number | string>;
    includeMeasurementNotes?: boolean;
  } = {}
): Promise<{ blob: Blob; filename: string }> {
  return new Promise((resolve, reject) => {
    pendingAgentExport = {
      quantities: options.quantities || {},
      includeMeasurementNotes: options.includeMeasurementNotes === true,
      resolve,
      reject,
    };
    (async () => {
      // One export at a time; an idle leftover dialog would shadow the new one's ids.
      const leftover = document.getElementById('generatePdfBtn') as HTMLButtonElement | null;
      if (leftover?.disabled) throw new Error('Another PDF export is still running');
      if (leftover) {
        let root: HTMLElement = leftover;
        while (root.parentElement && root.parentElement !== document.body)
          root = root.parentElement;
        root.remove();
      }
      await window.showPDFExportDialog(document.getElementById('projectName')?.value);
      const started = Date.now();
      let button = document.getElementById('generatePdfBtn');
      while (!button && Date.now() - started < 10000) {
        await new Promise(r => setTimeout(r, 100));
        button = document.getElementById('generatePdfBtn');
      }
      if (!button) throw new Error('The PDF export dialog did not open');
      (
        document.querySelector(
          `input[name=pdfExportUnit][value=${options.unit || 'cm'}]`
        ) as HTMLInputElement | null
      )?.click();
      const set = (id, value) => {
        const el = document.getElementById(id) as HTMLSelectElement | null;
        if (el && value) {
          el.value = value;
          el.dispatchEvent(new Event('change', { bubbles: true }));
        }
      };
      set('pdfQuality', options.quality || 'high');
      set('pdfRendererMode', options.renderer || 'modern');
      const notesCheckbox = document.getElementById(
        'includeMeasurementNotes'
      ) as HTMLInputElement | null;
      if (notesCheckbox) {
        notesCheckbox.checked = options.includeMeasurementNotes === true;
      }
      button.click();
    })().catch(error => {
      pendingAgentExport = null;
      reject(error instanceof Error ? error : new Error(String(error)));
    });
  });
}

// ── Measurement check request exports ───────────────────────────────

// Crop the capture frame out of the canvas like captureViewImage, but return
// both a JPEG data URL (for the server PDF) and a PNG blob (for downloads).
async function captureCheckFrameImage(scale = 2) {
  const canvas = window.app?.canvasManager?.fabricCanvas;
  const captureFrame = document.getElementById('captureFrame');
  if (!canvas || !captureFrame) return null;

  const frameRect = captureFrame.getBoundingClientRect();
  const canvasEl = canvas.lowerCanvasEl;
  const scaleX = canvasEl.width / canvasEl.offsetWidth;
  const scaleY = canvasEl.height / canvasEl.offsetHeight;
  const canvasRect = canvasEl.getBoundingClientRect();
  const left = (frameRect.left - canvasRect.left) * scaleX;
  const top = (frameRect.top - canvasRect.top) * scaleY;
  const width = frameRect.width * scaleX;
  const height = frameRect.height * scaleY;
  if (!(width > 2 && height > 2)) return null;

  const tempCanvas = document.createElement('canvas');
  tempCanvas.width = Math.max(1, Math.round(width * scale));
  tempCanvas.height = Math.max(1, Math.round(height * scale));
  const ctx = tempCanvas.getContext('2d');
  ctx.imageSmoothingEnabled = true;
  ctx.imageSmoothingQuality = 'high';
  ctx.scale(scale, scale);
  ctx.drawImage(canvasEl, left, top, width, height, 0, 0, width, height);

  const jpegDataUrl = tempCanvas.toDataURL('image/jpeg', 0.92);
  const pngBlob = await new Promise((resolve, reject) => {
    try {
      tempCanvas.toBlob(
        blob => (blob ? resolve(blob) : reject(new Error('PNG encoding failed'))),
        'image/png'
      );
    } catch (error) {
      reject(error instanceof Error ? error : new Error(String(error)));
    }
  });
  return { jpegDataUrl, pngBlob };
}

// Resolve a JSON request against the open project, capture each page with
// ONLY its requested measurement groups visible, and produce PNG / PDF / ZIP
// outputs. Runs inside a PDF export session so autosave, history and editor
// state are suppressed during capture and fully restored afterwards.
export async function exportMeasurementCheckRequest(
  request,
  { onProgress, pdfManifest, pdfUnit, output, rowNotes } = {}
) {
  const parsedRequest = parseCheckRequest(request);
  if (!parsedRequest.ok) {
    throw new Error(parsedRequest.error);
  }
  const normalized = parsedRequest.request;

  const context = buildCheckContextFromApp();
  const resolved = resolveCheckRequest(
    normalized,
    pdfManifest ? mergePdfValuesIntoContext(context, pdfManifest, pdfUnit) : context
  );
  const fatal = resolved.issues.filter(
    issue =>
      ['unknown-view', 'unknown-tab', 'unknown-frame', 'missing-code'].includes(issue.kind) ||
      (issue.kind === 'ambiguous-frame' && resolved.specVersion >= 2)
  );
  if (fatal.length) {
    const error = new Error(
      `${fatal.length} unresolved item(s) — open the Measurement check dialog for the list.`
    );
    error.issues = resolved.issues;
    throw error;
  }
  if (!resolved.pages.length) throw new Error('The request resolved to no pages.');
  // Same page order as the main export (the image list), so a check request
  // and the full PDF line up page for page. Pages on one view keep the
  // request's order.
  resolved.pages = orderByViewOrder(resolved.pages, page => page.viewId, getProjectViewOrder());

  const projectManager = window.app?.projectManager;
  if (!projectManager?.switchView) throw new Error('No project is open.');
  if (!resolved.pages.some(page => projectManager.views?.[page.viewId])) {
    throw new Error('None of the requested views exist in the open project.');
  }

  const effectiveOutput = { ...resolved.output, ...(output || {}) };
  const baseName = sanitizeFilenamePart(resolved.title, 'measurement-checks');

  const captures = [];
  const state = beginPdfExportSession();
  try {
    for (let index = 0; index < resolved.pages.length; index += 1) {
      const page = resolved.pages[index];
      onProgress?.(`Capturing ${page.title} (${index + 1}/${resolved.pages.length})…`);
      const capture = await withTemporaryCaptureTarget(page.viewId, page.tabId, async () => {
        const canvas = window.app?.canvasManager?.fabricCanvas;
        return withOnlyLabelsVisible(canvas, page.codes, () =>
          captureCheckFrameImage(effectiveOutput.scale)
        );
      });
      if (!capture) {
        throw new Error(
          `Could not capture "${page.title}". Make sure the capture frame is visible on the canvas.`
        );
      }
      captures.push({ page, ...capture });
    }
  } finally {
    await restorePdfExportSession(state);
  }

  onProgress?.('Building outputs…');

  const pngName = index => {
    const page = captures[index].page;
    // v2 requests with questions name images after the question so GPT and
    // the reply manifest can reference them unambiguously.
    if (page.questionIds?.length) {
      const framePart = page.frameLabel && page.frameLabel !== 'f1' ? `-${page.frameLabel}` : '';
      return `q${sanitizeFilenamePart(page.questionIds[0], 'q')}-${sanitizeFilenamePart(
        page.viewId,
        'view'
      )}${framePart}.png`;
    }
    return `${baseName}-check-${String(index + 1).padStart(2, '0')}-${sanitizeFilenamePart(
      page.viewId,
      'view'
    )}.png`;
  };
  const safeNote = note => {
    const text = String(note || '').trim();
    return text.length > 90 ? `${text.slice(0, 89)}…` : text;
  };

  const wantPng = effectiveOutput.png || effectiveOutput.zip;
  const wantPdf = effectiveOutput.pdf || effectiveOutput.zip;

  if (wantPng && !effectiveOutput.zip) {
    captures.forEach((capture, index) => triggerPdfDownload(capture.pngBlob, pngName(index)));
  }

  let pdfBlob = null;
  if (wantPdf) {
    onProgress?.('Rendering PDF…');
    const reportGroups = captures.map((capture, index) => ({
      title: `${index + 1}. ${capture.page.title}`.slice(0, 120),
      subtitle: '',
      mainImage: { title: capture.page.title.slice(0, 120), src: capture.jpegDataUrl },
      mainMeasurements: capture.page.rows.map(row => ({
        label: row.label.slice(0, 120),
        value: (row.value || '—').slice(0, 120),
        fieldName: row.fieldName,
        // Recheck exports print the reason under each value box.
        ...(rowNotes?.[row.label] ? { note: String(rowNotes[row.label]).slice(0, 160) } : {}),
      })),
      customerNote: safeNote(capture.page.note),
    }));
    const reportUnit = captures.some(capture =>
      capture.page.rows.some(row => row.value.endsWith('"'))
    )
      ? 'inch'
      : 'cm';
    const response = await requestServerRenderedPdf({
      source: 'report',
      report: {
        projectName: resolved.title.slice(0, 160),
        namingLine: buildPdfNamingLine(),
        unit: reportUnit,
        groups: reportGroups,
        reviewManifest: buildCheckReviewManifest(resolved, reportUnit),
      },
      options: {
        renderer: 'hybrid',
        pageSize: 'letter',
        landscape: false,
        injectFormFields: true,
        filename: `${baseName}.pdf`,
      },
    });
    pdfBlob = await response.blob();
    if (!effectiveOutput.zip) triggerPdfDownload(pdfBlob, `${baseName}.pdf`);
  }

  if (effectiveOutput.zip) {
    onProgress?.('Packaging ZIP…');
    const zip = new JSZip();
    const manifestPages = [];
    captures.forEach((capture, index) => {
      const name = pngName(index);
      zip.file(`checks/${name}`, capture.pngBlob);
      manifestPages.push({
        index: index + 1,
        view: capture.page.viewId,
        tabId: capture.page.tabId,
        title: capture.page.title,
        codes: capture.page.codes,
        image: `checks/${name}`,
      });
    });
    if (pdfBlob) zip.file(`checks/${baseName}.pdf`, pdfBlob);
    zip.file('check-request.json', JSON.stringify(normalized, null, 2));
    zip.file(
      'check-export-manifest.json',
      JSON.stringify(
        {
          generatedAt: new Date().toISOString(),
          projectName: resolved.title,
          unit: resolved.unit,
          pages: manifestPages,
        },
        null,
        2
      )
    );
    const zipBlob = await zip.generateAsync({
      type: 'blob',
      compression: 'DEFLATE',
      compressionOptions: { level: 6 },
    });
    triggerPdfDownload(zipBlob, `${baseName}.zip`);
  }

  return {
    pages: captures.length,
    issues: resolved.issues,
    projectName: resolved.title,
    request: normalized,
    resolved,
    captures: captures.map((capture, index) => ({
      pageIndex: capture.page.pageIndex,
      viewId: capture.page.viewId,
      viewTitle: capture.page.title,
      scopeKey: capture.page.scopeKey,
      tabId: capture.page.tabId,
      frameLabel: capture.page.frameLabel,
      codes: capture.page.codes,
      questionIds: capture.page.questionIds ?? [],
      pngName: pngName(index),
      pngBlob: capture.pngBlob,
      jpegDataUrl: capture.jpegDataUrl,
    })),
  };
}

export function initPdfExport() {
  ensurePdfDebugSurface();
  logVectorDebugSnapshot('initPdfExport:ready', {
    search: window.location?.search || '',
  });
  // Export utilities for saving multiple images and PDF generation with pdf-lib
  window.saveAllImages = async function () {
    const projectName = document.getElementById('projectName')?.value || 'OpenPaint';
    const metadata =
      window.app?.projectManager?.getProjectMetadata?.() || window.projectMetadata || {};
    const partLabels = metadata.imagePartLabels || {};
    const views = window.app?.projectManager?.views || {};
    const viewIds = Object.keys(views).filter(id => views[id].image);
    if (viewIds.length === 0) {
      alert('No images to save. Please upload images first.');
      return;
    }
    console.log(`[Export] Saving ${viewIds.length} images`);
    let savedCount = 0;
    for (let i = 0; i < viewIds.length; i++) {
      const viewId = viewIds[i];
      await window.app.projectManager.switchView(viewId);
      await new Promise(resolve => setTimeout(resolve, 100));
      const canvas = window.app.canvasManager.fabricCanvas;
      const captureFrame = document.getElementById('captureFrame');
      if (!canvas || !captureFrame) {
        console.warn(`[Export] Skipping ${viewId}`);
        continue;
      }
      const frameRect = captureFrame.getBoundingClientRect();
      const canvasEl = canvas.lowerCanvasEl;
      const scaleX = canvasEl.width / canvasEl.offsetWidth;
      const scaleY = canvasEl.height / canvasEl.offsetHeight;
      const canvasRect = canvasEl.getBoundingClientRect();
      const left = (frameRect.left - canvasRect.left) * scaleX;
      const top = (frameRect.top - canvasRect.top) * scaleY;
      const width = frameRect.width * scaleX;
      const height = frameRect.height * scaleY;
      const tempCanvas = document.createElement('canvas');
      tempCanvas.width = width;
      tempCanvas.height = height;
      const ctx = tempCanvas.getContext('2d');
      ctx.drawImage(canvasEl, left, top, width, height, 0, 0, width, height);
      await new Promise(resolve => {
        tempCanvas.toBlob(blob => {
          if (!blob) {
            resolve();
            return;
          }
          const url = URL.createObjectURL(blob);
          const a = document.createElement('a');
          a.href = url;
          const imageLabel = partLabels[viewId] || '';
          a.download = `${buildImageExportFilename(projectName, imageLabel, i)}.png`;
          a.click();
          URL.revokeObjectURL(url);
          savedCount += 1;
          resolve();
        });
      });
      await new Promise(resolve => setTimeout(resolve, 200));
    }
    if (savedCount > 0) {
      await rewardImageExport(projectName);
    }
    alert(`Saved ${viewIds.length} images!`);
  };

  const withHiddenCanvasObjects = async (canvas, callback) => {
    const overlayObjects = canvas?.getObjects?.() || [];
    if (!overlayObjects.length) {
      return callback();
    }

    const previousVisibility = new Map();
    overlayObjects.forEach(obj => {
      previousVisibility.set(obj, obj.visible !== false);
      obj.set('visible', false);
    });
    canvas.requestRenderAll();
    await waitForCanvasRenderStability(canvas);

    try {
      return await callback();
    } finally {
      overlayObjects.forEach(obj => {
        const previous = previousVisibility.get(obj);
        obj.set('visible', previous !== false);
      });
      canvas.requestRenderAll();
      await waitForCanvasRenderStability(canvas);
    }
  };

  window.saveAllImagesNoTags = async function (format = 'jpg') {
    const normalizedFormat = 'jpg';
    const mimeType = 'image/jpeg';
    const extension = 'jpg';
    const projectName = document.getElementById('projectName')?.value || 'OpenPaint';
    const metadata =
      window.app?.projectManager?.getProjectMetadata?.() || window.projectMetadata || {};
    const partLabels = metadata.imagePartLabels || {};
    const views = window.app?.projectManager?.views || {};
    const viewIds = Object.keys(views).filter(id => views[id].image);

    if (viewIds.length === 0) {
      alert('No images to save. Please upload images first.');
      return;
    }

    console.log(
      `[Export] Saving ${viewIds.length} images without tags as ${extension.toUpperCase()}`
    );
    let savedCount = 0;

    for (let i = 0; i < viewIds.length; i++) {
      const viewId = viewIds[i];
      await window.app.projectManager.switchView(viewId);
      await new Promise(resolve => setTimeout(resolve, 100));

      const canvas = window.app.canvasManager.fabricCanvas;
      const captureFrame = document.getElementById('captureFrame');
      if (!canvas || !captureFrame) {
        console.warn(`[Export] Skipping ${viewId}`);
        continue;
      }

      await withHiddenCanvasObjects(canvas, async () => {
        const frameRect = captureFrame.getBoundingClientRect();
        const canvasEl = canvas.lowerCanvasEl;
        const scaleX = canvasEl.width / canvasEl.offsetWidth;
        const scaleY = canvasEl.height / canvasEl.offsetHeight;
        const canvasRect = canvasEl.getBoundingClientRect();
        const left = (frameRect.left - canvasRect.left) * scaleX;
        const top = (frameRect.top - canvasRect.top) * scaleY;
        const width = frameRect.width * scaleX;
        const height = frameRect.height * scaleY;
        const tempCanvas = document.createElement('canvas');
        tempCanvas.width = width;
        tempCanvas.height = height;
        const ctx = tempCanvas.getContext('2d');
        ctx.drawImage(canvasEl, left, top, width, height, 0, 0, width, height);

        await new Promise(resolve => {
          tempCanvas.toBlob(
            blob => {
              if (!blob) {
                resolve();
                return;
              }
              const url = URL.createObjectURL(blob);
              const a = document.createElement('a');
              a.href = url;
              const imageLabel = partLabels[viewId] || '';
              a.download = `${buildImageExportFilename(projectName, imageLabel, i)}-no-tags.${extension}`;
              a.click();
              URL.revokeObjectURL(url);
              savedCount += 1;
              resolve();
            },
            mimeType,
            0.92
          );
        });
      });

      await new Promise(resolve => setTimeout(resolve, 200));
    }

    if (savedCount > 0) {
      await rewardImageExport(projectName);
    }

    alert(`Saved ${viewIds.length} no-tags images (${extension.toUpperCase()})!`);
  };

  window.showPDFExportDialog = async function (projectName) {
    projectName = projectName || document.getElementById('projectName')?.value || 'OpenPaint';
    const views = window.app?.projectManager?.views || {};
    // Pages follow the image list, not object key order, so a re-export lines
    // up page for page with the last one.
    const viewIds = orderViewIdsForExport(
      Object.keys(views).filter(id => views[id].image),
      getProjectViewOrder()
    );
    const pageTargets = getPdfPageTargets(viewIds);
    if (viewIds.length === 0) {
      alert('No images to export. Please upload images first.');
      return;
    }
    const overlay = document.createElement('div');
    overlay.style.cssText =
      'position:fixed;inset:0;width:100%;height:100%;background:rgba(11,13,16,0.5);z-index:30000;display:flex;align-items:center;justify-content:center;padding:16px;';
    overlay.innerHTML = `<div style="background:#fff;border-radius:16px;padding:30px;max-width:520px;width:min(100%,520px);box-shadow:0 24px 48px rgba(11,13,16,0.18),0 8px 16px rgba(11,13,16,0.08);font-family:'Instrument Sans','Inter',sans-serif;color:#0B0D10;"><h2 style="margin:0 0 8px 0;color:#151A20;font-size:24px;font-weight:700;font-family:'Instrument Sans','Inter',sans-serif;">Export PDF - ${projectName}</h2><p style="color:#3E4752;margin:0 0 20px 0;font-size:13px;">Creating PDF with ${viewIds.length} page(s) and editable form fields.</p><div style="margin-bottom:16px;"><label style="display:block;margin-bottom:6px;font-weight:600;color:#3E4752;font-size:13px;letter-spacing:0.08em;text-transform:uppercase;">Image Quality</label><select id="pdfQuality" style="width:100%;padding:10px 14px;border:1px solid #E7EAEE;border-radius:12px;font-size:14px;background:#fff;font-family:'Instrument Sans','Inter',sans-serif;outline:none;"><option value="high">High Quality</option><option value="medium" selected>Medium Quality</option><option value="low">Low Quality</option></select></div><div style="margin-bottom:16px;"><label style="display:block;margin-bottom:6px;font-weight:600;color:#3E4752;font-size:13px;letter-spacing:0.08em;text-transform:uppercase;">Page Size</label><select id="pdfPageSize" style="width:100%;padding:10px 14px;border:1px solid #E7EAEE;border-radius:12px;font-size:14px;background:#fff;font-family:'Instrument Sans','Inter',sans-serif;outline:none;"><option value="letter" selected>Letter (8.5" × 11")</option><option value="a4">A4</option></select></div><label style="display:flex;align-items:center;gap:10px;cursor:pointer;margin-bottom:10px;padding:12px 14px;border:1px solid #E7EAEE;border-radius:12px;background:#F6F7F9;"><input type="checkbox" id="includeMeasurements" checked style="transform:scale(1.3);accent-color:#0B0D10;"><span style="color:#0B0D10;font-size:14px;">Include editable measurement fields</span></label><label style="display:flex;align-items:flex-start;gap:10px;cursor:pointer;margin-bottom:20px;padding:12px 14px;border:1px solid #E7EAEE;border-radius:12px;background:#F6F7F9;"><input type="checkbox" id="includeRepeatedComparisons" checked style="margin-top:2px;transform:scale(1.3);accent-color:#0B0D10;"><span style="color:#0B0D10;font-size:14px;line-height:1.35;">Add repeated-label comparison page<br><span style="color:#667085;font-size:12px;">If a tag appears on multiple images, show only that tag side by side.</span></span></label><div style="display:flex;gap:10px;"><button id="generatePdfBtn" style="flex:1;padding:12px;background:#0B0D10;color:#fff;border:none;border-radius:12px;font-weight:600;cursor:pointer;font-family:'Instrument Sans','Inter',sans-serif;font-size:14px;">Generate PDF</button><button id="cancelPdfBtn" style="flex:1;padding:12px;background:#F6F7F9;color:#0B0D10;border:1px solid #E7EAEE;border-radius:12px;font-weight:600;cursor:pointer;font-family:'Instrument Sans','Inter',sans-serif;font-size:14px;">Cancel</button></div><div id="pdfProgress" style="display:none;margin-top:20px;text-align:center;"><div style="width:100%;height:8px;background:#E7EAEE;border-radius:999px;overflow:hidden;margin-bottom:10px;"><div id="pdfProgressBar" style="width:0%;height:100%;background:#0B0D10;transition:width 0.3s;border-radius:999px;"></div></div><p id="pdfProgressText" style="color:#3E4752;font-size:14px;font-family:'Instrument Sans','Inter',sans-serif;">Preparing PDF...</p></div></div>`;
    document.body.appendChild(overlay);
    const exportDialog = overlay.firstElementChild;
    if (exportDialog instanceof HTMLElement) {
      exportDialog.id = 'pdfExportDialog';
      exportDialog.setAttribute('role', 'dialog');
      exportDialog.setAttribute('aria-label', 'Export PDF');
      exportDialog.style.maxHeight = 'calc(100vh - 32px)';
      exportDialog.style.overflowY = 'auto';
      exportDialog.style.overscrollBehavior = 'contain';
    }

    const metadata =
      window.app?.projectManager?.getProjectMetadata?.() || window.projectMetadata || {};
    const partLabels = metadata.imagePartLabels || {};
    const pieceGroups = Array.isArray(metadata.pieceGroups) ? metadata.pieceGroups : [];
    const groupedTargets = getGroupedPdfPageTargets(pageTargets, pieceGroups, partLabels);

    // Values in: cm / inches. Printed everywhere in the export (image labels,
    // table, manifest) without changing the project's display unit.
    const initialUnit = defaultExportUnit({
      metadata,
      lastUnit: readLastExportUnit(),
      projectUnit: document.getElementById('unitSelector')?.value,
    });
    const unitSection = document.createElement('div');
    unitSection.style.cssText = 'margin-bottom:16px;';
    const unitHeading = document.createElement('div');
    unitHeading.id = 'pdfExportUnitLabel';
    unitHeading.textContent = 'Values in';
    unitHeading.style.cssText =
      'margin-bottom:6px;font-weight:600;color:#3E4752;font-size:13px;letter-spacing:0.08em;text-transform:uppercase;';
    const unitGroup = document.createElement('div');
    unitGroup.setAttribute('role', 'radiogroup');
    unitGroup.setAttribute('aria-labelledby', 'pdfExportUnitLabel');
    unitGroup.style.cssText = 'display:flex;gap:8px;';
    [
      ['cm', 'cm'],
      ['inch', 'inches'],
    ].forEach(([value, text]) => {
      const option = document.createElement('label');
      option.style.cssText =
        'flex:1;display:flex;align-items:center;justify-content:center;gap:8px;padding:10px 14px;border:1px solid #E7EAEE;border-radius:12px;background:#F6F7F9;cursor:pointer;font-size:14px;color:#0B0D10;';
      const input = document.createElement('input');
      input.type = 'radio';
      input.name = 'pdfExportUnit';
      input.value = value;
      input.checked = value === initialUnit;
      input.dataset.pdfExportUnit = value;
      input.style.cssText = 'accent-color:#0B0D10;';
      const span = document.createElement('span');
      span.textContent = text;
      option.append(input, span);
      unitGroup.appendChild(option);
    });
    const fileNote = document.createElement('p');
    fileNote.dataset.pdfExportFilename = '';
    fileNote.style.cssText = 'margin:8px 0 0;color:#667085;font-size:12px;word-break:break-word;';
    unitSection.append(unitHeading, unitGroup, fileNote);
    let chooseLocationInput = null;
    if (canChooseSaveLocation()) {
      const chooseLocation = document.createElement('label');
      chooseLocation.style.cssText =
        'display:flex;align-items:center;gap:8px;margin-top:8px;color:#0B0D10;font-size:13px;cursor:pointer;';
      chooseLocationInput = document.createElement('input');
      chooseLocationInput.type = 'checkbox';
      chooseLocationInput.id = 'pdfChooseSaveLocation';
      chooseLocationInput.checked = true;
      chooseLocationInput.style.cssText = 'accent-color:#0B0D10;';
      const chooseText = document.createElement('span');
      chooseText.textContent = 'Choose the folder and name when saving';
      chooseLocation.append(chooseLocationInput, chooseText);
      unitSection.appendChild(chooseLocation);
    }
    const selectedExportUnit = () =>
      overlay.querySelector('input[name="pdfExportUnit"]:checked')?.value === 'inch'
        ? 'inch'
        : 'cm';
    const exportFilename = () =>
      buildPdfExportFilename({ projectName, unit: selectedExportUnit(), metadata });
    const refreshFileNote = () => {
      fileNote.textContent = `File: ${exportFilename()}`;
    };
    unitGroup.addEventListener('change', refreshFileNote);
    refreshFileNote();
    document.getElementById('pdfQuality')?.closest('div')?.before(unitSection);
    const quantityOptions = getPdfQuantityOptions(groupedTargets, partLabels);
    if (quantityOptions.length) {
      const cushionSection = document.createElement('details');
      cushionSection.style.cssText =
        'margin-bottom:16px;padding:12px 14px;border:1px solid #E7EAEE;border-radius:12px;background:#F6F7F9;';
      const heading = document.createElement('summary');
      heading.textContent = 'Cushion QTY (optional)';
      heading.style.cssText =
        'font-weight:600;color:#3E4752;font-size:13px;letter-spacing:0.04em;text-transform:uppercase;cursor:pointer;user-select:none;';
      cushionSection.appendChild(heading);
      const help = document.createElement('p');
      help.textContent = 'Check the images that need a blank, fillable QTY box in the PDF.';
      help.style.cssText = 'margin:10px 0 8px;color:#667085;font-size:12px;';
      cushionSection.appendChild(help);

      quantityOptions.forEach(option => {
        const row = document.createElement('label');
        row.style.cssText =
          'display:flex;align-items:center;gap:10px;margin-top:8px;color:#0B0D10;font-size:13px;cursor:pointer;';
        const input = document.createElement('input');
        input.type = 'checkbox';
        input.checked = option.checked;
        input.dataset.cushionQuantityKey = option.key;
        input.setAttribute('aria-label', `Add cushion quantity box to ${option.label}`);
        input.style.cssText = 'width:16px;height:16px;accent-color:#0B0D10;';
        const label = document.createElement('span');
        label.textContent = option.label;
        row.append(input, label);
        cushionSection.appendChild(row);
      });

      document.getElementById('includeMeasurements')?.parentElement?.before(cushionSection);

      const noteSection = document.createElement('details');
      noteSection.style.cssText =
        'margin-bottom:16px;padding:12px 14px;border:1px solid #E7EAEE;border-radius:12px;background:#F6F7F9;';
      const noteHeading = document.createElement('summary');
      noteHeading.textContent = 'Notes (optional)';
      noteHeading.style.cssText =
        'font-weight:600;color:#3E4752;font-size:13px;letter-spacing:0.04em;text-transform:uppercase;cursor:pointer;user-select:none;';
      noteSection.appendChild(noteHeading);
      quantityOptions.forEach(option => {
        const label = document.createElement('label');
        label.style.cssText =
          'display:block;margin-top:10px;color:#0B0D10;font-size:12px;font-weight:600;';
        label.textContent = option.label;
        const input = document.createElement('input');
        input.type = 'text';
        input.maxLength = 90;
        input.dataset.pdfNoteKey = option.key;
        input.setAttribute('aria-label', `PDF note for ${option.label}`);
        input.style.cssText =
          'display:block;box-sizing:border-box;width:100%;margin-top:5px;padding:8px 10px;border:1px solid #D0D5DD;border-radius:8px;background:#fff;color:#0B0D10;font:13px/1.35 Instrument Sans,Inter,sans-serif;';
        label.appendChild(input);
        noteSection.appendChild(label);
      });
      cushionSection.after(noteSection);
    }
    const repeatedComparisonsInput = document.getElementById(
      'includeRepeatedComparisons'
    ) as HTMLInputElement | null;
    if (repeatedComparisonsInput) {
      repeatedComparisonsInput.checked = false;
    }

    const pageSizeSelect = document.getElementById('pdfPageSize');
    if (pageSizeSelect) {
      pageSizeSelect.value = 'a4';
      pageSizeSelect.disabled = false;
      const pageSizeWrap = pageSizeSelect.closest('div');
      if (pageSizeWrap) {
        pageSizeWrap.style.display = 'block';
      }
    }
    const includeMeasurementsLabel = document.getElementById('includeMeasurements')?.parentElement;
    if (includeMeasurementsLabel) {
      const rendererWrap = document.createElement('div');
      rendererWrap.style.marginBottom = '16px';
      rendererWrap.innerHTML = `<label style="display:block;margin-bottom:6px;font-weight:600;color:#3E4752;font-size:13px;letter-spacing:0.08em;text-transform:uppercase;">Renderer</label><select id="pdfRendererMode" style="width:100%;padding:10px 14px;border:1px solid #E7EAEE;border-radius:12px;font-size:14px;background:#fff;font-family:'Instrument Sans','Inter',sans-serif;outline:none;"><option value="modern" selected>Modern (Recommended)</option><option value="classic">Classic fallback</option></select>`;
      rendererWrap.style.fontFamily = "'Instrument Sans','Inter',sans-serif";
      includeMeasurementsLabel.parentElement?.insertBefore(rendererWrap, includeMeasurementsLabel);
    }
    const worksheetToggle = document.createElement('label');
    worksheetToggle.style.cssText =
      'display:flex;align-items:flex-start;gap:10px;padding:12px 14px;margin-bottom:16px;border:1px solid #E7EAEE;border-radius:12px;background:#F6F7F9;cursor:pointer';
    worksheetToggle.innerHTML = `<input type="checkbox" id="includeCushionWorksheet" style="margin-top:3px;accent-color:#0B0D10"><span>Add cushions table page<br><small style="color:#667085">T, L, box and wedge diagrams from the measurement guide gallery (CC-BK-T/L/W, CC-ST-BE) with Seat / Back, Type 1 / Type 2 and quantity fields. Uses the modern renderer.</small></span>`;
    document.getElementById('includeMeasurements')?.parentElement?.after(worksheetToggle);
    const hasMeasurementNotes = Object.values(metadata.measurementNotes || {}).some(
      val => typeof val === 'string' && val.trim().length > 0
    );
    let includeMeasurementNotesInput: HTMLInputElement | null = null;
    if (hasMeasurementNotes) {
      const notesToggle = document.createElement('label');
      notesToggle.style.cssText =
        'display:flex;align-items:flex-start;gap:10px;padding:12px 14px;margin-bottom:16px;border:1px solid #E7EAEE;border-radius:12px;background:#F6F7F9;cursor:pointer';
      notesToggle.innerHTML = `<input type="checkbox" id="includeMeasurementNotes" style="margin-top:3px;accent-color:#0B0D10"><span>Include per-line measurement notes<br><small style="color:#667085">Prints saved per-measurement notes below each row in the PDF table (modern renderer).</small></span>`;
      worksheetToggle.before(notesToggle);
      includeMeasurementNotesInput = notesToggle.querySelector('input');
    }
    const worksheetInput = worksheetToggle.querySelector('input')!;
    const syncRenderer = () => {
      const renderer = document.getElementById('pdfRendererMode') as HTMLSelectElement;
      if (!renderer) return;
      renderer.disabled = worksheetInput.checked || floorChecks.enabled.checked;
      if (renderer.disabled) renderer.value = 'modern';
    };
    const floorChecks = mountFloorChecks(
      worksheetToggle,
      metadata.longSkirtFloorChecks,
      state => window.app.projectManager.setProjectMetadata({ longSkirtFloorChecks: state }),
      syncRenderer
    );
    worksheetInput.addEventListener('change', syncRenderer);
    syncRenderer();
    document.getElementById('cancelPdfBtn').onclick = () => overlay.remove();
    document.getElementById('generatePdfBtn').onclick = async () => {
      const quality = document.getElementById('pdfQuality').value;
      const pageSize = document.getElementById('pdfPageSize')?.value || 'a4';
      const includeMeasurements = document.getElementById('includeMeasurements').checked;
      const includeRepeatedComparisons =
        (document.getElementById('includeRepeatedComparisons') as HTMLInputElement | null)
          ?.checked === true;
      const includeCushionWorksheet = worksheetInput.checked;
      const includeMeasurementNotes =
        includeMeasurementNotesInput?.checked === true ||
        pendingAgentExport?.includeMeasurementNotes === true;
      const rendererMode =
        includeCushionWorksheet || floorChecks.enabled.checked
          ? 'modern'
          : document.getElementById('pdfRendererMode')?.value || 'modern';
      const cushionQuantityViews = {};
      overlay.querySelectorAll('[data-cushion-quantity-key]').forEach(input => {
        if (input.checked) {
          cushionQuantityViews[input.dataset.cushionQuantityKey] = true;
        }
      });
      const customerNotes = {};
      overlay.querySelectorAll('[data-pdf-note-key]').forEach(input => {
        const note = input.value
          .replace(/[\r\n]+/g, ' ')
          .trim()
          .slice(0, 90);
        if (note) customerNotes[input.dataset.pdfNoteKey] = note;
      });
      const agentRequest = pendingAgentExport;
      pendingAgentExport = null;
      if (agentRequest) Object.assign(cushionQuantityViews, agentRequest.quantities);
      const exportUnit = selectedExportUnit();
      const filename = exportFilename();
      let saveHandle = null;
      if (chooseLocationInput?.checked && !agentRequest) {
        // Ask before the export: the picker needs this click's user activation.
        const picked = await pickPdfSaveTarget(filename);
        if (picked === 'cancelled') return;
        saveHandle = picked;
      }
      rememberExportUnit(exportUnit);
      const exportTarget = {
        filename: saveHandle?.name || filename,
        handle: saveHandle,
        capture: agentRequest?.resolve,
        delivered: false,
      };
      activePdfExportTarget = exportTarget;
      const exportSession = beginPdfExportSession();
      const restoreDisplayUnit = applyTemporaryDisplayUnit(exportUnit);
      window.__pdfExportingSince = Date.now();
      document.getElementById('pdfProgress').style.display = 'block';
      document.getElementById('generatePdfBtn').disabled = true;
      document.getElementById('cancelPdfBtn').disabled = true;

      try {
        if (rendererMode === 'modern') {
          await generatePDFWithServer(
            projectName,
            pageTargets,
            quality,
            pageSize,
            includeMeasurements,
            includeRepeatedComparisons,
            cushionQuantityViews,
            customerNotes,
            includeCushionWorksheet,
            floorChecks.enabled.checked ? await floorChecks.reportGroup() : null,
            includeMeasurementNotes
          );
        } else {
          await generatePDFWithPDFLib(
            projectName,
            pageTargets,
            quality,
            pageSize,
            includeMeasurements,
            includeRepeatedComparisons
          );
        }
      } catch (error) {
        console.error('[PDF] Export failed:', error);
        const progressTextEl = document.getElementById('pdfProgressText');
        if (includeCushionWorksheet || floorChecks.enabled.checked) {
          alert(
            `PDF export failed: ${String(error?.message || error)}. The selected worksheet requires the modern renderer; please retry.`
          );
          overlay.remove();
          return;
        }
        const modernFailure = rendererMode === 'modern';
        if (progressTextEl) {
          progressTextEl.textContent = modernFailure
            ? 'Modern renderer failed. Generating a clearly marked classic fallback...'
            : 'Export failed. Retrying with classic export...';
        }
        await generatePDFWithPDFLib(
          projectName,
          pageTargets,
          quality,
          pageSize,
          includeMeasurements,
          includeRepeatedComparisons
        );
        if (modernFailure) {
          const reason = String(error?.message || 'Unknown modern renderer failure')
            .replace(/\s+/g, ' ')
            .slice(0, 220);
          alert(
            `The modern branded PDF could not be rendered, so OpenPaint generated the classic fallback instead.\n\nReason: ${reason}`
          );
        } else {
          alert('PDF export failed. OpenPaint generated the classic fallback instead.');
        }
      } finally {
        activePdfExportTarget = null;
        await restorePdfExportSession(exportSession);
        restoreDisplayUnit();
        if (agentRequest && !exportTarget.delivered) {
          agentRequest.reject(new Error('The PDF export did not produce a file'));
        }
      }

      overlay.remove();
    };
  };

  async function generatePDFWithServer(
    projectName,
    pageTargets,
    quality,
    pageSize,
    includeMeasurements,
    includeRepeatedComparisons = false,
    cushionQuantityViews = {},
    customerNotes = {},
    includeCushionWorksheet = false,
    floorCheckGroup = null,
    includeMeasurementNotes = false
  ) {
    const progressBar = document.getElementById('pdfProgressBar');
    const progressText = document.getElementById('pdfProgressText');
    const metadata =
      window.app?.projectManager?.getProjectMetadata?.() || window.projectMetadata || {};
    const partLabels = metadata.imagePartLabels || {};
    const metaPieceGroups = Array.isArray(metadata.pieceGroups) ? metadata.pieceGroups : [];
    const groupedTargets = getGroupedPdfPageTargets(pageTargets, metaPieceGroups, partLabels);
    const currentUnit = document.getElementById('unitSelector')?.value || 'inch';
    const frameCountByView = pageTargets.reduce((acc, target) => {
      acc[target.viewId] = (acc[target.viewId] || 0) + 1;
      return acc;
    }, {});

    const namingLine = buildPdfNamingLine();

    const formatTargetDisplayName = target => {
      const partLabel = partLabels[target.viewId] || target.viewId;
      const tabName = String(target.tabName || '').trim();
      const frameCount = frameCountByView[target.viewId] || 1;
      const isSingleFrameOne = frameCount <= 1 && /^frame\s*1$/i.test(tabName);
      if (!tabName || isSingleFrameOne) return partLabel;
      return `${partLabel} - ${tabName}`;
    };

    const getTargetMeasurementRows = target => {
      if (!includeMeasurements) return [];
      const measurements = getScopedMeasurements(target.scopeKey, {
        scopeKey: target.scopeKey,
        includeBase: target.includeBase,
      });
      const measuredStrokes = Object.keys(measurements);
      const strokes = Array.from(
        new Set([
          ...getScopedStrokeLabels(target.scopeKey, {
            scopeKey: target.scopeKey,
            includeBase: target.includeBase,
          }),
          ...measuredStrokes,
        ])
      ).sort((a, b) => a.localeCompare(b));

      // Fallback: if scoped query found nothing and this is a tab target,
      // try the base viewId to pick up measurements stored at view level
      if (!strokes.length && target.tabId) {
        const baseKey = toBaseViewId(target.scopeKey);
        const baseMeasurements = getScopedMeasurements(baseKey, { includeBase: true });
        const baseStrokes = Array.from(
          new Set([
            ...getScopedStrokeLabels(baseKey, { includeBase: true }),
            ...Object.keys(baseMeasurements),
          ])
        ).sort((a, b) => a.localeCompare(b));
        return baseStrokes.map(strokeLabel => {
          const m = baseMeasurements[strokeLabel] || {};
          const note = includeMeasurementNotes
            ? resolvePdfMeasurementNote(
                metadata.measurementNotes,
                target.scopeKey,
                target.viewId,
                strokeLabel
              )
            : '';
          return {
            label: strokeLabel,
            value: formatExportMeasurement(m, currentUnit),
            fieldName: `m_${sanitizePdfFieldPart(target.viewId, 'view')}_${sanitizePdfFieldPart(strokeLabel, 'measurement')}`,
            ...(note ? { note } : {}),
          };
        });
      }

      return strokes.map(strokeLabel => {
        const m = measurements[strokeLabel] || {};
        const value = formatExportMeasurement(m, currentUnit);
        const note = includeMeasurementNotes
          ? resolvePdfMeasurementNote(
              metadata.measurementNotes,
              target.scopeKey,
              target.viewId,
              strokeLabel
            )
          : '';
        return {
          label: strokeLabel,
          value,
          fieldName: `m_${sanitizePdfFieldPart(target.viewId, 'view')}_${sanitizePdfFieldPart(strokeLabel, 'measurement')}`,
          ...(note ? { note } : {}),
        };
      });
    };

    const reviewManifest = {
      version: 1,
      projectName,
      unit: currentUnit,
      views: pageTargets.map(target => ({
        viewId: target.viewId,
        title: formatTargetDisplayName(target),
        measurements: getTargetMeasurementRows(target).map(row => ({
          label: row.label,
          value: row.value,
        })),
      })),
    };

    const captureCurrentFrameDataUrl = async () => {
      const canvas = window.app.canvasManager.fabricCanvas;
      const captureFrame = document.getElementById('captureFrame');
      if (!canvas || !captureFrame) return '';
      // Use a longer settle for captures to ensure background images are
      // fully decoded and rendered, especially in large multi-image exports.
      await waitForCanvasRenderStability(canvas, {
        visiblePasses: 3,
        timeoutVisibleMs: 200,
      });
      const qualityScales = { high: 1.25, medium: 1.0, low: 0.85 };
      const scale = qualityScales[quality] || 1.0;
      const frameRect = captureFrame.getBoundingClientRect();
      const canvasEl = canvas.lowerCanvasEl;
      const scaleX = canvasEl.width / canvasEl.offsetWidth;
      const scaleY = canvasEl.height / canvasEl.offsetHeight;
      const canvasRect = canvasEl.getBoundingClientRect();
      const left = (frameRect.left - canvasRect.left) * scaleX;
      const top = (frameRect.top - canvasRect.top) * scaleY;
      const width = frameRect.width * scaleX;
      const height = frameRect.height * scaleY;
      const tempCanvas = document.createElement('canvas');
      tempCanvas.width = width * scale;
      tempCanvas.height = height * scale;
      const ctx = tempCanvas.getContext('2d');
      ctx.imageSmoothingEnabled = true;
      ctx.imageSmoothingQuality = 'high';
      ctx.scale(scale, scale);
      ctx.drawImage(canvasEl, left, top, width, height, 0, 0, width, height);
      return tempCanvas.toDataURL('image/jpeg', 0.78);
    };

    const captureViewImageDataUrl = async target => {
      return withTemporaryCaptureTarget(target.viewId, target.tabId, captureCurrentFrameDataUrl);
    };

    const captureViewImageForRepeatedLabel = async (target, strokeLabel) => {
      return withTemporaryCaptureTarget(target.viewId, target.tabId, async () => {
        const canvas = window.app.canvasManager.fabricCanvas;
        return withOnlyPdfLabelVisible(canvas, strokeLabel, captureCurrentFrameDataUrl);
      });
    };

    const buildComparisonGroups = async () => {
      if (!includeRepeatedComparisons) return [];
      const repeatedGroups = getRepeatedLabelComparisonTargets(pageTargets);
      if (!repeatedGroups.length) return [];

      const comparisonGroups = [];
      for (let groupIndex = 0; groupIndex < repeatedGroups.length; groupIndex += 1) {
        const group = repeatedGroups[groupIndex];
        progressText.textContent = `Preparing repeated-label comparison (${groupIndex + 1}/${repeatedGroups.length})\u2026`;
        progressBar.style.width = `${Math.min(88, 68 + groupIndex * 2)}%`;
        const items = [];
        for (const target of group.targets) {
          const src = await captureViewImageForRepeatedLabel(target, group.label);
          if (!src) continue;
          items.push({
            title: formatTargetDisplayName(target),
            src,
          });
        }
        if (items.length >= 2) {
          comparisonGroups.push({
            label: group.label,
            items,
          });
        }
      }
      if (!comparisonGroups.length) return [];
      progressText.textContent = 'Review repeated-label comparisons…';
      progressBar.style.width = '88%';
      return showRepeatedComparisonApprovalDialog(comparisonGroups);
    };

    const guideState = getGuideModelLinkStateForExport(metadata);
    const guideSelections = groupedTargets
      .flatMap(entry => {
        const targets =
          entry.type === 'grouped'
            ? [entry.mainTarget, ...(entry.relatedTargets || [])]
            : [entry.target];
        return targets
          .map(target => resolveGuideSelectionForTarget(target, guideState))
          .filter(Boolean);
      })
      .filter(Boolean);
    const uniqueGuideSelections = Array.from(
      new Map(
        guideSelections.map(selection => [`${selection.code}::${selection.variant}`, selection])
      ).values()
    );
    let guideCardMap = new Map();
    if (includeMeasurements && uniqueGuideSelections.length > 0) {
      try {
        guideCardMap = await fetchGuideModelCards(uniqueGuideSelections);
      } catch (error) {
        console.warn('[PDF] Failed to fetch CW guide model cards:', error);
      }
    }

    const groups = [];
    for (let i = 0; i < groupedTargets.length; i++) {
      const entry = groupedTargets[i];
      const mainTarget = entry.type === 'grouped' ? entry.mainTarget : entry.target;
      const relatedTargets = entry.type === 'grouped' ? entry.relatedTargets || [] : [];
      if (!mainTarget) continue;

      progressText.textContent = `Preparing page data (${i + 1}/${groupedTargets.length})\u2026`;
      progressBar.style.width = `${(i / groupedTargets.length) * 100}%`;

      const mainSrc = await captureViewImageDataUrl(mainTarget);
      if (!mainSrc) continue;

      const relatedFrames = [];
      const relatedMeasurementCards = [];
      const mainGuideSelection = resolveGuideSelectionForTarget(mainTarget, guideState);
      const mainGuideKey = mainGuideSelection
        ? `${mainGuideSelection.code}::${mainGuideSelection.variant}`
        : '';
      const mainGuideCard = mainGuideKey ? guideCardMap.get(mainGuideKey) : null;
      if (mainGuideCard?.rows?.length) {
        relatedMeasurementCards.push({
          title: `${formatTargetDisplayName(mainTarget)} Guide Checks`,
          rows: mainGuideCard.rows,
        });
      }
      for (const target of relatedTargets) {
        const src = await captureViewImageDataUrl(target);
        if (!src) continue;
        const title = formatTargetDisplayName(target);
        relatedFrames.push({ title, src });
        relatedMeasurementCards.push({
          title,
          rows: getTargetMeasurementRows(target),
        });
        const guideSelection = resolveGuideSelectionForTarget(target, guideState);
        const guideKey = guideSelection ? `${guideSelection.code}::${guideSelection.variant}` : '';
        const guideCard = guideKey ? guideCardMap.get(guideKey) : null;
        if (guideCard?.rows?.length) {
          relatedMeasurementCards.push({
            title: `${title} Guide Checks`,
            rows: guideCard.rows,
          });
        }
      }

      groups.push({
        title: entry.note || formatTargetDisplayName(mainTarget),
        subtitle: '',
        mainImage: {
          title: formatTargetDisplayName(mainTarget),
          src: mainSrc,
        },
        mainMeasurements: getTargetMeasurementRows(mainTarget),
        relatedFrames,
        relatedMeasurementCards,
        ...(cushionQuantityViews[mainTarget.viewId]
          ? {
              cushionQuantity:
                cushionQuantityViews[mainTarget.viewId] === true
                  ? ''
                  : String(cushionQuantityViews[mainTarget.viewId]),
            }
          : {}),
        ...(customerNotes[mainTarget.viewId]
          ? { customerNote: customerNotes[mainTarget.viewId] }
          : {}),
      });
    }

    if (floorCheckGroup) groups.push(floorCheckGroup);
    const comparisonGroups = await buildComparisonGroups();

    let cushionDiagrams = {};
    if (includeCushionWorksheet) {
      progressText.textContent = 'Loading cushion diagrams from the guide gallery…';
      progressBar.style.width = '88%';
      cushionDiagrams = await fetchCushionWorksheetDiagrams();
    }

    // Cross-image connections / measurement validation summary page removed —
    // the fail/pass statuses were not actionable in the PDF output.

    progressText.textContent = 'Rendering modern PDF…';
    progressBar.style.width = '92%';
    const response = await requestServerRenderedPdf({
      source: 'report',
      report: {
        projectName,
        namingLine,
        unit: currentUnit,
        groups,
        comparisonGroups,
        includeCushionWorksheet,
        cushionDiagrams,
        reviewManifest,
      },
      options: {
        renderer: 'hybrid',
        pageSize,
        injectFormFields: includeMeasurements,
        filename:
          activePdfExportTarget?.filename ||
          `${sanitizeFilenamePart(projectName, 'OpenPaint Project')}.pdf`,
      },
    });

    const blob = await response.blob();
    await deliverExportPdf(blob, `${sanitizeFilenamePart(projectName, 'OpenPaint Project')}.pdf`);
    await rewardPdfExport(projectName);
    progressBar.style.width = '100%';
    progressText.textContent = 'Done';
  }

  async function generatePDFWithPDFLib(
    projectName,
    pageTargets,
    quality,
    pageSize,
    includeMeasurements,
    includeRepeatedComparisons
  ) {
    // PDFDocument, StandardFonts, rgb imported from pdf-lib above
    if (includeRepeatedComparisons) {
      // pdf-lib (classic renderer) does not support repeated-label comparison pages.
      // This is a known limitation — comparison rendering requires the modern (Puppeteer) path.
      const warnings = document.getElementById('pdfWarnings');
      if (warnings) {
        const note = document.createElement('div');
        note.className = 'pdf-warning-note';
        note.textContent =
          'Repeated-label comparison pages were requested but are only available with the modern PDF renderer.';
        warnings.appendChild(note);
      }
    }
    const progressBar = document.getElementById('pdfProgressBar');
    const progressText = document.getElementById('pdfProgressText');
    const pdfDoc = await PDFDocument.create();
    const usedFieldNames = new Set();
    const font = await pdfDoc.embedFont(StandardFonts.Helvetica);
    const fontBold = await pdfDoc.embedFont(StandardFonts.HelveticaBold);
    const fontMono = await pdfDoc.embedFont(StandardFonts.Courier);
    const metadata =
      window.app?.projectManager?.getProjectMetadata?.() || window.projectMetadata || {};
    const partLabels = metadata.imagePartLabels || {};
    const metaPieceGroups = Array.isArray(metadata.pieceGroups) ? metadata.pieceGroups : [];
    pdfDoc.setSubject(
      `SOFAPAINT_REVIEW_V1:${JSON.stringify({
        version: 1,
        projectName,
        unit: document.getElementById('unitSelector')?.value || 'inch',
        views: pageTargets.map(target => ({
          viewId: target.viewId,
          title: partLabels[target.viewId] || target.viewId,
          measurements: getScopedStrokeLabels(target.scopeKey, {
            includeBase: target.includeBase,
          }).map(label => ({
            label,
            value: formatExportMeasurement(
              getScopedMeasurements(target.scopeKey, { includeBase: target.includeBase })[label],
              document.getElementById('unitSelector')?.value || 'inch'
            ),
          })),
        })),
      })}`
    );
    const pageSizes = { letter: { width: 612, height: 792 }, a4: { width: 595, height: 842 } };
    const { width: pageWidth, height: pageHeight } = pageSizes[pageSize] || pageSizes.letter;
    const qualityScales = { high: 3.0, medium: 2.0, low: 1.5 };
    const scale = qualityScales[quality] || 2.0;

    // ── Design System ────────────────────────────────────────────────
    const colors = {
      pageBg: rgb(0.972, 0.976, 0.992),
      headerBg: rgb(0.07, 0.1, 0.18),
      accentStripe: rgb(0.345, 0.4, 0.95),
      accentStripeSoft: rgb(0.3, 0.45, 0.8),
      accentLight: rgb(0.93, 0.95, 0.995),
      panelBg: rgb(0.985, 0.99, 1),
      white: rgb(1, 1, 1),
      textPrimary: rgb(0.07, 0.09, 0.16),
      textSecondary: rgb(0.28, 0.34, 0.44),
      textMuted: rgb(0.45, 0.5, 0.6),
      border: rgb(0.78, 0.82, 0.9),
      borderLight: rgb(0.88, 0.91, 0.96),
      tableRowAlt: rgb(0.96, 0.97, 1),
      frameShadow: rgb(0.9, 0.93, 0.97),
      frameBorder: rgb(0.76, 0.81, 0.9),
      statusPass: rgb(0.13, 0.59, 0.33),
      statusFail: rgb(0.82, 0.18, 0.18),
      statusWarn: rgb(0.8, 0.58, 0.08),
      statusPending: rgb(0.55, 0.57, 0.62),
      badgePassBg: rgb(0.88, 0.97, 0.91),
      badgeFailBg: rgb(0.99, 0.9, 0.9),
      badgeWarnBg: rgb(1.0, 0.96, 0.88),
      badgePendBg: rgb(0.93, 0.94, 0.95),
    };
    const layout = {
      marginX: 40,
      headerH: 62,
      accentH: 4,
      footerH: 32,
      contentTop: pageHeight - 62 - 4 - 16,
      contentBottom: 32 + 12, // above footer + gap
      contentWidth: pageWidth - 80,
    };
    const typo = {
      title: 17,
      subtitle: 9,
      sectionHeader: 13,
      body: 10,
      table: 9,
      tableHeader: 9,
      small: 8,
      footer: 7,
    };

    // totalPages is computed after grouping; use a mutable variable so
    // header/footer helpers (closed over this scope) can reference it.
    let totalPages = pageTargets.length; // updated below after grouping

    // ── Helper Functions ─────────────────────────────────────────────

    function centerText(text, y, size, usedFont, color, page) {
      const w = usedFont.widthOfTextAtSize(safePdfText(text), size);
      page.drawText(safePdfText(text), {
        x: (pageWidth - w) / 2,
        y,
        size,
        font: usedFont,
        color,
      });
    }

    function rightAlignText(text, y, size, usedFont, color, page, rightMargin) {
      const w = usedFont.widthOfTextAtSize(safePdfText(text), size);
      page.drawText(safePdfText(text), {
        x: rightMargin - w,
        y,
        size,
        font: usedFont,
        color,
      });
    }

    function drawSketchFrame(page, x, y, width, height, color) {
      void page;
      void x;
      void y;
      void width;
      void height;
      void color;
    }

    function drawHeader(page, titleText, subtitleText, namingText, pageNum) {
      page.drawRectangle({
        x: 0,
        y: 0,
        width: pageWidth,
        height: pageHeight,
        color: colors.pageBg,
      });

      page.drawRectangle({
        x: 0,
        y: pageHeight - layout.headerH,
        width: pageWidth,
        height: layout.headerH,
        color: colors.headerBg,
      });

      page.drawRectangle({
        x: 0,
        y: pageHeight - layout.headerH - layout.accentH,
        width: pageWidth,
        height: layout.accentH / 2,
        color: colors.accentStripe,
      });
      page.drawRectangle({
        x: 0,
        y: pageHeight - layout.headerH - layout.accentH,
        width: pageWidth,
        height: layout.accentH / 2,
        color: colors.accentStripeSoft,
      });

      page.drawText('OPENPAINT', {
        x: layout.marginX,
        y: pageHeight - 20,
        size: 7,
        font: fontBold,
        color: rgb(0.62, 0.7, 0.88),
      });
      centerText(titleText, pageHeight - 30, typo.title, fontBold, colors.white, page);
      if (namingText) {
        centerText(namingText, pageHeight - 45, typo.small, font, rgb(0.75, 0.81, 0.93), page);
      }

      if (subtitleText) {
        page.drawText(safePdfText(subtitleText), {
          x: layout.marginX,
          y: pageHeight - 56,
          size: typo.subtitle,
          font,
          color: rgb(0.73, 0.8, 0.93),
        });
      }

      rightAlignText(
        `Page ${pageNum} of ${totalPages}`,
        pageHeight - 56,
        typo.subtitle,
        font,
        rgb(0.73, 0.8, 0.93),
        page,
        pageWidth - layout.marginX
      );
    }

    function drawFooter(page, pageNum) {
      const footerY = 20;
      page.drawRectangle({
        x: layout.marginX,
        y: footerY + 10,
        width: layout.contentWidth,
        height: 0.75,
        color: colors.borderLight,
      });
      page.drawText(safePdfText(`Generated: ${new Date().toLocaleDateString()}`), {
        x: layout.marginX,
        y: footerY,
        size: typo.footer,
        font,
        color: colors.textMuted,
      });
      // Page right
      rightAlignText(
        `Page ${pageNum} of ${totalPages}`,
        footerY,
        typo.footer,
        font,
        colors.textMuted,
        page,
        pageWidth - layout.marginX
      );
    }

    function drawImageFrame(page, image, maxWidth, maxHeight, topY, columnOpts) {
      const imgAspect = image.width / image.height;
      let imgWidth = maxWidth;
      let imgHeight = imgWidth / imgAspect;
      if (imgHeight > maxHeight) {
        imgHeight = maxHeight;
        imgWidth = imgHeight * imgAspect;
      }
      const colX = columnOpts?.columnX ?? 0;
      const colW = columnOpts?.columnWidth ?? pageWidth;
      const imgX = colX + (colW - imgWidth) / 2;
      const imgY = topY - imgHeight;

      page.drawRectangle({
        x: imgX + 3,
        y: imgY - 3,
        width: imgWidth,
        height: imgHeight,
        color: colors.frameShadow,
      });

      const pad = 4;
      page.drawRectangle({
        x: imgX - pad,
        y: imgY - pad,
        width: imgWidth + pad * 2,
        height: imgHeight + pad * 2,
        color: colors.white,
        borderColor: colors.frameBorder,
        borderWidth: 0.75,
      });
      drawSketchFrame(
        page,
        imgX - pad,
        imgY - pad,
        imgWidth + pad * 2,
        imgHeight + pad * 2,
        colors.border
      );
      page.drawImage(image, { x: imgX, y: imgY, width: imgWidth, height: imgHeight });
      return { imgX, imgY, imgWidth, imgHeight };
    }

    function drawSectionHeader(page, text, y, startX) {
      const x = startX ?? layout.marginX;
      const textW = fontBold.widthOfTextAtSize(safePdfText(text), typo.sectionHeader);
      page.drawRectangle({
        x: x - 6,
        y: y - 7,
        width: textW + 18,
        height: 18,
        color: colors.panelBg,
        borderColor: colors.borderLight,
        borderWidth: 0.75,
      });
      drawSketchFrame(page, x - 6, y - 7, textW + 18, 18, colors.border);
      page.drawText(safePdfText(text), {
        x,
        y,
        size: typo.sectionHeader,
        font: fontBold,
        color: colors.textPrimary,
      });
      page.drawRectangle({
        x,
        y: y - 6,
        width: textW + 8,
        height: 1.5,
        color: colors.accentStripe,
      });
      return y - 22;
    }

    function drawStatusBadge(page, status, x, y) {
      const s = String(status || 'pending').toLowerCase();
      const labelMap = { pass: 'PASS', fail: 'FAIL', warn: 'WARN', pending: 'PENDING' };
      const bgMap = {
        pass: colors.badgePassBg,
        fail: colors.badgeFailBg,
        warn: colors.badgeWarnBg,
        pending: colors.badgePendBg,
      };
      const fgMap = {
        pass: colors.statusPass,
        fail: colors.statusFail,
        warn: colors.statusWarn,
        pending: colors.statusPending,
      };
      const label = labelMap[s] || 'PENDING';
      const bg = bgMap[s] || colors.badgePendBg;
      const fg = fgMap[s] || colors.statusPending;
      const badgeW = fontBold.widthOfTextAtSize(label, 7) + 10;
      const badgeH = 12;
      // Badge background
      page.drawRectangle({
        x,
        y: y - 2,
        width: badgeW,
        height: badgeH,
        color: bg,
        borderColor: fg,
        borderWidth: 0.5,
      });
      // Badge text
      page.drawText(label, {
        x: x + 5,
        y: y + 1,
        size: 7,
        font: fontBold,
        color: fg,
      });
      return badgeW;
    }

    function drawMeasurementTable(
      page,
      strokes,
      measurements,
      currentUnit,
      scopeKey,
      pageIndex,
      form,
      columnOpts
    ) {
      // columnOpts: optional { tableX, tableW } for column-scoped tables
      const safeView = sanitizePdfFieldPart(scopeKey, `view_${pageIndex + 1}`);
      const tableX = columnOpts?.tableX ?? layout.marginX;
      const tableW = columnOpts?.tableW ?? layout.contentWidth;
      const rowH = 22;
      const headerH = 20;
      const labelColW = tableW * 0.45;
      const valueColW = tableW * 0.55;

      // Start Y — called after image frame, caller passes startY
      return function (startY) {
        let y = startY;

        // Section header
        y = drawSectionHeader(page, 'Measurements', y, tableX);
        y -= 2;

        // Unit checkboxes row
        const unitRowY = y;
        page.drawText('Unit:', {
          x: tableX,
          y: unitRowY,
          size: typo.small,
          font: fontBold,
          color: colors.textSecondary,
        });
        const cmName = createUniquePdfFieldName(`unit_cm_${safeView}`, usedFieldNames);
        const cmCheck = form.createCheckBox(cmName);
        cmCheck.addToPage(page, { x: tableX + 32, y: unitRowY - 2, width: 10, height: 10 });
        if (currentUnit === 'cm') cmCheck.check();
        page.drawText('cm', {
          x: tableX + 45,
          y: unitRowY,
          size: typo.small,
          font,
          color: colors.textSecondary,
        });
        const inchName = createUniquePdfFieldName(`unit_inch_${safeView}`, usedFieldNames);
        const inchCheck = form.createCheckBox(inchName);
        inchCheck.addToPage(page, { x: tableX + 68, y: unitRowY - 2, width: 10, height: 10 });
        if (currentUnit === 'inch') inchCheck.check();
        page.drawText('inch', {
          x: tableX + 81,
          y: unitRowY,
          size: typo.small,
          font,
          color: colors.textSecondary,
        });
        y -= 18;

        // Table header row
        page.drawRectangle({
          x: tableX,
          y: y - headerH + 6,
          width: tableW,
          height: headerH,
          color: colors.accentStripe,
        });
        page.drawText('Label', {
          x: tableX + 8,
          y: y - 8,
          size: typo.tableHeader,
          font: fontBold,
          color: colors.white,
        });
        page.drawText('Measurement', {
          x: tableX + labelColW + 8,
          y: y - 8,
          size: typo.tableHeader,
          font: fontBold,
          color: colors.white,
        });
        y -= headerH + 2;

        // Table rows
        strokes.forEach((strokeLabel, idx) => {
          if (y < layout.contentBottom + rowH) return; // don't overflow into footer

          const m = measurements[strokeLabel] || {};
          const measurement = formatExportMeasurement(m, currentUnit);

          // Alternating row background
          if (idx % 2 === 0) {
            page.drawRectangle({
              x: tableX,
              y: y - rowH + 8,
              width: tableW,
              height: rowH,
              color: colors.panelBg,
            });
          }

          // Row border bottom
          page.drawRectangle({
            x: tableX,
            y: y - rowH + 8,
            width: tableW,
            height: 0.5,
            color: colors.borderLight,
          });

          // Label text
          page.drawText(safePdfText(strokeLabel), {
            x: tableX + 8,
            y: y - 6,
            size: typo.table,
            font: fontBold,
            color: colors.textPrimary,
          });

          // Editable form field for value
          const safeStroke = sanitizePdfFieldPart(strokeLabel, `stroke_${idx + 1}`);
          const fieldName = createUniquePdfFieldName(`m_${safeView}_${safeStroke}`, usedFieldNames);
          const textField = form.createTextField(fieldName);
          textField.setText(measurement);
          textField.addToPage(page, {
            x: tableX + labelColW + 6,
            y: y - rowH + 10,
            width: valueColW - 14,
            height: rowH - 4,
            borderWidth: 0.75,
            borderColor: colors.border,
            backgroundColor: colors.white,
          });
          textField.setFontSize(typo.table);

          y -= rowH;
        });

        // Table outer border
        const tableTopY = startY - 18 - 2; // after unit row
        const tableBottomY = y + 8;
        if (tableTopY > tableBottomY) {
          page.drawRectangle({
            x: tableX,
            y: tableBottomY,
            width: tableW,
            height: tableTopY - tableBottomY + headerH,
            borderColor: colors.border,
            borderWidth: 0.75,
          });
        }

        return y;
      };
    }

    // ── Canvas Capture Helper ────────────────────────────────────────
    async function captureViewImage(viewId, tabId) {
      return withTemporaryCaptureTarget(viewId, tabId, async () => {
        const canvas = window.app.canvasManager.fabricCanvas;
        const captureFrame = document.getElementById('captureFrame');
        if (!canvas || !captureFrame) return null;

        const frameRect = captureFrame.getBoundingClientRect();
        const canvasEl = canvas.lowerCanvasEl;
        const scaleX = canvasEl.width / canvasEl.offsetWidth;
        const scaleY = canvasEl.height / canvasEl.offsetHeight;
        const canvasRect = canvasEl.getBoundingClientRect();
        const left = (frameRect.left - canvasRect.left) * scaleX;
        const top = (frameRect.top - canvasRect.top) * scaleY;
        const width = frameRect.width * scaleX;
        const height = frameRect.height * scaleY;
        const tempCanvas = document.createElement('canvas');
        tempCanvas.width = width * scale;
        tempCanvas.height = height * scale;
        const ctx = tempCanvas.getContext('2d');
        ctx.imageSmoothingEnabled = true;
        ctx.imageSmoothingQuality = 'high';
        ctx.scale(scale, scale);
        ctx.drawImage(canvasEl, left, top, width, height, 0, 0, width, height);
        const imageData = tempCanvas.toDataURL('image/jpeg', 0.95);
        const imageBytes = Uint8Array.from(atob(imageData.split(',')[1]), c => c.charCodeAt(0));
        return pdfDoc.embedJpg(imageBytes);
      });
    }

    function getTargetStrokes(scopeKey, includeBase) {
      if (!includeMeasurements) return { strokes: [], measurements: {} };
      const measurements = getScopedMeasurements(scopeKey, { scopeKey, includeBase });
      const measuredStrokes = Object.keys(measurements);
      const strokes = Array.from(
        new Set([...getScopedStrokeLabels(scopeKey, { scopeKey, includeBase }), ...measuredStrokes])
      ).sort((a, b) => a.localeCompare(b));
      return { strokes, measurements };
    }

    // ── Build grouped targets ─────────────────────────────────────────
    const groupedTargets = getGroupedPdfPageTargets(pageTargets, metaPieceGroups, partLabels);
    const hasRelationshipPage = false;
    totalPages = groupedTargets.length + (hasRelationshipPage ? 1 : 0);

    // ── Image Pages ──────────────────────────────────────────────────
    const namingLine = buildPdfNamingLine();
    const frameCountByView = pageTargets.reduce((acc, target) => {
      acc[target.viewId] = (acc[target.viewId] || 0) + 1;
      return acc;
    }, {});
    const formatTargetDisplayName = target => {
      const partLabel = partLabels[target.viewId] || target.viewId;
      const tabName = String(target.tabName || '').trim();
      const frameCount = frameCountByView[target.viewId] || 1;
      const isSingleFrameOne = frameCount <= 1 && /^frame\s*1$/i.test(tabName);
      if (!tabName || isSingleFrameOne) return partLabel;
      return `${partLabel} - ${tabName}`;
    };

    for (let i = 0; i < groupedTargets.length; i++) {
      const entry = groupedTargets[i];
      const pageNum = i + 1;

      if (entry.type === 'grouped') {
        progressText.textContent = `Processing grouped page (${i + 1}/${groupedTargets.length})\u2026`;
        progressBar.style.width = `${(i / groupedTargets.length) * 100}%`;

        const heroTarget = entry.mainTarget;
        const heroImage = heroTarget
          ? await captureViewImage(heroTarget.viewId, heroTarget.tabId)
          : null;
        if (!heroImage) continue;

        const relatedFrames = [];
        for (const relatedTarget of entry.relatedTargets || []) {
          const image = await captureViewImage(relatedTarget.viewId, relatedTarget.tabId);
          if (!image) continue;
          relatedFrames.push({ target: relatedTarget, image });
        }

        const page = pdfDoc.addPage([pageWidth, pageHeight]);
        const form = pdfDoc.getForm();
        const subtitle = (entry.partLabels || []).filter(Boolean).join(' + ');
        drawHeader(page, projectName, subtitle, namingLine, pageNum);

        const currentUnit = document.getElementById('unitSelector')?.value || 'inch';
        const splitGap = 14;
        const leftPaneW = layout.contentWidth * 0.56;
        const rightPaneW = layout.contentWidth - leftPaneW - splitGap;
        const leftPaneX = layout.marginX;
        const rightPaneX = leftPaneX + leftPaneW + splitGap;

        const topStartY = layout.contentTop;
        const leftStartY = drawSectionHeader(page, 'Main Piece', topStartY, leftPaneX);
        const rightStartY = drawSectionHeader(page, 'Main Measurements', topStartY, rightPaneX);

        const heroFrame = drawImageFrame(page, heroImage, leftPaneW - 10, 250, leftStartY + 2, {
          columnX: leftPaneX,
          columnWidth: leftPaneW,
        });
        page.drawText(safePdfText(`${formatTargetDisplayName(heroTarget)} (main)`).slice(0, 64), {
          x: leftPaneX + 4,
          y: heroFrame.imgY - 12,
          size: typo.small,
          font,
          color: colors.textSecondary,
        });

        const heroData = getTargetStrokes(heroTarget.scopeKey, heroTarget.includeBase);
        let rightEndY = rightStartY;
        if (heroData.strokes.length > 0) {
          const drawMainTable = drawMeasurementTable(
            page,
            heroData.strokes,
            heroData.measurements,
            currentUnit,
            heroTarget.scopeKey,
            i,
            form,
            { tableX: rightPaneX, tableW: rightPaneW }
          );
          rightEndY = drawMainTable(rightStartY);
        }

        const relatedMeasurementGroups = [];
        (entry.relatedTargets || []).forEach(target => {
          const { strokes, measurements } = getTargetStrokes(target.scopeKey, target.includeBase);
          const targetName = formatTargetDisplayName(target);
          const rows = [];
          strokes.forEach((strokeLabel, idx) => {
            const m = measurements[strokeLabel] || {};
            const measurementValue = formatExportMeasurement(m, currentUnit);
            rows.push({
              strokeLabel,
              measurementValue,
              rowIndex: idx,
            });
          });

          if (rows.length > 0) {
            relatedMeasurementGroups.push({
              targetName,
              scopeKey: target.scopeKey,
              rows,
            });
          }
        });

        const maxGroupCards = 4;
        const visibleGroupCards = relatedMeasurementGroups.slice(0, maxGroupCards);
        const maxRowsPerCard = 4;
        const cardGap = 10;
        const cardCols = visibleGroupCards.length > 1 ? 2 : 1;
        const cardW =
          cardCols === 1
            ? layout.contentWidth
            : (layout.contentWidth - cardGap * (cardCols - 1)) / cardCols;
        const cardH = 28 + maxRowsPerCard * 18 + 12;
        const cardRows = visibleGroupCards.length
          ? Math.ceil(visibleGroupCards.length / cardCols)
          : 0;
        const relatedCardsH = cardRows > 0 ? cardRows * cardH + (cardRows - 1) * cardGap + 26 : 0;
        const relatedCardsY = layout.contentBottom + 6;
        const relatedGridBottom = relatedCardsY + relatedCardsH + 10;

        const relatedSectionTop = Math.min(heroFrame.imgY - 24, rightEndY - 12);
        if (relatedFrames.length > 0) {
          const sectionTop = drawSectionHeader(
            page,
            'Related Frames',
            relatedSectionTop,
            layout.marginX
          );
          const sectionBottom = Math.max(layout.contentBottom + 48, relatedGridBottom);
          const sectionHeight = Math.max(70, sectionTop - sectionBottom);

          const maxCols = 4;
          const cols = Math.min(maxCols, Math.max(1, Math.ceil(Math.sqrt(relatedFrames.length))));
          const rows = Math.max(1, Math.ceil(relatedFrames.length / cols));
          const gap = 8;
          const cellW = (layout.contentWidth - gap * (cols - 1)) / cols;
          const cellH = (sectionHeight - gap * (rows - 1)) / rows;

          relatedFrames.forEach((frameEntry, idx) => {
            const row = Math.floor(idx / cols);
            const col = idx % cols;
            const colX = layout.marginX + col * (cellW + gap);
            const rowTop = sectionTop - row * (cellH + gap);
            const frame = drawImageFrame(page, frameEntry.image, cellW - 8, cellH - 18, rowTop, {
              columnX: colX,
              columnWidth: cellW,
            });
            const caption = formatTargetDisplayName(frameEntry.target);
            page.drawText(safePdfText(caption).slice(0, 36), {
              x: colX + 2,
              y: Math.max(sectionBottom, frame.imgY - 10),
              size: typo.small,
              font,
              color: colors.textSecondary,
            });
          });
        }

        if (visibleGroupCards.length > 0) {
          const sectionTitleY = relatedCardsY + relatedCardsH - 14;
          page.drawText('Related Measurements', {
            x: layout.marginX,
            y: sectionTitleY,
            size: typo.tableHeader,
            font: fontBold,
            color: colors.textPrimary,
          });

          visibleGroupCards.forEach((group, groupIdx) => {
            const gridRow = Math.floor(groupIdx / cardCols);
            const gridCol = groupIdx % cardCols;
            const cardX = layout.marginX + gridCol * (cardW + cardGap);
            const cardTopY = sectionTitleY - 8 - gridRow * (cardH + cardGap);
            const cardY = cardTopY - cardH;
            const safeScope = sanitizePdfFieldPart(
              group.scopeKey,
              `scope_${i + 1}_${groupIdx + 1}`
            );

            page.drawRectangle({
              x: cardX,
              y: cardY,
              width: cardW,
              height: cardH,
              color: colors.panelBg,
              borderColor: colors.border,
              borderWidth: 0.75,
            });

            page.drawRectangle({
              x: cardX,
              y: cardTopY - 18,
              width: cardW,
              height: 18,
              color: colors.accentStripe,
            });
            page.drawText(safePdfText(group.targetName).slice(0, 28), {
              x: cardX + 8,
              y: cardTopY - 12,
              size: typo.small,
              font: fontBold,
              color: colors.white,
            });

            const labelColW = cardW * 0.44;
            const valueColW = cardW - labelColW - 12;
            const visibleRows = group.rows.slice(0, maxRowsPerCard);
            visibleRows.forEach((row, rowIdx) => {
              const rowY = cardTopY - 36 - rowIdx * 18;
              if (rowIdx % 2 === 0) {
                page.drawRectangle({
                  x: cardX + 1,
                  y: rowY - 2,
                  width: cardW - 2,
                  height: 18,
                  color: colors.white,
                });
              }
              page.drawText(safePdfText(row.strokeLabel).slice(0, 14), {
                x: cardX + 8,
                y: rowY + 3,
                size: typo.small,
                font: fontBold,
                color: colors.textPrimary,
              });

              const safeStroke = sanitizePdfFieldPart(row.strokeLabel, `s_${rowIdx + 1}`);
              const fieldName = createUniquePdfFieldName(
                `gm_${safeScope}_${safeStroke}_${row.rowIndex + 1}`,
                usedFieldNames
              );
              const textField = form.createTextField(fieldName);
              textField.setText(row.measurementValue || '');
              textField.addToPage(page, {
                x: cardX + labelColW,
                y: rowY + 1,
                width: valueColW,
                height: 14,
                borderWidth: 0.75,
                borderColor: colors.border,
                backgroundColor: colors.white,
              });
              textField.setFontSize(typo.small);
            });

            if (group.rows.length > maxRowsPerCard) {
              page.drawText(`+${group.rows.length - maxRowsPerCard} more`, {
                x: cardX + 8,
                y: cardY + 6,
                size: typo.small,
                font,
                color: colors.textMuted,
              });
            }
          });

          if (relatedMeasurementGroups.length > maxGroupCards) {
            page.drawText(`+${relatedMeasurementGroups.length - maxGroupCards} related pieces`, {
              x: layout.marginX,
              y: relatedCardsY + 4,
              size: typo.small,
              font,
              color: colors.textMuted,
            });
          }
        }

        drawFooter(page, pageNum);
      } else {
        // ── Single page (existing logic) ──
        const target = entry.target;
        const { viewId, tabId, tabName, scopeKey, includeBase } = target;
        progressText.textContent = `Processing ${viewId} \u2013 ${tabName} (${i + 1}/${groupedTargets.length})\u2026`;
        progressBar.style.width = `${(i / groupedTargets.length) * 100}%`;

        const image = await captureViewImage(viewId, tabId);
        if (!image) continue;

        const page = pdfDoc.addPage([pageWidth, pageHeight]);
        const form = pdfDoc.getForm();

        // Page label
        const partLabel =
          partLabels[viewId] || `view-${String(target.viewIndex + 1).padStart(2, '0')}`;
        const pageLabel = `${partLabel} - ${tabName}`;

        // Header
        drawHeader(page, projectName, pageLabel, namingLine, pageNum);

        // Image frame — allocate space based on whether we have measurements
        const { strokes, measurements } = getTargetStrokes(scopeKey, includeBase);

        const hasMeasurements = strokes.length > 0;
        // Reserve space: if measurements exist, cap image height to leave room for table
        const maxImgH = hasMeasurements
          ? Math.min(340, layout.contentTop - layout.contentBottom - strokes.length * 22 - 80)
          : layout.contentTop - layout.contentBottom - 20;
        const imgMaxH = Math.max(180, maxImgH);

        const { imgY } = drawImageFrame(
          page,
          image,
          layout.contentWidth - 20,
          imgMaxH,
          layout.contentTop
        );

        // Measurements table
        if (hasMeasurements) {
          const currentUnit = document.getElementById('unitSelector')?.value || 'inch';
          const tableStartY = imgY - 16;
          const drawTable = drawMeasurementTable(
            page,
            strokes,
            measurements,
            currentUnit,
            scopeKey,
            i,
            form
          );
          drawTable(tableStartY);
        }

        // Footer
        drawFooter(page, pageNum);
      }
    }

    // ── Evaluate relationships AFTER image loop (all views now loaded) ──
    let relations = { checks: [], connections: [], pieceGroups: [] };
    if (hasRelationshipPage && typeof window.evaluateMeasurementRelations === 'function') {
      try {
        relations = window.evaluateMeasurementRelations() || relations;
      } catch (error) {
        console.warn('[PDF] Failed to evaluate measurement relations, continuing:', error);
      }
    }

    // ── Relationship Summary Page ────────────────────────────────────
    if (hasRelationshipPage) {
      const page = pdfDoc.addPage([pageWidth, pageHeight]);
      const pageNum = groupedTargets.length + 1;

      drawHeader(page, projectName, 'Measurement Checks & Connections', namingLine, pageNum);

      let y = layout.contentTop;
      const cardPadX = 10;
      const cardW = layout.contentWidth;

      // Helper to start a new page if needed
      const checkPageBreak = neededHeight => {
        if (y - neededHeight < layout.contentBottom) {
          return false;
        }
        return true;
      };

      // ── Checks Section ──
      if (relations.checks?.length > 0) {
        y = drawSectionHeader(page, 'Checks', y);
        y -= 4;

        relations.checks.forEach(check => {
          if (!checkPageBreak(42)) return;

          const cardH = 36;
          // Card background
          page.drawRectangle({
            x: layout.marginX,
            y: y - cardH,
            width: cardW,
            height: cardH,
            color: colors.accentLight,
            borderColor: colors.borderLight,
            borderWidth: 0.5,
          });

          // Status badge
          const badgeW = drawStatusBadge(page, check.status, layout.marginX + cardPadX, y - 10);

          // Formula in monospace
          const formulaText = safePdfText(check.formula || check.id || 'Check');
          page.drawText(formulaText.slice(0, 80), {
            x: layout.marginX + cardPadX + badgeW + 8,
            y: y - 10,
            size: typo.table,
            font: fontMono,
            color: colors.textPrimary,
          });

          // Reason (if not pending)
          const isPending = String(check.status || '').toLowerCase() === 'pending';
          if (!isPending && check.reason) {
            page.drawText(safePdfText(check.reason).slice(0, 100), {
              x: layout.marginX + cardPadX,
              y: y - 26,
              size: typo.small,
              font,
              color: colors.textSecondary,
            });
          }

          y -= cardH + 6;
        });

        y -= 8;
      }

      // ── Connections Section (per-measurement links with status) ──
      if (relations.connections?.length > 0) {
        if (checkPageBreak(40)) {
          y = drawSectionHeader(page, 'Cross-image Connections', y);
          y -= 4;

          relations.connections.forEach(connection => {
            if (!checkPageBreak(42)) return;

            const cardH = 36;
            // Card background
            page.drawRectangle({
              x: layout.marginX,
              y: y - cardH,
              width: cardW,
              height: cardH,
              color: colors.accentLight,
              borderColor: colors.borderLight,
              borderWidth: 0.5,
            });

            // Status badge
            const badgeW = drawStatusBadge(
              page,
              connection.status,
              layout.marginX + cardPadX,
              y - 10
            );

            // Connection text: "FromDisplay <-> ToDisplay"
            const fromLabel = safePdfText(connection.fromDisplay || connection.fromKey || '-');
            const toLabel = safePdfText(connection.toDisplay || connection.toKey || '-');
            const connText = `${fromLabel}  <->  ${toLabel}`;
            page.drawText(connText.slice(0, 80), {
              x: layout.marginX + cardPadX + badgeW + 8,
              y: y - 10,
              size: typo.table,
              font: fontMono,
              color: colors.textPrimary,
            });

            // Reason line
            const isPending = String(connection.status || '').toLowerCase() === 'pending';
            if (!isPending && connection.reason) {
              page.drawText(safePdfText(connection.reason).slice(0, 100), {
                x: layout.marginX + cardPadX,
                y: y - 26,
                size: typo.small,
                font,
                color: colors.textSecondary,
              });
            }

            y -= cardH + 6;
          });

          y -= 8;
        }
      }

      // ── Piece Groups Section (lightweight listing) ──
      const summaryPieceGroups = relations.pieceGroups || metaPieceGroups;
      if (summaryPieceGroups.length > 0) {
        if (checkPageBreak(40)) {
          y = drawSectionHeader(page, 'Piece Groups', y);
          page.drawText('Grouped images appear side-by-side in the PDF.', {
            x: layout.marginX,
            y: y + 4,
            size: typo.small,
            font,
            color: colors.textSecondary,
          });
          y -= 14;

          summaryPieceGroups.forEach((group, gIdx) => {
            if (!checkPageBreak(22)) return;

            const rowH = 18;
            if (gIdx % 2 === 0) {
              page.drawRectangle({
                x: layout.marginX,
                y: y - rowH + 4,
                width: cardW,
                height: rowH,
                color: colors.tableRowAlt,
              });
            }

            const mainLabel = safePdfText(partLabels[group.mainViewId] || group.mainViewId || '-');
            const relatedLabels = (group.relatedViewIds || [])
              .map(id => safePdfText(partLabels[id] || id || '-'))
              .join(', ');
            const groupText = `${mainLabel}  +  ${relatedLabels || 'none'}`;
            page.drawText(groupText.slice(0, 90), {
              x: layout.marginX + cardPadX,
              y: y - 8,
              size: typo.table,
              font: fontBold,
              color: colors.textPrimary,
            });

            y -= rowH + 2;
          });
        }
      }

      drawFooter(page, pageNum);
    }

    progressBar.style.width = '100%';
    progressText.textContent = 'Saving PDF\u2026';
    const pdfBytes = await pdfDoc.save();
    const blob = new Blob([pdfBytes], { type: 'application/pdf' });
    await deliverExportPdf(blob, `${sanitizeFilenamePart(projectName, 'OpenPaint Project')}.pdf`);
    await rewardPdfExport(projectName);
    console.log('[PDF] Generated with editable form fields using pdf-lib');
  }
}
