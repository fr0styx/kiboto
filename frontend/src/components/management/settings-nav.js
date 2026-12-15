/**
 * The Settings sidebar as groups (setui-a): Overview, then twelve groups; a group of several pages opens
 * its pages under it. Every page has its own address, #/settings/<group>/<page> (the Overview:
 * #/settings/overview), written to the address bar as the person moves (Back comes back), and every
 * older name of a page (a route, a section or pane id, a notification's link) lands on the page that
 * holds it now, because the sidebar's markup names the section and pane of each page
 * (management-window.html, data-settings-page).
 */
import { t } from '../../i18n.js';
import { EMPTY_GROUP, mark, tidyHeadings } from '../../hide-marks.js';

const ITEM = '.mgmt-sidebar-item';
const PATH = /^[a-z]+(?:\/[a-z]+)?$/;
const HUB = 'management-hub-view';
// pages that were renamed or split (setui-b): an old address lands on the page that holds it now
const RENAMED = { 'security/connections': 'security/keys', 'system/machine': 'system/about' };
// pages that left the sidebar for their apps (setui-b): the old address opens the app's settings
// (management.js openInApp), or Performance's page, which has no sidebar entry
const LEFT = {
  'apps/kib': ['mgmt-sec-ai', 'mgmt-pane-ai-index'],
  'apps/vms': ['mgmt-sec-vms', 'mgmt-pane-vms-list'],
  'apps/performance': ['mgmt-sec-activity', 'mgmt-pane-metrics'],
  // the alerts' pages: the Notification Center's own Settings (notifcv-a)
  'apps/notifications': ['mgmt-sec-system-group', 'mgmt-pane-notifications'],
  'notifications/notifications': ['mgmt-sec-system-group', 'mgmt-pane-notifications'],
  notifications: ['mgmt-sec-system-group', 'mgmt-pane-notifications'],
  'you/alerts': ['mgmt-sec-system-group', 'mgmt-pane-my-alerts'],
};

// a page reached from the Overview's list: on a phone, Back returns to the list (setui-c)
let fromHome = false;
let lastWasHub = false;

/** The group button that holds an entry: the entry itself for a group of one page. */
export function groupOf(entry, root = document) {
  if (!entry) return null;
  if (entry.hasAttribute('data-settings-group')) return entry;
  const pages = entry.closest('.mgmt-sidebar-pages');
  // a group of one page keeps its older pages out of sight (Storage, setcv-a): they open by address
  // and from the page's own links, and the group stands for them
  return pages
    ? root.querySelector(`${ITEM}[aria-controls="${pages.id}"], ${ITEM}[data-more-pages="${pages.id}"]`)
    : null;
}

/** The pages of a group, in order; a group of one page is its own page. */
export function pagesOf(group, root = document) {
  if (!group) return [];
  if (group.hasAttribute('data-settings-page')) return [group];
  const box = root.getElementById ? root.getElementById(group.getAttribute('aria-controls') || '') : null;
  return box ? /** @type {HTMLElement[]} */ (Array.from(box.querySelectorAll(`${ITEM}[data-settings-page]`))) : [];
}

/** The first page of a group this person may open (a page their rights or the machine hide is passed). */
export function firstPage(group, root = document) {
  const pages = pagesOf(group, root);
  return pages.find((p) => !p.hidden) || null;
}

/**
 * The sidebar entry for an address: 'storage/drives', a group alone ('storage', its first page), or
 * 'overview'. Null for a name the sidebar does not have.
 */
export function pageEntry(path, root = document) {
  const p =
    String(path || '')
      .replace(/^settings\/?/, '')
      .replace(/\/$/, '') || 'overview';
  if (!PATH.test(p)) return null;
  if (RENAMED[p]) return pageEntry(RENAMED[p], root);
  const exact = root.querySelector(`${ITEM}[data-settings-page="${p}"]`);
  if (exact) return /** @type {HTMLElement} */ (exact);
  if (p.includes('/')) return pageEntry(p.split('/')[0], root); // a page that moved within its group
  return firstPage(root.querySelector(`${ITEM}[data-settings-group="${p}"]`), root);
}

