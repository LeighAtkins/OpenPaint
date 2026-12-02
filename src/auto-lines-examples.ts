import './styles/auto-lines-examples.css';
import { guideUrl, showStage, tracePrediction } from './modules/ui/auto-lines-trace';
import type { TraceEvent } from './modules/ui/auto-lines-trace';
import type { MatchedTemplate } from './modules/ui/local-line-predict';

type Pt = [number, number];
type Line = {
  label: string;
  points: Pt[];
  curve: boolean;
  hiddenFrom?: number;
  geometrySource?: string;
  baseLabel?: string;
  cushionIndex?: number;
};
type Work = {
  fitVersion?: number;
  lines: Line[];
  original: Line[];
  matched?: MatchedTemplate;
  ran: boolean;
  reviewGuide?: string | null;
  unresolved?: string[];
  registeredFace?: { labels: string[]; points: Pt[]; extraPanels?: Pt[][] };
};
const references: Record<string, [string, string]> = {
  'visible-face': ['Visible panel spans', '/auto-lines-examples/visible-face.svg'],
  'square-front': ['Square-arm front', '/auto-lines-examples/square-front.svg'],
  'rolled-front': ['Rolled-arm front', '/auto-lines-examples/rolled-front.svg'],
  'rolled-side': ['Rolled arm, high back (side)', '/cw-svgs/CS1L-RA-HB/side.svg'],
  'sloped-side': ['Sloped arm, short back (side)', '/cw-svgs/CS3B-SLA-SB/side.svg'],
  'square-side': ['Square-arm high back · side', '/auto-lines-examples/square-side.svg'],
  'square-back': ['Back panel', '/auto-lines-examples/square-back.svg'],
  'rounded-t': ['CC-RT - rounded T cushion', '/cw-svgs/CC-RT/cushion.svg'],
  boxed: ['CC-BE · box cushion', '/cw-svgs/CC-BE/cushion.svg'],
  bolster: ['CC-BOL · bolster', '/cw-svgs/CC-BOL/cushion.svg'],
};
const examples = [
  ['sage-track', 'Track-arm sofa', 'front_standard', '/auto-lines-examples/square-front.svg'],
  ['oat-roll', 'Rolled-arm loveseat', 'front_standard', '/auto-lines-examples/rolled-front.svg'],
  ['rust-side', 'Armchair side', 'side', '/auto-lines-examples/square-side.svg'],
  ['indigo-back', 'Sofa back', 'back', '/auto-lines-examples/square-back.svg'],
  ['box-seat', 'Box cushion', 'cushion', '/cw-svgs/CC-BE/cushion.svg'],
  ['bolster', 'Bolster', 'cushion', '/cw-svgs/CC-BOL/cushion.svg'],
];
const el = <T extends HTMLElement = HTMLElement>(id: string) => document.getElementById(id) as T;
type Example = { id: string; name: string; view: string; reference?: string; src: string };
const studio: Example[] = examples.map(([id, name, view, reference]) => ({
  id: id!,
  name: name!,
  view: view!,
  reference,
  src: '/auto-lines-examples/' + id + '.webp',
}));
const svg = document.querySelector<SVGSVGElement>('#ink')!,
  ns = svg.namespaceURI;
const photo = el<HTMLImageElement>('photo'),
  guideSelect = el<HTMLSelectElement>('guides');
const run = el<HTMLButtonElement>('run'),
  remove = el<HTMLButtonElement>('remove'),
  undo = el<HTMLButtonElement>('undo'),
  download = el<HTMLButtonElement>('download');
let current: Example = studio[0]!,
  selected = -1,
  busy = false,
  work: Work,
  history: Work[] = [];
