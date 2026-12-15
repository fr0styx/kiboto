/**
 * setcv-e: Settings part 5 as the SettingsMap and SettingsPhonePage boards draw it. Backup as six
 * pages (parts of its one pane), Security's "Sign-in rules" as the two-step rule's one place, a
 * "Front panel" entry under Hardware & power where the machine has one, and on a phone "‹ Settings"
 * and a search icon over every page. Pages only move: every older address and part still lands on the
 * page that holds it now, and each page's lists still load only when that page is shown.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { api } from '../api.js';

const nav = await import('../components/management/settings-nav.js');
const { entryFor } = await import('../components/management/sidebar-current.js');
const { renderMfaPolicy } = await import('../components/management/mfa-policy.js');
const { renderLoginChooser } = await import('../components/management/login-chooser.js');
const { renderOutsideChecks } = await import('../components/management/outside-checks.js');
const { tableHead } = await import('../components/management/network.js');
const { NOT_HERE } = await import('../hide-marks.js');

const MW = readFileSync(resolve(__dirname, '../windows/management-window.html'), 'utf8');
const SECTION = 'mgmt-sec-system-group';
const byId = (id) => /** @type {HTMLElement} */ (document.getElementById(id));
const page = (p) => /** @type {HTMLElement} */ (document.querySelector(`[data-settings-page="${p}"]`));
const shown = (pane) =>
  [...byId(pane).querySelectorAll(':scope > .set-part')]
    .filter((p) => !(/** @type {HTMLElement} */ (p).hidden))
    .map((p) => p.id);

/** The real window markup (sidebar and pages). */
function realWindow() {
  const doc = new DOMParser().parseFromString(MW, 'text/html');
  document.body.innerHTML = '';
  document.body.append(.../** @type {any} */ (doc.body.childNodes));
}

afterEach(() => {
  vi.restoreAllMocks();
  document.body.className = '';
});

describe('Backup as six pages (SettingsMap)', () => {
  beforeEach(realWindow);

  it('the group lists the six pages in the board’s order, each opening its part of the pane', () => {
    const group = /** @type {HTMLElement} */ (document.querySelector('[data-settings-group="backup"]'));
    const pages = nav.pagesOf(group).map((p) => [p.dataset.settingsPage, p.textContent?.trim()]);
    expect(pages).toEqual([
      ['backup/safe', 'Are your files safe?'],
      ['backup/restore', 'Get something back'],
      ['backup/copies', 'Copies elsewhere'],
      ['backup/versions', 'Earlier versions'],
      ['backup/devices', 'Phones and computers'],
      ['backup/computers', 'Computers'], // PC backup on UrBackup (mkt-f)
      ['backup/settings', 'Kiboto’s own settings'],
    ]);
    const parts = nav.pagesOf(group).map((p) => nav.showPart(p)?.id);
    expect(parts).toEqual([
      'bkp-safe',
      'bkp-restore',
      'bkp-copies',
      'bkp-versions',
      'bkp-devices',
      'bkp-computers',
      'bkp-settings',
    ]);
    // the same rights as before; Computers is for administrators (its route needs system:config)
    for (const p of nav.pagesOf(group))
      expect(p.dataset.route).toBe(p.dataset.settingsPage === 'backup/computers' ? 'backup/computers' : 'backup');
  });

  it('the merged pages hold what the map merges, and every control is still there', () => {
    const inside = (part, ids) => ids.forEach((id) => expect(byId(part).querySelector(`#${id}`), id).not.toBeNull());
    inside('bkp-safe', ['backup-verdict', 'protection-jobs-mount']);
    inside('bkp-restore', ['backup-restore', 'app-backups-mount', 'app-backups-filter-app']);
    inside('bkp-copies', [
      'offsite-title',
      'btn-add-copy',
      'backup-fleet-grid',
      'two-way-sync-mount',
      'bk-replication',
    ]);
    inside('bkp-versions', ['snapshot-schedules-mount', 'kept-copies-mount', 'system-snapshots-mount']);
    inside('bkp-devices', ['phone-backup-mount']);
    inside('bkp-computers', ['pc-backup-mount']);
    inside('bkp-settings', [
      'pool-copy-card',
      'btn-open-create-backup-job',
      'backup-jobs-mount',
      'btn-backup-download',
      'backup-upload-input',
      'restore-staged-card',
    ]);
    expect(document.querySelector('details.bk-more')).toBeNull();
  });

  it('one page shows at a time; the pane itself opens the first', () => {
    nav.showPart(page('backup/copies'));
    expect(shown('mgmt-pane-backups')).toEqual(['bkp-copies']);
    nav.showPart(page('backup/safe')); // names the pane
    expect(shown('mgmt-pane-backups')).toEqual(['bkp-safe']);
    expect(nav.showPart(page('storage/storage'))).toBeNull(); // a page that is not a part: nothing changes
    expect(shown('mgmt-pane-backups')).toEqual(['bkp-safe']);
  });

  it('old addresses and parts land on the page that holds them now', () => {
    expect(nav.pageEntry('backup/backup')?.dataset.settingsPage).toBe('backup/safe');
    expect(nav.pageEntry('backup')?.dataset.settingsPage).toBe('backup/safe');
    expect(nav.settingsTarget('settings/backup/backup')).toEqual({
      hub: false,
      section: SECTION,
      pane: 'mgmt-pane-backups',
    });
    const at = (part) => entryFor(SECTION, part)?.getAttribute('data-settings-page');
    expect(at('mgmt-pane-backups')).toBe('backup/safe');
    expect(at('backup-verdict')).toBe('backup/safe');
    expect(at('app-backups-mount')).toBe('backup/restore');
    expect(at('offsite-title')).toBe('backup/copies');
    expect(at('two-way-sync-mount')).toBe('backup/copies');
    expect(at('replication-jobs-tbody')).toBe('backup/copies');
    expect(at('kept-copies-mount')).toBe('backup/versions');
    expect(at('phone-backup-mount')).toBe('backup/devices');
    expect(at('restore-staged-card')).toBe('backup/settings');
    expect(at('backup-jobs-mount')).toBe('backup/settings');
  });
});

