/**
 * The strip of thumbnails under the picture. It is built once per folder and only the thumbnails
 * in view are in the page (a folder of 5,000 photos keeps about 30 buttons). Each thumbnail is a
 * real button; arrow keys move along the strip, Home/End jump to the ends.
 */
import { escapeHtml, scrollMotion } from '../../utils.js';
import { t } from '../../i18n.js';
import { thumbAddress } from './photo-api.js';

export const ITEM_W = 52; // 44 px thumbnail + 8 px gap (25-mobile-ergonomics.css)
const SPARE = 6;
const WINDOW_WITHOUT_LAYOUT = 40; // before layout (or in tests) draw this many around the current one

/**
 * The range of items to draw for a scroll position.
 * @param {number} count @param {number} scrollLeft @param {number} width @param {number} current
 */
export function visibleRange(count, scrollLeft, width, current) {
  if (count <= 0) return { first: 0, last: -1 };
  if (!width) {
    const first = Math.max(0, Math.min(current - WINDOW_WITHOUT_LAYOUT / 2, count - WINDOW_WITHOUT_LAYOUT));
    return { first, last: Math.min(count - 1, first + WINDOW_WITHOUT_LAYOUT - 1) };
  }
  const first = Math.max(0, Math.floor(scrollLeft / ITEM_W) - SPARE);
  const last = Math.min(count - 1, Math.ceil((scrollLeft + width) / ITEM_W) + SPARE);
  return { first, last };
}

/**
 * @typedef {{path: string, name: string, mtime?: number|string, badge?: string}} StripItem
 * @param {HTMLElement} el the #quicklook-filmstrip element
 * @param {{items: StripItem[], index: number, onPick: (i: number) => void}} opts
 */
export function createFilmstrip(el, opts) {
  let items = opts.items;
  let index = opts.index;
  let focusIdx = index;
  let drawn = { first: 0, last: -1 };
  el.setAttribute('role', 'toolbar');
  el.setAttribute('aria-label', t('iv.strip_label', 'Photos in this folder'));
  el.innerHTML =
    '<span class="iv-strip-pad" aria-hidden="true"></span><span class="iv-strip-items"></span><span class="iv-strip-pad" aria-hidden="true"></span>';
  const [padL, box, padR] = /** @type {HTMLElement[]} */ (Array.from(el.children));

  const thumbHtml = (/** @type {StripItem} */ item, /** @type {number} */ i) => {
    const cur = i === index;
    const label = t('iv.strip_item', '{name}, photo {n} of {total}', {
      name: item.name,
      n: i + 1,
      total: items.length,
    });
    return `<button type="button" class="quicklook-thumb-item${cur ? ' active' : ''}" data-idx="${i}" tabindex="${i === focusIdx ? 0 : -1}" aria-label="${escapeHtml(label)}"${cur ? ' aria-current="true"' : ''} title="${escapeHtml(item.name)}"><img src="${escapeHtml(thumbAddress(item))}" alt="" loading="lazy" decoding="async" data-img-fallback="hide" />${item.badge ? `<span class="iv-strip-badge">${escapeHtml(item.badge)}</span>` : ''}</button>`;
  };

  const draw = (force = false) => {
    const range = visibleRange(items.length, el.scrollLeft, el.clientWidth, index);
    if (!force && range.first === drawn.first && range.last === drawn.last) return;
    drawn = range;
    const pad = (/** @type {HTMLElement} */ p, /** @type {number} */ n) => {
      p.hidden = n <= 0;
      p.style.width = `${Math.max(0, n * ITEM_W - 8)}px`;
    };
    pad(padL, range.first);
    pad(padR, items.length - 1 - range.last);
    let html = '';
    for (let i = range.first; i <= range.last; i++) html += thumbHtml(items[i], i);
    box.innerHTML = html;
  };

  const scrollTo = (/** @type {number} */ i, smooth = true) => {
    const w = el.clientWidth;
    if (!w) return;
    const target = Math.max(0, i * ITEM_W - (w / 2 - ITEM_W / 2));
    const far = Math.abs(target - el.scrollLeft) > w * 3;
    if (typeof el.scrollTo === 'function')
      el.scrollTo({ left: target, behavior: smooth && !far ? scrollMotion() : 'auto' });
    else el.scrollLeft = target;
  };

  const focusItem = (/** @type {number} */ i) => {
    focusIdx = Math.max(0, Math.min(items.length - 1, i));
    scrollTo(focusIdx, false);
    draw(true);
    /** @type {HTMLElement|null} */ (box.querySelector(`[data-idx="${focusIdx}"]`))?.focus();
  };

  el.addEventListener('scroll', () => draw(), { passive: true });
  el.addEventListener('click', (e) => {
    const btn = /** @type {HTMLElement|null} */ (
      /** @type {HTMLElement} */ (e.target).closest('.quicklook-thumb-item')
    );
    if (!btn) return;
    e.stopPropagation();
    const i = Number(btn.dataset.idx);
    if (Number.isInteger(i) && i !== index) opts.onPick(i);
  });
  el.addEventListener('keydown', (e) => {
    const moves = { ArrowRight: 1, ArrowLeft: -1, Home: -Infinity, End: Infinity };
    if (!(e.key in moves)) return;
    e.preventDefault();
    e.stopPropagation(); // the viewer's own arrow keys stay out of it
    const d = moves[/** @type {keyof typeof moves} */ (e.key)];
    focusItem(d === Infinity ? items.length - 1 : d === -Infinity ? 0 : focusIdx + d);
  });

  draw(true);
  scrollTo(index, false);
  if (typeof requestAnimationFrame === 'function') requestAnimationFrame(() => draw());

  return {
    /** Marks the shown photo without drawing the strip again. */
    setIndex(/** @type {number} */ i) {
      const old = box.querySelector('.quicklook-thumb-item.active');
      if (old) {
        old.classList.remove('active');
        old.removeAttribute('aria-current');
        old.setAttribute('tabindex', '-1');
      }
      index = i;
      focusIdx = i;
      scrollTo(i);
      draw();
      const now = box.querySelector(`[data-idx="${i}"]`);
      if (now) {
        now.classList.add('active');
        now.setAttribute('aria-current', 'true');
        now.setAttribute('tabindex', '0');
      } else draw(true);
    },
    /** A new list (pairs folded, timeline order): draws once more. */
    setItems(/** @type {StripItem[]} */ list, /** @type {number} */ i) {
      items = list;
      index = i;
      focusIdx = i;
      draw(true);
      scrollTo(i, false);
    },
    get drawnCount() {
      return box.children.length;
    },
  };
}
