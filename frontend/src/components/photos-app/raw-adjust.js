// Adjust a RAW photo (rawcv-b): exposure, white balance and crop, saved ONLY in its XMP sidecar as the
// Camera Raw fields Lightroom reads (PUT /api/fs/photo/raw-adjust); the RAW file is never changed.
// The panel covers the viewer's picture: the photo developed with the exposure and white balance
// asked (a draft, nothing saved: /api/fs/photo/raw-adjust/draft), and the crop drawn over it with
// handles (image-viewer/editor.js's dragCrop). Save keeps it (with Undo), Reset takes it all out.
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { formatNumber } from '../../format.js';
import { showActionToast, showToast } from '../../toast.js';
import { api } from '../../api.js';
import { errorText } from './api.js';
import { signedUrl } from '../../signed-url.js';
import { dragCrop } from '../image-viewer/editor.js';
import { trapFocus } from '../../utils.js';

const enc = encodeURIComponent;
export const PRESETS = /** @type {Record<string, [number, number]>} */ ({
  Daylight: [5500, 10],
  Cloudy: [6500, 10],
  Shade: [7500, 10],
  Tungsten: [2850, 0],
  Fluorescent: [3800, 21],
  Flash: [5500, 0],
});
const WB = ['As Shot', 'Auto', 'Daylight', 'Cloudy', 'Shade', 'Tungsten', 'Fluorescent', 'Flash', 'Custom'];
const WHOLE = { x: 0, y: 0, w: 1, h: 1 };
const DRAFT_MS = 350;

/** @typedef {{exposure: number, white_balance: string, temperature: number|null, tint: number|null,
 *   crop: {x: number, y: number, w: number, h: number}|null}} Adjust */

const wbWords = (/** @type {string} */ wb) =>
  ({
    'As Shot': t('rawa.wb_shot', 'As shot'),
    Auto: t('look.mode_auto', 'Auto'),
    Daylight: t('rawa.wb_daylight', 'Daylight'),
    Cloudy: t('rawa.wb_cloudy', 'Cloudy'),
    Shade: t('rawa.wb_shade', 'Shade'),
    Tungsten: t('rawa.wb_tungsten', 'Tungsten light'),
    Fluorescent: t('rawa.wb_fluorescent', 'Fluorescent light'),
    Flash: t('preview.flash', 'Flash'),
    Custom: t('dr.custom', 'Custom'),
  })[wb] || wb;

/** The draft picture's address for these adjustments. */
export function draftAddress(/** @type {string} */ path, /** @type {Adjust} */ a, size = 1600) {
  let q = `path=${enc(path)}&exposure=${a.exposure}&white_balance=${enc(a.white_balance)}&size=${size}`;
  if (a.white_balance !== 'As Shot' && a.white_balance !== 'Auto' && a.temperature != null)
    q += `&temperature=${a.temperature}&tint=${a.tint ?? 0}`;
  return `/api/fs/photo/raw-adjust/draft?${q}`;
}

/** What is sent to the server (a crop of the whole photo is no crop). */
export function bodyOf(/** @type {Adjust} */ a) {
  const c = a.crop;
  const whole = !c || (c.x <= 0.001 && c.y <= 0.001 && c.w >= 0.999 && c.h >= 0.999);
  const r4 = (/** @type {number} */ v) => Math.round(v * 10000) / 10000;
  const custom = a.white_balance !== 'As Shot' && a.white_balance !== 'Auto';
  return {
    exposure: Math.round(a.exposure * 100) / 100,
    white_balance: a.white_balance,
    temperature: custom ? a.temperature : null,
    tint: custom ? a.tint : null,
    crop: whole || !c ? null : { x: r4(c.x), y: r4(c.y), w: r4(Math.min(c.w, 1 - c.x)), h: r4(Math.min(c.h, 1 - c.y)) },
  };
}

/** Picking a white balance: a preset brings its temperature and tint; Custom keeps the last ones. */
export function pickWhite(/** @type {Adjust} */ a, /** @type {string} */ wb) {
  const preset = PRESETS[wb];
  if (preset) return { ...a, white_balance: wb, temperature: preset[0], tint: preset[1] };
  if (wb === 'Custom') return { ...a, white_balance: wb, temperature: a.temperature ?? 5500, tint: a.tint ?? 0 };
  return { ...a, white_balance: wb };
}

