/**
 * The Settings sidebar as groups (setui-a): Overview, then twelve groups; a group of several pages opens
 * its pages under it. Every page has its own address, #/settings/<group>/<page> (the Overview:
 * #/settings/overview), written to the address bar as the person moves (Back comes back), and every
 * older name of a page (a route, a section or pane id, a notification's link) lands on the page that
 * holds it now, because the sidebar's markup names the section and pane of each page
 * (management-window.html, data-settings-page).
 */
import { t } from '../../i18n.js';
import { KibotoEventBus } from '../../event-bus.js';
import { EMPTY_GROUP, NOT_HERE, mark, tidyHeadings } from '../../hide-marks.js';
import { clearWindowRouteHash, mirrorRouteHash } from '../../route-hash.js';

const ITEM = '.mgmt-sidebar-item';
const PATH = /^[a-z]+(?:\/[a-z]+)?$/;
const HUB = 'management-hub-view';
// pages that were renamed or split (setui-b): an old address lands on the page that holds it now
// (setcv-e) Backup became six pages: its one page's address opens the first, "Are your files safe?";
// (setcv-f) Network five, its one page's address opening the first, Home network
const RENAMED = {
  'security/connections': 'security/keys',
  'system/machine': 'system/about',
  'backup/backup': 'backup/safe',
  'network/network': 'network/home',
  'system/services': 'system/tasks', // Services and scripts became Scheduled tasks (sched-1)
};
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
  const exact = /** @type {HTMLElement | null} */ (root.querySelector(`${ITEM}[data-settings-page="${p}"]`));
  // Front panel on a machine without one (or before the machine has said): the Hardware page, which
  // holds the same tabs where they exist (setcv-e)
  if (exact && p === 'hardware/front' && exact.hidden) return pageEntry('hardware/hardware', root);
  if (exact) return exact;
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

/** Whether Settings is closed or minimized: a page drawn then (a language that arrived, a page whose
 *  part loaded late) does not put its address back, or the next reload would open Settings again. */
export function settingsAway(win = window) {
  const dm = /** @type {any} */ (win)?.DockManager;
  if (!dm?.windows) return false; // no window manager here: nothing says it is away
  const rec = dm.windows.management;
  return !rec || Boolean(rec.closed || rec.minimized);
}

/** Mirrors the open Settings page into Tier-1 session storage and replaces the URL without pushing history. */
export function writeAddress(page, win = window) {
  if (settingsAway(win)) return false;
  return mirrorRouteHash('management', addressOf(page), win);
}

/** Settings has just opened (or come back): the page it shows (its entry stands out in the sidebar)
 *  writes its address now. */
export function writeOpenAddress(root = document, win = window) {
  const page = root
    .querySelector(`${ITEM}[aria-current="page"][data-settings-page]`)
    ?.getAttribute('data-settings-page');
  return page ? writeAddress(page, win) : false;
}

/** Settings closed or minimized: clears its mirrored hash so a reload does not reopen or unminimize it. */
export function clearAddress(win = window) {
  fromHome = false; // the next opening starts afresh: Back closes until the Overview was shown
  lastWasHub = false;
  return clearWindowRouteHash('management', undefined, win);
}

/** Goes to the Overview (a phone's "‹ Settings"), and puts the focus in its Find a setting field when
 *  asked (the search icon beside it). */
export function toOverview(find = false, root = document) {
  const home = /** @type {HTMLElement | null} */ (root.querySelector(`${ITEM}[data-mgmt-target="${HUB}"]`));
  if (!home || home.hidden) return false;
  home.click();
  // the Overview shows as the click is handled; focus once it can take it
  const field = () => /** @type {HTMLElement | null} */ (root.getElementById?.('mgmt-phone-search') || null);
  if (find) setTimeout(() => field()?.focus(), 0);
  return true;
}

