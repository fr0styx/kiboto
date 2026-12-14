/**
 * setcv-b: Settings part 2 as the boards draw it. The monthly health check's day and hour (a setting
 * of its own, as it was by default), the board's missing pages as sidebar entries that open the
 * place that already holds them, the phone Overview's own title and Find a setting, and Home
 * Assistant as one card on Settings › Apps whose form opens in a dialog.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { api } from '../api.js';
import { signIn, OWNER } from './helpers/signed-in.js';

const { renderScrubCard, whenText, whenDays } = await import('../components/management/protection.js');
const home = await import('../components/management/storage-home.js');
const { groupOf, syncSettingsNav } = await import('../components/management/settings-nav.js');
const { entryFor } = await import('../components/management/sidebar-current.js');
const { wireSettingsSearch } = await import('../components/management.js');
const ha = await import('../components/management/home-assistant.js');
const toast = await import('../toast.js');

const MW = readFileSync(resolve(__dirname, '../windows/management-window.html'), 'utf8');
const FAMILY = { username: 'den', role_id: 'share_user', scopes: ['shares:read', 'storage:read', 'system:view'] };
const JOBS = [{ kind: 'scrub', id: 'tank', name: 'tank', status: 'off', enabled: false }];
const flush = () => new Promise((r) => setTimeout(r, 0));

/** The real window markup (sidebar and pages). */
function realWindow() {
  const doc = new DOMParser().parseFromString(MW, 'text/html');
  document.body.innerHTML = '';
  document.body.append(.../** @type {any} */ (doc.body.childNodes));
}

afterEach(() => vi.restoreAllMocks());

describe('the monthly health check: when it runs', () => {
  beforeEach(() => {
    signIn(OWNER);
    document.body.innerHTML = '<section id="storage-scrub-card" hidden></section>';
  });

  it('says the default as before, and names a chosen day and hour', () => {
    expect(whenText(undefined)).toBe('Once a month, at night');
    expect(whenText({ day: 'rolling', hour: 3 })).toBe('Once a month, at night');
    expect(whenText({ day: 'first-sun', hour: 2 })).toMatch(/^First Sunday, 0?2/);
    expect(whenText({ day: '7', hour: 23 })).toMatch(/^Day 7 of the month, /);
    expect(whenDays('7').map(([d]) => d)).toEqual(['rolling', 'first-sat', 'first-sun', '1', '15', '7']);
    expect(whenDays().map(([d]) => d)).toEqual(['rolling', 'first-sat', 'first-sun', '1', '15']);
  });

  it('an administrator picks the day and hour; the server is asked, and a refusal puts them back', async () => {
    const get = vi.spyOn(api, 'get').mockResolvedValue({ jobs: JOBS, scrub_when: { day: 'first-sun', hour: 2 } });
    const put = vi.spyOn(api, 'put').mockResolvedValue({ day: 'first-sat', hour: 2 });
    const card = /** @type {HTMLElement} */ (document.getElementById('storage-scrub-card'));
    expect(await renderScrubCard()).toBe(true);
    const day = /** @type {HTMLSelectElement} */ (card.querySelector('[data-when-day]'));
    const hour = /** @type {HTMLSelectElement} */ (card.querySelector('[data-when-hour]'));
    expect(day.value).toBe('first-sun');
    expect(hour.value).toBe('2');
    expect(hour.options).toHaveLength(24);
    expect(card.querySelector('.sth-when-said')?.textContent).toMatch(/^First Sunday/);
    day.value = 'first-sat';
    day.dispatchEvent(new Event('change'));
    await vi.waitFor(() =>
      expect(put).toHaveBeenCalledWith('/api/protection/scrub-schedule', { day: 'first-sat', hour: 2 })
    );
    await vi.waitFor(() => expect(get).toHaveBeenCalledTimes(2)); // drawn again from what the server keeps
    const say = vi.spyOn(toast, 'showToast').mockImplementation(() => {});
    put.mockRejectedValue(new Error('No right'));
    const hour2 = /** @type {HTMLSelectElement} */ (card.querySelector('[data-when-hour]'));
    hour2.value = '5';
    hour2.dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(say).toHaveBeenCalledWith(expect.stringContaining('No right'), 'error'));
    await vi.waitFor(() => expect(get).toHaveBeenCalledTimes(3));
    expect(/** @type {HTMLSelectElement} */ (card.querySelector('[data-when-hour]')).value).toBe('2');
  });

  it('someone who may not change it reads the line; a host’s own checks keep the fixed words', async () => {
    signIn(FAMILY);
    vi.spyOn(api, 'get').mockResolvedValue({ jobs: JOBS, scrub_when: { day: '15', hour: 4 } });
    const card = /** @type {HTMLElement} */ (document.getElementById('storage-scrub-card'));
    await renderScrubCard();
    await vi.waitFor(() =>
      expect(/** @type {HTMLElement} */ (card.querySelector('[data-scrub-when]')).hidden).toBe(true)
    );
    expect(card.querySelector('.sth-when-said')?.textContent).toMatch(/^Day 15 of the month/);
    vi.spyOn(api, 'get').mockResolvedValue({ jobs: [{ ...JOBS[0], status: 'host_owned' }] });
    await renderScrubCard();
    expect(card.querySelector('[data-when-day]')).toBeNull();
    expect(card.textContent).toContain('Once a month, at night');
  });

  it('Back to defaults puts a chosen day back to 30 days after the last check, at three', async () => {
    const put = vi.spyOn(api, 'put').mockResolvedValue({});
    await home.backToDefaults([], [], async () => true, { day: 'first-sun', hour: 2 });
    expect(put.mock.calls).toContainEqual(['/api/protection/scrub-schedule', { day: 'rolling', hour: 3 }]);
    put.mockClear();
    await home.backToDefaults([], [], async () => true, { day: 'rolling', hour: 3 });
    expect(put.mock.calls.map((c) => c[0])).not.toContain('/api/protection/scrub-schedule');
  });
});

