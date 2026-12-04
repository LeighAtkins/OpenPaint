import { createHmac, timingSafeEqual } from 'node:crypto';
import type { IncomingMessage, ServerResponse } from 'node:http';
import { createClient } from '@supabase/supabase-js';

// Only these de-identified, visually reviewed validation images are available.
const pool: Record<string, string[]> = {
  front_standard: [
    'c0007',
    'c0009',
    'c0016',
    'c0017',
    'c0030',
    'c0041',
    'c0044',
    'c0051',
    'c0063',
    'c0076',
    'c0085',
    'c0162',
    'c0224',
    'c0366',
    'c0418',
    'c0527',
    'c0752',
    'c0989',
  ],
  side: [
    'c0050',
    'c0106',
    'c0107',
    'c0115',
    'c0119',
    'c0151',
    'c0167',
    'c0173',
    'c0181',
    'c0196',
    'c0221',
    'c0417',
    'c0513',
    'c0588',
    'c0753',
    'c1162',
  ],
  back: [
    'c0300',
    'c0311',
    'c0386',
    'c0393',
    'c0559',
    'c0583',
    'c0595',
    'c0633',
    'c0677',
    'c0695',
    'c0749',
    'c0754',
    'c0770',
    'c0797',
    'c0846',
  ],
  cushion: [
    'c0228',
    'c0289',
    'c0299',
    'c0339',
    'c0351',
    'c0424',
    'c0426',
    'c0447',
    'c0459',
    'c0460',
    'c0478',
    'c0535',
    'c0536',
    'c0537',
    'c0538',
    'c0539',
    'c0557',
    'c0560',
    'c0561',
    'c0568',
    'c0594',
    'c0596',
    'c0600',
    'c0601',
    'c0613',
    'c0621',
    'c0634',
    'c0645',
    'c0664',
    'c0665',
    'c0732',
    'c0733',
    'c0750',
    'c0864',
    'c0868',
    'c0869',
    'c0930',
    'c0931',
    'c1000',
  ],
};
const ids = new Set(Object.values(pool).flat());
const cookie = '__Host-sofapaint-review';

function matches(value: string, expected: string) {
  const a = Buffer.from(value);
  const b = Buffer.from(expected);
  return a.length === b.length && timingSafeEqual(a, b);
}

export default async function handler(
  req: IncomingMessage & { body?: { invite?: string } },
  res: ServerResponse
) {
  res.setHeader('Cache-Control', 'private, no-store');
  res.setHeader('Vary', 'Cookie');
  res.setHeader('X-Content-Type-Options', 'nosniff');
  const key = process.env.SOFA_LINES_API_KEY?.trim();
  if (
    !key ||
    process.env.VERCEL_ENV !== 'preview' ||
    process.env.VERCEL_GIT_COMMIT_REF !== 'preview/auto-lines-modal'
  ) {
    res.writeHead(404).end();
    return;
  }
  const sign = (scope: string) =>
    createHmac('sha256', key)
      .update('sofapaint/customer-review/v1/' + scope)
      .digest('base64url');
  if (req.method === 'POST') {
    if (typeof req.body?.invite !== 'string' || !matches(req.body.invite, sign('invite'))) {
      res.writeHead(403).end();
      return;
    }
    res.setHeader(
      'Set-Cookie',
      cookie +
        '=' +
        sign('session') +
        '; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=2592000'
    );
    res.writeHead(204).end();
    return;
  }
  if (req.method !== 'GET') {
    res.writeHead(405, { Allow: 'GET, POST' }).end();
    return;
  }
  const token =
    req.headers.cookie
      ?.split(';')
      .map(c => c.trim())
      .find(c => c.startsWith(cookie + '='))
      ?.slice(cookie.length + 1) || '';
  if (!matches(token, sign('session'))) {
    res.writeHead(403).end();
    return;
  }
  const id = new URL(req.url || '/', 'https://preview.invalid').searchParams.get('id');
  if (id === null) {
    res.writeHead(200, { 'Content-Type': 'application/json' }).end(JSON.stringify(pool));
    return;
  }
  if (!ids.has(id)) {
    res.writeHead(404).end();
    return;
  }
  const url = process.env.SUPABASE_URL || process.env.VITE_SUPABASE_URL;
  const role = process.env.SUPABASE_SERVICE_ROLE_KEY;
  if (!url || !role) {
    res.writeHead(503).end();
    return;
  }
  try {
    const c = createClient(url, role, { auth: { persistSession: false, autoRefreshToken: false } });
    const { data, error } = await c.storage
      .from('autolines-customer-review')
      .download('v1/' + id + '.webp');
    if (error || !data) {
      res.writeHead(502).end();
      return;
    }
    res.writeHead(200, { 'Content-Type': 'image/webp' }).end(Buffer.from(await data.arrayBuffer()));
  } catch {
    res.writeHead(502).end();
  }
}
