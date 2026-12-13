/**
 * Files' one search (FM phase 2, filesui-a): results as you type, filter chips (a kind of file, when
 * it changed, its size, whose files, a label), where to look ("In: this folder / Everywhere", and
 * Everywhere asks the index only, so no drive wakes), whether to look inside files, where each
 * result lives and "Show more". The server does the looking (/api/fs/search, which never reads a
 * sleeping disk); this module builds its question and draws the chips. Kib's "find by meaning"
 * stays the ✨ AI switch in the search box.
 */
import { t } from '../i18n.js';
import { isGuest, searchMatch, setSearchMatch } from './fm-content-search.js';
import { labelName, labelOf, labelsInUse } from './fm-labels.js';
import { getPlaces } from './fm-places.js';

export const TYPES = ['', 'photo', 'video', 'audio', 'document', 'archive', 'folder'];
export const WHENS = ['', 'today', 'week', 'month', 'year'];
export const SIZES = ['', 'small', 'medium', 'large', 'huge'];
const MB = 1024 * 1024;
const DAY = 86400;
/** Typed letters wait this long before the server is asked, so a word is asked once. */
export const LIVE_MS = 350;

export const PEOPLE = ['', 'mine', 'others'];

export function noFilters() {
  return { type: '', when: '', size: '', person: '', label: '', scope: 'here' };
}

/** True when a filter narrows the search, so it may run without words. */
export function narrowing(f) {
  return Boolean(f && (f.type || f.when || f.size));
}

/** True when anything differs from a plain search of this folder. */
export function filtersOn(f) {
  return narrowing(f) || Boolean(f?.person || f?.label) || f?.scope === 'everywhere';
}

/**
 * The results the person and label chips keep, told from what the page already knows (the
 * person's own folder, the labels it loaded): "mine" is what lies in My files.
 * @param {any[]} items
 * @param {any} f the filters
 * @param {{ home?: string, label?: (path: string) => string | null | undefined }} [know]
 */
export function keepFound(items, f, know = {}) {
  const home = String(know.home ?? getPlaces()?.home?.path ?? '').replace(/\/+$/, '');
  const label = know.label || labelOf;
  const mine = (/** @type {string} */ p) => Boolean(home) && (p === home || p.startsWith(`${home}/`));
  return items.filter((it) => {
    const path = String(it?.path || '');
    if (f?.person === 'mine' && !mine(path)) return false;
    if (f?.person === 'others' && mine(path)) return false;
    return !f?.label || label(path) === f.label;
  });
}

/** "Changed" as seconds since 1970: the start of today, 7 or 30 days ago, the start of the year. */
export function sinceSeconds(when, now = Date.now()) {
  const d = new Date(now);
  if (when === 'today') return Math.floor(new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime() / 1000);
  if (when === 'week') return Math.floor(now / 1000) - 7 * DAY;
  if (when === 'month') return Math.floor(now / 1000) - 30 * DAY;
  if (when === 'year') return Math.floor(new Date(d.getFullYear(), 0, 1).getTime() / 1000);
  return null;
}

/** A size choice as bytes: { min, max }, either left out. */
export function sizeRange(size) {
  if (size === 'small') return { max: MB };
  if (size === 'medium') return { min: MB, max: 100 * MB };
  if (size === 'large') return { min: 100 * MB, max: 1024 * MB };
  if (size === 'huge') return { min: 1024 * MB };
  return {};
}

/** The server's question for one page of results. */
export function searchUrl({ path, q, filters, offset = 0, limit = 200, now = Date.now() }) {
  const f = filters || noFilters();
  const parts = [
    `path=${encodeURIComponent(path || '')}`,
    `q=${encodeURIComponent(q || '')}`,
    `limit=${limit}`,
    `offset=${offset}`,
  ];
  if (f.scope === 'everywhere') parts.push('scope=everywhere');
  if (TYPES.includes(f.type) && f.type) parts.push(`type=${f.type}`);
  const since = sinceSeconds(f.when, now);
  if (since !== null) parts.push(`modified_after=${since}`);
  const range = sizeRange(f.size);
  if (range.min !== undefined) parts.push(`size_min=${range.min}`);
  if (range.max !== undefined) parts.push(`size_max=${range.max}`);
  return `/api/fs/search?${parts.join('&')}`;
}

