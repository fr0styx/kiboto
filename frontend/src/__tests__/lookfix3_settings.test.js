// lookfix-3: Settings drawn to their boards. Signed-in browsers as rows, a missing app without a switch,
// plain confirm questions, the page heads' "Settings" and the script's sheet beside the list.
import { describe, it, expect, vi, beforeEach } from 'vitest';

const reply = (status, body) => ({
  status,
  ok: status < 300,
  json: async () => body,
  clone: () => reply(status, body),
});
const fetched = [];
let sessions = [];
vi.mock('../api.js', async (importOriginal) => {
  const real = /** @type {any} */ (await importOriginal());
  return {
    ...real,
    apiFetch: vi.fn(async (url, options = {}) => {
      fetched.push([url, options.method || 'GET']);
      if (url === '/api/auth/sessions') return sessions === null ? reply(500, {}) : reply(200, { sessions });
      return reply(200, {});
    }),
  };
});

const users = await import('../components/users.js');
const myTv = await import('../components/my-tv.js');
const music = await import('../components/music-phone.js');
const { showConfirmToast } = await import('../toast.js');
const { drawPageOf } = await import('../components/management/settings-nav.js');
const tick = () => new Promise((r) => setTimeout(r, 0));

const HERE = {
  id: 's1',
  is_current: true,
  user_agent: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Firefox/133.0',
  ip_address: '192.0.2.10',
  created_at: 1795000000,
  last_active_at: 1795000300,
};
const OTHER = { ...HERE, id: 's2', is_current: false, ip_address: '' };

describe('signed-in browsers', () => {
  beforeEach(() => {
    document.body.innerHTML = '<ul id="sessions-table-body"></ul>';
    fetched.length = 0;
  });

  it('draws each browser as a row: what it is and when, Sign out only on the others', async () => {
    sessions = [HERE, OTHER];
    await users.loadSessionsList();
    const rows = document.querySelectorAll('#sessions-table-body > li.acc-session');
    expect(rows.length).toBe(2);
    expect(document.querySelector('table, th')).toBeNull();
    expect(rows[0].querySelector('.acc-row-title').textContent).toContain('This browser');
    expect(rows[0].querySelector('.acc-session-here').textContent).toBe('This device');
    expect(rows[0].querySelector('.acc-row-sub').textContent).toContain('192.0.2.10');
    expect(rows[0].querySelector('.acc-row-sub').textContent).toContain('in use');
    expect(rows[0].querySelector('button')).toBeNull();
    expect(rows[1].querySelector('.acc-row-title').textContent).toContain('Another device');
    expect(rows[1].querySelector('.acc-row-sub').textContent).toContain('last active');
    expect(rows[1].querySelector('.acc-row-sub').textContent).toContain('Unknown');
    /** @type {HTMLElement} */ (rows[1].querySelector('.btn-revoke-session')).click();
    await tick();
    expect(fetched).toContainEqual(['/api/auth/sessions/s2', 'DELETE']);
  });

  it('says when there is nothing else, or why the list did not load', async () => {
    sessions = [];
    await users.loadSessionsList();
    expect(document.querySelector('.acc-session-said').textContent).toBe('No other sign-ins.');
    sessions = null;
    await users.loadSessionsList();
    expect(document.querySelector('.acc-session-said.is-crit').textContent).toContain('HTTP 500');
  });

  it('escapes what the browser sent', () => {
    const row = String(users.sessionRowHtml({ ...OTHER, ip_address: '<img src=x>' }));
    expect(row).not.toContain('<img');
  });
});

describe('a missing app', () => {
  it('has no greyed-out switch and says how to get it', () => {
    const tv = String(myTv.myTvHtml({ installed: false, can_turn_on: true, on: false }));
    expect(tv).not.toContain('data-jtv-me');
    expect(tv).toContain('An administrator can install it in Apps.');
    const mus = String(music.myMusicHtml({ installed: false, on: false, apps: [] }));
    expect(mus).not.toContain('data-mph-me');
    expect(mus).toContain('An administrator can install it in Apps.');
    // installed but not connected yet: the switch stays, off, with why
    expect(String(myTv.myTvHtml({ installed: true, connected: false, can_turn_on: true, on: false }))).toContain(
      'data-jtv-me'
    );
  });
});

describe('a plain confirm question', () => {
  it('has the title alone, no chat bubble or bin before it', () => {
    showConfirmToast('Sign out of Immich?', 'Immich can no longer renew your sign-in.', () => {});
    expect(document.getElementById('confirm-toast-title').textContent.trim()).toBe('Sign out of Immich?');
    showConfirmToast('Delete it?', 'Gone for good.', () => {}, null, { icon: '★' });
    expect(document.getElementById('confirm-toast-title').textContent).toContain('★');
  });
});

describe("a page head's Settings", () => {
  it('goes to the Overview from a page drawn in the window (My account, Keys, Updates)', () => {
    document.body.innerHTML =
      '<div id="management-window"><button class="sth-crumb" data-open-page="settings/overview">Settings</button></div>';
    const open = vi.fn();
    /** @type {any} */ (window).openManagementSection = open;
    expect(drawPageOf('you/account', document)).toBe(false);
    expect(document.getElementById('management-window').dataset.settingsAt).toBe('you/account');
    /** @type {HTMLElement} */ (document.querySelector('.sth-crumb')).click();
    expect(open).toHaveBeenCalledWith('settings/overview');
    drawPageOf('security/keys', document); // one listener
    /** @type {HTMLElement} */ (document.querySelector('.sth-crumb')).click();
    expect(open).toHaveBeenCalledTimes(2);
  });
});