const SVG = 'http://www.w3.org/2000/svg';
function icon(path) {
  const svg = document.createElementNS(SVG, 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('aria-hidden', 'true');
  const p = document.createElementNS(SVG, 'path');
  p.setAttribute('d', path);
  svg.append(p);
  return svg;
}

/**
 * A phone's head of every Settings page (setcv-e, the SettingsPhonePage board): "‹ Settings" back to the
 * Overview and a search icon on one line, then the page's name in big letters. Only phones show it
 * (60-mgmt-window.css); a page that draws its own head shows the line and not the name.
 * @param {HTMLElement} head the page head (#mgmt-page-head)
 * @param {Element} entry the open page's sidebar entry
 */
export function phoneBar(head, entry, root = document) {
  let bar = head.querySelector('.mgmt-phone-bar');
  if (!bar) {
    bar = document.createElement('div');
    bar.className = 'mgmt-phone-bar';
    const back = document.createElement('button');
    back.type = 'button';
    back.className = 'mgmt-phone-back';
    back.append(icon('M15 18l-6-6 6-6'), document.createElement('span'));
    back.addEventListener('click', () => toOverview(false, root));
    const find = document.createElement('button');
    find.type = 'button';
    find.className = 'mgmt-phone-find';
    find.append(icon('M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14z M20 20l-4-4'));
    find.addEventListener('click', () => toOverview(true, root));
    const name = document.createElement('p'); // not a heading: each page's own headings start below it
    name.className = 'mgmt-phone-name';
    bar.append(back, find);
    head.prepend(bar, name);
  }
  /** @type {HTMLElement} */ (bar.querySelector('.mgmt-phone-back span')).textContent = t('mgmt.title', 'Settings');
  bar.querySelector('.mgmt-phone-find')?.setAttribute('aria-label', t('mgmt.sidebar_search', 'Find a setting'));
  const name = /** @type {HTMLElement} */ (head.querySelector('.mgmt-phone-name'));
  name.textContent = entry.querySelector('.mgmt-sidebar-text')?.textContent?.trim() || '';
  return bar;
}

/**
 * Pages that are parts of one pane (setcv-e: Backup's six pages, Security's check and Sign-in rules;
 * setcv-f: People's, Shared folders' and Network's five each):
 * only the open page's part shows. The part is the one the page's entry names, or holds what it names;
 * an entry that names the whole pane opens its first part. Nothing changes for any other page.
 * @param {Element | null} entry the open page's sidebar entry
 * @returns {HTMLElement | null} the part shown
 */
export function showPart(entry, root = document) {
  const id = entry?.getAttribute('data-mgmt-pane');
  const named = id && root.getElementById ? root.getElementById(id) : null;
  if (!named) return null;
  const part = /** @type {HTMLElement | null} */ (
    named.classList.contains('mgmt-tab-pane') ? named.querySelector(':scope > .set-part') : named.closest('.set-part')
  );
  if (!part?.parentElement) return null;
  for (const p of part.parentElement.querySelectorAll(':scope > .set-part'))
    /** @type {HTMLElement} */ (p).hidden = p !== part;
  return part;
}

// groups whose Overview line stays on the Overview: Hardware & power's ("UPS 100 % · Quiet · 34 °C")
// says nothing on its pages, which show the UPS, the fans and the temperatures themselves (fpfix-a)
export const NO_PAGE_LINE = new Set(['hardware']);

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
  // a page that draws its own head (Storage) has none of this one, but on a phone its bar (setcv-e)
  const own = entry.hasAttribute('data-own-head');
  const phone = !!document.body?.classList.contains('phone-shell');
  head.hidden = hub || (own && !phone);
  if (head.hidden) return head;
  head.classList.toggle('is-own', own);
  phoneBar(head, entry, root);
  if (own) return head;
  const name = /** @type {HTMLElement | null} */ (group)?.dataset.settingsGroup || '';
  // a page marked data-no-group-line says its own state further down: Backup's pages repeated the
  // group's "No copy outside this NAS yet" on every one of them, only "Are your files safe?" keeps it
  const row =
    name && !NO_PAGE_LINE.has(name) && !entry.hasAttribute('data-no-group-line')
      ? root.querySelector(`.mgmt-home-row[data-home-group="${name}"] .mgmt-home-row-line`)
      : null;
  const line = /** @type {HTMLElement} */ (head.querySelector('.mgmt-page-line'));
  // and what the page itself adds (data-page-line: Backup's "1 folder without a copy elsewhere")
  line.textContent = [row?.textContent?.trim(), entry.getAttribute('data-page-line')].filter(Boolean).join(' · ');
  line.hidden = !line.textContent;
  const saves = /** @type {HTMLElement} */ (head.querySelector('.mgmt-page-saves'));
  saves.textContent = t('setc.saves_now', 'Changes save at once.');
  saves.hidden = !entry.hasAttribute('data-saves-now');
  return head;
}

// pages drawn to their boards by settings-pages.js (setcv-c), loaded when one of them opens
const DRAWN = ['you/look', 'you/desktop', 'away/away', 'system/about', 'system/updates'];

/** @type {any} settings-pages.js once it is in: a page is then drawn in the frame it shows in */
let pagesCode = null;

/** Loads what the drawn pages are drawn with (settings-pages.js, and Kib's card for Look); Settings ›
 *  Look's part waits for it (main.js), so a refresh with Look open draws the page whole at once. */
export function loadDrawnPages() {
  // both at once: Kib's card does not wait for the pages' code to ask for it
  return Promise.all([import('./settings-pages.js'), import('../kib-look-card.js')]).then(([m]) =>
    Promise.resolve(m.loadLookCard?.()).then(() => {
      pagesCode = m;
      return m;
    })
  );
}