describe('the board’s pages in the sidebar (SettingsMap)', () => {
  beforeEach(() => realWindow());

  it('every page of the board has an entry, and each opens a place that is there', () => {
    const pages = {
      'you/desktop': 'mgmt-pane-dock',
      'you/data': 'account-data-mount',
      'security/firewall': 'firewall-card',
      'security/company': 'sec-sso-card',
      'security/ssh': 'machine-ssh-mount',
      'hardware/cooling': 'mgmt-pane-unraid',
      'hardware/nights': 'pw-auto-title',
      'hardware/cpu': 'machine-power-mount',
      'system/updates': 'updates-card',
    };
    for (const [page, pane] of Object.entries(pages)) {
      const entry = /** @type {HTMLElement} */ (document.querySelector(`[data-settings-page="${page}"]`));
      expect(entry?.dataset.mgmtPane, page).toBe(pane);
      expect(document.getElementById(pane), pane).not.toBeNull();
      expect(document.getElementById(entry.dataset.mgmtTarget || ''), page).not.toBeNull();
    }
    // the Remote shell and CPU power mode are parts of This machine: only on a machine set up for Kiboto
    for (const page of ['security/ssh', 'hardware/cpu'])
      expect(document.querySelector(`[data-settings-page="${page}"]`)?.hasAttribute('data-machine-only')).toBe(true);
    // My notifications opens the Notification Center's For me, as Notifications opens its Household
    expect(document.querySelector('#mgmt-pages-you [data-mgmt-action="my-alerts"]')?.textContent?.trim()).toBe(
      'My notifications'
    );
    expect(document.querySelector('[data-settings-page="security/security"]')?.textContent?.trim()).toBe(
      'Security check'
    );
  });

  it('a part with an entry is that entry’s page; Storage’s parts open the Storage page', () => {
    const fw = entryFor('mgmt-sec-system-group', 'firewall-card');
    expect(fw?.getAttribute('data-settings-page')).toBe('security/firewall');
    expect(groupOf(fw)?.getAttribute('data-settings-group')).toBe('security');
    expect(entryFor('mgmt-sec-system-group', 'mgmt-pane-security')?.getAttribute('data-settings-page')).toBe(
      'security/security'
    );
    // drive sleep and the monthly check are on the Storage page itself (setcv-a): its entry stands for them
    expect(entryFor('mgmt-sec-storage', 'drive-sleep-card')?.getAttribute('data-settings-page')).toBe(
      'storage/storage'
    );
  });
});

