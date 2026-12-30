// Photos' own viewer: the whole Photos window, dark, one photo at a time (File Explorer keeps Quick
// Look). On top "‹" back, the date and place, and Favourite · Share · Turn · Info · Delete; big ‹ ›
// at the sides; a filmstrip of the photos around it. Wheel, pinch and double-click zoom; ← → move,
// Esc goes back, Delete asks first. Info opens Details (viewer-info.js) beside the photo, or over it
// on a phone, where the buttons sit in a bar at the bottom. Delete moves the photo to the Recycle
// Bin with Undo; Share is File Explorer's share sheet; Turn turns the file itself, with Undo.
// A video in the list shows its picture and plays in the video player. A RAW + JPEG pair is one
// photo: "JPEG / RAW" on top shows either file (the RAW as the preview its camera stored, or developed
// on this NAS where the household develops RAW photos: raw-develop.js), Turn turns both (the RAW in its
// XMP sidecar) and Delete asks which files go. A RAW photo zoomed past its preview's pixels is shown
// developed at its full size; Details offers "Download as JPEG". Adjust (raw-adjust.js, loaded when
// opened) changes a RAW file's exposure, white balance and crop, kept only in its XMP sidecar.
import { html, raw } from '../../html.js';
import { t } from '../../i18n.js';
import { formatDate } from '../../format.js';
import { showToast, showActionToast, showConfirmToast } from '../../toast.js';
import { photosApi, thumbUrl, errorText, hdrScreen } from './api.js';
import { getMarks, putMarks } from './marks-api.js';
import { screenUrl, getPreview, getInsights, rotateFile, undoRotate, bumpVersion } from '../image-viewer/photo-api.js';
import { moveToBin, offerBinUndo, sharePhoto } from '../image-viewer/actions.js';
import { zoomAt, wheelFactor, clampPan, turnFit } from '../image-viewer/pan-zoom.js';
import { attachPictureGestures } from '../image-viewer/gestures.js';
import { isPicture, isRaw } from '../image-viewer/formats.js';
import { appHooks } from './select.js';
import { drawInfo, infoHtml } from './viewer-info.js';
import { askPairDelete, kindOf, pathsFor } from './raw-pair.js';
import { developedUrl, downloadJpeg, loadPicture, pastThePreview } from './raw-develop.js';

/** @typedef {import('./grid.js').Photo & {width?: number, height?: number}} Photo */

const SVG = (/** @type {string} */ d, size = 20) =>
  raw(
    `<svg viewBox="0 0 24 24" width="${size}" height="${size}" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="${d}"/></svg>`
  );
const LEFT = 'M15 18l-6-6 6-6';
const RIGHT = 'M9 18l6-6-6-6';
const zi = (/** @type {string} */ name) =>
  raw(`<svg class="zi pa-vw-ic" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-${name}" /></svg>`);

const STRIP_SIDE = 12; // photos shown in the filmstrip on each side of the one open
export const SLIDESHOW_MS = 4000;
const SAVE_TURN_MS = 900; // a few quick Turns become one save
const SIDE = 88; // the room each big arrow keeps beside the photo

