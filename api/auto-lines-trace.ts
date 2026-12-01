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
    if (!reply.ok || !reply.body) {
      res.writeHead(502).end('Prediction service unavailable');
      return;
    }
    res.writeHead(200, {
      'Content-Type': 'application/x-ndjson',
      'Cache-Control': 'no-store, no-transform',
    });
    const reader = reply.body.getReader();
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      res.write(value);
    }
    res.end();
  } catch {
    if (!res.headersSent) res.writeHead(502);
    res.end();
  }
}
