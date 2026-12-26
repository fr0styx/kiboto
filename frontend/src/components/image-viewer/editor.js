/**
 * Crop, straighten and turn, without changing the photo: the edit is saved next to it (the
 * server keeps it in the photo's sidecar) and the viewer shows the edited picture. Revert drops
 * the edit; the original can always be downloaded as it was.
 *
 * What is saved (PUT /api/fs/photo/edit):
 *   rotate      quarter turns clockwise, 0-3, applied first (sent as degrees: photo-api.js)
 *   straighten  degrees (-45..45, clockwise positive), the picture enlarged just enough that no
 *               empty corners show (the same rule as the preview drawn here)
 *   crop        {x, y, w, h} as fractions (0-1) of the turned and straightened frame, or null
 */
import { escapeHtml } from '../../utils.js';
import { t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { screenMaxDim } from '../viewer-kit.js';
import { IV_ICONS } from './icons.js';
import { screenUrl, putEdit, editTurns } from './photo-api.js';
import { downloadOriginal, downloadEdited } from './actions.js';
import { createPanel } from './panel.js';
import { clamp } from './pan-zoom.js';
import { formatNumber } from '../../format.js';

export const ASPECTS = { free: 0, original: -1, '1:1': 1, '4:3': 4 / 3, '3:2': 3 / 2, '16:9': 16 / 9 };

/**
 * The scale that keeps a frame covered when the picture inside it turns by `deg`.
 * @param {number} deg @param {number} w @param {number} h
 */
export function coverScale(deg, w, h) {
  const a = (Math.abs(deg) * Math.PI) / 180;
  if (!a || !w || !h) return 1;
  return Math.max(Math.cos(a) + (h / w) * Math.sin(a), Math.cos(a) + (w / h) * Math.sin(a));
}

/**
 * The largest crop of a given aspect (width/height of the frame in pixels), centred.
 * @param {number} aspect @param {number} fw frame width @param {number} fh frame height
 */
export function cropForAspect(aspect, fw, fh) {
  if (!aspect || !fw || !fh) return { x: 0, y: 0, w: 1, h: 1 };
  const frame = fw / fh;
  if (aspect > frame) {
    const h = frame / aspect;
    return { x: 0, y: (1 - h) / 2, w: 1, h };
  }
  const w = aspect / frame;
  return { x: (1 - w) / 2, y: 0, w, h: 1 };
}

/**
 * Moves one edge or corner (or the whole box) of a crop by dx/dy (fractions), keeping it inside
 * the frame and at least 5 % wide/high.
 * @param {{x: number, y: number, w: number, h: number}} c @param {string} handle n s e w ne nw se sw or move
 * @param {number} dx @param {number} dy
 */
export function dragCrop(c, handle, dx, dy) {
  const MIN = 0.05;
  let { x, y, w, h } = c;
  if (handle === 'move') {
    return { x: clamp(x + dx, 0, 1 - w), y: clamp(y + dy, 0, 1 - h), w, h };
  }
  if (handle.includes('w')) {
    const nx = clamp(x + dx, 0, x + w - MIN);
    w += x - nx;
    x = nx;
  }
  if (handle.includes('e')) w = clamp(w + dx, MIN, 1 - x);
  if (handle.includes('n')) {
    const ny = clamp(y + dy, 0, y + h - MIN);
    h += y - ny;
    y = ny;
  }
  if (handle.includes('s')) h = clamp(h + dy, MIN, 1 - y);
  return { x, y, w, h };
}

function editorHtml() {
  const handles = ['n', 's', 'e', 'w', 'ne', 'nw', 'se', 'sw']
    .map((h) => `<span class="iv-crop-h" data-h="${h}"></span>`)
    .join('');
  const aspects = Object.keys(ASPECTS)
    .map(
      (k) =>
        `<option value="${k}">${escapeHtml(k === 'free' ? t('iv.ed_free', 'Free') : k === 'original' ? t('iv.ed_original', 'As the photo') : k)}</option>`
    )
    .join('');
  return `
    <div class="iv-ed-stage"><canvas class="iv-ed-canvas"></canvas><div class="iv-crop" data-h="move" aria-hidden="true">${handles}</div></div>
    <div class="iv-ed-tools">
      <label class="iv-ed-field"><span>${escapeHtml(t('iv.ed_aspect', 'Shape'))}</span><select class="iv-ed-aspect">${aspects}</select></label>
      <label class="iv-ed-field iv-ed-straighten"><span>${escapeHtml(t('iv.ed_straighten', 'Straighten'))}</span><input type="range" min="-45" max="45" step="0.1" value="0" class="iv-ed-angle" /><output class="iv-ed-angle-out">0°</output></label>
      <button type="button" class="btn-pill-toggle" data-ed="left">${IV_ICONS.undo}<span>${escapeHtml(t('iv.turn_left', 'Turn left'))}</span></button>
      <button type="button" class="btn-pill-toggle" data-ed="right">${IV_ICONS.swap}<span>${escapeHtml(t('iv.turn_right', 'Turn right'))}</span></button>
      <button type="button" class="btn-pill-toggle" data-ed="reset">${escapeHtml(t('iv.ed_reset', 'Start over'))}</button>
      <span class="iv-ed-spacer"></span>
      <button type="button" class="btn-pill-toggle" data-ed="dl-original">${IV_ICONS.download}<span>${escapeHtml(t('iv.download_original', 'Download original'))}</span></button>
      <button type="button" class="btn-pill-toggle" data-ed="dl-edited">${IV_ICONS.download}<span>${escapeHtml(t('iv.download_edited', 'Download edited'))}</span></button>
      <button type="button" class="btn-pill-toggle" data-ed="revert">${escapeHtml(t('iv.ed_revert', 'Revert to original'))}</button>
      <button type="button" class="btn-pill-toggle is-primary" data-ed="save">${IV_ICONS.check}<span>${escapeHtml(t('iv.ed_save', 'Save edit'))}</span></button>
    </div>
    <p class="iv-note">${escapeHtml(t('iv.ed_note', 'The photo file is not changed: the edit is kept beside it, and Revert brings back the original.'))}</p>`;
}

/**
 * @param {{body: HTMLElement, item: {path: string, name: string, mtime?: any}, edited: boolean, edit: any,
 *   onClose: () => void, onEdited: (edited: boolean, saved?: any) => void}} ctx
 */
export function openEditor(ctx) {
  /** @type {Array<() => void>} */
  const teardowns = [];
  const panel = createPanel(ctx.body, t('iv.edit_title', 'Crop and straighten: {name}', { name: ctx.item.name }), {
    onClose: () => {
      while (teardowns.length) teardowns.pop()?.();
      ctx.onClose?.();
    },
    cls: 'iv-editor',
  });
  panel.content.innerHTML = editorHtml();
  const q = (/** @type {string} */ s) => /** @type {HTMLElement} */ (panel.content.querySelector(s));
  const canvas = /** @type {HTMLCanvasElement} */ (q('.iv-ed-canvas'));
  const cropEl = q('.iv-crop');
  const angleEl = /** @type {HTMLInputElement} */ (q('.iv-ed-angle'));
  const angleOut = q('.iv-ed-angle-out');
  const aspectEl = /** @type {HTMLSelectElement} */ (q('.iv-ed-aspect'));
  const saved = ctx.edit && typeof ctx.edit === 'object' ? ctx.edit : {};
  const st = {
    rotate: editTurns(saved), // the server keeps degrees
    straighten: clamp(Number(saved.straighten) || 0, -45, 45),
    crop: saved.crop && saved.crop.w > 0 ? { ...saved.crop } : { x: 0, y: 0, w: 1, h: 1 },
    aspect: 'free',
  };
  angleEl.value = String(st.straighten);
  const img = new Image();
  img.decoding = 'async';
  // the plain screen copy: the edit is drawn here on top of the untouched picture
  img.src = screenUrl(ctx.item, Math.min(2048, screenMaxDim()));
  let frame = { x: 0, y: 0, w: 0, h: 0 }; // where the frame sits in the canvas (CSS px)

  const draw = () => {
    const stage = /** @type {HTMLElement} */ (canvas.parentElement);
    const sw = stage.clientWidth;
    const sh = stage.clientHeight;
    if (!img.naturalWidth || !sw || !sh) return;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    canvas.width = Math.round(sw * dpr);
    canvas.height = Math.round(sh * dpr);
    const ctx2 = canvas.getContext('2d');
    if (!ctx2) return;
    const turned = st.rotate % 2 === 1;
    const iw = turned ? img.naturalHeight : img.naturalWidth;
    const ih = turned ? img.naturalWidth : img.naturalHeight;
    const s = Math.min((sw - 24) / iw, (sh - 24) / ih);
    frame = { w: iw * s, h: ih * s, x: (sw - iw * s) / 2, y: (sh - ih * s) / 2 };
    ctx2.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx2.clearRect(0, 0, sw, sh);
    ctx2.save();
    ctx2.beginPath();
    ctx2.rect(frame.x, frame.y, frame.w, frame.h);
    ctx2.clip();
    ctx2.translate(frame.x + frame.w / 2, frame.y + frame.h / 2);
    ctx2.rotate(((st.rotate * 90 + st.straighten) * Math.PI) / 180);
    const cover = coverScale(st.straighten, frame.w, frame.h);
    ctx2.scale(s * cover, s * cover);
    ctx2.drawImage(img, -img.naturalWidth / 2, -img.naturalHeight / 2);
    ctx2.restore();
    const c = st.crop;
    cropEl.style.left = `${frame.x + c.x * frame.w}px`;
    cropEl.style.top = `${frame.y + c.y * frame.h}px`;
    cropEl.style.width = `${c.w * frame.w}px`;
    cropEl.style.height = `${c.h * frame.h}px`;
    angleOut.textContent = `${formatNumber(st.straighten, { minimumFractionDigits: 1, maximumFractionDigits: 1 })}°`;
  };

  const setAspect = () => {
    const a = ASPECTS[/** @type {keyof typeof ASPECTS} */ (st.aspect)];
    const ratio = a === -1 ? frame.w / frame.h : a;
    if (ratio) st.crop = cropForAspect(ratio, frame.w, frame.h);
    draw();
  };

  // dragging the crop box or a handle (RAF-coalesced)
  /** @type {null | {h: string, x: number, y: number, crop: any}} */
  let drag = null;
  let moveRaf = 0;
  let pendingX = 0;
  let pendingY = 0;
  let hasPendingMove = false;
  const cancelMoveRaf = () => {
    if (moveRaf && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(moveRaf);
    moveRaf = 0;
  };
  const applyCropDrag = () => {
    moveRaf = 0;
    if (!drag || !frame.w || !frame.h || !hasPendingMove) return;
    hasPendingMove = false;
    const dx = (pendingX - drag.x) / frame.w;
    const dy = (pendingY - drag.y) / frame.h;
    st.crop = dragCrop(drag.crop, drag.h, dx, dy);
    draw();
  };
  cropEl.addEventListener('pointerdown', (e) => {
    const h = /** @type {HTMLElement} */ (e.target).dataset.h;
    if (!h) return;
    e.preventDefault();
    e.stopPropagation();
    cancelMoveRaf();
    hasPendingMove = false;
    drag = { h, x: e.clientX, y: e.clientY, crop: { ...st.crop } };
    try {
      cropEl.setPointerCapture(e.pointerId);
    } catch (_) {}
  });
  cropEl.addEventListener('pointermove', (e) => {
    if (!drag || !frame.w) return;
    pendingX = e.clientX;
    pendingY = e.clientY;
    hasPendingMove = true;
    if (moveRaf) return;
    if (typeof requestAnimationFrame === 'function') moveRaf = requestAnimationFrame(applyCropDrag);
    else applyCropDrag();
  });
  const endDrag = (/** @type {PointerEvent} */ e) => {
    if (!drag) return;
    cancelMoveRaf();
    if (hasPendingMove && e?.type !== 'pointercancel') applyCropDrag();
    hasPendingMove = false;
    drag = null;
  };
  cropEl.addEventListener('pointerup', endDrag);
  cropEl.addEventListener('pointercancel', endDrag);
  teardowns.push(() => {
    cancelMoveRaf();
    hasPendingMove = false;
    drag = null;
  });

  angleEl.addEventListener('input', () => {
    st.straighten = clamp(Number(angleEl.value) || 0, -45, 45);
    draw();
  });
  aspectEl.addEventListener('change', () => {
    st.aspect = aspectEl.value;
    setAspect();
  });

  const save = async (/** @type {any} */ edit, /** @type {string} */ okText, /** @type {boolean} */ edited) => {
    try {
      const res = await putEdit(ctx.item.path, edit);
      if (res === null) {
        showToast(t('iv.ed_unavailable', "This server can't save edits yet."), 'info');
        return;
      }
      showToast(okText, 'success');
      ctx.onEdited(edited, res);
      panel.close();
    } catch (err) {
      showToast(
        t('iv.ed_failed', "The edit wasn't saved: {error}", { error: /** @type {any} */ (err)?.message || '' }),
        'error'
      );
    }
  };

  panel.content.addEventListener('click', (e) => {
    const b = /** @type {HTMLElement|null} */ (/** @type {HTMLElement} */ (e.target).closest('[data-ed]'));
    if (!b) return;
    const act = b.dataset.ed;
    if (act === 'left' || act === 'right') {
      st.rotate = (st.rotate + (act === 'right' ? 1 : 3)) % 4;
      st.crop = { x: 0, y: 0, w: 1, h: 1 };
      draw(); // the turned frame first: the shape's crop is measured in it
      if (st.aspect !== 'free') setAspect();
    } else if (act === 'reset') {
      st.rotate = 0;
      st.straighten = 0;
      angleEl.value = '0';
      st.crop = { x: 0, y: 0, w: 1, h: 1 };
      draw();
    } else if (act === 'save') {
      const full = st.crop.x <= 0.001 && st.crop.y <= 0.001 && st.crop.w >= 0.999 && st.crop.h >= 0.999;
      const round = (/** @type {number} */ v) => Math.round(v * 10000) / 10000;
      save(
        {
          rotate: st.rotate,
          straighten: Math.round(st.straighten * 10) / 10,
          crop: full ? null : { x: round(st.crop.x), y: round(st.crop.y), w: round(st.crop.w), h: round(st.crop.h) },
        },
        t('iv.ed_saved', 'Edit saved. The original file is unchanged.'),
        true
      );
    } else if (act === 'revert') {
      save({ rotate: 0, straighten: 0, crop: null }, t('iv.ed_reverted', 'Back to the original.'), false);
    } else if (act === 'dl-original') downloadOriginal(ctx.item.path);
    else if (act === 'dl-edited') downloadEdited(ctx.item);
  });

  img.onload = () => draw();
  if (typeof ResizeObserver !== 'undefined' && canvas.parentElement) {
    const stageEl = /** @type {HTMLElement} */ (canvas.parentElement);
    let roRaf = 0;
    let lastW = stageEl.clientWidth || 0;
    let lastH = stageEl.clientHeight || 0;
    const ro = new ResizeObserver(() => {
      if (panel.closed) {
        ro.disconnect();
        return;
      }
      const w = stageEl.clientWidth || 0;
      const h = stageEl.clientHeight || 0;
      if (w === lastW && h === lastH) return;
      lastW = w;
      lastH = h;
      if (roRaf) return;
      const run = () => {
        roRaf = 0;
        if (!panel.closed) draw();
      };
      if (typeof requestAnimationFrame === 'function') roRaf = requestAnimationFrame(run);
      else run();
    });
    ro.observe(stageEl);
    teardowns.push(() => {
      if (roRaf && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(roRaf);
      roRaf = 0;
      ro.disconnect();
    });
  }
  const dlEdited = /** @type {HTMLElement|null} */ (panel.content.querySelector('[data-ed="dl-edited"]'));
  if (dlEdited) dlEdited.hidden = !ctx.edited;
  const revert = /** @type {HTMLElement|null} */ (panel.content.querySelector('[data-ed="revert"]'));
  if (revert) revert.hidden = !ctx.edited;
  return panel;
}