const key = () => 'sofapaint.review.v1.' + current.id;
function persist() {
  try {
    localStorage.setItem(key(), JSON.stringify(work));
  } catch {
    el('status').textContent = 'Browser storage unavailable. Export corrections to keep them.';
  }
}
function checkpoint() {
  history.push(structuredClone(work));
  if (history.length > 50) history.shift();
}
function incoming(line: any): Line {
  const pt = (x: number, y: number): Pt => [x * 1000, y * 1000];
  const traced = Array.isArray(line.curvePoints) && line.curvePoints.length >= 2;
  const curve = !traced && line.isCurve && Number.isFinite(line.mx) && Number.isFinite(line.my);
  const points: Pt[] = traced
    ? line.curvePoints.map(([x, y]: Pt) => pt(x, y))
    : [pt(line.x1, line.y1), ...(curve ? [pt(line.mx, line.my)] : []), pt(line.x2, line.y2)];
  if (points.some(p => !p.every(Number.isFinite))) throw Error('Invalid coordinates in prediction');
  return {
    label: line.label,
    points,
    curve: !!curve,
    hiddenFrom: line.hiddenFrom,
    geometrySource: line.geometrySource,
    baseLabel: line.baseLabel,
    cushionIndex: line.cushionIndex,
  };
}
function route(line: Line) {
  const [a, b, c] = line.points;
  if (line.curve && a && b && c)
    return (
      'M ' + a + ' Q ' + [2 * b[0] - (a[0] + c[0]) / 2, 2 * b[1] - (a[1] + c[1]) / 2] + ' ' + c
    );
  return 'M ' + line.points.join(' L ');
}
function draw(name: string, attrs: Record<string, string | number>) {
  const node = document.createElementNS(ns, name);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, String(value));
  svg.append(node);
  return node;
}
const defaultHelp = el('help').textContent;
function render() {
  svg.replaceChildren();
  el('labels').replaceChildren();
  const picked = work.lines[selected];
  const selection = picked?.cushionIndex !== undefined
    ? `Cushion ${picked.cushionIndex + 1} · Guide ${picked.baseLabel}.`
    : picked?.label;
  el('help').textContent = selection
    ? [selection, picked?.geometrySource && `Original placement · ${picked.geometrySource}`, 'Drag a handle to adjust the line.'].filter(Boolean).join(' ')
    : defaultHelp;
  const face = work.registeredFace;
  const showFace = !!picked && !!face && face.labels.includes(picked.label);
  if (showFace) {
    for (const polygon of [face.points, ...(face.extraPanels ?? [])]) draw('polygon', {
      points: polygon.join(' '),
      fill: '#13a98b',
      'fill-opacity': 0.14,
      stroke: '#077860',
      'stroke-width': 1.5,
      'vector-effect': 'non-scaling-stroke',
      'pointer-events': 'none',
      'aria-label': 'Photographed face used by Auto Lines',
    });
  }
  el('face-note').hidden = !showFace;
  const anchors: Pt[] = [];
  work.lines.forEach((line, i) => {
    const split = line.hiddenFrom;
    const color = selected === i ? '#b61a52' : split === undefined ? '#006cda' : '#08754f';
    draw('path', {
      class: 'measurement-route',
      pathLength: 1,
      d: split === undefined ? route(line) : 'M ' + line.points.slice(0, split + 1).join(' L '),
      fill: 'none',
      stroke: color,
      'stroke-width': 2,
      'vector-effect': 'non-scaling-stroke',
    });
    if (split !== undefined)
      draw('path', {
        class: 'hidden-wrap',
        d: 'M ' + line.points.slice(split).join(' L '),
        fill: 'none',
        stroke: color,
        'stroke-width': 2,
        'stroke-dasharray': '5 5',
        'vector-effect': 'non-scaling-stroke',
      });
    draw('path', {
      d: route(line),
      fill: 'none',
      stroke: 'transparent',
      'stroke-width': 16,
      'vector-effect': 'non-scaling-stroke',
      'data-line': i,
      cursor: 'move',
    });
    const first = line.points[0]!,
      last = line.points.at(-1)!;
    const mid: Pt =
      split !== undefined
        ? line.points[Math.floor(split / 2)]!
        : line.points.length > 2
          ? line.points[Math.floor(line.points.length / 2)]!
          : [(first[0] + last[0]) / 2, (first[1] + last[1]) / 2];
    const anchor: Pt = [Math.min(965, mid[0] + 5), Math.max(25, mid[1] - 8)];
    while (anchors.some(([x, y]) => Math.abs(x - anchor[0]) < 36 && Math.abs(y - anchor[1]) < 28))
      anchor[1] += 28;
    anchors.push(anchor);
    const label = draw('text', {
      x: anchor[0],
      y: anchor[1],
      fill: color,
    });
    label.textContent = line.label;
    const button = document.createElement('button');
    button.textContent = line.label;
    if (line.cushionIndex !== undefined)
      button.title = `Cushion ${line.cushionIndex + 1} · guide ${line.baseLabel}`;
    button.setAttribute('aria-pressed', String(i === selected));
    button.onclick = () => {
      stopPlayback();
      selected = i;
      render();
    };
    el('labels').append(button);
  });
  if (selected >= 0)
    work.lines[selected]?.points.forEach(([x, y], p) =>
      draw('circle', {
        cx: x,
        cy: y,
        r: 8,
        fill: 'white',
        stroke: '#b61a52',
        'stroke-width': 3,
        'data-point': p,
        'data-line': selected,
        cursor: 'grab',
      })
    );
  remove.disabled = selected < 0 || busy;
  undo.disabled = !history.length || busy;
  download.disabled = !work.ran || busy;
  el<HTMLButtonElement>('reset').disabled = !work.ran || busy;
  el('wrap-note').hidden = !work.lines.some(l => l.hiddenFrom !== undefined);
}

