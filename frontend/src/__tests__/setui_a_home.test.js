/** setui-a: Settings' Overview — the account card, Needs a look, Everything and Changed lately. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { api } from '../api.js';
import { KibotoEventBus } from '../event-bus.js';
import { state } from '../state.js';
import { signIn, OWNER } from './helpers/signed-in.js';
import {
  AREA_PAGE,
  alertsTile,
  backupTile,
  countLine,
  drawRows,
  drawTiles,
  drivesTile,
  forgetLines,
  openPage,
  paintAccount,
  renderChanges,
  renderHome,
  syncRows,
  updatesTile,
} from '../components/management/settings-home.js';

const MW = readFileSync(resolve(__dirname, '../windows/management-window.html'), 'utf8');
const NOW = 1_800_000_000;
const SAM = { ...OWNER, display_name: 'Sam', role_id: 'superadmin', mfa_enabled: true, scopes: ['*'] };
const JO = { username: 'jo', role_id: 'share_user', mfa_enabled: false, scopes: ['shares:read', 'system:view'] };

/** The real Overview and sidebar, from the window's own markup. */
function realHub() {
  const doc = new DOMParser().parseFromString(MW, 'text/html');
  document.body.innerHTML = '';
  document.body.append(
    /** @type {Element} */ (doc.querySelector('.mgmt-sidebar-nav')),
    /** @type {Element} */ (doc.getElementById('management-hub-view'))
  );
}
const byId = (id) => /** @type {HTMLElement} */ (document.getElementById(id));

afterEach(() => {
  forgetLines();
  vi.restoreAllMocks();
  vi.useRealTimers();
  state.latestStats = null;
});

describe('the four tiles say what needs a look, in words', () => {
  it('Updates: a new version asks for a look; otherwise when it was checked, or that the check is off', () => {
    expect(updatesTile(null).shown).toBe(false);
    const ready = updatesTile({ available: true, latest: '2.1.4' });
    expect(ready).toMatchObject({ shown: true, warn: true, big: 'Kiboto 2.1.4 is ready' });
    expect(updatesTile({ available: false, daily: true, last_check: NOW }).note).toMatch(/^Checked /);
    expect(updatesTile({ available: false, daily: true }).note).toBe('');
    expect(updatesTile({ available: false, daily: false })).toMatchObject({
      big: 'Up to date',
      note: 'The daily check is off.',
    });
  });

  it('Storage health: from the drives the status box names; Drive health for whoever may open it', () => {
    expect(drivesTile(null).shown).toBe(false);
    const bad = drivesTile({ items: [{ kind: 'drive_warning' }, { kind: 'ups' }] }, { disks: [{}, {}] }, SAM);
    expect(bad).toMatchObject({ warn: true, big: '1 drive needs a look', actText: 'Open Drive health' });
    const emit = vi.spyOn(KibotoEventBus, 'emit');
    bad.act?.();
    expect(emit).toHaveBeenCalledWith('modal:smart:open', null);
    const fine = drivesTile({ items: [] }, { disks: [{}, {}] }, { scopes: ['backup:read'] });
    expect(fine).toMatchObject({ big: '2 drives, all healthy', actText: 'Storage' });
    expect(drivesTile({ items: [] }, {}, SAM).big).toBe('No drive needs a look');
  });

  it('Last backup: none yet asks for a look; else when the newest copy outside was made', () => {
    expect(backupTile(null).shown).toBe(false);
    expect(backupTile({ level: 'none' })).toMatchObject({ warn: true, big: 'No copy outside this NAS yet' });
    expect(backupTile({ level: 'good', last_good: NOW }).big).not.toBe('—');
    expect(backupTile({ level: 'good' }).big).toBe('Copies outside this NAS');
  });

  it("Alerts: this week's entries that ask for a look, the newest named", () => {
    const events = [
      { level: 'warning', title: 'Fan 2 stopped', ts: NOW - 60 },
      { level: 'error', title: 'Old', ts: NOW - 8 * 86400 },
      { level: 'info', title: 'A zip was made', ts: NOW - 30 },
    ];
    const tile = alertsTile(events, NOW);
    expect(tile).toMatchObject({ warn: true, big: '1 alert this week' });
    expect(tile.note).toContain('Fan 2');
    expect(alertsTile([], NOW)).toMatchObject({ shown: true, big: 'Nothing new this week' });
    window.toggleNotificationCenter = vi.fn();
    tile.act?.();
    expect(window.toggleNotificationCenter).toHaveBeenCalled();
    delete window.toggleNotificationCenter;
  });

  it('every area of a change opens a page of Settings that exists', () => {
    realHub();
    for (const page of Object.values(AREA_PAGE)) {
      const [group, own] = page.split('/');
      const sel = own ? `[data-settings-page="${page}"]` : `[data-settings-group="${group}"]`;
      expect(document.querySelector(sel), page).not.toBeNull();
    }
  });
});

