/**
 * The one search matcher: Start's search finds and ranks apps, and Spotlight's index (Settings
 * pages, actions), with the same rules.
 *
 * - Folding: accents, width and case do not count ("Ｃafé" is "cafe"), ß is ss, ı is i, and a German
 *   name with ä, ö or ü is also found typed with ae, oe or ue ("Muell" finds "Müll").
 * - Fixed tiers (lower is better), so results do not reshuffle while the same word is typed.
 * - A word still being composed with an input method (Chinese, Japanese) is not searched, and the
 *   Enter that confirms it opens nothing.
 *
 * Loaded with the Start panel, or with Spotlight's index: never in the first load.
 */

const EXTRA = { ß: 'ss', ı: 'i', ø: 'o', æ: 'ae', œ: 'oe', đ: 'd', ł: 'l', þ: 'th' };
const UMLAUT = { ä: 'ae', ö: 'oe', ü: 'ue', Ä: 'Ae', Ö: 'Oe', Ü: 'Ue' };
// Kana, CJK ideographs (with extension A), CJK compatibility ideographs and Hangul, written as escapes: a
// look-alike character once started the compatibility range at U+8C48, taking in Yi, the surrogates and
// the private-use area
const CJK = /[\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff\uac00-\ud7af]/;

/** Accent, width and case folding: "Ｃafé" and "cafe" are the same; ß is ss. */
export function fold(text) {
  return String(text || '')
    .normalize('NFKD')
    .replace(/\p{M}/gu, '')
    .toLowerCase()
    .replace(/[ßıøæœđłþ]/g, (c) => EXTRA[/** @type {keyof typeof EXTRA} */ (c)]);
}

/** A text as it may be typed: folded, and with ä written ae as well when it has an umlaut. */
function forms(text) {
  const raw = String(text || '');
  const plain = fold(raw);
  if (!/[äöüÄÖÜ]/.test(raw)) return [plain];
  return [plain, fold(raw.replace(/[äöüÄÖÜ]/g, (c) => UMLAUT[/** @type {keyof typeof UMLAUT} */ (c)]))];
}

function split(folded) {
  return folded.split(/[^\p{L}\p{N}]+/u).filter(Boolean);
}

function spaced(text) {
  return String(text || '')
    .replace(/([a-z])([A-Z])/g, '$1 $2')
    .replace(/([぀-ヿ㐀-鿿]+)/g, ' $1 ');
}

/** The words of a name, folded: split on spaces, punctuation and camelCase; each Han or kana run
 *  is a word of its own. */
export function words(text) {
  return split(fold(spaced(text)));
}

/** The words of a text in every form it may be typed in. */
function allWords(text) {
  return forms(spaced(text)).flatMap(split);
}

/** One edit apart (a letter added, dropped, changed or two swapped): "fiels" finds "files". */
export function oneEditApart(a, b) {
  if (a === b) return true;
  if (Math.abs(a.length - b.length) > 1) return false;
  let i = 0;
  while (i < a.length && i < b.length && a[i] === b[i]) i++;
  if (a.length === b.length) {
    if (a.slice(i + 1) === b.slice(i + 1)) return true; // changed
    return a[i] === b[i + 1] && a[i + 1] === b[i] && a.slice(i + 2) === b.slice(i + 2); // swapped
  }
  const [long, short] = a.length > b.length ? [a, b] : [b, a];
  return long.slice(i + 1) === short.slice(i);
}

/**
 * @typedef {object} Searchable
 * @property {string} name what the entry is called, in the reader's language
 * @property {string} [alt] its English name when the reader's language is another, matched like the name
 * @property {string[]} [keys] more words that find it
 * @property {string} [sub] its line of explanation, found by a part of a word
 */

/** The tier of a match on the name alone, or 0. */
function nameTier(q, name) {
  const names = forms(name);
  if (names.includes(q)) return 1;
  if (names.some((n) => n.startsWith(q))) return 2;
  const ws = allWords(name);
  if (ws.some((w) => w.startsWith(q))) return 3;
  const plain = words(name);
  if (
    plain.length > 1 &&
    plain
      .map((w) => w[0])
      .join('')
      .startsWith(q)
  )
    return 4;
  return 0;
}

/**
 * How well a query matches an entry, as a fixed tier (lower is better), or 0 for no match (the English
 * name, in another language, counts as the name):
 * 1 the whole name, 2 the start of the name, 3 the start of a word in the name, 4 the initials,
 * 5 the start of a search word, 6 anywhere in the name, the search words or the line under it
 * (2+ letters; one Han character is enough), 7 one typo away from the start of a word (4+ letters).
 * @param {string} query folded query
 * @param {Searchable} item
 */
export function tier(query, item) {
  const q = query.trim();
  if (!q) return 0;
  const byName = nameTier(q, item.name) || (item.alt ? nameTier(q, item.alt) : 0);
  if (byName) return byName;
  const keys = (item.keys || []).filter((k) => typeof k === 'string');
  const keyForms = keys.flatMap(forms);
  if (keyForms.some((k) => k.startsWith(q)) || keys.flatMap(allWords).some((w) => w.startsWith(q))) return 5;
  if (q.length >= 2 || CJK.test(q)) {
    const texts = [...forms(item.name), ...forms(item.alt || ''), ...keyForms, ...forms(item.sub)];
    if (texts.some((s) => s.includes(q))) return 6;
  }
  if (q.length >= 4) {
    const near = (/** @type {string} */ w) =>
      [q.length - 1, q.length, q.length + 1].some((n) => n > 0 && oneEditApart(q, w.slice(0, n)));
    if ([item.name, item.alt || ''].flatMap(allWords).some(near) || keys.flatMap(allWords).some(near)) return 7;
  }
  return 0;
}

/**
 * The entries that match, best first; ties by name in the reader's language. `view` reads an entry
 * as {name, keys, sub} when it is shaped otherwise (Spotlight's {title, keywords, subtitle}).
 * @template T
 * @param {string} query
 * @param {T[]} items
 * @param {string} [locale]
 * @param {(item: T) => Searchable} [view]
 * @returns {T[]}
 */
export function search(query, items, locale, view = (item) => /** @type {any} */ (item)) {
  const q = fold(query).trim();
  if (!q) return [];
  const collator = new Intl.Collator(locale || undefined, { numeric: true, sensitivity: 'base' });
  return items
    .map((item) => ({ item, s: view(item), t: tier(q, view(item)) }))
    .filter((r) => r.t > 0)
    .sort((a, b) => a.t - b.t || collator.compare(a.s.name, b.s.name))
    .map((r) => r.item);
}

/**
 * Wires a search box so that a word still being composed with an input method is not searched:
 * `onQuery(text)` runs on each change, and once more when the word is finished. The returned
 * `busy(event)` says whether an Enter only confirms a composed word (Safari ends the composition
 * before that Enter, so keyCode 229 counts too).
 * @param {HTMLInputElement} input
 * @param {(text: string) => void} onQuery
 */
export function imeSafe(input, onQuery) {
  let composing = false;
  input.addEventListener('compositionstart', () => (composing = true));
  input.addEventListener('compositionend', () => {
    composing = false;
    onQuery(input.value);
  });
  input.addEventListener('input', (e) => {
    if (/** @type {InputEvent} */ (e).isComposing || composing) return;
    onQuery(input.value);
  });
  return {
    busy: (/** @type {KeyboardEvent} */ e) => Boolean(e?.isComposing || e?.keyCode === 229 || composing),
  };
}