function panelHtml(/** @type {Adjust} */ a, /** @type {string} */ name) {
  const handles = ['n', 's', 'e', 'w', 'ne', 'nw', 'se', 'sw'].map(
    (h) => html`<span class="pa-ra-h" data-h="${h}"></span>`
  );
  return html`<div class="pa-ra" role="dialog" aria-modal="true" aria-labelledby="pa-ra-title">
    <div class="pa-ra-stage" data-ra-stage>
      <img class="pa-ra-img" data-ra-img alt="" draggable="false" />
      <div class="pa-ra-crop" data-ra-crop data-h="move" hidden>${handles}</div>
      <p class="pa-ra-wait" data-ra-wait>${t('common.loading', 'Loading…')}</p>
    </div>
    <div class="pa-ra-tools">
      <h2 class="pa-ra-title" id="pa-ra-title">${t('rawa.adjust', 'Adjust')}: ${name}</h2>
      <label class="pa-ra-field"><span>${t('preview.exposure', 'Exposure')}</span>
        <input type="range" min="-5" max="5" step="0.05" value="${a.exposure}" data-ra="exposure" />
        <output data-ra-out="exposure"></output></label>
      <label class="pa-ra-field"><span>${t('preview.white_balance', 'White balance')}</span>
        <select class="pa-set-select" data-ra="white_balance">${WB.map((wb) => html`<option value="${wb}"${wb === a.white_balance ? ' selected' : ''}>${wbWords(wb)}</option>`)}</select></label>
      <label class="pa-ra-field" data-ra-row="temperature"><span>${t('rawa.temperature', 'Temperature')}</span>
        <input type="range" min="2000" max="12000" step="50" value="${a.temperature ?? 5500}" data-ra="temperature" />
        <output data-ra-out="temperature"></output></label>
      <label class="pa-ra-field" data-ra-row="tint"><span>${t('rawa.tint', 'Tint')}</span>
        <input type="range" min="-150" max="150" step="1" value="${a.tint ?? 0}" data-ra="tint" />
        <output data-ra-out="tint"></output></label>
      <div class="pa-ra-btns">
        <button type="button" class="btn-pill-toggle" data-ra-act="crop" aria-pressed="false">${t('rawa.crop', 'Crop')}</button>
        <button type="button" class="btn-pill-toggle" data-ra-act="whole">${t('rawa.whole', 'Whole photo')}</button>
      </div>
      <p class="pa-ra-note">${t('rawa.note', 'Kept in the photo’s XMP file. The RAW file is not changed.')}</p>
      <div class="pa-ra-btns is-end">
        <button type="button" class="btn-pill-toggle" data-ra-act="reset">${t('settings.reset_ok', 'Reset')}</button>
        <button type="button" class="btn-pill-toggle" data-ra-act="cancel">${t('common.cancel', 'Cancel')}</button>
        <button type="button" class="btn-pill-toggle is-primary" data-ra-act="save">${t('common.save', 'Save')}</button>
      </div>
    </div>
  </div>`;
}

/**
 * Opens the panel over `host` (the viewer) for the RAW file. Answers when it closes: the new state
 * after a save, a reset or an undo, null when nothing changed.
 * @param {HTMLElement} host @param {{path: string, name: string}} file
 * @param {{onChanged?: (state: any) => void, wait?: number}} [opts]
 */