function words() {
  return {
    type: [
      t('fmsrch.any_kind', 'Any kind'),
      t('fmsrch.photos', 'Pictures'),
      t('fmsrch.videos', 'Videos'),
      t('fmsrch.music', 'Music'),
      t('fmsrch.documents', 'Documents'),
      t('fmsrch.archives', 'Archives'),
      t('fmsrch.folders', 'Folders'),
    ],
    when: [
      t('fmsrch.any_time', 'Any time'),
      t('fmsrch.today', 'Today'),
      t('fmsrch.week', 'Last 7 days'),
      t('fmsrch.month', 'Last 30 days'),
      t('fmsrch.year', 'This year'),
    ],
    size: [
      t('fmsrch.any_size', 'Any size'),
      t('fmsrch.small', 'Small (under 1 MB)'),
      t('fmsrch.medium', 'Medium (1 to 100 MB)'),
      t('fmsrch.large', 'Large (100 MB to 1 GB)'),
      t('fmsrch.huge', 'Huge (over 1 GB)'),
    ],
  };
}

/** The three kinds the row offers as chips of their own (the board FilesHome); the rest are in "More kinds". */
export const KIND_CHIPS = ['photo', 'video', 'document'];

const KIND_ICONS = {
  photo: 'M3 5h18v14H3z M3 16l5-5 4 4 3-3 6 6 M15.5 9h.01',
  video: 'M3 6h13v12H3z M16 10l5-3v10l-5-3',
  document: 'M6 3h9l4 4v14H6z M14 3v5h5 M9 13h7 M9 17h5',
};

/** A chip that picks one value from a list: its name shows until something is chosen. */
function chip(prefix, name, label, values, names, value) {
  const wrap = document.createElement('label');
  wrap.className = 'fm-chip fm-chip-pick';
  wrap.htmlFor = `${prefix}filter-${name}`;
  const text = document.createElement('span');
  text.className = 'fm-chip-label sr-only';
  text.textContent = label;
  const select = document.createElement('select');
  select.id = `${prefix}filter-${name}`;
  select.className = 'fm-chip-select';
  select.dataset.filter = name;
  values.forEach((v, i) => {
    const opt = document.createElement('option');
    opt.value = v;
    opt.textContent = names[i];
    select.append(opt);
  });
  select.value = values.includes(value) ? value || '' : '';
  wrap.classList.toggle('is-on', Boolean(value) && values.includes(value));
  const caret = document.createElement('span');
  caret.className = 'fm-chip-caret';
  caret.setAttribute('aria-hidden', 'true');
  wrap.append(text, select, caret);
  return wrap;
}

/** Photos, Videos, Documents: one press looks for that kind, a second press stops. */
function kindChip(kind, label, on) {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = `fm-chip fm-chip-kind${on ? ' is-on' : ''}`;
  b.dataset.kind = kind;
  b.setAttribute('aria-pressed', on ? 'true' : 'false');
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('width', '14');
  svg.setAttribute('height', '14');
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('class', 'fm-chip-icon');
  const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
  path.setAttribute('d', KIND_ICONS[kind]);
  svg.append(path);
  b.append(svg, document.createTextNode(label));
  return b;
}

/** "Inside files: Off · Turn on": the search looks at names, or at names and the text inside files
 *  (from Kib's index); guests search names only and do not see it. */
