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
};
type Work = {
  lines: Line[];
  original: Line[];
  matched?: MatchedTemplate;
  ran: boolean;
  reviewGuide?: string | null;
  unresolved?: string[];
};
const references: Record<string, [string, string]> = {
  'square-front': ['Square-arm front', '/auto-lines-examples/square-front.svg'],
  'rolled-front': ['Rolled-arm front', '/auto-lines-examples/rolled-front.svg'],
  'square-side': ['Square-arm high back · side', '/auto-lines-examples/square-side.svg'],
  'square-back': ['Back panel', '/auto-lines-examples/square-back.svg'],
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
const svg = document.querySelector<SVGSVGElement>('#ink')!,
  ns = svg.namespaceURI;
const photo = el<HTMLImageElement>('photo'),
  guideSelect = el<HTMLSelectElement>('guides');
const run = el<HTMLButtonElement>('run'),
  remove = el<HTMLButtonElement>('remove'),
  undo = el<HTMLButtonElement>('undo'),
  download = el<HTMLButtonElement>('download');
let current = 0,
  selected = -1,
  busy = false,
  work: Work,
  history: Work[] = [];
const key = () => 'sofapaint.review.v1.' + examples[current]![0];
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
function render() {
  svg.replaceChildren();
  el('labels').replaceChildren();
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
          : examples[current]![3]!;
  const viewer = el('guide');
  viewer.replaceChildren();
  if (!url) {
    viewer.textContent = 'No guide file was returned.';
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
  guideSelect.replaceChildren(new Option('Example SVG', 'example'));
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
function openExample(i: number) {
  if (busy) return;
  stopPlayback();
  frames = [];
  replay.hidden = true;
  current = i;
  history = [];
  selected = -1;
  work = { lines: [], original: [], ran: false };
  try {
    const saved = JSON.parse(localStorage.getItem(key()) || 'null');
    if (saved && Array.isArray(saved.lines) && Array.isArray(saved.original)) work = saved;
  } catch {}
  const [id, name] = examples[i]!;
  photo.src = '/auto-lines-examples/' + id + '.webp';
  photo.alt = name!;
  el('name').textContent = name!;
  el('stages').replaceChildren();
  el('status').textContent = !work.ran
    ? 'Ready'
    : work.reviewGuide === undefined
      ? 'Earlier drawing restored. Run Auto Lines to try the updated fit.'
      : 'Restored your drawing.' + unresolvedStatus();
  Array.from(el('examples').children).forEach((b, j) =>
    b.setAttribute('aria-pressed', String(i === j))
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
  btn.onclick = () => openExample(i);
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
            example: examples[current]![0],
            view: examples[current]![2],
            reference: examples[current]![3],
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
  a.download = examples[current]![0] + '-corrections.json';
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
};
run.onclick = async () => {
  if (
    busy ||
    (work.ran && !confirm('Replace this drawing with a fresh prediction? You can undo this.'))
  )
    return;
  busy = true;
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
      { viewOverride: examples[current]![2], fitReviewGuide: true },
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
      ran: true,
      lines,
      original: structuredClone(lines),
      reviewGuide: data.reviewGuide,
      unresolved: data.unresolvedLabels,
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
    render();
    if (finished) {
      replay.hidden = !frames.length;
      revealDrawing();
    } else stopPlayback();
  }
};
openExample(0);
