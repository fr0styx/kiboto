/** setui-a: Settings as groups with an address per page; every older name of a page lands on its new place. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { ROUTES, openRoute, routeFromHash } from '../router.js';
import { SUBPANE_MAP, CALENDAR_IDS } from '../components/management.js';
import { entryFor } from '../components/management/sidebar-current.js';
import {
  addressOf,
  clearAddress,
  firstPage,
  groupOf,
  pageEntry,
  settingsTarget,
  syncGroups,
  syncSettingsNav,
  wireSettingsNav,
  writeAddress,
} from '../components/management/settings-nav.js';
import { hideUnusable } from '../route-access.js';

const MW = readFileSync(resolve(__dirname, '../windows/management-window.html'), 'utf8');

/** The real sidebar, from the window's own markup, under a title bar. */
function realSidebar() {
  const doc = new DOMParser().parseFromString(MW, 'text/html');
  document.body.innerHTML = `<div id="management-window-header"><svg class="mgmt-title-ic"><use href="#i-management"></use></svg>
    <span id="management-header-title-text">Settings</span></div>`;
  document.body.append(/** @type {Element} */ (doc.querySelector('.mgmt-sidebar-nav')));
  // Storage's pages: the pools are a part of Drives and pools (setui-b), found by the pane around them
  document.body.append(/** @type {Element} */ (doc.getElementById('mgmt-sec-storage')));
}

// ids that leave Settings: App Center's own window, Kib's window (its settings too, setui-b), the
// Calendar app, the Virtual Machines' settings, and Performance, a page with no sidebar entry (setui-b)
const APP_SECTIONS = new Set(['mgmt-sec-docker', 'mgmt-sec-ai', 'mgmt-sec-vms', 'mgmt-sec-activity']);
// and the alerts' pages: the Notification Center's own Settings (notifcv-a)
const NOTIF_PANES = new Set(['mgmt-pane-notifications', 'mgmt-pane-my-alerts']);
const LEAVES = (id, to) =>
  APP_SECTIONS.has(to.section) ||
  CALENDAR_IDS.has(id) ||
  NOTIF_PANES.has(id) ||
  NOTIF_PANES.has(to.pane || '') ||
  /ai-(chat|rag|visual)|^(chatbot|chat|rag)$/.test(id);

/** The page an old id opens, as showSection finds it: the id's section and pane, then the sidebar's entry. */
function landing(id) {
  const to = SUBPANE_MAP[id] || { section: id, pane: null };
  return entryFor(to.section, to.pane) || entryFor(to.section, null);
}

