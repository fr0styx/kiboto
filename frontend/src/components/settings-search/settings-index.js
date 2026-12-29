/**
 * "Search settings": the index read from the window's markup at build time (settings-index-build.mjs),
 * the cards code draws and the apps' own settings (settings-extra.js), as entries in the person's
 * language; which of them this person may find; the search; opening a result where it lives,
 * highlighted; and the same entries for Start's search.
 */
import { places, entries, mounts } from 'virtual:settings-index';
import { getLanguage, t } from '../../i18n.js';
import { canOpen, currentUser } from '../../route-access.js';
import { isAdministrator } from '../../admin-only.js';
import { fold, tier } from '../search-match.js';
import { PAGES, TABS, words } from '../spotlight-pages.js';
import { KibotoEventBus } from '../../event-bus.js';
import { APP_SETTINGS, DRAWN, OS_ONLY, SYNONYMS } from './settings-extra.js';
import { appSetEntries, mayFindSet, openAppSet } from './app-settings-list.js';

const ADMIN = 1;
const HIDDEN_TAB = 4; // a tab shown only where the machine has the part (fans, a light bar, a front screen)
const RANK = { p: 0, a: 0, t: 1, g: 2, s: 3 };

/**
 * @typedef {object} SettingsEntry
 * @property {string} id
 * @property {'p'|'t'|'g'|'s'|'a'} kind a page, a tab, a heading, a setting, an app's own settings
 * @property {string} key its name's i18n key
 * @property {string} name in the person's language
 * @property {string} [alt] the English name, so English words find it in another language too
 * @property {string[]} keys more words that find it
 * @property {string} sub its line of explanation
 * @property {string} path page › tab
 * @property {string} section
 * @property {string} pane
 * @property {string} anchor where it is in the pane ('' for a page or tab)
 * @property {string} route the place whose rights it needs
 * @property {number} flags
 * @property {{app?: string, view?: string, page?: string}} [open] how an app's settings open (kind 'a')
 * @property {string} [app] the name of the app whose own settings it opens (kind 'a', setcv-b)
 * @property {{app: string, part: string, sel: string, src: string, show: any}} [set] one setting of an
 *   app's own (setcv-f, app-settings-list.js): found by who may open that part of the app's Settings
 * @property {string[][]} [need] the rights it needs, each list one of whose rights is enough
 */

const sameName = (a, b) => Boolean(b) && fold(a).trim() === fold(b).trim();
const localWords = (key, english) => [...new Set([...words(t(key, english)), ...words(english)])];

/** Every entry of the index, in the current language. */
export function settingsEntries() {
  const drawn = DRAWN.filter(([id]) => mounts[id]).map(([id, key, en, dk, den, own = 0]) => [
    's',
    key,
    en,
    dk,
    den,
    mounts[id][0],
    `#${id}`,
    mounts[id][1] | Number(own),
  ]);
  const pageWords = Object.fromEntries(PAGES.map((p) => [p[1], [p[3], p[4]]]));
  const tabWords = Object.fromEntries(TABS.map((p) => [p[1], [p[4], p[5]]]));
  const english = getLanguage() === 'en';
  const seen = new Set();
  /** @type {SettingsEntry[]} */
  const out = [];
  for (const [kind, key, en, descKey, descEn, at, anchor, flags] of [...entries, ...drawn]) {
    const place = places[/** @type {number} */ (at)];
    if (!place) continue;
    const [section, pane, pageKey, pageEn, tabKey, tabEn, route, tabFlags, groupKey, groupEn] = place;
    const name = t(String(key), String(en)).trim();
    const page = t(String(pageKey), String(pageEn));
    const tab = tabKey ? t(String(tabKey), String(tabEn)) : '';
    // the way there, from the sidebar's group: "Security › Connections › Single sign-on" (setui-a)
    const group = groupKey ? t(String(groupKey), String(groupEn)) : '';
    const inPage = kind === 't' || !tab || tab === page ? page : `${page} › ${tab}`;
    const path = kind === 'p' ? (sameName(name, group) ? '' : group) : [group, inPage].filter(Boolean).join(' › ');
    const id = `${pane}|${key}|${anchor}`;
    if (!name || seen.has(`${name}|${path}`)) continue;
    seen.add(`${name}|${path}`);
    // a tab or heading named like its page, or a heading named like its tab, is that place again:
    // the page's or the tab's own entry stands for it ("Network" once, not as page and heading)
    if ((kind === 't' || kind === 'g') && (sameName(name, page) || sameName(name, group))) continue; // or its group (setcv-f)
    if (kind === 'g' && sameName(name, tab)) continue;
    const more =
      kind === 'p' && pageWords[String(key)] ? pageWords[String(key)] : kind === 't' && tabWords[String(pane)];
    out.push({
      id,
      kind: /** @type {any} */ (kind),
      key: String(key),
      name,
      alt: english || !en ? undefined : String(en),
      keys: [...(more ? localWords(more[0], more[1]) : []), ...words(SYNONYMS[String(key)] || '')],
      sub: descKey ? t(String(descKey), String(descEn)) : '',
      path,
      section: String(section),
      pane: String(pane),
      anchor: String(anchor || ''),
      route: String(route || ''),
      flags: Number(flags) | Number(tabFlags),
    });
  }
  return [...out, ...appEntries(english), ...appSetEntries(english)];
}

