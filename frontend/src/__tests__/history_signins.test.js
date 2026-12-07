import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { api } from '../api.js';
import { maySeeSignins, signinSentence } from '../components/history-signins.js';
import { renderEventLog } from '../components/events.js';

afterEach(() => vi.restoreAllMocks());
beforeEach(() => {
  /** @type {any} */ (globalThis).kibotoUser = null;
});

const now = Math.floor(Date.now() / 1000);

describe('History -> Sign-ins (Activity report section 4, row 5)', () => {
  it('only for people who may read the security log', () => {
    expect(maySeeSignins({ scopes: ['*'] })).toBe(true);
    expect(maySeeSignins({ user: { scopes: ['audit:read'] } })).toBe(true);
    expect(maySeeSignins({ scopes: ['files:read'] })).toBe(false);
    expect(maySeeSignins(null)).toBe(false);
  });

  it('writes each entry as a sentence', () => {
    expect(signinSentence({ event_type: 'auth.login.success', actor_username: 'anna' })).toBe('anna signed in');
    expect(signinSentence({ event_type: 'auth.lockout', actor_ip: '192.168.1.9' })).toBe(
      '192.168.1.9 was blocked after failed sign-ins'
    );
    expect(signinSentence({ event_type: 'auth.login.failure' })).toBe('A sign-in as Someone failed');
    expect(signinSentence({ event_type: 'odd.thing', actor_username: 'ben' })).toBe('odd.thing (ben)');
    expect(signinSentence({ event_type: 'smb.login.failure', actor_username: 'ana', details: { count: 20 } })).toBe(
      'File sharing: 20 failed sign-ins as ana'
    );
    expect(signinSentence({ event_type: 'smb.login.failure', actor_username: 'ana' })).toBe(
      'File sharing: 1 failed sign-in as ana'
    );
  });

  it('every kind of entry reads as a sentence, families and confirmed actions too (OS9-UI-23f)', () => {
    expect(signinSentence({ event_type: 'auth.session.locked', actor_username: 'anna' })).toBe(
      'anna locked the desktop'
    );
    expect(signinSentence({ event_type: 'storage.zfs_trim', actor_username: 'ben' })).toBe(
      'ben started TRIM on a pool'
    );
    expect(signinSentence({ event_type: 'storage.spare_copy_on', actor_username: 'ben' })).toBe(
      'ben made a storage change'
    );
    expect(signinSentence({ event_type: 'auth.passkey.register_failed', actor_username: 'kim' })).toBe(
      'A passkey step failed for kim'
    );
    expect(signinSentence({ event_type: 'confirm.no.such.action', actor_username: 'kim' })).toBe(
      'kim confirmed a change'
    );
    expect(signinSentence({ event_type: 'confirm.users.delete', actor_username: 'kim' })).toBe(
      'kim confirmed: Delete the account'
    );
    expect(signinSentence({ event_type: 'redfish.enabled' })).toBe('Someone turned on Redfish management');
    expect(signinSentence({ event_type: 'container.terminal.allowed', actor_username: 'kim' })).toBe(
      "kim opened a root terminal in an app, with an administrator's password"
    );
  });

  it('the chip shows for an administrator and switches History to the Activity timeline of sign-ins', async () => {
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['*'] };
    document.body.innerHTML = '<div><div id="events-list"></div></div>';
    renderEventLog([{ id: 1, ts: now, level: 'info', title: 'x', message: 'y' }]);
    const chip = /** @type {HTMLElement} */ (document.querySelector('[data-filter="signins"]'));
    await vi.waitFor(() => expect(chip.hidden).toBe(false));
    const get = vi.spyOn(api, 'get').mockResolvedValue({
      items: [
        {
          key: 's:1',
          source: 'security',
          id: 1,
          ts: now,
          kind: 'auth.logout',
          person: 'anna',
          category: 'signins',
          trigger: 'person',
          result: 'ok',
        },
      ],
      next: null,
    });
    chip.click();
    await vi.waitFor(() => expect(document.getElementById('events-list')?.textContent).toContain('anna signed out'));
    expect(String(get.mock.calls.at(-1)?.[0])).toContain('category=signins');
    renderEventLog([{ id: 2, ts: now, level: 'info', title: 'new', message: 'z' }]); // stays on the sign-ins
    expect(document.getElementById('events-list')?.textContent).toContain('anna signed out');
    /** @type {HTMLElement} */ (document.querySelector('[data-filter="all"]')).click();
    expect(document.getElementById('events-list')?.textContent).toContain('new');
  });

  it('Files shows the same timeline of file activity, for the same people', async () => {
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['audit:read'] };
    document.body.innerHTML = '<div><div id="events-list"></div></div>';
    renderEventLog([{ id: 1, ts: now, level: 'info', title: 'x', message: 'y' }]);
    const chip = /** @type {HTMLElement} */ (document.querySelector('[data-filter="files"]'));
    await vi.waitFor(() => expect(chip.hidden).toBe(false));
    const get = vi.spyOn(api, 'get').mockResolvedValue({ items: [], next: null });
    chip.click();
    await vi.waitFor(() =>
      expect(document.getElementById('events-list')?.textContent).toContain('Nothing in this period matches.')
    );
    expect(String(get.mock.calls.at(-1)?.[0])).toContain('category=files');
    expect(/** @type {HTMLElement} */ (document.querySelector('.history-search')).hidden).toBe(true);
  });
});
