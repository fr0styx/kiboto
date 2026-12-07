// OS10-UI-14: the Updates card in General -> About and the "also the server's zone" box are for administrators.
// The server refuses everyone else (the update watch needs system:config, installing system:power): a kid or a share
// user saw the controls, and Search listed them. Marked data-admin-only, they are hidden and Search leaves them out.
import { describe, it, expect } from 'vitest';
import { extractSettingsIndex, readManagementHtml } from '../../scripts/settings-index-build.mjs';
import { hideAdminOnly } from '../admin-only.js';

describe('update controls are for administrators', () => {
  const page = readManagementHtml();

  it('Search marks every update entry and the server zone box admin-only', () => {
    const { entries } = extractSettingsIndex(page);
    const of = (key) => entries.filter((e) => e[1] === key);
    for (const key of [
      'updates.title',
      'updates.daily',
      'updates.check_btn',
      'updates.btn_install_now',
      'tz.apply_server',
    ]) {
      expect(of(key).length, key).toBeGreaterThan(0);
      for (const e of of(key)) expect(e[7] & 1, key).toBe(1);
    }
  });

  it('a kid does not see the card', () => {
    document.body.innerHTML = page;
    const card = document.getElementById('update-daily-toggle').closest('.drawer-card');
    expect(card.hidden).toBe(false);
    expect(hideAdminOnly(document, { username: 'sam', scopes: ['files:read'] })).toBe(true);
    expect(card.hidden).toBe(true);
    expect(document.getElementById('tz-server-row').hidden).toBe(true);
    document.body.innerHTML = '';
  });
});