describe('the phone Overview (SettingsPhone)', () => {
  beforeEach(() => realWindow());

  it('has its own big title and Find a setting, wired like the sidebar’s field', () => {
    const head = document.querySelector('#management-hub-view .mgmt-phone-head');
    expect(head?.querySelector('.mgmt-phone-title')?.textContent).toBe('Settings');
    const field = /** @type {HTMLInputElement} */ (document.getElementById('mgmt-phone-search'));
    expect(field.getAttribute('role')).toBe('combobox');
    expect(field.placeholder).toBe('Find a setting');
    wireSettingsSearch(/** @type {HTMLElement} */ (document.getElementById('management-window')));
    expect(field.dataset.ssetWired).toBe('1');
  });

  it('the window knows when the Overview is open, so a phone hides its strip there', () => {
    const win = /** @type {HTMLElement} */ (document.getElementById('management-window'));
    const hub = document.querySelector('.mgmt-sidebar-item[data-mgmt-target="management-hub-view"]');
    syncSettingsNav(hub);
    expect(win.classList.contains('is-hub')).toBe(true);
    syncSettingsNav(document.querySelector('[data-settings-page="apps/apps"]'));
    expect(win.classList.contains('is-hub')).toBe(false);
  });
});

describe('Home Assistant on Settings › Apps', () => {
  beforeEach(() => {
    signIn(OWNER);
    document.body.innerHTML =
      '<section class="apps-links"><div id="notif-ha-grid"></div></section><div id="network-services-grid"></div>';
  });

  it('says whether it is connected and what it sends', () => {
    expect(ha.haLinkLine({ enabled: false })).toEqual(['Not connected', 'idle']);
    const [ok, tone] = ha.haLinkLine({ enabled: true, status: { last_ok: true, sensors: 14, last_at: 1700000000 } });
    expect(ok).toMatch(/^Connected · 14 sensors sent/);
    expect(tone).toBe('ok');
    expect(ha.haLinkLine({ enabled: true, status: { last_ok: false, last_error: 'refused' } })[1]).toBe('warn');
  });

  it('one card with Change or Set up; its form opens in a dialog, and the card follows when it closes', async () => {
    const get = vi.spyOn(api, 'get').mockResolvedValue({ enabled: false });
    expect(await ha.renderHaLink()).toBe(true);
    const btn = /** @type {HTMLElement} */ (document.getElementById('ha-link-change'));
    expect(btn.textContent).toBe('Set up');
    expect(document.querySelector('[data-ha-link] .apps-card-line')?.getAttribute('data-tone')).toBe('idle');
    btn.click();
    const dlg = /** @type {HTMLDialogElement} */ (document.getElementById('ha-dialog'));
    expect(dlg).not.toBeNull();
    await vi.waitFor(() => expect(dlg.querySelector('#ha-card')).not.toBeNull()); // the form, in the dialog
    get.mockResolvedValue({ enabled: true, status: { last_ok: true, sensors: 3, last_at: 1700000000 } });
    /** @type {HTMLElement} */ (dlg.querySelector('[data-ha-close]')).click();
    await flush();
    expect(document.getElementById('ha-dialog')).toBeNull();
    await vi.waitFor(() => expect(document.getElementById('ha-link-change')?.textContent).toBe('Change'));
  });

  it('no answer (no right to it): the links part stays away', async () => {
    vi.spyOn(api, 'get').mockRejectedValue(new Error('403'));
    expect(await ha.renderHaLink()).toBe(false);
    expect(/** @type {HTMLElement} */ (document.querySelector('.apps-links')).hidden).toBe(true);
    document.body.innerHTML = '';
    expect(await ha.renderHaLink()).toBe(false);
  });
});