type Frame = Pick<TraceEvent, 'stage' | 'image' | 'region'>;
let frames: Frame[] = [];
let playbackId = 0;
const reduced = matchMedia('(prefers-reduced-motion: reduce)');
const stageImage = el<HTMLImageElement>('stage-image');
const caption = el('stage-caption');
const replay = el<HTMLButtonElement>('replay');
function stopPlayback() {
  playbackId++;
  el('board').classList.remove('playing');
  stageImage.hidden = caption.hidden = true;
}
async function showFrame(frame: Frame, id: number) {
  if (!frame.image || id !== playbackId) return;
  const image = new Image();
  image.src = frame.image;
  try {
    await image.decode();
  } catch {
    return;
  }
  if (id !== playbackId) return;
  const [x, y, w, h] = frame.region || [0, 0, 1, 1];
  Object.assign(stageImage.style, {
    left: x * 100 + '%',
    top: y * 100 + '%',
    width: w * 100 + '%',
    height: h * 100 + '%',
  });
  stageImage.src = image.src;
  stageImage.hidden = caption.hidden = false;
  el('board').classList.add('playing');
  caption.textContent = frame.stage;
  if (!reduced.matches) {
    stageImage.animate([{ opacity: 0.15 }, { opacity: 1 }], { duration: 230 });
    await new Promise(resolve => setTimeout(resolve, 600));
  }
}
function revealDrawing() {
  stopPlayback();
  if (reduced.matches) return;
  svg.querySelectorAll('.measurement-route').forEach((p, i) =>
    p.animate(
      [
        { strokeDasharray: '1 1', strokeDashoffset: '1' },
        { strokeDasharray: '1 1', strokeDashoffset: '0' },
      ],
      { duration: 650, delay: i * 45, fill: 'backwards', easing: 'ease-out' }
    )
  );
}
replay.onclick = async () => {
  if (busy) return;
  stopPlayback();
  const id = playbackId;
  for (const frame of frames) await showFrame(frame, id);
  if (id === playbackId) revealDrawing();
};
function reference() {
  const m = work.matched,
    url =
      guideSelect.value === 'matched'
        ? guideUrl(m)
        : guideSelect.value === 'fit'
          ? references[work.reviewGuide || '']?.[1]
          : current.reference;
  const viewer = el('guide');
  viewer.replaceChildren();
  if (!url) {
    viewer.textContent = work.ran
      ? 'No supported guide fit for this photo.'
      : 'The guide appears after Auto Lines runs.';
    return;
  }
  if (guideSelect.value === 'matched' && m?.path.toLowerCase().endsWith('.pdf')) {
    const obj = document.createElement('object');
    obj.data = url;
    obj.type = 'application/pdf';
    viewer.append(obj);
  } else {
    const img = new Image();
    img.alt = 'Measurement reference drawing';
    img.src = url;
    img.onerror = () => {
      img.replaceWith('Guide image unavailable.');
    };
    viewer.append(img);
  }
}
function guideOptions() {
  guideSelect.replaceChildren();
  if (current.reference) guideSelect.add(new Option('Example SVG', 'example'));
  else if (!work.reviewGuide)
    guideSelect.add(new Option(work.ran ? 'No guide fit' : 'Awaiting fit', 'example'));
  const fit = references[work.reviewGuide || ''];
  if (fit) {
    guideSelect.add(new Option(fit[0], 'fit'));
    guideSelect.value = 'fit';
  }
  if (work.matched && guideUrl(work.matched)) {
    guideSelect.add(new Option('Original model guess · ' + work.matched.modelCode, 'matched'));
  }
  reference();
}
function openExample(example: Example) {
  if (busy) return;
  stopPlayback();
  frames = [];
  replay.hidden = true;
  if (current.src.startsWith('blob:') && current.src !== example.src)
    URL.revokeObjectURL(current.src);
  current = example;
  history = [];
  selected = -1;
  work = { lines: [], original: [], ran: false };
  try {
    const saved = JSON.parse(localStorage.getItem(key()) || 'null');
    if (saved && Array.isArray(saved.lines) && Array.isArray(saved.original)) {
      const untouchedOldPrediction =
        saved.ran &&
        saved.fitVersion !== 27 &&
        JSON.stringify(saved.lines) === JSON.stringify(saved.original);
      if (!untouchedOldPrediction) work = saved;
    }
  } catch {}
  photo.src = example.src;
  photo.alt = example.name;
  el('name').textContent = example.name;
  el('stages').replaceChildren();
  el('status').textContent = !work.ran
    ? 'Ready'
    : work.fitVersion !== 27
      ? 'Earlier drawing restored. Run Auto Lines to try the updated fit.'
      : 'Restored your drawing.' + unresolvedStatus();
  Array.from(el('examples').children).forEach((b, j) =>
    b.setAttribute('aria-pressed', String(example.id === studio[j]?.id))
  );
  render();
  guideOptions();
}
examples.forEach(([id, title], i) => {
  const btn = document.createElement('button'),
    img = new Image(),
    span = document.createElement('span');
  img.src = '/auto-lines-examples/' + id + '.webp';
  img.alt = '';
  span.textContent = title!;
  btn.append(img, span);
  btn.onclick = () => {
    if (!loadingCustomer) openExample(studio[i]!);
  };
  el('examples').append(btn);
});
guideSelect.onchange = reference;
function unresolvedStatus() {
  if (work.reviewGuide === null) return ' No supported guide fit.';
  return work.unresolved?.length ? ' Unresolved: ' + work.unresolved.join(', ') + '.' : '';
}
function point(e: PointerEvent): Pt {
  const r = svg.getBoundingClientRect();
  return [((e.clientX - r.left) * 1000) / r.width, ((e.clientY - r.top) * 1000) / r.height];
}
let drag: { origin: Pt; points: Pt[]; handle: number; pointer: number } | undefined;
svg.onpointerdown = e => {
  if (busy || drag) return;
  const target = e.target as SVGElement;
  if (!target.hasAttribute('data-line')) return;
  selected = Number(target.getAttribute('data-line'));
  checkpoint();
  drag = {
    origin: point(e),
    points: structuredClone(work.lines[selected]!.points),
    handle: target.hasAttribute('data-point') ? Number(target.getAttribute('data-point')) : -1,
    pointer: e.pointerId,
  };
  svg.setPointerCapture(e.pointerId);
  render();
  e.preventDefault();
};
svg.onpointermove = e => {
  if (!drag || drag.pointer !== e.pointerId) return;
  const [x, y] = point(e),
    d = drag,
    clamp = (v: number) => Math.min(1000, Math.max(0, v));
  work.lines[selected]!.points = d.points.map((p, i) =>
    d.handle < 0 || i === d.handle
      ? [clamp(p[0] + x - d.origin[0]), clamp(p[1] + y - d.origin[1])]
      : p
  );
  const edited = work.lines[selected]!;
  if (edited.hiddenFrom !== undefined) {
    const last = edited.points.length - 1;
    if (d.handle === last) edited.points[0] = [...edited.points[last]!];
    else edited.points[last] = [...edited.points[0]!];
  }
  render();
};
svg.onpointerup = svg.onpointercancel = e => {
  if (drag?.pointer === e.pointerId) {
    drag = undefined;
    persist();
  }
};
remove.onclick = () => {
  if (selected < 0) return;
  checkpoint();
  work.lines.splice(selected, 1);
  selected = -1;
  render();
  persist();
};
undo.onclick = () => {
  stopPlayback();
  replay.hidden = true;
  const prev = history.pop();
  if (prev) {
    work = prev;
    selected = -1;
    render();
    guideOptions();
    el('stages').replaceChildren();
    el('status').textContent = work.ran ? 'Restored drawing.' + unresolvedStatus() : 'Ready';
    persist();
  }
};
document.addEventListener('keydown', e => {
  if (e.key === 'Delete' && !remove.disabled) {
    e.preventDefault();
    remove.click();
  }
});
el('reset').onclick = () => {
  if (busy || !work.ran) return;
  checkpoint();
  stopPlayback();
  replay.hidden = true;
  work = { ran: false, lines: [], original: [] };
  selected = -1;
  el('stages').replaceChildren();
  el('status').textContent = 'Ready';
  render();
  guideOptions();
  persist();
};
download.onclick = () => {
  const url = URL.createObjectURL(
    new Blob(
      [
        JSON.stringify(
          {
            example: current.id,
            view: current.view,
            reference: current.reference ?? references[work.reviewGuide || '']?.[1] ?? null,
            coordinateSpace: '1000 x 1000 image coordinates',
            ...work,
            removed: work.original
              .filter(l => !work.lines.some(v => v.label === l.label))
              .map(l => l.label),
          },
          null,
          2
        ),
      ],
      { type: 'application/json' }
    )
  );
  const a = document.createElement('a');
  a.href = url;
  a.download = current.id + '-corrections.json';
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
};
const vectorFile=el<HTMLInputElement>('vectorFile');
const importVector=el<HTMLButtonElement>('importVector');
const importedFaces=new Map<string,{redraw:string;svg:string}>();
importVector.onclick=()=>{ if (!busy && !loadingCustomer) vectorFile.click(); };
vectorFile.onchange=async ()=>{
  const file=vectorFile.files?.[0], id=current.id;
  vectorFile.value='';
  if (!file || busy || loadingCustomer) return;
  try {
    if(file.size>750000) throw Error('Choose a redraw smaller than 750 KB.');
    const source=await file.text();
    if(id!==current.id || busy || !photo.naturalWidth) return;
    const doc=new DOMParser().parseFromString(source,'image/svg+xml');
    if(doc.documentElement.localName!=='svg' || !doc.documentElement.hasAttribute('viewBox'))
      throw Error('Choose an SVG redraw with a viewBox.');
    importedFaces.set(id,{redraw:file.name.slice(0,120),svg:source});
    el('status').textContent='Baidu redraw ready. Run Auto Lines to check its faces against this photo.';
  } catch(error) {el('status').textContent=String(error);}
};
run.onclick = async () => {
  if (
    busy ||
    loadingCustomer ||
    (work.ran && !confirm('Replace this drawing with a fresh prediction? You can undo this.'))
  )
    return;
  busy = true;
  pickerControls();
  stopPlayback();
  const id = playbackId;
  replay.hidden = true;
  frames = [];
  let animation = Promise.resolve();
  let finished = false;
  run.disabled = true;
  for (const b of el('examples').querySelectorAll('button')) b.disabled = true;
  render();
  const stages = el('stages');
  stages.replaceChildren();
  try {
    const source = await fetch(photo.src);
    if (!source.ok) throw Error('Could not load the example photo.');
    const blob = await source.blob();
    const imageData = await new Promise<string>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result));
      reader.onerror = () => reject(Error('Could not read the example photo.'));
      reader.readAsDataURL(blob);
    });
    const data = await tracePrediction(
      imageData,
      { viewOverride: current.view, fitReviewGuide: true, vectorProposal: importedFaces.get(current.id) },
      event => {
        showStage(stages, event);
        el('status').textContent = event.stage;
        if (
          event.image &&
          !event.result &&
          event.stage !== 'Sending photo to GPU' &&
          (!event.stage.startsWith('Relative depth') || event.region)
        ) {
          const frame = { stage: event.stage, image: event.image, region: event.region };
          frames.push(frame);
          animation = animation.then(() => showFrame(frame, id));
        }
      }
    );
    if (data.reviewGuide === undefined)
      throw Error('The updated GPU fitter is starting. Try again shortly.');
    const lines = (data.lines || []).map(incoming);
    await animation;
    checkpoint();
    work = {
      fitVersion: data.reviewFitVersion,
      ran: true,
      lines,
      original: structuredClone(lines),
      reviewGuide: data.reviewGuide,
      unresolved: data.unresolvedLabels,
      registeredFace: data.vectorFaceEvidence?.panel?.length
        ? {
            labels: data.vectorFaceEvidence.panelLabels ?? data.vectorFaceEvidence.applied,
            extraPanels: data.vectorFaceEvidence.extraPanels?.map(ring => ring.map(([x, y]): Pt => [1000 * x, 1000 * y])),
            points: data.vectorFaceEvidence.panel.map(([x, y]) => [1000 * x, 1000 * y]),
          }
        : undefined,
      matched: data.matchedTemplates?.find(t => t.id === data.originalTemplate),
    };
    selected = -1;
    guideOptions();
    persist();
    el('status').textContent = lines.length + ' editable lines.' + unresolvedStatus();
    finished = true;
  } catch (error) {
    el('status').textContent = String(error);
  } finally {
    busy = false;
    run.disabled = false;
    for (const b of el('examples').querySelectorAll('button')) b.disabled = false;
    pickerControls();
    render();
    if (finished) {
      replay.hidden = !frames.length;
      revealDrawing();
    } else stopPlayback();
  }
};

