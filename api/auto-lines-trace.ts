import type { IncomingMessage, ServerResponse } from 'node:http';

export const config = { maxDuration: 150 };

export default async function handler(req: IncomingMessage & { body?: any }, res: ServerResponse) {
  if (
    process.env.VERCEL_ENV !== 'preview' ||
    process.env.VERCEL_GIT_COMMIT_REF !== 'preview/auto-lines-modal'
  ) {
    res.writeHead(404).end();
    return;
  }
  if (req.method !== 'POST') {
    res.writeHead(405).end();
    return;
  }
  const data = typeof req.body === 'string' ? JSON.parse(req.body) : req.body;
  if (
    typeof data?.imageDataUrl !== 'string' ||
    !data.imageDataUrl.startsWith('data:image/') ||
    data.imageDataUrl.length > 5500000
  ) {
    res.writeHead(400).end();
    return;
  }
  const abort = new AbortController();
  res.on('close', () => abort.abort());
  res.writeHead(200, {
    'Content-Type': 'application/x-ndjson',
    'Cache-Control': 'no-store, no-transform',
  });
  function event(data: { stage?: string; error?: string }) {
    if (!res.destroyed && !res.writableEnded) res.write(JSON.stringify(data) + '\n');
  }
  event({ stage: 'Request received · connecting to the GPU' });
  const waiting = setTimeout(() => {
    event({ stage: 'Waiting for the GPU · startup after idle can take over a minute' });
  }, 8000);
  try {
    const reply = await fetch(
      'https://leigh-atkins1--sofapaint-review-trace-review-api.us-east.modal.run/trace',
      {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-API-Key': process.env.SOFA_LINES_API_KEY || '',
        },
        body: JSON.stringify(data),
        signal: abort.signal,
      }
    );
    clearTimeout(waiting);
    if (!reply.ok || !reply.body) {
      event({ error: 'GPU service unavailable (HTTP ' + reply.status + '). Try Auto Lines again.' });
      res.end();
      return;
    }
    const reader = reply.body.getReader();
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      res.write(value);
    }
    res.end();
  } catch {
    event({ error: 'The GPU connection closed before prediction finished. Try Auto Lines again.' });
    res.end();
  } finally {
    clearTimeout(waiting);
  }
}
