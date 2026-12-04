/**
 * Compare two photos side by side. Zoom and pan are linked: what you do on one side happens on
 * the other, so the same spot can be checked for sharpness in both. The right side steps through
 * the folder with the arrow keys (or its buttons); Swap trades the sides.
 */
import { escapeHtml } from '../../utils.js';
import { t } from '../../i18n.js';
import { screenMaxDim } from '../viewer-kit.js';
import { IV_ICONS } from './icons.js';
import { screenUrl, originalUrl, imageUrl } from './photo-api.js';
import { needsConversion } from './formats.js';
import { clampPan, zoomAt, wheelFactor } from './pan-zoom.js';
import { attachPictureGestures } from './gestures.js';
import { createPanel } from './panel.js';

/** @typedef {{path: string, name: string, mtime?: number|string}} CPhoto */

/** The two panes and the line saying how they work together. */
function gridHtml() {
  const help = escapeHtml(
    t('iv.cmp_help', 'Zoom and drag on either photo: both follow. Arrow keys change the photo on the right.')
  );
  return `<div class="iv-cmp-grid">${paneHtml('l')}${paneHtml('r')}</div><p class="iv-note iv-cmp-help">${help}</p>`;
}

function paneHtml(/** @type {string} */ side) {
  return `<figure class="iv-cmp-pane" data-side="${side}"><div class="iv-cmp-view"><img alt="" draggable="false" decoding="async" /></div><figcaption></figcaption></figure>`;
}

function actionsHtml() {
  const b = (/** @type {string} */ act, /** @type {string} */ label, /** @type {string} */ icon) =>
    `<button type="button" class="btn-pill-toggle iv-cmp-act" data-cmp="${act}" title="${escapeHtml(label)}">${icon}<span>${escapeHtml(label)}</span></button>`;
  return (
    b('prev', t('iv.cmp_prev', 'Other photo: previous'), IV_ICONS.undo) +
    b('next', t('iv.cmp_next', 'Other photo: next'), IV_ICONS.swap) +
    b('swap', t('iv.cmp_swap', 'Swap sides'), IV_ICONS.compare)
  );
}

/**
 * @param {{body: HTMLElement, item: CPhoto, host: {gallery: () => CPhoto[], index: () => number}, onClose: () => void}} ctx
 */
export function openCompare(ctx) {
  const g = ctx.host.gallery();
  let left = ctx.host.index();
  let right = left + 1 < g.length ? left + 1 : Math.max(0, left - 1);
  const panel = createPanel(ctx.body, t('iv.compare_title', 'Compare'), { onClose: ctx.onClose, cls: 'iv-compare' });
  panel.actions.innerHTML = actionsHtml();
  panel.content.innerHTML = gridHtml();
  const panes = /** @type {HTMLElement[]} */ (Array.from(panel.content.querySelectorAll('.iv-cmp-pane')));
  let view = { zoom: 1, panX: 0, panY: 0 };

  const boxOf = (/** @type {HTMLElement} */ pane) => {
    const vp = /** @type {HTMLElement} */ (pane.querySelector('.iv-cmp-view'));
    const img = /** @type {HTMLImageElement} */ (pane.querySelector('img'));
    return { viewW: vp.clientWidth, viewH: vp.clientHeight, fitW: img.clientWidth, fitH: img.clientHeight };
  };
  const apply = () => {
    for (const pane of panes) {
      const v = clampPan(view, boxOf(pane));
      const img = /** @type {HTMLImageElement} */ (pane.querySelector('img'));
      img.style.transform = `translate3d(${v.panX}px, ${v.panY}px, 0) scale(${v.zoom})`;
      // past the screen copy, the original, or the server's large copy of a HEIC, TIFF or RAW file
      const it = /** @type {any} */ (pane).photo;
      if (view.zoom > 1.6 && it && !img.dataset.full) {
        img.dataset.full = '1';
        img.src = needsConversion(it.name) ? imageUrl(it, 3072) : originalUrl(it.path);
      }
    }
  };
  const show = () => {
    [left, right].forEach((i, n) => {
      const pane = panes[n];
      const it = g[i];
      /** @type {any} */ (pane).photo = it;
      const img = /** @type {HTMLImageElement} */ (pane.querySelector('img'));
      delete img.dataset.full;
      img.src = screenUrl(it, screenMaxDim() / 2);
      img.alt = it.name;
      /** @type {HTMLElement} */ (pane.querySelector('figcaption')).textContent = `${it.name} · ${i + 1} / ${g.length}`;
    });
    apply();
  };
  const stepRight = (/** @type {number} */ d) => {
    let n = right;
    do n = (n + d + g.length) % g.length;
    while (n === left && g.length > 2);
    right = n;
    show();
  };

  for (const pane of panes) {
    const vp = /** @type {HTMLElement} */ (pane.querySelector('.iv-cmp-view'));
    vp.addEventListener(
      'wheel',
      (e) => {
        e.preventDefault();
        const r = vp.getBoundingClientRect();
        view = zoomAt(
          view,
          wheelFactor(e),
          e.clientX - (r.left + r.width / 2),
          e.clientY - (r.top + r.height / 2),
          boxOf(pane),
          { min: 1 }
        );
        apply();
      },
      { passive: false }
    );
    attachPictureGestures(vp, {
      view: () => view,
      box: () => boxOf(pane),
      setView: (v) => {
        view = v;
        apply();
      },
      onSwipe: (d) => stepRight(d),
      onSwipeDown: () => panel.close(),
      onSwipeUp: () => {},
      onDoubleTap: (cx, cy) => {
        view = view.zoom > 1.05 ? { zoom: 1, panX: 0, panY: 0 } : zoomAt(view, 2.5, cx, cy, boxOf(pane));
        apply();
      },
    });
    // a mouse drag pans even before zooming in a little: start at 1, so make it 2x on double-click
    vp.addEventListener('dblclick', (e) => {
      const r = vp.getBoundingClientRect();
      view =
        view.zoom > 1.05
          ? { zoom: 1, panX: 0, panY: 0 }
          : zoomAt(view, 2.5, e.clientX - (r.left + r.width / 2), e.clientY - (r.top + r.height / 2), boxOf(pane));
      apply();
    });
    pane.querySelector('img')?.addEventListener('load', apply);
  }
  panel.actions.addEventListener('click', (e) => {
    const b = /** @type {HTMLElement|null} */ (/** @type {HTMLElement} */ (e.target).closest('[data-cmp]'));
    if (!b) return;
    if (b.dataset.cmp === 'next') stepRight(1);
    else if (b.dataset.cmp === 'prev') stepRight(-1);
    else if (b.dataset.cmp === 'swap') {
      [left, right] = [right, left];
      show();
    }
  });
  panel.el.addEventListener('keydown', (e) => {
    const keys = /** @type {Record<string, () => void>} */ ({
      ArrowRight: () => stepRight(1),
      ArrowLeft: () => stepRight(-1),
      '+': () => ((view = { ...view, zoom: Math.min(64, view.zoom * 1.25) }), apply()),
      '-': () => ((view = { ...view, zoom: Math.max(1, view.zoom / 1.25) }), apply()),
      0: () => ((view = { zoom: 1, panX: 0, panY: 0 }), apply()),
    });
    if (e.key in keys) {
      e.preventDefault();
      e.stopPropagation();
      keys[e.key]();
    }
  });
  show();
  return panel;
}