export async function openAdjust(host, file, opts = {}) {
  /** @type {any} */
  let got;
  try {
    got = await api.get(`/api/fs/photo/raw-adjust?path=${enc(file.path)}`);
  } catch (err) {
    showToast(errorText(err), 'error');
    return null;
  }
  if (!got?.can_adjust) {
    showToast(t('srv.photo_folder_read_only', "Kiboto can't write in this folder."), 'info');
    return null;
  }
  /** @type {Adjust} */
  const saved = { ...got.adjust, crop: got.adjust.crop || null };
  /** @type {Adjust} */
  let a = { ...saved, crop: saved.crop ? { ...saved.crop } : null };
  const back = document.createElement('div');
  back.className = 'pa-ra-back';
  back.innerHTML = panelHtml(a, file.name);
  host.appendChild(back);
  const q = (/** @type {string} */ s) => /** @type {HTMLElement} */ (back.querySelector(s));
  const img = /** @type {HTMLImageElement} */ (q('[data-ra-img]'));
  const cropEl = q('[data-ra-crop]');
  const stage = q('[data-ra-stage]');
  const wait = q('[data-ra-wait]');
  let cropping = Boolean(a.crop);
  let timer = /** @type {any} */ (0);
  let shownDraft = '';
  const untrap = trapFocus(back);

  const outputs = () => {
    q('[data-ra-out="exposure"]').textContent =
      `${a.exposure > 0 ? '+' : ''}${formatNumber(a.exposure, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
    q('[data-ra-out="temperature"]').textContent = `${formatNumber(a.temperature ?? 5500)} K`;
    q('[data-ra-out="tint"]').textContent = `${(a.tint ?? 0) > 0 ? '+' : ''}${a.tint ?? 0}`;
    const kelvin = a.white_balance !== 'As Shot' && a.white_balance !== 'Auto';
    q('[data-ra-row="temperature"]').hidden = !kelvin;
    q('[data-ra-row="tint"]').hidden = !kelvin;
    /** @type {HTMLSelectElement} */ (q('[data-ra="white_balance"]')).value = a.white_balance;
    /** @type {HTMLInputElement} */ (q('[data-ra="temperature"]')).value = String(a.temperature ?? 5500);
    /** @type {HTMLInputElement} */ (q('[data-ra="tint"]')).value = String(a.tint ?? 0);
    q('[data-ra-act="crop"]').setAttribute('aria-pressed', String(cropping));
  };

  /** Where the picture sits in the stage, for the crop box. */
  const frame = () => {
    const s = stage.getBoundingClientRect();
    const r = img.getBoundingClientRect();
    return { x: r.left - s.left, y: r.top - s.top, w: r.width, h: r.height };
  };
  const drawCrop = () => {
    cropEl.hidden = !cropping;
    if (!cropping) return;
    const f = frame();
    const c = a.crop || WHOLE;
    cropEl.style.setProperty('left', `${f.x + c.x * f.w}px`);
    cropEl.style.setProperty('top', `${f.y + c.y * f.h}px`);
    cropEl.style.setProperty('width', `${c.w * f.w}px`);
    cropEl.style.setProperty('height', `${c.h * f.h}px`);
  };

  const draft = () => {
    const url = signedUrl(draftAddress(file.path, a));
    if (url === shownDraft) return;
    shownDraft = url;
    wait.hidden = false;
    img.src = url;
  };
  const later = () => {
    clearTimeout(timer);
    timer = setTimeout(draft, opts.wait ?? DRAFT_MS);
  };
  img.addEventListener('load', () => {
    wait.hidden = true;
    drawCrop();
  });
  img.addEventListener('error', () => {
    // busy (another RAW photo is developed) or not developed: ask again a little later
    wait.textContent = t('rawd.err_busy', 'Another RAW photo is being developed. Try again in a moment.');
    shownDraft = '';
    clearTimeout(timer);
    timer = setTimeout(draft, 5000);
  });

  back.addEventListener('input', (e) => {
    const el = /** @type {HTMLInputElement} */ (e.target);
    const key = el.dataset.ra;
    if (key === 'exposure') a = { ...a, exposure: Number(el.value) || 0 };
    else if (key === 'temperature' || key === 'tint') a = { ...a, white_balance: 'Custom', [key]: Number(el.value) };
    else return;
    outputs();
    later();
  });
  back.addEventListener('change', (e) => {
    const el = /** @type {HTMLSelectElement} */ (e.target);
    if (el.dataset.ra !== 'white_balance') return;
    a = pickWhite(a, el.value);
    outputs();
    later();
  });

  /** @type {null | {h: string, x: number, y: number, crop: any, frame: {x: number, y: number, w: number, h: number}}} */
  let drag = null;
  let moveRaf = 0;
  let resizeRaf = 0;
  let pendingX = 0;
  let pendingY = 0;
  let hasPendingMove = false;
  const cancelMoveRaf = () => {
    if (moveRaf && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(moveRaf);
    moveRaf = 0;
  };
  const applyCropDrag = () => {
    moveRaf = 0;
    if (!drag || !hasPendingMove) return;
    hasPendingMove = false;
    const f = drag.frame.w && drag.frame.h ? drag.frame : frame();
    if (!f.w || !f.h) return;
    a = { ...a, crop: dragCrop(drag.crop, drag.h, (pendingX - drag.x) / f.w, (pendingY - drag.y) / f.h) };
    drawCrop();
  };
  cropEl.addEventListener('pointerdown', (e) => {
    const h = /** @type {HTMLElement} */ (e.target).dataset.h;
    if (!h) return;
    e.preventDefault();
    cancelMoveRaf();
    hasPendingMove = false;
    drag = { h, x: e.clientX, y: e.clientY, crop: { ...(a.crop || WHOLE) }, frame: frame() };
    try {
      cropEl.setPointerCapture?.(e.pointerId);
    } catch (_) {}
  });
  cropEl.addEventListener('pointermove', (e) => {
    if (!drag) return;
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
  const onResize = () => {
    if (resizeRaf) return;
    const run = () => {
      resizeRaf = 0;
      drawCrop();
    };
    if (typeof requestAnimationFrame === 'function') resizeRaf = requestAnimationFrame(run);
    else run();
  };
  window.addEventListener('resize', onResize, { passive: true });

  return new Promise((resolve) => {
    const close = (/** @type {any} */ state) => {
      clearTimeout(timer);
      cancelMoveRaf();
      if (resizeRaf && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(resizeRaf);
      resizeRaf = 0;
      drag = null;
      hasPendingMove = false;
      window.removeEventListener('resize', onResize);
      untrap?.();
      back.remove();
      resolve(state);
    };
    const offerUndo = (/** @type {any} */ res, /** @type {string} */ words) => {
      if (!res?.undo?.token) return showToast(words, 'success');
      showActionToast(words, t('fm.undo', 'Undo'), async () => {
        try {
          const again = await api.post('/api/fs/photo/raw-adjust/undo', { path: file.path, token: res.undo.token });
          opts.onChanged?.(again);
        } catch (err) {
          showToast(errorText(err), 'error');
        }
      });
    };
    const send = async (/** @type {'save'|'reset'} */ what) => {
      try {
        const res =
          what === 'save'
            ? await api.put(`/api/fs/photo/raw-adjust?path=${enc(file.path)}`, bodyOf(a))
            : await api.delete(`/api/fs/photo/raw-adjust?path=${enc(file.path)}`);
        offerUndo(
          res,
          what === 'save'
            ? t('rawa.saved', 'Saved. The RAW file is unchanged.')
            : t('rawa.reset_done', 'Adjustments taken out.')
        );
        opts.onChanged?.(res);
        close(res);
      } catch (err) {
        showToast(errorText(err), 'error');
      }
    };
    back.addEventListener('click', (e) => {
      const b = /** @type {HTMLElement|null} */ (/** @type {Element} */ (e.target).closest('[data-ra-act]'));
      if (!b) return;
      const act = b.dataset.raAct;
      if (act === 'crop') {
        cropping = !cropping;
        if (cropping && !a.crop) a = { ...a, crop: { ...WHOLE } };
        outputs();
        drawCrop();
      } else if (act === 'whole') {
        a = { ...a, crop: null };
        cropping = false;
        outputs();
        drawCrop();
      } else if (act === 'cancel') close(null);
      else if (act === 'reset') send('reset');
      else if (act === 'save') send('save');
    });
    back.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') {
        e.stopPropagation();
        close(null);
      }
    });
    outputs();
    drawCrop();
    draft();
    /** @type {HTMLElement} */ (q('[data-ra="exposure"]')).focus();
  });
}