/** "Thu 8 Oct 2026 · 16:42": the camera's own clock, never moved to the reader's time zone. */
export function whenText(/** @type {Photo} */ p) {
  const at = String(p.taken_at || '').slice(0, 19);
  const when = at || (p.mtime ? new Date(p.mtime * 1000).toISOString().slice(0, 19) : '');
  if (!when) return p.name;
  const day = formatDate(when, { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' }, '');
  const time = at ? formatDate(at, { hour: '2-digit', minute: '2-digit' }, '') : '';
  return [day, time].filter(Boolean).join(' · ') || p.name;
}

/** The filmstrip's photos: up to STRIP_SIDE on each side of photo i. */
export function stripRange(/** @type {number} */ count, /** @type {number} */ i) {
  const from = Math.max(0, Math.min(i - STRIP_SIDE, count - 1 - 2 * STRIP_SIDE));
  return { from, to: Math.min(count - 1, from + 2 * STRIP_SIDE) };
}

/** A filmstrip picture keeps its photo's shape, 48 px high. */
export const stripWidth = (/** @type {Photo} */ p) =>
  p.width && p.height ? Math.round(Math.min(96, Math.max(32, (48 * p.width) / p.height))) : 64;

/**
 * The photos to load ahead once the one at i is shown (A11-PERF-22): the next, then the one before;
 * pictures only (a video shows its small picture). None on a connection that saves data, costs money
 * or is slow (as the image viewer judges it): the bytes would be spent on photos maybe never seen.
 * @param {Photo[]} list @param {number} i
 */
export function aheadOf(list, i, nav = /** @type {any} */ (navigator)) {
  const c = nav?.connection;
  if (c && (c.saveData || c.type === 'cellular' || /(^|-)(2g|3g)$/.test(String(c.effectiveType || '')))) return [];
  return [list[i + 1], list[i - 1]].filter((p) => p && isPicture(p.name));
}

/** The viewer open now (one at a time). */
let open = /** @type {ReturnType<typeof createViewer>|null} */ (null);

/** Whether the viewer is open (Photos leaves Escape to it). */
export const viewerOpen = () => Boolean(open);

/**
 * Opens the viewer over the Photos window at photo i of `items`.
 * @param {Photo[]} items @param {number} i @param {HTMLElement|null} [host] the Photos window
 */
export function openViewer(items, i, host = document.getElementById('photos-window')) {
  open?.close(false);
  if (!host || !items[i]) return null;
  open = createViewer(host, items.slice(), i);
  return open;
}

/** @param {HTMLElement} host @param {Photo[]} list @param {number} start */
function createViewer(host, list, start) {
  const ov = appHooks().overview() || {};
  const may = {
    mark: ov.can_album !== false, // guests keep no marks and move nothing to the bin
    share: Boolean(ov.can_link),
    name: ov.can_name !== false,
  };
  const back = /** @type {HTMLElement|null} */ (document.activeElement);
  const S = {
    i: start,
    view: { zoom: 1, panX: 0, panY: 0 },
    turns: 0, // quarter turns shown and not saved yet
    rotation: 0,
    /** @type {any} */ saveTimer: 0,
    info: false,
    /** @type {Set<string>} what changed, for the view behind on close */ changed: new Set(),
    /** @type {Map<string, any>} the marks (favourite, caption) of each photo seen */ marks: new Map(),
    /** @type {any} */ data: null,
    seq: 0,
    side: /** @type {'lead'|'raw'} */ ('lead'), // which file of a RAW + JPEG pair is shown
    developed: '', // the developed picture shown ("path|size"), '' for the preview
    developing: '', // the developed picture being loaded
    /** @type {HTMLImageElement[]} the photos either side, loading ahead */ ahead: [],
    slideshow: false,
    /** @type {any} */ slideshowTimer: 0,
  };
  const root = document.createElement('div');
  root.className = 'pa-vw';
  root.tabIndex = -1; // a click on the photo keeps the keys here
  root.setAttribute('role', 'dialog');
  root.setAttribute('aria-modal', 'true');
  root.innerHTML = frameHtml(may);
  const isPhone = document.body.classList.contains('phone-shell');
  if (isPhone) {
    root.classList.add('kb-phone-fullscreen');
    document.body.classList.add('kb-phone-fs-open');
  }
  host.appendChild(root);
  host.classList.add('pa-has-viewer');
  const $ = (/** @type {string} */ sel) => /** @type {HTMLElement} */ (root.querySelector(sel));
  const stage = $('[data-vw-stage]');
  const img = /** @type {HTMLImageElement} */ ($('[data-vw-img]'));
  const info = $('[data-vw-info]');
  info.innerHTML = infoHtml();

  const current = () => list[S.i];
  /** The file shown: the photo, or the RAW file of its pair when RAW is chosen. */
  const shownFile = () => {
    const p = current();
    return S.side === 'raw' && p.raw ? p.raw : p;
  };
  const box = () => {
    const r = stage.getBoundingClientRect();
    const p = current();
    const nw = img.naturalWidth || p?.width || 4;
    const nh = img.naturalHeight || p?.height || 3;
    // room for the arrows at the sides on a computer; a phone's photo goes edge to edge
    const [mx, my] = host.classList.contains('pa-is-tabs') ? [0, 0] : [SIDE, 24];
    const aw = Math.max(1, r.width - 2 * mx);
    const ah = Math.max(1, r.height - 2 * my);
    const fit = Math.min(aw / nw, ah / nh);
    const turn = turnFit(S.rotation, nw * fit, nh * fit, aw, ah);
    return { viewW: r.width, viewH: r.height, fitW: nw * fit * turn, fitH: nh * fit * turn, fit, nw, nh, turn };
  };
  const paint = () => {
    const b = box();
    img.style.setProperty('width', `${Math.round(b.nw * b.fit)}px`);
    img.style.setProperty('height', `${Math.round(b.nh * b.fit)}px`);
    const v = S.view;
    img.style.setProperty(
      'transform',
      `translate(-50%, -50%) translate(${v.panX}px, ${v.panY}px) scale(${v.zoom * b.turn}) rotate(${S.rotation}deg)`
    );
    stage.classList.toggle('is-zoomed', v.zoom > 1.01);
  };
  /** @param {{zoom: number, panX: number, panY: number}} v */
  const setView = (v) => {
    S.view = clampPan(v, box());
    paint();
    if (develops() && isRaw(shownFile().name) && pastThePreview(S.view, box(), current()))
      swapDeveloped(shownFile(), 'full');
  };
  /** The household develops RAW photos on this NAS (and LibRaw is there). */
  const develops = () => Boolean(appHooks().overview()?.raw_develop);
  const zoomToggle = (/** @type {number} */ cx, /** @type {number} */ cy) =>
    setView(S.view.zoom > 1.01 ? { zoom: 1, panX: 0, panY: 0 } : zoomAt(S.view, 2.5, cx, cy, box()));

  // ---------- showing a photo ----------

  function show(/** @type {number} */ i) {
    flushTurn();
    S.i = Math.max(0, Math.min(list.length - 1, i));
    S.view = { zoom: 1, panX: 0, panY: 0 };
    S.rotation = 0;
    S.side = 'lead';
    S.developed = S.developing = '';
    const p = current();
    const my = ++S.seq;
    const picture = isPicture(p.name);
    root.classList.toggle('is-video', !picture);
    drawSides();
    drawAdjust();
    img.removeAttribute('src');
    img.src = picture ? screenUrl(p, screenMax(), hdrScreen()) : thumbUrl(p, 512) || '';
    img.alt = p.name;
    root.setAttribute('aria-label', whenText(p));
    $('[data-vw-when]').textContent = whenText(p);
    $('[data-vw-where]').textContent = p.place || '';
    $('[data-vw-prev]').hidden = S.i === 0;
    $('[data-vw-next]').hidden = S.i >= list.length - 1;
    const ssBtn = /** @type {HTMLElement | null} */ (root.querySelector('[data-vw-act="slideshow"]'));
    if (ssBtn) ssBtn.hidden = list.length <= 1;
    drawStrip();
    paint();
    S.data = { item: p, canMark: may.mark, canName: may.name, people: null };
    loadMarks(p, my);
    if (S.info) loadInfo(my);
  }

  /** The "JPEG / RAW" switch: shown for a pair only, with the file shown pressed. */
  function drawSides() {
    const p = current();
    const sides = $('[data-vw-sides]');
    sides.hidden = !p.raw;
    const lead = $('[data-vw-side="lead"]');
    lead.textContent = kindOf(p.name);
    lead.setAttribute('aria-pressed', String(S.side === 'lead'));
    const rawBtn = $('[data-vw-side="raw"]');
    rawBtn.setAttribute('aria-pressed', String(S.side === 'raw'));
    const title = develops()
      ? t('rawd.developed_title', 'The RAW file, developed on this Kiboto')
      : t('rawp.raw_preview', 'The preview the camera stored in the RAW file');
    rawBtn.setAttribute('title', title);
  }

  /** Shows the developed picture of a RAW file in place of its preview once it has loaded (the zoom
   *  stays); the preview stays when it can't be made. */
  async function swapDeveloped(/** @type {{path: string, name: string}} */ file, /** @type {string|number} */ size) {
    const key = `${file.path}|${size}`;
    if (S.developing === key || S.developed === key || S.developed.endsWith('|full')) return;
    S.developing = key;
    const my = S.seq;
    const url = developedUrl(file, size);
    const ok = await loadPicture(url);
    if (S.developing === key) S.developing = '';
    if (!ok || my !== S.seq || shownFile().path !== file.path) return;
    S.developed = key;
    img.src = url;
  }

  /** Shows the other file of a pair (the same photo: the zoom and the marks stay). */
  function pickSide(/** @type {'lead'|'raw'} */ side) {
    const p = current();
    if (!p.raw || side === S.side) return;
    flushTurn();
    S.side = side;
    S.rotation = 0;
    S.developed = S.developing = '';
    drawSides();
    drawAdjust();
    img.src = screenUrl(shownFile(), screenMax(), side === 'lead' && hdrScreen());
    paint();
    if (side === 'raw' && develops()) swapDeveloped(shownFile(), screenMax());
  }

  const asked = new Set();
  /** The photos either side start loading once the one shown is in: a swipe then shows the next at once,
   *  from the browser's cache (the same address), not after an empty frame. */
  function loadAhead() {
    if (S.side !== 'lead') return;
    for (const p of aheadOf(list, S.i)) {
      const url = screenUrl(p, screenMax(), hdrScreen());
      if (asked.has(url)) continue;
      if (asked.size > 64) asked.clear();
      asked.add(url);
      const pic = new Image();
      pic.decoding = 'async';
      pic.src = url;
      S.ahead = [pic, ...S.ahead].slice(0, 4); // held until loaded, the last few only
    }
  }

  const screenMax = () =>
    Math.min(3072, Math.max(innerWidth || 1280, innerHeight || 800) * Math.min(2, devicePixelRatio || 1));

  async function loadMarks(/** @type {Photo} */ p, /** @type {number} */ my) {
    let marks = S.marks.get(p.path);
    if (!marks) {
      marks = (await getMarks(p.path).catch(() => null)) || {};
      S.marks.set(p.path, marks);
    }
    if (my !== S.seq) return;
    S.data.marks = marks;
    markFavourite(Boolean(marks.favourite));
    if (S.info) draw(['caption']);
  }

  function markFavourite(/** @type {boolean} */ on) {
    const b = root.querySelector('[data-vw-act="fav"]');
    b?.setAttribute('aria-pressed', String(on));
  }

  /** The details of the photo shown: each part drawn as it arrives. */
  function loadInfo(/** @type {number} */ my) {
    const p = current();
    const d = S.data;
    draw();
    const done = (/** @type {string} */ key, /** @type {string[]} */ parts) => (/** @type {any} */ res) => {
      if (my !== S.seq) return;
      d[key] = res;
      draw(parts);
    };
    getPreview(p.path)
      .then(done('meta', ['place', 'facts']))
      .catch(() => {});
    getInsights(p.path)
      .then(done('insights', ['place']))
      .catch(() => {});
    photosApi
      .inAlbums(p.path)
      .then((res) => done('albums', ['facts'])(res?.albums || []))
      .catch(() => {});
    if (p.file_id)
      photosApi
        .photoPeople(p.file_id)
        .then((res) => done('people', ['people'])(res?.people || []))
        .catch(() => {});
  }

  const draw = (/** @type {string[]|undefined} */ parts = undefined) =>
    drawInfo(
      info,
      S.data,
      {
        onCaption: (text) => saveMarks({ caption: text }),
        onMarks: (change) => saveMarks(change),
        onNamed: () => S.info && loadInfo(S.seq),
        onFiles: (folder) => showInFiles(folder),
        onJpeg: (file) => saveJpeg(file),
      },
      parts
    );

  function toggleInfo(/** @type {boolean} */ on = !S.info) {
    S.info = on;
    root.classList.toggle('is-info', on);
    info.hidden = !on;
    root.querySelector('[data-vw-act="info"]')?.setAttribute('aria-pressed', String(on));
    if (on) loadInfo(S.seq);
    requestAnimationFrame(() => setView(S.view)); // the stage changed size
  }

  // ---------- what the buttons do ----------

  async function saveMarks(/** @type {any} */ change) {
    const p = current();
    try {
      const res = await putMarks(p.path, change);
      const marks = { ...(S.marks.get(p.path) || {}), ...change, ...(res || {}) };
      S.marks.set(p.path, marks);
      if (p === current()) S.data.marks = marks;
      if ('favourite' in change) {
        markFavourite(Boolean(marks.favourite));
        S.changed.add('fav');
      }
    } catch (err) {
      showToast(errorText(err), 'error');
    }
  }

  async function toBin(/** @type {'both'|'lead'|'raw'} */ choice = 'both') {
    flushTurn();
    const p = current();
    const ids = await moveToBin(pathsFor([p], choice));
    if (!ids.length) return;
    S.changed.add('bin');
    offerBinUndo(ids, () => appHooks().refresh('bin'));
    const at = list.indexOf(p);
    if (p.raw && choice !== 'both') {
      // one file of the pair is left: it is the photo now, on its own
      const left = choice === 'lead' ? { ...p, ...p.raw, raw: null, thumb: false } : { ...p, raw: null };
      if (at >= 0) list[at] = left;
      return show(Math.max(0, at));
    }
    if (at >= 0) list.splice(at, 1);
    if (!list.length) close();
    else show(Math.min(at, list.length - 1));
  }

  /** A pair asks which of its files go; a photo of one file goes at once (Delete key: asked first). */
  async function binPair() {
    const choice = await askPairDelete([current()], root);
    if (choice) await toBin(choice);
  }

  function askBin() {
    if (!may.mark) return;
    if (current().raw) return void binPair();
    showConfirmToast(
      t('phb.sel_bin_title', 'Move to Trash?'),
      t('phb.sel_bin_text', 'Photos: {n}. They go to the Trash of their folder, where they can be restored.', {
        n: 1,
      }),
      () => {
        toBin();
      },
      null,
      { okText: t('vm.delete', 'Delete') }
    );
  }

  function turn() {
    S.rotation = (S.rotation + 90) % 360;
    S.turns += 1;
    setView({ zoom: 1, panX: 0, panY: 0 });
    clearTimeout(S.saveTimer);
    S.saveTimer = setTimeout(saveTurn, SAVE_TURN_MS);
  }

  function flushTurn() {
    if (!S.saveTimer) return;
    clearTimeout(S.saveTimer);
    saveTurn();
  }

  /** Turns the file itself, as shown, and offers Undo (as Quick Look does). A pair's RAW turns in
   *  its XMP sidecar (the RAW file is never written); turning a pair turns both files. */
  async function saveTurn() {
    S.saveTimer = 0;
    const p = current();
    const file = shownFile();
    const turns = S.turns % 4;
    S.turns = 0;
    if (!turns) return;
    try {
      const res = /** @type {any} */ (await rotateFile(file.path, turns));
      if (!res) return;
      changed(p);
      const token = res.undo?.token;
      const turned = String(res.path || file.path); // a pair turns from its JPEG, whichever is shown
      if (token)
        showActionToast(t('iv.rotated', 'Turned and saved.'), t('fm.undo', 'Undo'), async () => {
          await undoRotate(turned, token).catch((err) => showToast(errorText(err), 'error'));
          changed(p);
          showToast(t('iv.rotate_undone', 'The turn is undone.'), 'success');
        });
      else showToast(t('iv.rotated', 'Turned and saved.'), 'success');
    } catch (err) {
      if (p === current()) {
        S.rotation = 0;
        paint();
      }
      showToast(
        t('iv.rotate_failed', "The turn wasn't saved: {error}", { error: /** @type {any} */ (err)?.message || '' }),
        'error'
      );
    }
  }

  /** The file changed (turned): new addresses for its pictures, the one shown loaded again. */
  function changed(/** @type {Photo} */ p) {
    bumpVersion(p.path);
    if (p.raw) bumpVersion(p.raw.path); // a pair turns as one
    S.changed.add('turn');
    if (p !== current()) return;
    S.rotation = 0;
    S.developed = S.developing = '';
    img.src = screenUrl(shownFile(), screenMax(), S.side === 'lead' && hdrScreen());
    paint();
    if (S.side === 'raw' && develops()) swapDeveloped(shownFile(), screenMax());
  }

  /** "Download as JPEG": the RAW file developed (or its preview), saved as name.jpg. */
  async function saveJpeg(/** @type {{path: string, name: string}} */ file) {
    showToast(t('rawd.downloading', 'Making a JPEG of the RAW file…'), 'info');
    const err = await downloadJpeg(file);
    if (!err) return;
    const words =
      err === 'raw_busy'
        ? t('rawd.err_busy', 'Another RAW photo is being developed. Try again in a moment.')
        : err === 'raw_too_large'
          ? t('rawd.err_too_large', 'This RAW photo needs more memory than developing may use on this Kiboto.')
          : t('rawd.err_failed', 'This RAW file could not be developed.');
    showToast(words, 'error');
  }

  function showInFiles(/** @type {string} */ folder) {
    const w = /** @type {any} */ (window);
    if (typeof w.openFileManager === 'function') w.openFileManager(folder);
  }

  /** Adjust, for a RAW file shown where the household develops RAW photos. */
  function drawAdjust() {
    const b = root.querySelector('[data-vw-act="adjust"]');
    if (b) /** @type {HTMLElement} */ (b).hidden = !(develops() && isRaw(shownFile().name));
  }

  async function adjust() {
    const file = shownFile();
    const { openAdjust } = await import('./raw-adjust.js');
    const again = () => {
      // the pictures follow the sidecar: the developed one again, and the grid's small pictures
      S.developed = S.developing = '';
      if (shownFile().path === file.path) swapDeveloped(file, screenMax());
      appHooks().refresh('adjust');
    };
    await openAdjust(/** @type {HTMLElement} */ (root.querySelector('.pa-vw-main')), file, { onChanged: again });
    /** @type {HTMLElement|null} */ (root.querySelector('[data-vw-act="adjust"]'))?.focus();
  }

  async function play() {
    const p = current();
    const m = await import('../file-preview-modal.js');
    m.openFilePreviewModal(p.path, p.name, null, [{ path: p.path, name: p.name, mtime: p.mtime, size: p.size }]);
  }

  function drawSlideshowBtn() {
    const b = /** @type {HTMLElement | null} */ (root.querySelector('[data-vw-act="slideshow"]'));
    if (!b) return;
    const label = S.slideshow ? t('photos.slideshow_stop', 'Pause slideshow') : t('photos.slideshow', 'Slideshow');
    b.setAttribute('aria-pressed', String(S.slideshow));
    b.title = `${label} (P)`;
    b.setAttribute('aria-label', label);
    const span = b.querySelector('span');
    if (span) span.textContent = label;
    root.classList.toggle('is-slideshow', S.slideshow);
  }

  function stopSlideshow() {
    if (S.slideshowTimer) clearInterval(S.slideshowTimer);
    S.slideshowTimer = 0;
    if (!S.slideshow) return false;
    S.slideshow = false;
    drawSlideshowBtn();
    return true;
  }

  function armSlideshow() {
    if (S.slideshowTimer) clearInterval(S.slideshowTimer);
    S.slideshowTimer = setInterval(() => {
      if (list.length <= 1) {
        stopSlideshow();
        return;
      }
      show((S.i + 1) % list.length);
    }, SLIDESHOW_MS);
  }

  function toggleSlideshow(force = !S.slideshow) {
    if (!force || list.length <= 1) {
      stopSlideshow();
      return false;
    }
    S.slideshow = true;
    drawSlideshowBtn();
    armSlideshow();
    return true;
  }

  const acts = /** @type {Record<string, () => void>} */ ({
    back: () => close(),
    prev: () => {
      if (S.i > 0) {
        show(S.i - 1);
        if (S.slideshow) armSlideshow();
      }
    },
    next: () => {
      if (S.i < list.length - 1) {
        show(S.i + 1);
        if (S.slideshow) armSlideshow();
      }
    },
    slideshow: () => toggleSlideshow(),
    fav: () => saveMarks({ favourite: !S.data?.marks?.favourite }),
    share: () => sharePhoto(current().path, root.querySelector('[data-vw-act="share"]')),
    turn: () => turn(),
    adjust: () => adjust(),
    info: () => toggleInfo(),
    bin: () => {
      stopSlideshow();
      return current().raw ? binPair() : toBin();
    },
    play: () => {
      stopSlideshow();
      return play();
    },
  });

  // ---------- the filmstrip ----------

  function drawStrip() {
    const strip = $('[data-vw-strip]');
    const { from, to } = stripRange(list.length, S.i);
    const items = [];
    for (let k = from; k <= to; k++) {
      const p = list[k];
      const src = thumbUrl(p);
      items.push(
        html`<button type="button" class="pa-vw-thumb${k === S.i ? ' is-current' : ''}" data-vw-go="${k}" aria-label="${p.name}" title="${p.name}"${raw(k === S.i ? ' aria-current="true"' : '')} data-w="${stripWidth(p)}">${src ? html`<img src="${src}" alt="" loading="lazy" decoding="async" />` : ''}</button>`
      );
    }
    strip.innerHTML = html`${items}`;
    strip.querySelectorAll('[data-w]').forEach((el) => {
      /** @type {HTMLElement} */ (el).style.setProperty('width', `${/** @type {HTMLElement} */ (el).dataset.w}px`);
    });
    // the photo open in the middle of the strip (the strip alone scrolls, never the window)
    const cur = /** @type {HTMLElement|null} */ (strip.querySelector('.is-current'));
    if (cur) strip.scrollLeft = Math.max(0, cur.offsetLeft - (strip.clientWidth - cur.offsetWidth) / 2);
  }

  // ---------- keys, clicks, gestures ----------

  root.addEventListener('click', (e) => {
    const el = /** @type {HTMLElement|null} */ (
      /** @type {Element} */ (e.target).closest('[data-vw-act], [data-vw-go], [data-vi-close], [data-vw-side]')
    );
    if (!el) return;
    if (el.dataset.vwSide) return pickSide(/** @type {any} */ (el.dataset.vwSide));
    if (el.dataset.viClose !== undefined) return toggleInfo(false);
    if (el.dataset.vwGo !== undefined) return show(Number(el.dataset.vwGo));
    acts[el.dataset.vwAct || '']?.();
  });
  root.addEventListener('keydown', (e) => {
    const typing = /** @type {Element} */ (e.target).closest?.('input, textarea, select, form');
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation(); // the viewer closes, not the window
      const raCancel = /** @type {HTMLElement | null} */ (root.querySelector('.pa-ra-back [data-ra-act="cancel"]'));
      if (raCancel) raCancel.click();
      else if (typing) /** @type {HTMLElement} */ (e.target).blur();
      else if (stopSlideshow()) return;
      else if (S.info && host.classList.contains('pa-is-tabs')) toggleInfo(false);
      else close();
      return;
    }
    if (typing) return;
    if (e.key === 'ArrowLeft') acts.prev();
    else if (e.key === 'ArrowRight') acts.next();
    else if (e.key === 'p' || e.key === 'P') toggleSlideshow();
    else if (e.code === 'Space' && S.slideshow) stopSlideshow();
    else if (e.key === 'Delete') askBin();
    else return;
    e.preventDefault();
    e.stopPropagation();
  });
  stage.addEventListener(
    'wheel',
    (e) => {
      e.preventDefault();
      const r = stage.getBoundingClientRect();
      setView(
        zoomAt(S.view, wheelFactor(e), e.clientX - r.left - r.width / 2, e.clientY - r.top - r.height / 2, box(), {
          min: 1,
          max: 8,
        })
      );
    },
    { passive: false }
  );
  stage.addEventListener('dblclick', (e) => {
    if (/** @type {Element} */ (e.target).closest('button')) return;
    const r = stage.getBoundingClientRect();
    zoomToggle(e.clientX - r.left - r.width / 2, e.clientY - r.top - r.height / 2);
  });
  const ungesture = attachPictureGestures(stage, {
    view: () => S.view,
    box: () => box(),
    setView: (v) => setView({ ...v, zoom: Math.max(1, Math.min(8, v.zoom)) }),
    onSwipe: (dir) => (dir > 0 ? acts.next() : acts.prev()),
    onSwipeDown: () => close(),
    onSwipeUp: () => toggleInfo(true),
    onDoubleTap: (cx, cy) => zoomToggle(cx, cy),
    ignore: (target) => Boolean(target.closest('button')),
  });
  img.addEventListener('load', () => {
    paint();
    loadAhead();
  });
  const resize = new ResizeObserver(() => setView(S.view));
  resize.observe(stage);
  const onVis = () => {
    if (document.hidden) stopSlideshow();
  };
  document.addEventListener('visibilitychange', onVis);

  /** Back to the view behind; `redraw` false when another viewer takes over at once. */
  function close(redraw = true) {
    document.removeEventListener('visibilitychange', onVis);
    stopSlideshow();
    flushTurn();
    ungesture();
    resize.disconnect();
    root.classList.remove('kb-phone-fullscreen');
    root.remove();
    host.classList.remove('pa-has-viewer');
    if (/** @type {any} */ (host)._paViewerPageBack === viewerPageBack)
      delete (/** @type {any} */ (host)._paViewerPageBack);
    if (/** @type {any} */ (host)._paViewerClose === forceClose) delete (/** @type {any} */ (host)._paViewerClose);
    if (!document.querySelector('.kb-phone-fullscreen')) {
      document.body.classList.remove('kb-phone-fs-open');
    }
    if (open === api) open = null;
    if (redraw) for (const why of S.changed) appHooks().refresh(why);
    if (back?.isConnected) back.focus();
  }

  const viewerPageBack = () => {
    const raCancel = /** @type {HTMLElement | null} */ (root.querySelector('.pa-ra-back [data-ra-act="cancel"]'));
    if (raCancel) {
      raCancel.click();
      return true;
    }
    if (stopSlideshow()) return true;
    if (S.info) {
      toggleInfo(false);
      return true;
    }
    close();
    return true;
  };
  const forceClose = () => close(false);
  /** @type {any} */ (host)._paViewerPageBack = viewerPageBack;
  /** @type {any} */ (host)._paViewerClose = forceClose;

  const api = {
    close,
    show,
    toggleInfo,
    toggleSlideshow,
    isSlideshow: () => S.slideshow,
    root,
    list,
    index: () => S.i,
  };
  show(start);
  /** @type {HTMLElement} */ (root.querySelector('[data-vw-act="back"]')).focus();
  return api;
}

/** The viewer's frame; the photo, the filmstrip and Details are filled in by createViewer. */
function frameHtml(/** @type {{mark: boolean, share: boolean}} */ may) {
  const act = (
    /** @type {string} */ id,
    /** @type {string} */ icon,
    /** @type {string} */ words,
    pressed = false,
    hidden = false
  ) =>
    html`<button type="button" class="pa-vw-act" data-vw-act="${id}"${raw(pressed ? ' aria-pressed="false"' : '')}${raw(hidden ? ' hidden' : '')}>${zi(icon)}<span>${words}</span></button>`;
  const back = t('fm.back', 'Back');
  return html`<div class="pa-vw-main">
      <div class="pa-vw-top">
        <button type="button" class="pa-vw-round" data-vw-act="back" data-i18n-title="fm.back" data-i18n-aria-label="fm.back" title="${back}" aria-label="${back}">${SVG(LEFT, 18)}</button>
        <div class="pa-vw-title"><span class="pa-vw-when" data-vw-when></span><span class="pa-vw-where" data-vw-where></span></div>
        <div class="pa-vw-pair" role="group" data-vw-sides hidden aria-label="${t('rawp.which', 'Which file')}" data-i18n-aria-label="rawp.which">
          <button type="button" class="pa-vw-side" data-vw-side="lead" aria-pressed="true">JPEG</button>
          <button type="button" class="pa-vw-side" data-vw-side="raw" aria-pressed="false" title="${t('rawp.raw_preview', 'The preview the camera stored in the RAW file')}" data-i18n-title="rawp.raw_preview">RAW</button>
        </div>
      </div>
      <div class="pa-vw-acts" role="toolbar" aria-label="${t('photos.title', 'Photos')}" data-i18n-aria-label="photos.title">
        ${act('slideshow', 'play', t('photos.slideshow', 'Slideshow'), true)}
        ${may.mark ? act('fav', 'star', t('phb.sel_fav', 'Favourite'), true) : ''}
        ${may.share ? act('share', 'link', t('snap.share', 'Share')) : ''}
        ${may.mark ? act('turn', 'refresh-cw', t('pv.turn', 'Turn')) : ''}
        ${may.mark ? act('adjust', 'sliders-horizontal', t('rawa.adjust', 'Adjust'), false, true) : ''}
        ${act('info', 'info', t('pv.info', 'Info'), true)}
        ${may.mark ? act('bin', 'trash-2', t('vm.delete', 'Delete')) : ''}
      </div>
      <div class="pa-vw-stage" data-vw-stage>
        <img class="pa-vw-img" data-vw-img alt="" decoding="async" draggable="false" />
        <button type="button" class="pa-vw-play" data-vw-act="play" data-i18n-title="video.play" data-i18n-aria-label="video.play" title="${t('video.play', 'Play')}" aria-label="${t('video.play', 'Play')}">${zi('play')}</button>
        <button type="button" class="pa-vw-round pa-vw-arrow is-prev" data-vw-act="prev" data-vw-prev data-i18n-title="preview.prev" data-i18n-aria-label="preview.prev" title="${t('preview.prev', 'Previous')}" aria-label="${t('preview.prev', 'Previous')}">${SVG(LEFT)}</button>
        <button type="button" class="pa-vw-round pa-vw-arrow is-next" data-vw-act="next" data-vw-next data-i18n-title="preview.next" data-i18n-aria-label="preview.next" title="${t('preview.next', 'Next')}" aria-label="${t('preview.next', 'Next')}">${SVG(RIGHT)}</button>
      </div>
      <div class="pa-vw-strip" data-vw-strip></div>
    </div>
    <aside class="pa-vw-info" data-vw-info hidden aria-label="${t('toast.details', 'Details')}" data-i18n-aria-label="toast.details"></aside>`;
}