describe('Security › Sign-in rules (SettingsMap)', () => {
  beforeEach(realWindow);

  it('has its own entry, after Security check, with Security’s rights', () => {
    const signin = page('security/signin');
    expect(signin.textContent?.trim()).toBe('Sign-in rules');
    expect(signin.dataset.route).toBe('security');
    expect(signin.previousElementSibling?.getAttribute('data-settings-page')).toBe('security/security');
    expect(entryFor(SECTION, 'sec-signin')).toBe(signin);
    nav.showPart(signin);
    expect(shown('mgmt-pane-security')).toEqual(['sec-signin']);
    nav.showPart(page('security/firewall')); // a card of Security check
    expect(shown('mgmt-pane-security')).toEqual(['sec-check']);
  });

  it('the two-step rule and the sign-in page’s names are drawn there; the checks stay on Security check', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (String(url).includes('login-chooser')) return { on: false };
      if (String(url).includes('mfa')) return { required_roles: ['superadmin'], without_two_step: {} };
      return { checks: [] };
    });
    await renderMfaPolicy();
    await renderLoginChooser();
    await renderOutsideChecks();
    const signin = byId('sec-signin');
    expect([...signin.children].map((c) => c.id)).toEqual(['sec-mfa-policy', 'sec-login-chooser']);
    expect(signin.querySelector('input[data-mfa-role="superadmin"]')).not.toBeNull();
    expect(byId('sec-check').querySelector('#sec-outside-checks')).not.toBeNull();
    expect(entryFor(SECTION, 'sec-mfa-policy')).toBe(page('security/signin'));
  });

  it('People’s "Two-step sign-in per role" opens it', () => {
    const link = /** @type {HTMLAnchorElement} */ (document.querySelector('a[data-i18n="people.per_role"]'));
    expect(link.getAttribute('href')).toBe('#/settings/security/signin');
  });
});