describe('the Overview drawn from the real markup', () => {
  beforeEach(() => {
    realHub();
    signIn(SAM);
  });

  it('the account card: picture, name, role and two-step sign-in; its buttons open You', async () => {
    expect(paintAccount(document, SAM)).toBe(true);
    expect(byId('mgmt-home-account').hidden).toBe(false);
    expect(byId('mgmt-home-name').textContent).toBe('Sam');
    expect(byId('mgmt-home-account-line').textContent).toContain('two-step sign-in on');
    expect(byId('mgmt-home-avatar').textContent).toBe('S');
    expect(paintAccount(document, JO)).toBe(true);
    expect(byId('mgmt-home-account-line').textContent).toContain('two-step sign-in off');
    expect(paintAccount(document, null)).toBe(false);
    expect(byId('mgmt-home-account').hidden).toBe(true);
  });

  it('draws the tiles and lines, counts what needs a look and opens pages; nothing is read twice', async () => {
    vi.useFakeTimers({ toFake: ['Date'] }); // the alert tile counts this week's alerts from the clock
    vi.setSystemTime(NOW * 1000);
    state.latestStats = { disks: [{}, {}, {}], events: [{ level: 'warning', title: 'UPS on battery', ts: NOW - 60 }] };
    const get = vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url === '/api/users') return { users: [{}, {}, {}, {}], total: 4 };
      if (url === '/api/system/about') return { version: '2.1.3', edition: 'Kiboto OS' };
      if (url === '/api/auth/sessions')
        return { sessions: [{ user_agent: 'a' }, { user_agent: 'a' }, { user_agent: 'b' }] };
      if (url === '/api/network/remote-access') return { state: 'Running' };
      if (url === '/api/security/firewall') return { enabled: true, possible: true };
      if (url === '/api/notifications/notifications/me') return { route: { email: 'sam@example.com' } };
      if (url === '/api/storage/shares') return { shares: [{}, {}] };
      if (String(url).startsWith('/api/activity'))
        return {
          items: [
            { source: 'change', person: 'alex', area: 'storage', kind: '', text: 'Drive sleep', ts: NOW },
            { source: 'file', person: 'alex', area: 'files', ts: NOW },
            { source: 'change', person: 'sam', area: 'mystery', text: 'x', ts: NOW },
          ],
        };
      throw new Error(`unexpected ${url}`);
    });
    const open = vi.fn();
    window.openManagementSection = open;
    await renderHome(document, {
      summary: { items: [{ kind: 'drive_failing' }] },
      protection: { level: 'none' },
      watch: { available: true, latest: '2.1.4' },
    });
    expect(byId('mgmt-home-look').hidden).toBe(false);
    expect(byId('mgmt-home-updates-big').textContent).toBe('Kiboto 2.1.4 is ready');
    expect(byId('mgmt-home-look-count').textContent).toBe('4 of 4');
    expect(byId('mgmt-home-line-people').textContent).toBe('4 people');
    expect(byId('mgmt-home-line-system').textContent).toBe('Kiboto OS 2.1.3 · Kiboto 2.1.4 is ready');
    expect(byId('mgmt-home-line-system').dataset.tone).toBe('warn');
    expect(byId('mgmt-home-line-away').textContent).toBe('Tailscale on');
    expect(byId('mgmt-home-line-security').textContent).toBe('Security check passed · Firewall on');
    expect(byId('mgmt-home-line-notifications').textContent).toBe('E-mail');
    expect(byId('mgmt-home-line-folders').textContent).toBe('2 folders');
    expect(byId('mgmt-home-account-line').textContent).toContain('signed in on 2 devices');
    expect(get.mock.calls.map((c) => String(c[0]).split('?')[0]).sort()).toEqual([
      '/api/activity',
      '/api/auth/sessions',
      '/api/network/remote-access',
      '/api/notifications/notifications/me',
      '/api/security/firewall',
      '/api/storage/shares',
      '/api/system/about',
      '/api/users',
    ]);
    // Changed lately: changes only, each opening its page; one whose area has no page cannot be clicked
    const changes = [...document.querySelectorAll('#mgmt-home-changes-list .mgmt-home-change')];
    expect(byId('mgmt-home-changes').hidden).toBe(false);
    expect(changes.length).toBe(2);
    expect(changes[0].textContent).toContain('alex');
    /** @type {HTMLElement} */ (changes[0]).click();
    expect(open).toHaveBeenLastCalledWith('settings/storage');
    expect(/** @type {HTMLButtonElement} */ (changes[1]).disabled).toBe(true);
    // the rows and the account card's buttons open their pages
    /** @type {HTMLElement} */ (document.querySelector('.mgmt-home-row[data-home-group="away"]')).click();
    expect(open).toHaveBeenLastCalledWith('settings/away');
    /** @type {HTMLElement} */ (document.querySelector('#mgmt-home-account [data-settings-open="you/look"]')).click();
    expect(open).toHaveBeenLastCalledWith('settings/you/look');
    byId('mgmt-home-backup-act').click();
    expect(open).toHaveBeenLastCalledWith('settings/backup');
    byId('mgmt-home-updates-act').click();
    expect(open).toHaveBeenLastCalledWith('settings/system/about');
    // a live reading with no alert left: the tile and the count follow
    state.latestStats = { events: [] };
    KibotoEventBus.emit('stats:updated', {});
    await vi.waitFor(() => expect(byId('mgmt-home-alerts-big').textContent).toBe('Nothing new this week'));
    expect(countLine()).toBe(3);
    delete window.openManagementSection;
    vi.useRealTimers();
  });

  it('a family member: no Updates or drive tile they may not open, no People count, no Changed lately', async () => {
    signIn(JO);
    const get = vi.spyOn(api, 'get').mockResolvedValue({ items: [] });
    await renderHome(document, { summary: { items: [] }, protection: { level: 'good' }, watch: null });
    expect(byId('mgmt-home-t-updates').hidden).toBe(true);
    expect(byId('mgmt-home-t-drives').hidden).toBe(true); // Storage is not theirs (storage:read)
    expect(byId('mgmt-home-t-backup').hidden).toBe(true);
    expect(byId('mgmt-home-t-alerts').hidden).toBe(false);
    expect(byId('mgmt-home-changes').hidden).toBe(true);
    // only their own: where they are signed in, their alerts, the version, the remote and firewall state
    // (system:view); never the people, the folders or the record
    const asked = get.mock.calls.map((c) => String(c[0]).split('?')[0]);
    for (const not of ['/api/users', '/api/activity']) expect(asked).not.toContain(not);
    expect(byId('mgmt-home-look-count').textContent).toBe('all fine');
  });

  it('Everything: one row per sidebar group, in its order, drawn once; a row shows while its group does', () => {
    expect(drawRows()).toBe(true);
    expect(drawRows()).toBe(false);
    const rows = [...document.querySelectorAll('.mgmt-home-row')].map(
      (r) => /** @type {HTMLElement} */ (r).dataset.homeGroup
    );
    const groups = [...document.querySelectorAll('.mgmt-sidebar-item[data-settings-group]')].map(
      (g) => /** @type {HTMLElement} */ (g).dataset.settingsGroup
    );
    expect(rows).toEqual(groups);
    expect(byId('mgmt-hub-cooling-line').closest('[data-home-group]')?.getAttribute('data-home-group')).toBe(
      'hardware'
    );
    expect(byId('mgmt-home-line-away').textContent).toBe(''); // no fixed sentence: empty until its answer (setcv-a)
    expect(document.querySelectorAll('.mgmt-home-row .mgmt-home-row-ic svg').length).toBe(rows.length);
    expect(document.querySelectorAll('.mgmt-home-row .mgmt-home-chev').length).toBe(rows.length);
    expect(drawTiles()).toBe(true);
    expect(drawTiles()).toBe(false);
    expect(byId('mgmt-home-t-backup').dataset.route).toBe('backup');
    /** @type {HTMLElement} */ (document.querySelector('.mgmt-sidebar-item[data-settings-group="people"]')).hidden =
      true;
    syncRows();
    expect(/** @type {HTMLElement} */ (document.querySelector('.mgmt-home-row[data-home-group="people"]')).hidden).toBe(
      true
    );
    expect(/** @type {HTMLElement} */ (document.querySelector('.mgmt-home-row[data-home-group="you"]')).hidden).toBe(
      false
    );
  });

  it('Changed lately stays hidden when the record has no change or does not answer', async () => {
    vi.spyOn(api, 'get').mockRejectedValue(new Error('offline'));
    expect(await renderChanges(document, SAM)).toBe(0);
    expect(byId('mgmt-home-changes').hidden).toBe(true);
    document.body.innerHTML = '';
    expect(await renderChanges(document, SAM)).toBe(0);
  });

  it('openPage hands Settings the address of the page', () => {
    const open = vi.fn();
    window.openManagementSection = open;
    openPage('people');
    expect(open).toHaveBeenCalledWith('settings/people');
    delete window.openManagementSection;
  });
});