/** The apps' own settings (settings-extra.js APP_SETTINGS): found by the app's name too, with the
 *  way there under them ("Photos › Settings", or the Settings page that holds them). */
function appEntries(english) {
  const settings = t('mgmt.title', 'Settings');
  return APP_SETTINGS.map(([id, route, key, en, appKey, appEn, more, how]) => {
    const app = t(appKey, appEn);
    const name = t(key, en, { app });
    const place = how.mount && mounts[how.mount] ? places[mounts[how.mount][0]] : null;
    const page = place || (how.section && places.find((p) => p[0] === how.section));
    const path = page
      ? [page[9] && t(String(page[8]), String(page[9])), t(String(page[2]), String(page[3]))]
          .filter((w, i, all) => w && !(i && sameName(w, all[0])))
          .join(' › ')
      : `${app} › ${settings}`;
    return {
      id: `app|${id}`,
      kind: /** @type {'a'} */ ('a'),
      key,
      name,
      alt: english ? undefined : en.replace('{app}', appEn),
      keys: [...localWords(appKey, appEn), ...words(more)],
      sub: how.view ? t('setx.from_app', 'Opens in {app}', { app }) : '',
      path,
      section: place ? String(place[0]) : '',
      pane: place ? String(place[1]) : '',
      anchor: place ? `#${how.mount}` : '',
      route,
      flags: place ? Number(mounts[String(how.mount)][1]) : 0,
      open: place ? undefined : how,
      app: how.app ? app : undefined, // the chip that says the app it opens in
    };
  });
}

/** The tab that shows a pane, in the window as it is now (null before Settings has loaded). */
function liveTab(pane, doc) {
  return (
    [...doc.querySelectorAll('.mgmt-inner-tab')].find((el) => {
      const b = /** @type {HTMLElement} */ (el);
      return (b.dataset.tabPanes || b.dataset.tabTarget || '').split(/\s+/).includes(pane);
    }) || null
  );
}

/**
 * Whether this person may find an entry: their rights (the page's place, administrators' cards), a
 * tab this machine does not show, and a setting only Kiboto OS has (time-zone-prefs.js notes the edition).
 * @param {SettingsEntry} item
 */
export function mayFind(item, user = currentUser(), doc = document) {
  if (item.set) return mayFindSet(item, user);
  if (item.route && !canOpen(item.route, user)) return false;
  if (item.flags & ADMIN && !isAdministrator(user)) return false;
  if (item.flags & OS_ONLY && doc.documentElement.dataset.edition !== 'os') return false;
  if (item.flags & HIDDEN_TAB) {
    const tab = /** @type {HTMLElement | null} */ (liveTab(item.pane, doc));
    if (tab && tab.hidden && !tab.hasAttribute('data-in-app')) return false; // in the Front screen app (frontcv-a)
  }
  return true;
}

