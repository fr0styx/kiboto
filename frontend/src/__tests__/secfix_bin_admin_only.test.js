import { describe, it, expect, vi } from 'vitest';

vi.mock('../i18n.js', async (orig) => ({ ...(await orig()), getLanguage: () => 'de' }));

import { explain } from '../error-text.js';

describe('a family member deleting from a shared bin for good (Files audit)', () => {
  it('is told in their language who can, and what they can still do', () => {
    const msg = explain('Only an administrator can …', 'bin_admin_only', { code: 403 });
    expect(msg).toContain('Only an administrator');
    expect(msg).toContain('restore');
    expect(msg).not.toBe(explain('x', 'forbidden', { code: 403 }));
  });
});

describe('turning on HTTPS at home without accepting the agreement (Settings audit)', () => {
  it('says what is missing and what to do', () => {
    const msg = explain('send accept_terms true', 'terms_not_accepted', { code: 400 });
    expect(msg).toContain('Subscriber Agreement');
    expect(msg).not.toContain('accept_terms');
  });
});
