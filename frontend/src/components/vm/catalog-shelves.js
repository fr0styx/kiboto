/**
 * The download catalog's shelves and search, shared by Disc images (Get one) and the new machine's
 * picker: the shelf an entry stands on (its section: Desktop, Server, Network and firewall, Home
 * automation or Other), the chips for the shelves that have something on them, and a search that
 * also finds an entry by its other names (aliases such as "mint", "pfsense" or "omarchy"), its
 * distribution and its shelf's name. Rules and markup only.
 */
import { html } from '../../html.js';
import { t } from '../../i18n.js';

/** The shelves, in the order the chips show them. */
export const SHELVES = ['desktop', 'server', 'network', 'home', 'other'];

/** A shelf's name; "all" is every shelf. */
export function shelfWords(id) {
  return (
    {
      all: t('vmcv.f_all', 'All'),
      desktop: t('vmcat.desktop', 'Desktop'),
      server: t('vmcat.server', 'Server'),
      network: t('vmcat.network', 'Network and firewall'),
      home: t('vmcat.home', 'Home automation'),
      other: t('vmcat.other', 'Other'),
    }[id] || String(id)
  );
}

/**
 * The shelf of a catalog entry. An entry from an older Kiboto has no section: its category says it.
 * @param {any} e
 */
export function shelfOf(e) {
  const section = String(e?.section || '');
  if (SHELVES.includes(section)) return section;
  if (e?.category === 'windows' || e?.guided_url) return 'desktop';
  if (e?.network === 'home' || /home assistant/i.test(String(e?.distribution || e?.name || ''))) return 'home';
  if (e?.category === 'appliance') return 'network';
  if (e?.category === 'drivers') return 'other';
  return 'server';
}

/** Lower case, accents and punctuation gone: "Pop!_OS" reads "pop os". Letters of every script stay. */
const fold = (text) =>
  String(text || '')
    .toLowerCase()
    .normalize('NFKD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/[^\p{L}\p{N}]+/gu, ' ')
    .trim();

/**
 * At most `max` letters added, left out, changed or swapped between a and b (a and b short words).
 * @param {string} a
 * @param {string} b
 * @param {number} max
 */
function near(a, b, max) {
  if (Math.abs(a.length - b.length) > max) return false;
  let prev2 = [];
  let prev = Array.from({ length: b.length + 1 }, (_, j) => j);
  for (let i = 1; i <= a.length; i++) {
    const row = [i];
    let best = i;
    for (let j = 1; j <= b.length; j++) {
      const cost = a[i - 1] === b[j - 1] ? 0 : 1;
      let d = Math.min(prev[j] + 1, row[j - 1] + 1, prev[j - 1] + cost);
      if (i > 1 && j > 1 && a[i - 1] === b[j - 2] && a[i - 2] === b[j - 1]) d = Math.min(d, prev2[j - 2] + 1);
      row.push(d);
      best = Math.min(best, d);
    }
    if (best > max) return false;
    prev2 = prev;
    prev = row;
  }
  return prev[b.length] <= max;
}

/**
 * A typed word with a small slip ("omachy", "ubunut") still finds the word it meant: one slip from
 * four letters, two from eight. The word may be the start of a longer one ("omarc" finds Omarchy).
 * @param {string} w
 * @param {string[]} tokens
 */
function nearWord(w, tokens) {
  if (w.length < 4 || /^\p{N}+$/u.test(w)) return false; // short words and numbers must be exact
  const max = w.length >= 8 ? 2 : 1;
  return tokens.some(
    (tk) => tk.length >= 3 && (near(w, tk, max) || (tk.length > w.length && near(w, tk.slice(0, w.length), max)))
  );
}

/**
 * True when every word typed is found in the entry's name, distribution, version, description, other
 * names or shelf name, allowing a small typing slip in longer words (nearWord). Spaces may be left
 * out: "popos" finds Pop!_OS.
 * @param {any} e a catalog entry (or a picker tile's fields)
 * @param {string} query
 */
export function catalogMatch(e, query) {
  const words = fold(query).split(' ').filter(Boolean);
  if (!words.length) return true;
  const aliases = Array.isArray(e?.aliases) ? e.aliases.join(' ') : '';
  const hay = fold(
    [e?.name, e?.distribution, e?.version, e?.description, aliases, shelfWords(shelfOf(e))].filter(Boolean).join(' ')
  );
  const tight = hay.replace(/ /g, '');
  const tokens = hay.split(' ');
  return words.every((w) => hay.includes(w) || tight.includes(w) || nearWord(w, tokens));
}

/**
 * The entries a shelf and a search leave.
 * @param {any[]} entries
 * @param {string} shelf "all" or a shelf
 * @param {string} query
 */
export function onShelf(entries, shelf = 'all', query = '') {
  return (Array.isArray(entries) ? entries : []).filter(
    (e) => e && (shelf === 'all' || shelfOf(e) === shelf) && catalogMatch(e, query)
  );
}

/**
 * The chips: All, then each shelf something stands on. `attr` names the data attribute a chip
 * carries its shelf in (the two pages listen for their own).
 * @param {string[]} shelves the shelves of the entries shown
 * @param {string} on the chosen chip
 * @param {string} attr
 */
export function shelfChipsHtml(shelves, on, attr) {
  const ids = ['all', ...SHELVES.filter((id) => shelves.includes(id))];
  return html`<div class="vmcr-filters vmcat-shelves" role="group" aria-label="${t('vmcv.show', 'Show')}" data-i18n-aria-label="vmcv.show">${ids.map(
    (id) =>
      html`<button type="button" class="vmcr-chip" ${attr}="${id}" aria-pressed="${on === id ? 'true' : 'false'}">${shelfWords(id)}</button>`
  )}</div>`;
}
