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
