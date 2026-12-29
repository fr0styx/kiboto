/** The bell and a restart at night: told beforehand with "Don't restart tonight", and how it ended. */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', async (orig) => {
  const api = {
    get: vi.fn(async () => {
      throw new Error('not here');
    }),
    put: vi.fn(async () => ({})),
    post: vi.fn(async () => ({})),
  };
  return { ...(await orig()), api, default: api };
});
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showDangerConfirm: vi.fn() }));

const { api } = await import('../api.js');
const { showToast } = await import('../toast.js');
const { state } = await import('../state.js');
const bell = await import('../components/dock/notifications.js');

const w = /** @type {any} */ (globalThis);
const flush = () => new Promise((r) => setTimeout(r, 0));
const $ = (sel) => /** @type {HTMLButtonElement} */ (document.querySelector(sel));
const now = new Date(2026, 11, 28, 20, 0).getTime() / 1000;
const night = (id, key, level) => ({
  id,
  ts: now - 60 * id,
  level,
  kind: `update_night_${key}`,
  link: 'settings',
  group: key.padEnd(16, 'x'),
  title: key,
  message: 'words',
  details: { alert: 'update', ...(level === 'warning' ? {} : { bell: true }) },
});
const PLANNED = night(1, 'planned', 'warning');

async function open(events, scopes = ['*']) {
  w.kibotoUser = { username: 'sam', scopes, preferences: {} };
  state.latestStats = { events };
  bell.resetCheckedEventsState();
  document.body.innerHTML = `<button class="dock-notif-btn"></button>
    <div id="notif-center-panel" style="display:none"><div id="notif-center-list"></div></div>`;
  w.toggleNotificationCenter();
  await vi.waitFor(() => expect($('#notif-center-list').childElementCount).toBeGreaterThan(0));
  await flush();
}
const labels = () => [...document.querySelectorAll('.ncx-card .ncx-btn')].map((b) => b.textContent.trim());

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(now * 1000);
  api.post.mockReset().mockResolvedValue({});
  showToast.mockReset();
  w.openManagementSection = vi.fn();
});
afterEach(() => vi.useRealTimers());

describe('a restart planned for the night', () => {
  it('can be called off in the bell, and the card goes', async () => {
    await open([PLANNED]);
    expect(labels()).toEqual(['Don’t restart tonight', 'Open Updates']);
    api.post.mockRejectedValueOnce(new Error('No answer'));
    $('[data-ncx-act="night-off"]').click();
    await vi.waitFor(() => expect(showToast).toHaveBeenLastCalledWith('No answer', 'error'));
    expect($('[data-ncx-act="night-off"]').hasAttribute('aria-disabled')).toBe(false);
    const told = vi.fn();
    document.addEventListener('kiboto:night-restart', told, { once: true });
    $('[data-ncx-act="night-off"]').focus();
    $('[data-ncx-act="night-off"]').click();
    $('[data-ncx-act="night-off"]').click(); // once is enough
    expect(document.activeElement).toBe($('[data-ncx-act="night-off"]')); // it keeps the focus meanwhile
    await vi.waitFor(() => expect($('.ncx-card')).toBeNull());
    expect(api.post).toHaveBeenCalledTimes(2);
    expect(told).toHaveBeenCalledTimes(1); // an open Updates page draws its card again
    expect(document.activeElement).toBe($('#notif-center-panel')); // as after "Mark read"
    expect(api.post).toHaveBeenLastCalledWith('/api/system/night-restart', { tonight: false });
    // the server makes the entry of a plan that is over plain information: gone here as well, not "Earlier"
    expect(bell.bellEvents([{ ...PLANNED, level: 'info' }], [])).toEqual([]);
  });

  it('only by who may restart this machine; Updates opens for everyone who sees it', async () => {
    await open([PLANNED], ['system:config']);
    expect(labels()).toEqual(['Open Updates', 'Mark read']);
    $('[data-ncx-act="open"]').click();
    expect(w.openManagementSection).toHaveBeenCalledWith('settings/system/updates');
  });

  it('that did not happen is a card; one that did only stands under its app', async () => {
    const done = night(2, 'ok', 'success');
    await open([night(1, 'not', 'warning'), done]);
    expect(labels()).toEqual(['Open Updates', 'Mark read']);
    expect(document.querySelectorAll('.ncx-card')).toHaveLength(1);
    expect($('.ncx-grp').textContent).toContain('ok');
    expect(bell.unreadCount()).toBe(1);
    // an entry like it that the server did not mark stays in the log alone
    expect(bell.bellEvents([{ ...done, details: {} }], [])).toEqual([]);
  });
});
