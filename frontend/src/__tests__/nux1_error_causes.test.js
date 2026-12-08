import { describe, it, expect, vi } from 'vitest';

vi.mock('../i18n.js', async (orig) => ({ ...(await orig()), getLanguage: () => 'de' }));

import { explain } from '../error-text.js';

describe('errors say their real cause in every language (NUX-1)', () => {
  it('a wrong folder password is not a name clash', () => {
    const msg = explain('That password is wrong.', 'wrong_password', { code: 409 });
    expect(msg).not.toMatch(/another name|andere/i);
  });

  it('each new slug has its own sentence', () => {
    for (const slug of ['wrong_password', 'folder_busy', 'already_running', 'not_ready']) {
      expect(explain('x', slug, { code: 409 })).not.toBe(explain('x', 'conflict', { code: 409 }));
    }
  });
});

describe('a full disk or quota is said as such (OS9-UI-8)', () => {
  it('is not a server failure, and says what to do', () => {
    const failure = explain('x', 'internal_error', { code: 500 });
    for (const slug of ['over_quota', 'disk_full', 'insufficient_storage', 'gone', 'bad_gateway', 'passkey_failed']) {
      const code = { gone: 410, bad_gateway: 502, passkey_failed: 400 }[slug] || 507;
      expect(explain('x', slug, { code })).not.toBe(failure);
    }
    expect(explain('x', 'over_quota', { code: 507 })).toContain('more space');
    expect(explain('x', 'disk_full', { code: 507 })).not.toBe(explain('x', 'over_quota', { code: 507 }));
  });
});

describe('every slug the server sends has its own words (OS9-UI-18)', () => {
  it('none falls back to the sentence picked by the status code', async () => {
    const { readFileSync } = await import('node:fs');
    const { resolve } = await import('node:path');
    const src = readFileSync(resolve(__dirname, '..', 'error-text.js'), 'utf8');
    const block = src.slice(src.indexOf('const MESSAGES = {'), src.indexOf('\n};', src.indexOf('const MESSAGES = {')));
    const slugs = [...block.matchAll(/^\s+(\w+): \(\) =>/gm)].map((m) => m[1]);
    expect(slugs).toContain('watch_role');
    const byStatus = explain('x', 'no_such_slug', { code: 409 });
    for (const slug of slugs) expect(explain('x', slug, { code: 409 }), slug).not.toBe(byStatus);
    expect(explain('x', 'too_many_uploads', { code: 429 })).toContain('uploads');
  });
});

describe('a pool take-in whose mount failed says so', () => {
  it('names the failed mount, not a sentence picked by the status code', () => {
    const msg = explain('mount failed', 'pool_mount_failed', { code: 422 });
    expect(msg).not.toBe(explain('mount failed', 'no_such_slug', { code: 422 }));
    expect(msg).toMatch(/eingebunden|mounted/);
  });
});
