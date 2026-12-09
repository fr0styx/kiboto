/**
 * "Search settings": the index read from the window's markup at build time (settings-index-build.mjs)
 * and the cards code draws (settings-extra.js), as entries in the person's language; which of them
 * this person may find; the search; and opening a result where it lives, highlighted.
 */
import { places, entries, mounts } from 'virtual:settings-index';
import { getLanguage, t } from '../../i18n.js';
import { advancedOn } from '../../advanced.js';
import { canOpen, currentUser } from '../../route-access.js';
import { isAdministrator } from '../../admin-only.js';
import { announceA11y } from '../../a11y.js';
import { fold, tier } from '../search-match.js';
import { PAGES, TABS, words } from '../spotlight-pages.js';
import { DRAWN, SYNONYMS } from './settings-extra.js';

const ADMIN = 1;
const ADVANCED = 2;
const HIDDEN_TAB = 4; // a tab shown only where the machine has the part (fans, a light bar, a front screen)
const RANK = { p: 0, t: 1, g: 2, s: 3 };

/**
 * @typedef {object} SettingsEntry
 * @property {string} id
 * @property {'p'|'t'|'g'|'s'} kind a page, a tab, a heading, a setting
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
 */

const sameName = (a, b) => Boolean(b) && fold(a).trim() === fold(b).trim();
const localWords = (key, english) => [...new Set([...words(t(key, english)), ...words(english)])];

/** Every entry of the index, in the current language. */
export function settingsEntries() {
  const drawn = DRAWN.filter(([id]) => mounts[id]).map(([id, key, en, dk, den]) => [
    's',
    key,
    en,
    dk,
    den,
    mounts[id][0],
    `#${id}`,
    mounts[id][1],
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
    if ((kind === 't' || kind === 'g') && sameName(name, page)) continue;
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
  return out;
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
 * Whether this person may find an entry: their rights (the page's place, administrators' cards), and
 * a tab this machine does not show. Advanced does not hide an entry: needsAdvanced() marks it.
 * @param {SettingsEntry} item
 */
export function mayFind(item, user = currentUser(), doc = document) {
  if (item.route && !canOpen(item.route, user)) return false;
  if (item.flags & ADMIN && !isAdministrator(user)) return false;
  if (item.flags & HIDDEN_TAB) {
    const tab = /** @type {HTMLElement | null} */ (liveTab(item.pane, doc));
    if (tab && tab.hidden && !tab.hasAttribute('data-advanced-off')) return false;
  }
  return true;
}

/** Whether an entry shows only with "Show advanced tools", which is off for this person now. */
export const needsAdvanced = (/** @type {SettingsEntry} */ item, on = advancedOn()) =>
  !on && Boolean(item.flags & ADVANCED);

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
    .sort((a, b) => a.at - b.at || RANK[a.item.kind] - RANK[b.item.kind] || collator.compare(a.item.name, b.item.name))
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
  if (isDrawn(now) || (item.kind !== 's' && item.kind !== 'g')) return Promise.resolve(now);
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

/** Two frames: after a window that just opened has put the focus on its own first control
 *  (window-focus.js focuses a restored window in the next frame). */
const afterOpen = () =>
  new Promise((done) => {
    const frame = typeof requestAnimationFrame === 'function' ? requestAnimationFrame : (fn) => setTimeout(fn, 0);
    frame(() => frame(() => done(undefined)));
  });

/** An entry that shows only with Advanced: Settings opens at the switch, which is highlighted, and
 *  the person is told why (the switch is their own choice; a search does not overrule it). Start's
 *  search uses it too (start-model.js). The focus moves once the window has opened, which may first
 *  load it: before, the window's own focus came after and won (VM trial, 9 Dec). */
export async function pointToAdvanced(doc = document) {
  await /** @type {any} */ (window).openManagementWindow?.();
  await afterOpen();
  const row = /** @type {HTMLElement | null} */ (doc.querySelector('.mgmt-advanced-row'));
  const msg = t('sset.adv_hint', 'Turn on “Show advanced tools” at the foot of the sidebar to see this.');
  announceA11y(msg);
  if (!row) return null;
  const hit = highlight(row);
  /** @type {HTMLElement | null} */ (row.querySelector('input'))?.focus({ preventScroll: true });
  return hit;
}

/**
 * Opens a result: its page and tab (a lazy page loads first), then scrolls to it and highlights it.
 * @param {SettingsEntry} item
 * @returns {Promise<Element | null>} the highlighted row, if there is one
 */
export async function openSettingsResult(item, doc = document) {
  if (needsAdvanced(item)) return pointToAdvanced(doc);
  const w = /** @type {any} */ (window);
  w.openManagementWindow?.(item.section, item.pane === item.section ? null : item.pane);
  const el = await waitForAnchor(item, doc);
  return el ? highlight(el) : null;
}