/** Pages before tabs, headings and single settings; an app's own setting ranks as a single setting. */
const rank = (item) => (item.set ? RANK.s : RANK[item.kind]);

/** Whether the words are one of the entry's synonyms as a whole ("ip" is the Network page): such a
 *  match ranks with the name itself, before a setting that only has the word in its name. */
const synonymFor = (q, item) =>
  String(SYNONYMS[item.key] || '')
    .split(',')
    .some((w) => fold(w).trim() === q);

/**
 * The entries that match, best first: by how well the words match (search-match.js), then pages
 * before tabs, headings and single settings, then by name.
 * @param {string} query
 * @param {SettingsEntry[]} items
 */
export function searchSettings(query, items) {
  const q = fold(query).trim();
  if (!q) return [];
  const collator = new Intl.Collator(getLanguage() || undefined, { numeric: true, sensitivity: 'base' });
  return items
    .map((item) => ({ item, at: synonymFor(q, item) ? 1 : tier(q, item) }))
    .filter((r) => r.at > 0)
    .sort((a, b) => a.at - b.at || rank(a.item) - rank(b.item) || collator.compare(a.item.name, b.item.name))
    .map((r) => r.item);
}

/** The element an entry stands for, once its pane is in the page. */
export function anchorOf(item, doc = document) {
  if (!item.anchor && (item.kind === 'p' || item.kind === 't')) return null;
  const pane = doc.getElementById(item.pane);
  if (!pane || pane.hasAttribute('data-lazy-section')) return null;
  if (item.anchor.startsWith('#')) return doc.getElementById(item.anchor.slice(1));
  return pane.querySelector(item.anchor || `[data-i18n="${item.key}"]`);
}

/** A part that opens when something in it is wanted (data-unfold: My account's password form). */
function unfoldable(el) {
  const box = el.closest('[hidden]');
  return box && box.hasAttribute('data-unfold') && !box.parentElement?.closest('[hidden]') ? box : null;
}

/** Hidden, and not a part that opens by itself. */
const folded = (el) => Boolean(el.closest('[hidden]')) && !unfoldable(el);

/** Whether an anchor is drawn: shown, and a card or mount code fills has its content (the Firewall
 *  card is in the markup hidden and empty until its code has asked the server). */
export function isDrawn(el) {
  if (!el || folded(el)) return false;
  return (
    el.matches('input, select, textarea, button, img') || el.childElementCount > 0 || Boolean(el.textContent?.trim())
  );
}

/** Resolves with the entry's element once it is drawn (a lazy page, a card drawn by code), or null
 *  when it never appears; an element that is there but never drawn within `ms` is given as it is. */
export function waitForAnchor(item, doc = document, ms = 6000) {
  const now = anchorOf(item, doc);
  if (isDrawn(now) || (item.kind !== 's' && item.kind !== 'g' && !item.anchor)) return Promise.resolve(now);
  return new Promise((resolve) => {
    const obs = new MutationObserver(() => {
      const el = anchorOf(item, doc);
      if (isDrawn(el)) finish(el);
    });
    const timer = setTimeout(() => finish(anchorOf(item, doc)), ms);
    function finish(/** @type {Element | null} */ el) {
      obs.disconnect();
      clearTimeout(timer);
      resolve(el);
    }
    obs.observe(doc.body, { childList: true, subtree: true, attributes: true, attributeFilter: ['hidden'] });
  });
}

const reducedMotion = () => Boolean(window.matchMedia?.('(prefers-reduced-motion: reduce)').matches);
const ROW = 'label, section, .kb-card, .drawer-card, .nt-row, .mgmt-card-intro, [class*="-row"]';