describe('the page addresses', () => {
  beforeEach(realSidebar);

  it('every old section and pane id (SUBPANE_MAP) lands on a page of a group, or leaves Settings', () => {
    const lost = [];
    for (const [id, to] of Object.entries(SUBPANE_MAP)) {
      if (LEAVES(id, to)) continue;
      const page = landing(id)?.getAttribute('data-settings-page');
      if (!page || !groupOf(landing(id))) lost.push(id);
    }
    expect(lost).toEqual([]);
  });

  it('every route that opens Settings (links, alerts, Start, the phone) lands on a page', () => {
    const open = vi.fn();
    window.openManagementSection = open;
    const lost = [];
    for (const [name, go] of Object.entries(ROUTES)) {
      open.mockClear();
      try {
        go();
      } catch {
        /* routes into other windows that this test does not build */
      }
      const id = open.mock.calls[0]?.[0];
      if (!id || LEAVES(id, SUBPANE_MAP[id] || { section: id })) continue;
      const page = landing(id)?.getAttribute('data-settings-page');
      if (!page) lost.push(`${name} → ${id}`);
    }
    expect(lost).toEqual([]);
    delete window.openManagementSection;
  });

  it('old names land where the new groups say: a table of the main ones', () => {
    const table = {
      'mgmt-pane-account': 'you/account',
      'mgmt-sec-wallpaper': 'you/look',
      'mgmt-pane-dock': 'you/desktop', // its own page since setcv-b (SettingsMap)
      timezone: 'you/language',
      'mgmt-pane-users': 'people/people',
      'mgmt-pane-storage-topo': 'storage/drives',
      'mgmt-pane-storage-shares': 'folders/folders',
      'mgmt-pane-backups': 'backup/safe', // Backup's first page (setcv-e)
      'mgmt-pane-apps': 'apps/apps',
      'mgmt-pane-network-ports': 'network/services', // Network's pages (setcv-f)
      'mgmt-pane-network-wireguard': 'away/away',
      'mgmt-sec-system-group': 'security/security',
      'mgmt-pane-connections': 'security/keys',
      'mgmt-pane-hardware-fans': 'hardware/hardware',
      ups: 'hardware/power',
      'mgmt-pane-about': 'system/about',
      diagnostics: 'system/diagnostics',
      'mgmt-pane-storage-care': 'storage/care',
    };
    for (const [id, page] of Object.entries(table))
      expect(landing(id)?.getAttribute('data-settings-page'), id).toBe(page);
  });

  it('the alerts’ old addresses still name their panes, which open the Notification Center’s Settings', () => {
    for (const [address, pane] of [
      ['settings/notifications/notifications', 'mgmt-pane-notifications'],
      ['settings/apps/notifications', 'mgmt-pane-notifications'],
      ['settings/you/alerts', 'mgmt-pane-my-alerts'],
    ])
      expect(settingsTarget(address)).toEqual({ hub: false, section: 'mgmt-sec-system-group', pane });
  });

  it('an address names a page, a group (its first page this person may open) or the Overview', () => {
    expect(settingsTarget('settings/storage/drives')).toEqual({
      hub: false,
      section: 'mgmt-sec-storage',
      pane: 'mgmt-pane-chassis-twin',
    });
    // a renamed page's old address (setui-b): Connections is Keys for apps and scripts (polish-b)
    expect(settingsTarget('settings/security/connections')).toEqual({
      hub: false,
      section: 'mgmt-sec-system-group',
      pane: 'mgmt-pane-connections',
    });
    expect(pageEntry('settings/you')?.getAttribute('data-settings-page')).toBe('you/account');
    expect(pageEntry('storage/nothing')?.getAttribute('data-settings-page')).toBe('storage/storage'); // a page that moved: Storage's one page (setcv-a)
    expect(settingsTarget('settings/overview')?.hub).toBe(true);
    expect(settingsTarget('management-hub-view')?.hub).toBe(true);
    expect(settingsTarget('settings/no-such')?.hub).toBe(true); // an unknown name: the Overview, not a blank page
    expect(settingsTarget('mgmt-pane-users')).toBeNull(); // an old id: showSection maps it itself
    expect(pageEntry('../x')).toBeNull();
    expect(pageEntry('system/machine')?.getAttribute('data-settings-page')).toBe('system/about'); // split up (setui-b)
    // Kib's, the machines' and Performance's pages left the sidebar for their apps (setui-b)
    expect(pageEntry('settings/apps')?.getAttribute('data-settings-page')).toBe('apps/apps');
    expect(settingsTarget('settings/apps/kib')).toEqual({
      hub: false,
      section: 'mgmt-sec-ai',
      pane: 'mgmt-pane-ai-index',
    });
    expect(settingsTarget('settings/apps/vms/')?.section).toBe('mgmt-sec-vms');
    expect(settingsTarget('settings/apps/performance')?.pane).toBe('mgmt-pane-metrics');
    const apps = /** @type {HTMLElement} */ (document.querySelector('[data-settings-group="apps"]'));
    expect(firstPage(apps)?.getAttribute('data-settings-page')).toBe('apps/apps');
    expect(addressOf('')).toBe('#/settings/overview');
  });

  it('the router knows the addresses and opens their page', () => {
    const open = vi.fn();
    window.openManagementSection = open;
    expect(routeFromHash('#/settings/storage/drives')).toBe('settings');
    expect(routeFromHash('#/settings/apps')).toBe('settings');
    expect(openRoute('#/settings/away/away')).toBe(true);
    expect(open).toHaveBeenLastCalledWith('settings/away/away');
    expect(openRoute('#/settings')).toBe(true); // older alerts about sign-ins and tokens: Security still
    expect(open).toHaveBeenLastCalledWith('mgmt-sec-system-group');
    expect(routeFromHash('#/settings/Bad')).toBeNull();
    delete window.openManagementSection;
  });
});