describe('Hardware & power › Front panel', () => {
  beforeEach(realWindow);

  it('shows only where the machine has a screen, a light bar or a copy button', () => {
    const front = page('hardware/front');
    expect(front.hidden).toBe(true); // until the machine says
    nav.syncFrontEntry({});
    expect(front.hidden).toBe(true);
    expect(front.hasAttribute(NOT_HERE)).toBe(true);
    nav.syncFrontEntry({ led: true, copy: true });
    expect(front.hidden).toBe(false);
    expect(front.dataset.mgmtPane).toBe('mgmt-pane-hardware-led');
    expect(entryFor('mgmt-sec-hardware', 'mgmt-pane-hardware-copy')).toBe(front); // its tabs keep it current
    expect(entryFor('mgmt-sec-hardware', 'mgmt-pane-hardware-lcd')).not.toBe(front);
    nav.syncFrontEntry({ lcd: true });
    expect(front.dataset.mgmtPane).toBe('mgmt-pane-hardware-lcd');
    expect(nav.pageEntry('hardware/front')).toBe(front);
    nav.syncFrontEntry({});
    expect(nav.pageEntry('hardware/front')?.dataset.settingsPage).toBe('hardware/hardware'); // no empty page
  });
});

describe('a phone’s page head (SettingsPhonePage)', () => {
  beforeEach(realWindow);

  it('"‹ Settings" goes to the Overview and the search icon to Find a setting', async () => {
    document.body.classList.add('phone-shell');
    const hub = /** @type {HTMLElement} */ (document.querySelector('[data-mgmt-target="management-hub-view"]'));
    const opened = vi.fn();
    hub.addEventListener('click', opened);
    const search = byId('mgmt-phone-search');
    byId('management-modal-overlay').style.display = 'block'; // Settings is open
    const entry = page('backup/copies');
    const head = /** @type {HTMLElement} */ (nav.syncPageHead(entry, null, false));
    const back = /** @type {HTMLButtonElement} */ (head.querySelector('.mgmt-phone-back'));
    const find = /** @type {HTMLButtonElement} */ (head.querySelector('.mgmt-phone-find'));
    expect(back.textContent).toBe('Settings');
    expect(find.getAttribute('aria-label')).toBe('Find a setting');
    expect(head.querySelector('.mgmt-phone-name')?.textContent).toBe('Copies elsewhere');
    back.click();
    expect(opened).toHaveBeenCalledTimes(1);
    find.click();
    expect(opened).toHaveBeenCalledTimes(2);
    await vi.waitFor(() => expect(document.activeElement).toBe(search));
    nav.syncPageHead(page('backup/versions'), null, false); // one bar, renamed
    expect(head.querySelectorAll('.mgmt-phone-bar')).toHaveLength(1);
    expect(head.querySelector('.mgmt-phone-name')?.textContent).toBe('Earlier versions');
  });

  it('a page with its own head keeps the bar on a phone only', () => {
    const own = page('storage/storage');
    expect(own.hasAttribute('data-own-head')).toBe(true);
    expect(nav.syncPageHead(own, null, false)?.hidden).toBe(true);
    document.body.classList.add('phone-shell');
    const head = /** @type {HTMLElement} */ (nav.syncPageHead(own, null, false));
    expect(head.hidden).toBe(false);
    expect(head.classList.contains('is-own')).toBe(true);
    expect(head.querySelector('.mgmt-phone-bar')).not.toBeNull();
  });
});

describe('what the window’s markup no longer carries', () => {
  it('the copies’ tables get their column names when they are drawn', () => {
    document.body.innerHTML = '<table><tbody id="b"></tbody></table>';
    const head = tableHead(
      byId('b'),
      [
        ['mw.schedule', 'Schedule'],
        ['mw.actions', 'Actions'],
      ],
      'srep-x-2'
    );
    expect([...(head?.querySelectorAll('th') || [])].map((th) => [th.textContent, th.scope, th.className])).toEqual([
      ['Schedule', 'col', ''],
      ['Actions', 'col', 'srep-x-2'],
    ]);
    tableHead(byId('b'), [['mw.schedule', 'Schedule']]);
    expect(document.querySelectorAll('thead')).toHaveLength(1);
    document.body.innerHTML = '<div class="srep-box"><table><tbody id="c"></tbody></table></div>';
    tableHead(byId('c'), [['mw.schedule', 'Schedule']], '', 'Active replications');
    const box = /** @type {HTMLElement} */ (document.querySelector('.srep-box'));
    expect([box.tabIndex, box.getAttribute('role'), box.getAttribute('aria-label')]).toEqual([
      0,
      'region',
      'Active replications',
    ]); // the keyboard scrolls it sideways
  });
});
