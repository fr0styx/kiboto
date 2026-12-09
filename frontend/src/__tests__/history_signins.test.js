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

  it('Sign-ins and Files lead to the Activity app, already filtered; History keeps its own list', async () => {
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['*'] };
    document.body.innerHTML = '<div><div id="events-list"></div></div>';
    vi.spyOn(api, 'get').mockResolvedValue({ items: [], next: null });
    renderEventLog([{ id: 1, ts: now, level: 'info', title: 'x', message: 'y' }]);
    const link = /** @type {HTMLElement} */ (document.querySelector('[data-open-activity="signins"]'));
    await vi.waitFor(() => expect(link.hidden).toBe(false));
    expect(link.classList.contains('history-chip')).toBe(false); // not a filter of History
    link.click();
    const win = await vi.waitFor(() => {
      const w = document.getElementById('activity-window');
      if (!w) throw new Error('not open yet');
      return w;
    });
    expect(win.dataset.view).toBe('all');
    await vi.waitFor(() =>
      expect(vi.mocked(api.get).mock.calls.some(([u]) => String(u).includes('category=signins'))).toBe(true)
    );
    expect(document.getElementById('events-list')?.textContent).toContain('x');
    win.remove();
  });

  it('a Storage admin gets Files but not Sign-ins; a family member neither', async () => {
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['storage:*', 'activity:files'] };
    document.body.innerHTML = '<div><div id="events-list"></div></div>';
    renderEventLog([{ id: 1, ts: now, level: 'info', title: 'x', message: 'y' }]);
    const files = /** @type {HTMLElement} */ (document.querySelector('[data-open-activity="files"]'));
    await vi.waitFor(() => expect(files.hidden).toBe(false));
    expect(/** @type {HTMLElement} */ (document.querySelector('[data-open-activity="signins"]')).hidden).toBe(true);
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['shares:read'] };
    document.body.innerHTML = '<div><div id="events-list"></div></div>';
    renderEventLog([{ id: 2, ts: now, level: 'info', title: 'x', message: 'y' }]);
    await new Promise((r) => setTimeout(r, 20));
    expect(/** @type {HTMLElement} */ (document.querySelector('[data-open-activity="files"]')).hidden).toBe(true);
  });
});