type CustomerPool = Record<string, string[]>;
const category = el<HTMLSelectElement>('customer-category');
const randomPhoto = el<HTMLButtonElement>('random-photo');
const previousPhoto = el<HTMLButtonElement>('previous-photo');
const pickerInfo = el('picker-info');
const drawHistory: string[] = [];
const seenByCategory = new Map<string, Set<string>>();
let customerPool: CustomerPool | undefined;
let loadingCustomer = false;

function pickerControls() {
  const locked = busy || loadingCustomer;
  run.disabled = randomPhoto.disabled = category.disabled = locked;
  previousPhoto.disabled = locked || !drawHistory.length;
}

async function requestCustomer(url: string, options?: RequestInit) {
  const res = await fetch(url, { cache: 'no-store', ...options });
  if (res.status === 403) throw Error('Open your customer review link to load these photos.');
  if (!res.ok) throw Error('Customer photos are unavailable. Try again shortly.');
  return res;
}

function poolForCategory() {
  if (!customerPool) return [];
  return category.value === 'all'
    ? Object.values(customerPool).flat()
    : customerPool[category.value] || [];
}

function showPoolCount() {
  if (customerPool) pickerInfo.textContent = poolForCategory().length + ' customer photos';
}

async function drawCustomer(previous: boolean) {
  if (busy || loadingCustomer) return;
  loadingCustomer = true;
  pickerControls();
  pickerInfo.textContent = 'Loading photo…';
  let predict = false;
  let pendingUrl: string | undefined;
  try {
    customerPool ??= (await (await requestCustomer('/api/customer-review')).json()) as CustomerPool;
    const pool = poolForCategory();
    const seen = seenByCategory.get(category.value) ?? new Set<string>();
    let available = pool.filter(id => !seen.has(id));
    const newCycle = available.length === 0;
    if (newCycle) available = pool;
    if (available.length > 1) available = available.filter(id => 'customer-' + id !== current.id);
    const id = previous
      ? drawHistory.at(-1)
      : available[Math.floor(Math.random() * available.length)];
    const view = Object.keys(customerPool).find(view => customerPool![view]!.includes(id!));
    if (!id || !view) throw Error('No photos available in this category.');
    const response = await requestCustomer('/api/customer-review?id=' + encodeURIComponent(id));
    pendingUrl = URL.createObjectURL(await response.blob());
    const img = new Image();
    img.src = pendingUrl;
    await img.decode();
    if (previous) drawHistory.pop();
    else {
      if (current.id.startsWith('customer-'))
        drawHistory.push(current.id.slice('customer-'.length));
      if (newCycle) seen.clear();
      seen.add(id);
      seenByCategory.set(category.value, seen);
    }
    const viewName =
      Array.from(category.options).find(option => option.value === view)?.text ?? view;
    openExample({
      id: 'customer-' + id,
      name: viewName + ' · Customer photo ' + id.slice(1),
      view,
      src: pendingUrl,
    });
    pendingUrl = undefined;
    showPoolCount();
    predict = !previous && !work.ran;
  } catch (error) {
    pickerInfo.textContent = error instanceof Error ? error.message : 'Could not load this photo.';
  } finally {
    if (pendingUrl) URL.revokeObjectURL(pendingUrl);
    loadingCustomer = false;
    pickerControls();
  }
  if (predict) run.click();
}

category.onchange = showPoolCount;
randomPhoto.onclick = () => void drawCustomer(false);
previousPhoto.onclick = () => void drawCustomer(true);
openExample(studio[0]!);

async function activateCustomerReview(invite: string) {
  loadingCustomer = true;
  pickerControls();
  try {
    await requestCustomer('/api/customer-review', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ invite }),
    });
    customerPool = await (await requestCustomer('/api/customer-review')).json();
    showPoolCount();
  } catch (error) {
    pickerInfo.textContent = error instanceof Error ? error.message : 'Could not open the review.';
  } finally {
    loadingCustomer = false;
    pickerControls();
  }
}
const invite = new URLSearchParams(location.hash.slice(1)).get('customer-review');
if (invite) {
  window.history.replaceState(null, '', location.pathname + location.search);
  void activateCustomerReview(invite);
}
