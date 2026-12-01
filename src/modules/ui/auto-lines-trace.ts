import type { AutoLinesOptions, LocalPredictResponse, MatchedTemplate } from './local-line-predict';
export interface TraceEvent {
  stage: string;
  image?: string;
  detail?: string;
  region?: [number, number, number, number];
  result?: LocalPredictResponse;
  error?: string;
}
export async function tracePrediction(
  imageDataUrl: string,
  options: AutoLinesOptions,
  onStage: (event: TraceEvent) => void,
  signal?: AbortSignal
) {
  onStage({ stage: 'Sending photo to GPU', image: imageDataUrl });
  const response = await fetch('/api/auto-lines-trace', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ imageDataUrl, ...options }),
    signal,
  });
  if (!response.ok || !response.body)
    throw Error('GPU connection failed (' + response.status + '). Try Auto Lines again.');
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let pending = '',
    result: LocalPredictResponse | undefined;
  while (true) {
    const { value, done } = await reader.read();
    pending += value || '';
    const rows = pending.split('\n');
    pending = rows.pop()!;
    for (const row of rows) {
      if (!row.trim()) continue;
      const event: TraceEvent = JSON.parse(row);
      if (event.error) throw Error(event.error);
      onStage(event);
      if (event.result) result = event.result;
    }
    if (done) break;
  }
  if (!result?.success || !result.svg)
    throw Error('Prediction ended before the paths arrived. Try again.');
  return result;
}
export function guideUrl(t?: MatchedTemplate) {
  if (!t?.path) return '';
  if (/^public\/cw-svgs\/[A-Za-z0-9_-]+\/[A-Za-z0-9_-]+\.svg$/i.test(t.path))
    return '/' + t.path.slice(7);
  if (t.path.startsWith('public/measurement-guides/'))
    return '/api/measurement-guides/file?path=' + encodeURIComponent(t.path);
  return '';
}
export function showStage(host: HTMLElement, event: TraceEvent) {
  const item = document.createElement('div'),
    caption = document.createElement('span');
  caption.textContent = event.detail ? event.stage + ' · ' + event.detail : event.stage;
  item.append(caption);
  if (event.image) {
    const img = new Image();
    img.src = event.image;
    img.alt = event.stage;
    const zoom = document.createElement('button');
    zoom.type = 'button';
    zoom.setAttribute('aria-label', 'Enlarge ' + event.stage);
    zoom.style.cssText = 'border:0;background:none;padding:0;cursor:zoom-in';
    zoom.append(img);
    zoom.onclick = () => {
      const dialog = document.createElement('dialog');
      dialog.setAttribute('aria-label', event.stage);
      const full = new Image();
      full.src = img.src;
      full.alt = img.alt;
      full.style.cssText = 'display:block;max-width:80vw;max-height:75vh;object-fit:contain';
      const close = document.createElement('button');
      close.textContent = 'Close';
      close.onclick = () => dialog.close();
      dialog.append(caption.cloneNode(true), full, close);
      dialog.addEventListener('close', () => dialog.remove(), { once: true });
      document.body.append(dialog);
      dialog.showModal();
    };
    item.append(zoom);
  }
  host.append(item);
  host.scrollLeft = host.scrollWidth;
}
export function editorTrace() {
  let panel = document.querySelector<HTMLDetailsElement>('#autoLinesTrace');
  if (!panel) {
    panel = document.createElement('details');
    panel.id = 'autoLinesTrace';
    panel.style.cssText =
      'position:fixed;right:12px;bottom:52px;z-index:9998;background:white;border:1px solid #bccacc;border-radius:8px;padding:8px;max-width:min(420px,92vw);font:13px system-ui;box-shadow:0 3px 16px #0002';
    panel.innerHTML = '<summary>Auto Lines process</summary><div class="trace-steps"></div>';
    document.body.append(panel);
  }
  panel.open = true;
  const host = panel.querySelector<HTMLElement>('.trace-steps')!;
  host.replaceChildren();
  return (e: TraceEvent) => showStage(host, e);
}
