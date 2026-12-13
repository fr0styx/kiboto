import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { api } from '../api.js';
import * as toast from '../toast.js';
import { renderActivityLog } from '../components/activity-log.js';
import { renderMyActivity } from '../components/my-activity.js';
import { lossLines, renderActivitySettings } from '../components/activity-settings.js';

const NOW = 1_796_400_000; // a fixed moment in December 2026

afterEach(() => {
  vi.restoreAllMocks();
  document.body.innerHTML = '';
});
beforeEach(() => {
  /** @type {any} */ (globalThis).kibotoUser = null;
});

const settings = {
  syslog: { enabled: false, host: '', port: 514, transport: 'udp', categories: [], status: { dropped: 0 } },
  alerts: {},
  alert_kinds: [],
  record: { lost: 0, dropped_early: 0, rows: 10, cap: 1000000 },
  files: { not_recorded: 0, dropped_early: 0, rows: 0, cap: 2000000 },
};

describe('Activity settings: what went missing', () => {
  it('says nothing while nothing is missing', async () => {
    expect(lossLines(settings)).toEqual([]);
    expect(lossLines(undefined)).toEqual([]);
    const host = document.createElement('div');
    vi.spyOn(api, 'get').mockResolvedValue(settings);
    await renderActivitySettings(host);
    expect(host.querySelector('.actlog-losses')).toBeNull();
  });

  it('names each kind of loss plainly when there is one', async () => {
    const lossy = {
      ...settings,
      syslog: { ...settings.syslog, status: { dropped: 4 } },
      record: { ...settings.record, lost: 2, dropped_early: 3 },
      files: { ...settings.files, not_recorded: 5, dropped_early: 6 },
    };
    const lines = lossLines(lossy);
    expect(lines).toHaveLength(5);
    expect(lines[0]).toContain("2 changes weren't recorded");
    expect(lines[1]).toContain('The 3 oldest changes');
    expect(lines[2]).toContain('5 file changes over SMB or WebDAV');
    expect(lines[3]).toContain('The 6 oldest file entries');
    expect(lines[4]).toContain("4 entries didn't reach the syslog server");
    const host = document.createElement('div');
    vi.spyOn(api, 'get').mockResolvedValue(lossy);
    await renderActivitySettings(host);
    const box = host.querySelector('.actlog-losses');
    expect(box?.getAttribute('role')).toBe('status');
    expect(box?.querySelectorAll('li')).toHaveLength(5);
    expect(box?.querySelector('.kb-title')?.textContent).toBe('Missing entries');
  });
});

describe('My activity opened again and again', () => {
  it('asks once per chip click and signs out once, however often it was drawn', async () => {
    document.body.innerHTML = '<button id="btn-revoke-all-sessions"></button><div id="m"></div>';
    const revoke = vi.fn();
    document.getElementById('btn-revoke-all-sessions')?.addEventListener('click', revoke);
    const two = [
      { session_id_hash: 'a'.repeat(64), user_agent: 'Firefox/1 (X11; Linux)', is_current: true },
      { session_id_hash: 'b'.repeat(64), user_agent: 'Safari/1 (iPhone)', last_active_at: 1 },
    ];
    const get = vi.spyOn(api, 'get').mockResolvedValue({ items: [], next: null, sessions: two });
    const del = vi.spyOn(api, 'delete').mockResolvedValue({});
    const asks = vi.spyOn(toast, 'showDangerConfirm').mockImplementation((_t, _m, ok) => {
      ok();
      return /** @type {any} */ (undefined);
    });
    vi.spyOn(toast, 'showToast').mockImplementation(() => /** @type {any} */ (undefined));
    const host = /** @type {HTMLElement} */ (document.getElementById('m'));
    for (let i = 0; i < 3; i++) await renderMyActivity(host);
    get.mockClear();
    const lists = () => get.mock.calls.filter(([u]) => String(u).startsWith('/api/activity/mine?'));
    /** @type {HTMLElement} */ (host.querySelector('[data-cat="signins"]')).click();
    await vi.waitFor(() => expect(lists()).toHaveLength(1));
    expect(String(lists()[0][0])).toContain('category=signins');
    const others = await vi.waitFor(() => {
      const b = host.querySelector('.actlog-devices [data-signout-others]');
      if (!b) throw new Error('no devices yet');
      return /** @type {HTMLElement} */ (b);
    });
    expect(host.querySelectorAll('[data-signout-others]')).toHaveLength(1);
    others.click();
    await vi.waitFor(() => expect(del).toHaveBeenCalledTimes(1));
    expect(asks).toHaveBeenCalledTimes(1);
    expect(del).toHaveBeenCalledWith('/api/auth/sessions');
    expect(revoke).not.toHaveBeenCalled();
  });
});

describe('Saving the activity past the row limit', () => {
  it('tells the page when the file holds the newest entries only', async () => {
    const host = document.createElement('div');
    vi.spyOn(api, 'get').mockResolvedValue({ items: [], next: null });
    const headers = new Headers({ 'x-kiboto-truncated': '20000' });
    vi.spyOn(api, 'downloadBlob').mockImplementation(async (_url, name, opts) => {
      opts?.onHeaders?.(headers);
      return name;
    });
    const shown = vi.spyOn(toast, 'showToast').mockImplementation(() => /** @type {any} */ (undefined));
    await renderActivityLog(host, { now: () => NOW });
    const save = /** @type {HTMLButtonElement} */ (
      [...host.querySelectorAll('button')].find((b) => b.textContent === 'Save as CSV')
    );
    save.click();
    await vi.waitFor(() => expect(shown).toHaveBeenCalledTimes(1));
    expect(shown.mock.calls[0][0]).toContain('Saved the newest 20000 entries only');
    expect(shown.mock.calls[0][1]).toBe('warn');
    headers.delete('x-kiboto-truncated');
    save.click();
    await vi.waitFor(() => expect(api.downloadBlob).toHaveBeenCalledTimes(2));
    expect(shown).toHaveBeenCalledTimes(1); // all of it saved: nothing to say
  });

  it('downloadBlob hands the response headers over before saving', async () => {
    const res = new Response('a,b', { status: 200, headers: { 'x-kiboto-truncated': '20000' } });
    vi.spyOn(window, 'fetch').mockResolvedValue(res);
    window.URL.createObjectURL = vi.fn().mockReturnValue('blob:x');
    window.URL.revokeObjectURL = vi.fn();
    const clicked = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    const seen = [];
    const name = await api.downloadBlob('/api/activity/export?format=csv', 'a.csv', {
      onHeaders: (h) => seen.push(h.get('x-kiboto-truncated')),
    });
    expect(name).toBe('a.csv');
    expect(seen).toEqual(['20000']);
    expect(clicked).toHaveBeenCalledTimes(1);
    const init = /** @type {any} */ (window.fetch).mock.calls[0][1];
    expect(init.onHeaders).toBeUndefined(); // not handed to fetch
  });
});