describe('the groups follow the open page and the person', () => {
  beforeEach(() => {
    realSidebar();
    history.replaceState(null, '', '/');
  });
  afterEach(() => history.replaceState(null, '', '/'));

  it('opens the group of the open page, names the window after the page and writes its address', () => {
    const conn = /** @type {HTMLElement} */ (document.querySelector('[data-settings-page="security/keys"]'));
    const group = syncSettingsNav(conn);
    expect(group?.getAttribute('data-settings-group')).toBe('security');
    expect(group?.getAttribute('aria-expanded')).toBe('true');
    expect(document.getElementById('mgmt-pages-security')?.hidden).toBe(false);
    expect(document.getElementById('mgmt-pages-you')?.hidden).toBe(true);
    expect(document.getElementById('management-header-title-text')?.textContent).toBe('Keys for apps and scripts');
    expect(document.querySelector('.mgmt-title-ic use')?.getAttribute('href')).toBe('#i-shield');
    expect(location.hash).toBe('#/settings/security/keys');
    syncSettingsNav(document.querySelector('[data-mgmt-target="management-hub-view"]'));
    expect(document.getElementById('mgmt-pages-security')?.hidden).toBe(true);
    expect(document.getElementById('management-header-title-text')?.textContent).toBe('Settings');
    expect(syncSettingsNav(null)).toBeNull(); // a page with no entry changes nothing
  });

  it('moving between pages goes on the history; the first page replaces the link that opened it', () => {
    history.replaceState(null, '', '/#/storage');
    const length = history.length;
    expect(writeAddress('storage/drives')).toBe(true);
    expect(location.hash).toBe('#/settings/storage/drives');
    expect(history.length).toBe(length); // replaced
    expect(writeAddress('backup/backup')).toBe(true);
    expect(history.length).toBe(length + 1); // a step Back comes back to
    expect(writeAddress('backup/backup')).toBe(false); // the same page: nothing
    document.body.classList.add('phone-shell');
    writeAddress('people/people');
    expect(history.length).toBe(length + 1); // the phone's Back has its own steps
    document.body.classList.remove('phone-shell');
    expect(clearAddress()).toBe(true);
    expect(location.hash).toBe('');
    expect(clearAddress()).toBe(false);
  });

  it('a click on a group of several pages opens its first page; a group with nothing left for the person hides', () => {
    const opened = vi.fn();
    const account = /** @type {HTMLElement} */ (document.querySelector('[data-settings-page="you/account"]'));
    account.addEventListener('click', opened);
    expect(wireSettingsNav()).toBe(true);
    expect(wireSettingsNav()).toBe(false); // once
    /** @type {HTMLElement} */ (document.querySelector('[data-settings-group="you"]')).click();
    expect(opened).toHaveBeenCalled();
    // This machine shows only on Kiboto OS for administrators; a family member sees About only
    hideUnusable(document, { username: 'jo', role_id: 'share_user', scopes: ['shares:read', 'system:view'] });
    syncGroups();
    const shown = (g) => !(/** @type {HTMLElement} */ (document.querySelector(`[data-settings-group="${g}"]`)).hidden);
    // Apps: the photos, videos, files and calendar this person opens (setui-b)
    expect(['you', 'system', 'apps', 'security', 'hardware'].map(shown)).toEqual([true, true, true, false, false]);
    hideUnusable(document, { username: 'sam', role_id: 'admin', scopes: ['*'] });
    syncGroups();
    expect(['apps', 'security', 'hardware'].map(shown)).toEqual([true, true, true]);
  });

  it('a page hidden later hides its group by itself', async () => {
    wireSettingsNav();
    for (const p of document.querySelectorAll('#mgmt-pages-hardware [data-settings-page]'))
      /** @type {HTMLElement} */ (p).hidden = true;
    await vi.waitFor(() =>
      expect(/** @type {HTMLElement} */ (document.querySelector('[data-settings-group="hardware"]')).hidden).toBe(true)
    );
  });
});