function insideRow(win, onChange) {
  if (isGuest()) return null;
  const on = searchMatch(win) === 'content';
  const row = document.createElement('div');
  row.className = 'fm-chip-inside';
  row.setAttribute('role', 'group');
  row.setAttribute('aria-label', t('fmsrch.inside', 'Inside files'));
  const said = document.createElement('span');
  said.className = 'fm-chip-lead';
  said.textContent = `${on ? t('fmsrch.inside_on', 'Inside files: on') : t('fmsrch.inside_off', 'Inside files: off')} · `;
  const flip = document.createElement('button');
  flip.type = 'button';
  flip.className = 'fm-chip-inside-btn';
  flip.dataset.inside = on ? 'off' : 'on';
  flip.textContent = on ? t('fmsrch.turn_off', 'Turn off') : t('fmsrch.turn_on', 'Turn on');
  flip.addEventListener('click', () => {
    setSearchMatch(win, on ? 'names' : 'content');
    renderFilterBar(win, onChange);
    onChange?.(win.pane.filters);
  });
  row.append(said, flip);
  return row;
}

/**
 * Draws the chips of a pane's search into its bar; `onChange(filters)` hears each change. The bar
 * shows while the search box is in use, a search is on, or a filter is set.
 */
export function renderFilterBar(win, onChange) {
  const bar = /** @type {HTMLElement | null} */ (win.filterBar);
  if (!bar) return null;
  const f = win.pane?.filters || noFilters();
  const w = words();
  const p = win.prefix || 'fm-';
  const home = Boolean(win.atHome);
  const sep = () => {
    const s = document.createElement('span');
    s.className = 'fm-chip-sep';
    s.setAttribute('aria-hidden', 'true');
    return s;
  };
  const kinds = [
    kindChip('photo', t('fmsrch.photos_chip', 'Photos'), f.type === 'photo'),
    kindChip('video', t('fmsrch.videos', 'Videos'), f.type === 'video'),
    kindChip('document', t('fmsrch.documents', 'Documents'), f.type === 'document'),
  ];
  const more = TYPES.filter((v) => v && !KIND_CHIPS.includes(v));
  const kindNames = Object.fromEntries(TYPES.map((v, i) => [v, w.type[i]]));
  const labels = labelsInUse().map((l) => l.colour);
  if (f.label && !labels.includes(f.label)) labels.push(f.label);
  const clear = document.createElement('button');
  clear.type = 'button';
  clear.className = 'fm-chip-clear';
  clear.textContent = t('fmsrch.clear', 'Clear filters');
  clear.hidden = !filtersOn(f) || (home && !narrowing(f) && !f.person && !f.label);
  const had = focusedPart(bar);
  const people = [t('fmsrch.person', 'Person'), t('fmsrch.mine', 'Mine'), t('fmsrch.others', 'Others’')];
  const gap = document.createElement('span');
  gap.className = 'fm-chip-gap';
  // where to look: the folder in view or everywhere (the index only, so no drive wakes); Home has no folder
  const folder = String(win.currentPath || '')
    .split('/')
    .filter(Boolean)
    .pop();
  const scopes = home ? ['everywhere'] : ['here', 'everywhere'];
  const scopeNames = home
    ? [t('fmsrch.in_everywhere', 'In: Everywhere')]
    : [
        t('fmsrch.in_here', 'In: {name}', { name: folder || t('fmsrch.here', 'This folder') }),
        t('fmsrch.in_everywhere', 'In: Everywhere'),
      ];
  const scope = chip(
    p,
    'scope',
    t('fmsrch.where', 'Where to look'),
    scopes,
    scopeNames,
    home ? 'everywhere' : f.scope === 'everywhere' ? 'everywhere' : 'here'
  );
  scope.classList.add('fm-chip-scope-pick');
  scope.classList.toggle('is-on', home || f.scope === 'everywhere');
  scope.title = t('fmsrch.everywhere_hint', 'Only indexed files are searched, so no drive wakes.');
  bar.replaceChildren(
    ...[
      ...kinds,
      chip(
        p,
        'type',
        t('fmsrch.kind', 'Type'),
        ['', ...more],
        [t('fmsrch.more_kinds', 'More kinds'), ...more.map((v) => kindNames[v])],
        f.type
      ),
      sep(),
      chip(
        p,
        'when',
        t('fmsrch.changed', 'Changed'),
        WHENS,
        [t('fmsrch.changed', 'Changed'), ...w.when.slice(1)],
        f.when
      ),
      chip(p, 'size', t('fmsrch.size', 'Size'), SIZES, [t('fmsrch.size', 'Size'), ...w.size.slice(1)], f.size),
      chip(p, 'person', t('fmsrch.person', 'Person'), PEOPLE, people, f.person),
      labels.length
        ? chip(
            p,
            'label',
            t('fmsrch.label', 'Label'),
            ['', ...labels],
            [t('fmsrch.label', 'Label'), ...labels.map(labelName)],
            f.label
          )
        : null,
      clear,
      gap,
      insideRow(win, onChange),
      scope,
    ].filter((el) => el !== null)
  );
  const changed = (next) => {
    win.pane.filters = next;
    renderFilterBar(win, onChange);
    onChange?.(next);
  };
  bar.querySelectorAll('select[data-filter]').forEach((sel) => {
    sel.addEventListener('change', () => {
      const s = /** @type {HTMLSelectElement} */ (sel);
      changed({ ...win.pane.filters, [s.dataset.filter || '']: s.value });
    });
  });
  bar.querySelectorAll('[data-kind]').forEach((b) => {
    b.addEventListener('click', () => {
      const kind = /** @type {HTMLElement} */ (b).dataset.kind || '';
      changed({ ...win.pane.filters, type: win.pane.filters?.type === kind ? '' : kind });
    });
  });
  clear.addEventListener('click', () => changed({ ...noFilters(), scope: home ? 'everywhere' : 'here' }));
  if (had) focusAgain(bar, had);
  return bar;
}

