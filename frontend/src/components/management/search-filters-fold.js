/**
 * The AI search's extra filters (document kinds and years, photo years and places) in one
 * "Filters" line under the search row, closed until asked for, with how many are on. Each filter
 * module puts its row in here and reports how many of its chips are chosen.
 */
import { t } from '../../i18n.js';
import '../../styles/82-ai-filters.css'; // loads with the AI search

const FOLD_ID = 'ai-more-filters';
const OPEN_KEY = 'kiboto_ai_filters_open';
const active = new Map();

function wasOpen() {
  try {
    return localStorage.getItem(OPEN_KEY) === '1';
  } catch {
    return false;
  }
}

function label() {
  const n = [...active.values()].reduce((a, b) => a + b, 0);
  return n ? t('ai.filters_n', 'Filters · {n}', { n }) : t('ai.filters', 'Filters');
}

/** The fold's body to put a filter row in, made the first time: in Kib Find's "Looked for" row before
 * the match mode (kibcv-d), else under the search row; null where the page has neither (the filter
 * then sits where it always did). */
export function filtersFold(root = document) {
  const existing = root.getElementById(FOLD_ID);
  if (existing) return existing.querySelector('.ai-more-body');
  const modes = root.getElementById('ai-search-match-tabs');
  const looked = modes?.parentElement?.classList.contains('kibf-looked') ? modes : null;
  const row = root.getElementById('ai-search-sort-select')?.closest('.rag-row-2');
  if (!looked && !row) return null;
  const fold = document.createElement('details');
  fold.id = FOLD_ID;
  fold.className = 'ai-more-filters';
  fold.open = wasOpen();
  const summary = document.createElement('summary');
  summary.className = 'btn-pill-toggle is-small';
  summary.textContent = label();
  const body = document.createElement('div');
  body.className = 'ai-more-body';
  fold.append(summary, body);
  fold.addEventListener('toggle', () => {
    try {
      localStorage.setItem(OPEN_KEY, fold.open ? '1' : '0');
    } catch {
      /* private window: it opens closed next time */
    }
  });
  if (looked) looked.insertAdjacentElement('beforebegin', fold);
  else row?.insertAdjacentElement('afterend', fold);
  return body;
}

/** A filter module says how many of its chips are on; the summary shows the total. */
export function reportActive(source, count, root = document) {
  active.set(source, Number(count) || 0);
  const summary = root.querySelector(`#${FOLD_ID} > summary`);
  if (summary) summary.textContent = label();
}

/** Puts el in the fold, or after anchor where there is no fold. */
export function placeFilter(el, anchor, root = document) {
  const body = filtersFold(root);
  if (body) body.appendChild(el);
  else anchor.insertAdjacentElement('afterend', el);
}

/** Kib's way to File Explorer's Free up space (D3): a button after the filters; `open` opens it. */
export function installFreeSpaceButton(root = document, open = () => {}) {
  const anchor = root.getElementById('ai-doc-filters') || root.getElementById('ai-search-sort-select')?.parentElement;
  if (!anchor || root.getElementById('ai-free-space-btn')) return null;
  const btn = Object.assign(document.createElement('button'), {
    id: 'ai-free-space-btn',
    type: 'button',
    className: 'btn-pill-toggle is-small',
    textContent: t('fsp.title', 'Free up space'),
    title: t('fsp.hint', 'Files kept more than once, of every kind'),
  });
  btn.addEventListener('click', () => open());
  placeFilter(btn, anchor, root);
  return btn;
}

export function _reset() {
  active.clear();
}