/**
 * What a Settings address opens: { hub } for the Overview, else the section and pane of its page.
 * Null when `id` is not an address (an old section or pane id: showSection maps those itself).
 * @returns {{hub: boolean, section: string, pane: string | null} | null}
 */
export function settingsTarget(id, root = document) {
  const s = String(id || '');
  if (s !== HUB && !s.startsWith('settings/')) return null;
  const left = LEFT[s.replace(/^settings\//, '').replace(/\/$/, '')];
  if (left) return { hub: false, section: left[0], pane: left[1] };
  const entry = s === HUB ? null : pageEntry(s, root);
  const section = entry?.dataset.mgmtTarget || HUB;
  return { hub: section === HUB, section, pane: entry?.dataset.mgmtPane || null };
}

/** The address of a page as the address bar shows it. */
export const addressOf = (page) => `#/settings/${page || 'overview'}`;

/** Writes the open page's address. Moving between Settings pages goes on the history, so Back comes
 *  back; the first page after opening replaces the address that opened it (an older link such as
 *  #/storage). On a phone the phone's own Back handles the steps (phone-shell.js), so it is replaced. */
export function writeAddress(page, win = window) {
  const hash = addressOf(page);
  const loc = win.location;
  if (!loc || loc.hash === hash) return false;
  const phone = win.document?.body?.classList.contains('phone-shell');
  if (!phone && loc.hash.startsWith('#/settings')) win.history.pushState(null, '', hash);
  else win.history.replaceState(win.history.state, '', hash);
  return true;
}

/** Settings closed: its address leaves the address bar, so a reload does not open it again. */
export function clearAddress(win = window) {
  fromHome = false; // the next opening starts afresh: Back closes until the Overview was shown
  lastWasHub = false;
  const loc = win.location;
  if (!loc?.hash.startsWith('#/settings')) return false;
  win.history.replaceState(win.history.state, '', loc.pathname + loc.search);
  return true;
}

/**
 * The line under a page's name (setui-c, SettingsPage): how its group stands, as the Overview's row
 * says it, and "Changes save at once" on a page where every switch saves as it is changed (marked
 * data-saves-now in the sidebar). One head, moved to the top of the open page; none on the Overview.
 * @param {Element} entry the open page's sidebar entry
 * @param {Element | null} group its group
 * @param {boolean} hub the Overview is open
 */
export function syncPageHead(entry, group, hub, root = document) {
  const content = root.getElementById ? root.getElementById('mgmt-content-pane') : null;
  if (!content) return null;
  let head = /** @type {HTMLElement | null} */ (root.getElementById('mgmt-page-head'));
  if (!head) {
    head = document.createElement('div');
    head.id = 'mgmt-page-head';
    head.className = 'mgmt-page-head';
    const line = document.createElement('p');
    line.className = 'mgmt-page-line';
    const saves = document.createElement('p');
    saves.className = 'mgmt-page-saves';
    saves.setAttribute('data-i18n', 'setc.saves_now');
    head.append(line, saves);
    content.prepend(head);
  }
  head.hidden = hub || entry.hasAttribute('data-own-head'); // a page that draws its own head (Storage)
  if (head.hidden) return head;
  const name = /** @type {HTMLElement | null} */ (group)?.dataset.settingsGroup || '';
  const row = name ? root.querySelector(`.mgmt-home-row[data-home-group="${name}"] .mgmt-home-row-line`) : null;
  const line = /** @type {HTMLElement} */ (head.querySelector('.mgmt-page-line'));
  line.textContent = row?.textContent?.trim() || '';
  line.hidden = !line.textContent;
  const saves = /** @type {HTMLElement} */ (head.querySelector('.mgmt-page-saves'));
  saves.textContent = t('setc.saves_now', 'Changes save at once.');
  saves.hidden = !entry.hasAttribute('data-saves-now');
  return head;
}

// pages drawn to their boards by settings-pages.js (setcv-c), loaded when one of them opens
const DRAWN = ['you/look', 'you/desktop', 'away/away', 'system/about', 'system/updates'];

/** The open page is named on the window (its layout follows it) and a drawn page is drawn. */
export function drawPageOf(page, root = document) {
  const win = root.getElementById?.('management-window');
  if (win) win.dataset.settingsAt = page || '';
  if (!DRAWN.includes(page || '')) return false;
  import('./settings-pages.js').then((m) => m.drawPage(page, root)).catch(() => {});
  return true;
}

/**
 * Back on a phone (phone-shell.js calls the window's pageBack): a page opened from the Overview's
 * list goes back to the list; anything else lets the phone close Settings.
 * @returns {boolean} true when Back was handled here
 */
export function settingsBack(root = document) {
  if (!fromHome || lastWasHub) return false;
  const home = /** @type {HTMLElement | null} */ (root.querySelector(`${ITEM}[data-mgmt-target="${HUB}"]`));
  if (!home || home.hidden) return false;
  home.click();
  return true;
}

/**
 * The open page's group stands out and shows its pages; the others fold. The window's title is the
 * page's name as the sidebar says it ("Connections"; Settings on the Overview), and its icon the
 * group's. The address bar follows. A page with no entry of its own changes nothing here.
 * @param {Element | null} entry the open page's sidebar entry (the Overview's for the Overview)
 */
export function syncSettingsNav(entry, root = document, win = window) {
  if (!entry) return null;
  const group = groupOf(entry, root);
  root.querySelectorAll(`${ITEM}[data-settings-group]`).forEach((g) => {
    const open = g === group;
    g.classList.toggle('is-open', open);
    const box = g.getAttribute('aria-controls');
    if (!box) return;
    g.setAttribute('aria-expanded', String(open));
    const pages = root.getElementById ? root.getElementById(box) : null;
    if (pages) pages.hidden = !open;
  });
  const hub = entry.getAttribute('data-mgmt-target') === HUB;
  // the Overview on a phone has its own big title (setcv-b): the window's strip steps aside
  root.getElementById?.('management-window')?.classList.toggle('is-hub', hub);
  const title = root.getElementById ? root.getElementById('management-header-title-text') : null;
  const name = hub ? t('mgmt.title', 'Settings') : entry.querySelector('.mgmt-sidebar-text')?.textContent?.trim();
  if (title && name) title.textContent = name;
  const icon = root.querySelector('#management-window-header .mgmt-title-ic use');
  const own = hub ? '' : group?.querySelector('.mgmt-sidebar-svg use')?.getAttribute('href');
  if (icon) icon.setAttribute('href', own || '#i-management');
  fromHome = !hub && (lastWasHub || fromHome);
  lastWasHub = hub;
  syncPageHead(entry, group, hub, root);
  const page = entry.getAttribute('data-settings-page');
  if (page) writeAddress(page, win);
  drawPageOf(page, root);
  return group;
}

/** A group whose pages are all hidden (rights, a part the machine lacks) is hidden too, and a cluster
 *  line with nothing under it goes. */
export function syncGroups(root = document) {
  root.querySelectorAll(`${ITEM}[data-settings-group][aria-controls]`).forEach((g) => {
    const empty = !pagesOf(g, root).some((p) => !p.hidden);
    if (g.hasAttribute(EMPTY_GROUP) !== empty) mark(g, EMPTY_GROUP, empty);
  });
  tidyHeadings(root);
}

/** A click on a group of several pages opens its first page; the groups follow the pages' rights. */
export function wireSettingsNav(root = document) {
  const nav = root.querySelector('.mgmt-sidebar-nav');
  if (!nav || nav.hasAttribute('data-groups-wired')) return false;
  nav.setAttribute('data-groups-wired', '');
  nav.querySelectorAll(`${ITEM}[data-settings-group][aria-controls]`).forEach((g) => {
    g.addEventListener('click', () => firstPage(g, root)?.click());
  });
  syncGroups(root);
  if (typeof MutationObserver === 'function') {
    // a page shown or hidden later (the session's rights, This machine on Kiboto OS) shows or hides its group
    new MutationObserver((records) => {
      if (records.some((r) => /** @type {Element} */ (r.target).matches?.('[data-settings-page]'))) syncGroups(root);
    }).observe(nav, { subtree: true, attributes: true, attributeFilter: ['hidden'] });
  }
  return true;
}