/** The open page is named on the window (its layout follows it) and a drawn page is drawn. */
export function drawPageOf(page, root = document) {
  const win = root.getElementById?.('management-window');
  if (win) win.dataset.settingsAt = page || '';
  // a page head's "Settings" (My account, Keys, Updates draw theirs in the page): one listener, as
  // settings-pages.js's, which then finds it there
  if (win && !win.dataset.pageLinks) {
    win.dataset.pageLinks = '1';
    win.addEventListener('click', (e) => {
      const link = e.target instanceof Element ? e.target.closest('[data-open-page]') : null;
      if (link) /** @type {any} */ (window).openManagementSection?.(link.getAttribute('data-open-page'));
    });
  }
  if (!DRAWN.includes(page || '')) return false;
  if (pagesCode) pagesCode.drawPage(page, root);
  else
    loadDrawnPages()
      .then((m) => m.drawPage(page, root))
      .catch(() => {});
  return true;
}

/**
 * Back on a phone (phone-shell.js calls the window's pageBack): a page opened from the Overview's
 * list goes back to the list; anything else lets the phone close Settings.
 * @returns {boolean} true when Back was handled here
 */
export function settingsBack(root = document) {
  if (!fromHome || lastWasHub) return false;
  return toOverview(false, root);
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
  if (title && name) {
    title.textContent = name;
    // the words are translated again when a language arrives (applyTranslations): the title keeps the
    // page's name, not the "Settings" of the window's markup
    const key = hub ? 'mgmt.title' : entry.querySelector('.mgmt-sidebar-text')?.getAttribute('data-i18n');
    if (key) title.setAttribute('data-i18n', key);
    else title.removeAttribute('data-i18n');
  }
  // the window as a landmark says Settings and the page (setcv-e): a page named as its first card
  // ("Are your files safe?") would otherwise name two regions alike
  const winEl = root.getElementById?.('management-window');
  if (winEl && name) {
    winEl.removeAttribute('aria-labelledby');
    winEl.setAttribute('aria-label', hub ? name : `${t('mgmt.title', 'Settings')}: ${name}`);
  }
  const icon = root.querySelector('#management-window-header .mgmt-title-ic use');
  const own = hub ? '' : group?.querySelector('.mgmt-sidebar-svg use')?.getAttribute('href');
  if (icon) icon.setAttribute('href', own || '#i-management');
  fromHome = !hub && (lastWasHub || fromHome);
  lastWasHub = hub;
  if (!hub) showPart(entry, root); // before the page's cards load: a hidden part loads when it is shown
  syncPageHead(entry, group, hub, root);
  const page = entry.getAttribute('data-settings-page');
  if (page) writeAddress(page, win);
  drawPageOf(page, root);
  if (document.body?.classList.contains('phone-shell')) {
    const canHub = Boolean(root.querySelector(`${ITEM}[data-mgmt-target="${HUB}"]:not([hidden])`));
    KibotoEventBus.emit('phone:header', {
      pageId: 'management-window',
      title: name || t('mgmt.title', 'Settings'),
      backLabel: !hub && canHub ? t('mgmt.title', 'Settings') : '',
      onBack: !hub && canHub ? () => toOverview(false, root) : null,
      primaryAction:
        !hub && canHub
          ? {
              label: t('icon.search', 'Search'),
              ariaLabel: t('mgmt.sidebar_search', 'Find a setting'),
              onClick: () => toOverview(true, root),
            }
          : null,
    });
  }
  return group;
}

// the front panel's parts on the Hardware page, in the order its entry opens the first one found
const FRONT = {
  lcd: ['mgmt-pane-hardware-lcd'],
  led: ['mgmt-pane-hardware-led'],
  copy: ['mgmt-pane-hardware-copy', 'mgmt-pane-copy'],
};

/**
 * Hardware & power › Front panel (setcv-e, SettingsMap): shown only where the machine has a front
 * screen, a light bar or a copy button, as their tabs on the Hardware page are. It opens the first of
 * them (on a machine whose screen Kiboto drives, the Front panel app: management.js openInApp) and
 * stands for all three, so their tabs keep it current.
 * @param {{lcd?: boolean, led?: boolean, copy?: boolean}} has what the machine has (hw-overview.js)
 */
export function syncFrontEntry(has, root = document) {
  const entry = /** @type {HTMLElement | null} */ (root.querySelector(`${ITEM}[data-settings-page="hardware/front"]`));
  if (!entry) return null;
  const found = Object.keys(FRONT).filter((k) => has?.[/** @type {'lcd' | 'led' | 'copy'} */ (k)]);
  mark(entry, NOT_HERE, !found.length);
  if (!found.length) return entry;
  entry.dataset.mgmtPane = FRONT[/** @type {'lcd' | 'led' | 'copy'} */ (found[0])][0];
  entry.dataset.mgmtAlso = found.flatMap((k) => FRONT[/** @type {'lcd' | 'led' | 'copy'} */ (k)]).join(' ');
  return entry;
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