/** The row to highlight for an element: the card a mount is, else the row it sits in. */
export function rowOf(el) {
  if (/(-card|-mount|-panel)$/.test(el.id) || el.tagName === 'SECTION') return el;
  const row = el.closest(ROW);
  return row && !row.classList.contains('mgmt-tab-pane') && row.closest('.mgmt-tab-pane, .mgmt-detail-card') ? row : el;
}

/** Scrolls to the element, highlights its row for a moment (still, with less motion) and puts the
 *  focus on it when it is a control. */
export function highlight(el, ms = 2600) {
  if (!el) return null;
  const box = unfoldable(el);
  if (box) box.hidden = false;
  // a button that opens a part in place ("Change password"): the result opens that part too, as a click would
  const controls = el.getAttribute('aria-controls');
  const part = controls ? el.ownerDocument.getElementById(controls) : null;
  if (part && part.hidden && part.hasAttribute('data-unfold')) part.hidden = false;
  // a setting inside a closed fold (Kib's For experts, kibcv-a): open each fold around it
  for (let d = el.closest('details:not([open])'); d; d = d.parentElement?.closest('details:not([open])') || null)
    /** @type {HTMLDetailsElement} */ (d).open = true;
  if (el.closest('[hidden]')) return null;
  const row = /** @type {HTMLElement} */ (rowOf(el));
  const still = reducedMotion();
  row.scrollIntoView?.({ block: 'center', behavior: still ? 'auto' : 'smooth' });
  row.classList.add('sset-hit');
  row.classList.toggle('is-still', still);
  setTimeout(() => row.classList.remove('sset-hit', 'is-still'), ms);
  if (el.matches('input, select, textarea, button, a[href]'))
    /** @type {HTMLElement} */ (el).focus({ preventScroll: true });
  return row;
}

/**
 * Opens a result: its page and tab (a lazy page loads first), then scrolls to it and highlights it.
 * @param {SettingsEntry} item
 * @returns {Promise<Element | null>} the highlighted row, if there is one
 */
export async function openSettingsResult(item, doc = document) {
  const w = /** @type {any} */ (window);
  if (item.set) return openAppSet(item, highlight, doc);
  if (item.open) return openAppSettings(item.open);
  // a pane of several pages (Backup, Security, setcv-e): the page whose part holds the result
  const partOf = (/** @type {Element | null} */ el) =>
    /** @type {HTMLElement | null} */ (el?.closest('.set-part') || null);
  const part = partOf(anchorOf(item, doc));
  w.openManagementWindow?.(item.section, part ? part.id : item.pane === item.section ? null : item.pane);
  const el = await waitForAnchor(item, doc);
  const late = partOf(el); // a card its code drew after the page opened
  if (late?.hidden) w.openManagementWindow?.(item.section, late.id);
  return el ? highlight(el) : null;
}

/** Opens an app's own settings: the app at its Settings view (dock/apps.js APP_VIEW_OPENERS), the app
 *  itself, or the page of Settings that holds them. Nothing to highlight here: the app shows its own. */
export function openAppSettings(/** @type {{app?: string, view?: string, page?: string}} */ how) {
  if (how.page) /** @type {any} */ (window).openManagementSection?.(`settings/${how.page}`);
  else if (how.app) KibotoEventBus.emit('app:open', how.view ? { id: how.app, view: how.view } : { id: how.app });
  return null;
}

/**
 * The settings, headings and apps' settings as entries of Start's search (spotlight.js): pages and tabs
 * are there already (spotlight-pages.js). Each says its way under it and opens like a result here.
 * @param {SettingsEntry[]} [items]
 */
export function startItems(items = settingsEntries()) {
  return items
    .filter((i) => i.kind === 's' || i.kind === 'g' || i.kind === 'a')
    .map((i) => ({
      id: `set:${i.id}`,
      title: i.name,
      subtitle: i.path,
      icon: '',
      category: 'setting',
      keywords: [...i.keys, ...(i.alt ? words(i.alt) : [])],
      may: () => mayFind(i),
      run: () => openSettingsResult(i),
    }));
}