/** Which chip of the bar has the keyboard focus, as a selector, or ''. @param {HTMLElement} bar */
function focusedPart(bar) {
  const el = typeof document !== 'undefined' ? /** @type {HTMLElement | null} */ (document.activeElement) : null;
  if (!el || !bar.contains(el)) return '';
  if (el.dataset.filter) return `select[data-filter="${el.dataset.filter}"]`;
  if (el.dataset.kind) return `[data-kind="${el.dataset.kind}"]`;
  if (el.dataset.inside) return '.fm-chip-inside-btn';
  return el.classList.contains('fm-chip-clear') ? '.fm-chip-clear' : '';
}

/**
 * The focus goes back to the same chip after the bar is drawn again (each change drew new chips
 * and the keyboard focus was lost); "Clear filters" hides itself, so its focus goes to the first chip.
 * @param {HTMLElement} bar
 * @param {string} sel
 */
function focusAgain(bar, sel) {
  const same = /** @type {HTMLElement | null} */ (bar.querySelector(sel));
  const to = same && !same.hidden ? same : /** @type {HTMLElement | null} */ (bar.querySelector('[data-kind]'));
  to?.focus();
}

/**
 * Shows or hides a pane's bar: shown while its search box has the focus, words are typed, or a
 * filter is set. The window's own row (data-always) stays on a computer, where it holds the place
 * of the selection bar; `is-active` tells a phone, which shows it only while searching.
 */
export function showFilterBar(win, focused = false) {
  const bar = /** @type {HTMLElement | null} */ (win.filterBar);
  if (!bar) return false;
  const typed = Boolean(String(win.searchInput?.value || '').trim());
  const inBar = typeof document !== 'undefined' && bar.contains(document.activeElement);
  const f = win.pane?.filters;
  // Home always looks everywhere: that alone is not a filter the person chose
  const chosen = win.atHome ? filtersOn({ ...f, scope: 'here' }) : filtersOn(f);
  const active = !win.aiSearchMode && (focused || typed || inBar || chosen);
  const always = bar.hasAttribute('data-always');
  bar.classList.toggle('is-active', active);
  bar.hidden = !(active || always);
  if (!bar.hidden && !bar.firstChild) renderFilterBar(win, win._onFilters);
  return active;
}
