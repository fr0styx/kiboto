/**
 * ADR 0025 step 2: an /api address the browser loads by itself (a picture's or a film's src, a link,
 * a new tab, an EventSource, a CSS background) carries no header, so it must be signed with the
 * page key (signedUrl in signed-url.js) or the server refuses it. This guard fails when a line puts a raw
 * /api address into such a place. Addresses that need no session are listed in PUBLIC.
 */
import { describe, it, expect } from 'vitest';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, relative, resolve } from 'node:path';

const SRC = resolve(__dirname, '..');
// where the browser loads an address by itself
const SINK =
  /\b(?:src|href|poster|data-img-fallback)=|\.(?:src|href|poster)\s*=[^=]|new EventSource\(|window\.open\(|new Audio\(|url\(|backgroundImage|background-image|setAttribute\(\s*['"](?:src|href|poster)/;
const API = /\/api\/[\w$-]/;
// what answers without Kiboto's session (backend/auth.py is_public_path) or is only shown as text
const PUBLIC = [
  '/api/wallpapers/download/',
  '/api/auth/oidc/login',
  '/api/remotes/oauth/mobile-page',
  '/api/cast/media/',
  '/api/fs/shared/',
  '/api/shared/',
  '/api/invite/',
  '/api/health',
];

function files(dir) {
  return readdirSync(dir).flatMap((name) => {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) return name === '__tests__' || name === 'locales' ? [] : files(p);
    return name.endsWith('.js') ? [p] : [];
  });
}

/** Lines that put a raw /api address where the browser loads it by itself. */
export function rawApiUrls(text) {
  return text
    .split('\n')
    .map((line, i) => [i + 1, line])
    .filter(([, line]) => {
      const code = line.trim();
      if (code.startsWith('//') || code.startsWith('*') || code.startsWith('/*')) return false;
      if (!SINK.test(line) || !API.test(line) || line.includes('signedUrl(')) return false;
      return !PUBLIC.some((p) => line.includes(p));
    });
}

describe('raw /api addresses the browser loads by itself (ADR 0025)', () => {
  it('the guard sees the kinds of place it is meant to', () => {
    const bad = [
      'img.src = `/api/fs/download?path=${p}`;',
      'html`<img src="/api/media/thumbnail/${id}">`',
      "a.href = '/api/fs/download?path=x';",
      "new EventSource('/api/fs/transfers/stream');",
      "window.open(`/api/fs/download?path=${p}`, '_blank');",
      's.setProperty(\'background-image\', `url("/api/media/thumbnail/${id}")`);',
    ];
    for (const line of bad) expect(rawApiUrls(line), line).toHaveLength(1);
    const fine = [
      'img.src = signedUrl(`/api/fs/download?path=${p}`);',
      "const res = await api.get('/api/fs/labels');",
      "win.location.href = '/api/auth/oidc/login';",
      '// img.src = `/api/fs/download`',
      "if (a.src === b) return '/api/x';".replace('/api/x', 'x'),
    ];
    for (const line of fine) expect(rawApiUrls(line), line).toEqual([]);
  });

  it('no page puts one in markup, a link, a new tab, a live stream or a background', () => {
    const found = files(SRC).flatMap((p) =>
      rawApiUrls(readFileSync(p, 'utf8')).map(([n, line]) => `${relative(SRC, p)}:${n}: ${line.trim()}`)
    );
    expect(found, 'Wrap the address in signedUrl() from signed-url.js (ADR 0025):\n' + found.join('\n')).toEqual([]);
  });
});
