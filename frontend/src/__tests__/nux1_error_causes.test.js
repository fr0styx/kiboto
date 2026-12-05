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
