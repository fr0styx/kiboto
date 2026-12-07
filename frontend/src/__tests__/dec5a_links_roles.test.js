import { describe, it, expect } from 'vitest';
import { canMakeLinks } from '../components/fm-view-prefs.js';
import { makerLine } from '../components/shared-links.js';

describe('links for outsiders and roles', () => {
  it('kids and guests make no links; others, and an account not known yet, may', () => {
    expect(canMakeLinks({ role_id: 'kid' })).toBe(false);
    expect(canMakeLinks({ user: { role_id: 'guest' } })).toBe(false);
    expect(canMakeLinks({ role_id: 'share_user' })).toBe(true);
    expect(canMakeLinks(null)).toBe(true);
  });

  it("an administrator's list says why a kid's link stopped", () => {
    const line = makerLine({ created_by: 'lea', maker_may_not_share: true }, 'admin');
    expect(line).toContain('lea');
    expect(line).toContain('no longer works');
    expect(makerLine({ created_by: 'ann' }, 'admin')).toBe('Made by ann');
  });
});
