/**
 * The picture viewer (photos in Quick Look). file-preview-modal.js owns the window, the gallery
 * list and the other file types; for a picture it hands over to this controller:
 *
 *   open(item, body)   shows the picture at once (the screen copy was preloaded) and loads the
 *                      rest alongside: marks, what Kib found, pairs
 *   details(res)       the /api/fs/preview answer (size, EXIF) when it arrives
 *   handleKey(e)       the viewer's keys; handleEscape() closes a panel or the slideshow first
 *
 * Detail: the screen copy first; zooming past it loads the original (or, for HEIC/RAW/TIFF, a
 * full-size picture the server makes), or Deep Zoom tiles for very large photos. A label says
 * which one is shown, so 100% never pretends.
 */
import { t } from '../../i18n.js';
import { showToast, showActionToast, showConfirmToast } from '../../toast.js';
import { KibotoEventBus } from '../../event-bus.js';
import { formatBytes } from '../../format.js';
import { loadLabels, labelOf, setLabel } from '../fm-labels.js';
import { screenMaxDim } from '../viewer-kit.js';
import { IV_ICONS } from './icons.js';
import {
  screenUrl,
  imageUrl,
  originalUrl,
  getMeta,
  putMeta,
  getInsights,
  getPairs,
  getTiles,
  rotateFile,
  undoRotate,
  bumpVersion,
  hasFeature,
  motionUrl,
  getPreview,
  editTurns,
} from './photo-api.js';
import { needsConversion, formatWord, extOf, loadFormats } from './formats.js';
import {
  clampPan,
  zoomAt,
  wheelFactor,
  turnFit,
  oneToOne,
  orientedDims,
  parseDims,
  panByKey,
  canPan,
} from './pan-zoom.js';
import { parseDzi, TileLayer } from './deep-zoom.js';
import { createFilmstrip } from './filmstrip.js';
import { renderInspector, pairWord } from './info-panel.js';
import { attachPictureGestures } from './gestures.js';
import { openMenu, closeMenu } from './menu.js';
import { createSlideshow } from './slideshow.js';
import {
  moveToBin,
  offerBinUndo,
  renamePhoto,
  movePhoto,
  sharePhoto,
  copyPicture,
  downloadOriginal,
  downloadEdited,
} from './actions.js';
import { stageHtml, badgesHtml } from './stage.js';
import { signedUrl } from '../../signed-url.js';

/**
 * @typedef {{path: string, name: string, mtime?: number|string, size?: number, badge?: string}} Photo
 * @typedef {{overlay: HTMLElement, gallery: () => Photo[], index: () => number, go: (i: number) => void,
 *   setGallery: (items: Photo[], i: number, reload: boolean) => void, close: () => void,
 *   toggleInspector: (force?: boolean|null) => void, inspectorOpen: () => boolean,
 *   toggleMaximize: () => void, isMaximized: () => boolean, setMeta: (text: string) => void,
 *   setOcrText?: (text: string) => void}} Host
 */

const BIG_ORIGINAL_BYTES = 15 * 1024 * 1024;
const IS_SAFARI =
  typeof navigator !== 'undefined' && /^((?!chrome|android|crios|fxios|edg).)*safari/i.test(navigator.userAgent || '');

/** True on a phone connection that costs money or is slow (where the browser says so). */
export function onMeteredConnection(nav = typeof navigator !== 'undefined' ? navigator : null) {
  const c = nav && /** @type {any} */ (nav).connection;
  if (!c) return false;
  return Boolean(c.saveData || c.type === 'cellular' || /(^|-)(2g|3g)$/.test(String(c.effectiveType || '')));
}

const dirOf = (/** @type {string} */ p) => p.slice(0, p.lastIndexOf('/')) || '/';
const nameOf = (/** @type {string} */ p) => p.split('/').pop() || p;
const $ = (/** @type {ParentNode} */ root, /** @type {string} */ sel) =>
  /** @type {HTMLElement|null} */ (root.querySelector(sel));

/** @param {Host} host */
export function createImageViewer(host) {
  const S = {
    seq: 0,
    /** @type {Photo|null} */ item: null,
    /** @type {any} */ meta: null,
    /** @type {any} */ marks: null,
    /** @type {any} */ insights: null,
    /** the people found in the photo (photos-app/faces-block.js): their markup and how to paint the faces */
    /** @type {{html: any, paint: (box: HTMLElement) => void}|null} */ people: null,
    /** @type {{w: number, h: number}|null} */ dims: null,
    view: { zoom: 1, panX: 0, panY: 0 },
    rotation: 0,
    flip: false,
    pending: { turns: 0, flip: false },
    /** @type {any} */ saveTimer: 0,
    /** @type {any} */ detailTimer: 0,
    /** 'screen' | 'loading' | 'original' | 'full' | 'capped' | 'tiles' */
    source: 'screen',
    /** @type {TileLayer|null} */ tiles: null,
    /** @type {HTMLElement|null} */ body: null,
    /** @type {HTMLElement|null} */ viewport: null,
    /** @type {HTMLImageElement|null} */ img: null,
    /** @type {ReturnType<typeof createFilmstrip>|null} */ strip: null,
    /** @type {Map<string, any>} */ pairs: new Map(),
    pairsFolder: '',
    /** @type {{dir: number, at: number}|null} */ edge: null,
    /** @type {any} */ hintTimer: 0,
    /** @type {{close: () => void}|null} */ panel: null,
    hdr: false,
    meteredOk: new Set(),
    viewOnlyTold: false,
    maximizedByShow: false,
    /** @type {HTMLVideoElement|null} */ motion: null,
    /** 'folder' | 'timeline': the order next/previous follow */
    order: 'folder',
    /** @type {Photo[]|null} */ folderGallery: null,
    panelKind: '',
    /** the preview came without picture facts (its drive slept): asked again once the picture is in */
    deferred: false,
  };
  const dialog = /** @type {HTMLElement} */ ($(host.overlay, '#quicklook-modal-dialog') || host.overlay);
  const slideshow = createSlideshow({
    stage: dialog,
    count: () => host.gallery().length,
    index: () => host.index(),
    show: (i) => host.go(i),
    onChange: (on) => {
      const b = $(host.overlay, '#ql-slideshow-btn');
      b?.setAttribute('aria-pressed', String(on));
      if (on && !host.isMaximized()) {
        S.maximizedByShow = true;
        host.toggleMaximize();
      } else if (!on && S.maximizedByShow) {
        S.maximizedByShow = false;
        if (host.isMaximized()) host.toggleMaximize();
      }
    },
  });

  // ---------- geometry ----------

  function box() {
    const vp = S.viewport;
    const img = S.img;
    const viewW = vp ? vp.clientWidth : 0;
    const viewH = vp ? vp.clientHeight : 0;
    const w = img ? img.clientWidth : 0;
    const h = img ? img.clientHeight : 0;
    const turned = S.rotation % 180 !== 0;
    const tf = turned ? turnFit(S.rotation, w, h, viewW - 32, viewH - 32) : 1;
    return { viewW, viewH, fitW: (turned ? h : w) * tf, fitH: (turned ? w : h) * tf, tf };
  }

  /** The original's size, turned to match what is shown. */
  function originalDims() {
    const img = S.img;
    return orientedDims(S.dims, img ? img.naturalWidth : 0, img ? img.naturalHeight : 0);
  }

  /** Zoom as a share of the original's pixels, when both are known. */
  function truePercent() {
    const d = originalDims();
    const b = box();
    if (!d || !b.fitW) return 0;
    const turned = S.rotation % 180 !== 0;
    return Math.round(((S.view.zoom * b.fitW) / (turned ? d.h : d.w)) * 100);
  }

  function applyTransform(animate = false) {
    const img = S.img;
    if (!img) return;
    const b = box();
    S.view = clampPan(S.view, b);
    const v = S.view;
    const scale = Math.round(v.zoom * b.tf * 10000) / 10000;
    img.style.transition = animate ? 'transform 0.22s cubic-bezier(0.2, 0, 0, 1)' : 'none';
    const identity = scale === 1 && !v.panX && !v.panY && !S.rotation && !S.flip;
    // Safari shows an HDR photo in HDR only while nothing transforms it: at fit it gets no
    // transform at all (zoomed in, Safari may show it in SDR; that is the browser's limit)
    img.style.transform =
      S.hdr && IS_SAFARI && identity
        ? 'none'
        : `translate3d(${v.panX}px, ${v.panY}px, 0px) scale(${scale}) rotate(${S.rotation}deg) scaleX(${S.flip ? -1 : 1})`;
    const pill = $(host.overlay, '#quicklook-zoom-pill');
    if (pill) {
      const pct = truePercent();
      pill.textContent = Math.abs(v.zoom - 1) < 0.03 ? t('preview.fit', 'Fit') : `${pct || Math.round(v.zoom * 100)}%`;
    }
    S.viewport?.classList.toggle('is-zoomed', canPan(v, b));
    placeTiles(animate);
    updateResChip();
    scheduleDetail();
  }

  // ---------- detail: original, full size, tiles ----------

  function scheduleDetail() {
    clearTimeout(S.detailTimer);
    S.detailTimer = setTimeout(ensureDetail, 160);
  }

  function ensureDetail() {
    const img = S.img;
    if (!img || !S.item || S.source !== 'screen' || !img.naturalWidth) return;
    const b = box();
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const need = S.view.zoom * (S.rotation % 180 ? b.fitH : b.fitW) * dpr;
    if (need <= img.naturalWidth * 1.15) return;
    const d = originalDims();
    if (d && d.w <= img.naturalWidth * 1.05) return; // the screen copy is the whole picture already
    // the server offers tiles (tiles_url) only for a picture large enough to need them
    if (S.meta && S.meta.tiles_url && hasFeature('tiles') && !S.rotation && !S.flip) {
      startTiles();
      return;
    }
    loadDetail();
  }

  function loadDetail() {
    const item = S.item;
    if (!item) return;
    const bytes = Number(S.meta?.size || item.size || 0);
    if (onMeteredConnection() && bytes > BIG_ORIGINAL_BYTES && !S.meteredOk.has(item.path)) {
      S.source = 'asking';
      showConfirmToast(
        t('iv.metered_title', 'Load the full photo?'),
        t('iv.metered_msg', 'You seem to be on mobile data. The full photo is {size}.', { size: formatBytes(bytes) }),
        () => {
          S.meteredOk.add(item.path);
          S.source = 'screen';
          if (S.item === item) loadDetail();
        },
        () => {
          if (S.item === item) S.source = 'declined';
          updateResChip();
        },
        { okText: t('iv.metered_ok', 'Load it') }
      );
      return;
    }
    const seq = S.seq;
    const converted = needsCopy(item);
    // the server's full size stops at full_capped_at pixels: then it is not the whole photo
    const fullKind = S.meta && S.meta.full_capped_at ? 'capped' : 'full';
    const primary = converted ? imageUrl(item, 'full') : originalUrl(item.path);
    S.source = 'loading';
    updateResChip();
    const swap = (/** @type {string} */ src, /** @type {string} */ kind, last = false) => {
      const pre = new Image();
      pre.decoding = 'async';
      pre.onload = () => {
        if (seq !== S.seq || !S.img) return;
        S.img.src = src;
        S.source = kind;
        if (kind === 'capped' && !S.dims) S.dims = { w: pre.naturalWidth, h: pre.naturalHeight };
        applyTransform(false);
      };
      pre.onerror = () => {
        if (seq !== S.seq) return;
        if (converted && !last)
          swap(signedUrl(`/api/fs/preview/image?path=${encodeURIComponent(item.path)}`), 'capped', true);
        else {
          S.source = 'failed';
          updateResChip();
        }
      };
      pre.src = src;
    };
    swap(primary, converted ? fullKind : 'original');
  }

  /** Whether the browser needs the server's copy: the preview answer says, else the file's type. */
  function needsCopy(/** @type {Photo} */ item) {
    return S.meta && typeof S.meta.server_copy === 'boolean' ? S.meta.server_copy : needsConversion(item.name);
  }

  async function startTiles() {
    const item = S.item;
    if (!item || !S.viewport) return;
    const seq = S.seq;
    S.source = 'loading';
    updateResChip();
    let dzi;
    try {
      const text = await getTiles(item.path, (S.meta && S.meta.tiles_url) || '');
      dzi = text ? parseDzi(text) : null;
    } catch (_) {
      dzi = null;
    }
    if (seq !== S.seq || !S.viewport) return;
    if (!dzi) {
      S.source = 'screen';
      loadDetail();
      return;
    }
    S.tiles = new TileLayer(S.viewport, dzi, item.path);
    S.source = 'tiles';
    applyTransform(false);
  }

  function placeTiles(animate = false) {
    const tl = S.tiles;
    if (!tl || !S.viewport) return;
    if (S.rotation || S.flip) return tl.setHidden(true);
    const b = box();
    const w = b.fitW * S.view.zoom;
    const h = b.fitH * S.view.zoom;
    tl.place({ left: b.viewW / 2 + S.view.panX - w / 2, top: b.viewH / 2 + S.view.panY - h / 2, width: w, height: h });
    if (animate) {
      tl.setHidden(true);
      setTimeout(() => tl.setHidden(false), 240);
    } else tl.setHidden(false);
  }

  function dropTiles() {
    S.tiles?.destroy();
    S.tiles = null;
  }

  function resChipText() {
    const name = S.item ? S.item.name : '';
    switch (S.source) {
      case 'original':
        return t('iv.src_original', 'Original file');
      case 'full':
        return t('iv.src_full', 'Full size, made from the {format} file', { format: formatWord(name) });
      case 'capped':
        return t('iv.src_capped', 'Largest copy this server makes, not full size');
      case 'tiles':
        return t('iv.src_tiles', 'Full detail, loaded in pieces');
      case 'loading':
      case 'asking':
        return t('iv.src_loading', 'Loading full detail…');
      case 'declined':
        return t('iv.src_declined', 'Screen copy: full photo not loaded');
      case 'failed':
        return t('iv.src_failed', "Screen copy: the full photo didn't load");
      default:
        return t('iv.src_screen', 'Screen copy');
    }
  }

  function updateResChip() {
    const chip = $(host.overlay, '#iv-res-chip');
    if (!chip) return;
    const zoomed = S.view.zoom > 1.02;
    chip.hidden = !zoomed;
    if (zoomed) chip.textContent = resChipText();
  }

  // ---------- building the stage ----------

  function ensureStage(/** @type {HTMLElement} */ bodyEl) {
    if (S.viewport && S.viewport.isConnected && bodyEl.contains(S.viewport)) return;
    S.strip = null;
    S.panel = null;
    bodyEl.innerHTML = stageHtml();
    S.body = bodyEl;
    S.viewport = $(bodyEl, '#quicklook-viewport');
    S.img = /** @type {HTMLImageElement|null} */ ($(bodyEl, '#quicklook-img'));
    const img = /** @type {HTMLImageElement} */ (S.img);
    img.addEventListener('load', onPictureLoad);
    img.addEventListener('error', onPictureError);
    $(bodyEl, '#ql-nav-prev')?.addEventListener('click', (e) => {
      e.stopPropagation();
      step(-1);
    });
    $(bodyEl, '#ql-nav-next')?.addEventListener('click', (e) => {
      e.stopPropagation();
      step(1);
    });
    const badges = $(bodyEl, '#iv-badges');
    badges?.addEventListener('click', onBadgeClick);
    // Live photos play while pointed at (mouse) or held (touch), and stop when let go
    const liveBtn = (/** @type {Event} */ e) => /** @type {HTMLElement} */ (e.target).closest('[data-badge="live"]');
    const livePair = () => (S.item ? S.pairs.get(S.item.path) : null);
    badges?.addEventListener('pointerover', (e) => {
      const pair = livePair();
      if (liveBtn(e) && pair) playMotion(pair);
    });
    badges?.addEventListener('pointerout', (e) => {
      const btn = liveBtn(e);
      if (btn && !btn.contains(/** @type {Node|null} */ (/** @type {PointerEvent} */ (e).relatedTarget))) stopMotion();
    });
    badges?.addEventListener('pointerup', (e) => {
      if (liveBtn(e) && /** @type {PointerEvent} */ (e).pointerType !== 'mouse') stopMotion();
    });
    bindViewport(/** @type {HTMLElement} */ (S.viewport));
  }

  function onPictureLoad() {
    const img = S.img;
    if (!img || !img.naturalWidth) return;
    if (!S.dims && S.source === 'screen' && S.meta && !S.meta.dimensions && !S.deferred) {
      S.meta.dimensions = `${img.naturalWidth} × ${img.naturalHeight}`;
      renderInfo();
    }
    applyTransform(false);
    if (S.deferred) askDetailsAgain();
  }

  /** The drive was asleep when the details were asked: it is awake now that the picture came. */
  function askDetailsAgain() {
    const item = S.item;
    S.deferred = false;
    if (!item) return;
    const seq = S.seq;
    getPreview(item.path)
      .then((res) => {
        if (seq === S.seq && res && res.type === 'image' && !res.metadata_deferred) details(res);
      })
      .catch(() => {});
  }

  function onPictureError() {
    const img = S.img;
    const item = S.item;
    if (!img || !item) return;
    if (img.dataset.edited === '1') {
      // the server has no edited copy (or no such endpoint): the plain screen copy
      img.dataset.edited = '0';
      img.src = screenUrl(item, screenMaxDim());
      return;
    }
    if (!img.dataset.triedOriginal && !needsCopy(item)) {
      img.dataset.triedOriginal = '1';
      img.src = originalUrl(item.path);
      return;
    }
    showHint(t('iv.load_failed', "This photo couldn't be shown. You can still download it."));
  }

  function bindViewport(/** @type {HTMLElement} */ vp) {
    vp.addEventListener(
      'wheel',
      (e) => {
        e.preventDefault();
        const b = box();
        // a trackpad's two-finger scroll pans a zoomed photo; a wheel or a pinch (ctrlKey) zooms
        if (!e.ctrlKey && canPan(S.view, b) && e.deltaMode === 0 && (e.deltaX !== 0 || !Number.isInteger(e.deltaY))) {
          S.view = clampPan({ zoom: S.view.zoom, panX: S.view.panX - e.deltaX, panY: S.view.panY - e.deltaY }, b);
        } else {
          const r = vp.getBoundingClientRect();
          S.view = zoomAt(
            S.view,
            wheelFactor(e),
            e.clientX - (r.left + r.width / 2),
            e.clientY - (r.top + r.height / 2),
            b
          );
        }
        applyTransform(false);
      },
      { passive: false }
    );
    vp.addEventListener('dblclick', (e) => {
      if (/** @type {HTMLElement} */ (e.target).closest('.iv-badges, .iv-motion-btn')) return;
      const r = vp.getBoundingClientRect();
      toggleZoomAt(e.clientX - (r.left + r.width / 2), e.clientY - (r.top + r.height / 2));
    });
    attachPictureGestures(vp, {
      view: () => S.view,
      box,
      setView: (v) => {
        S.view = v;
        applyTransform(false);
      },
      onSwipe: (dir) => step(dir),
      onSwipeDown: () => host.close(),
      onSwipeUp: () => host.toggleInspector(true),
      onDoubleTap: (cx, cy) => toggleZoomAt(cx, cy),
      ignore: (el) => Boolean(el.closest('.iv-badges, .iv-show-bar, .iv-motion-btn')),
    });
  }

  function toggleZoomAt(/** @type {number} */ cx, /** @type {number} */ cy) {
    if (S.view.zoom <= 1.05) S.view = zoomAt({ zoom: 1, panX: 0, panY: 0 }, 2.5, cx, cy, box());
    else S.view = { zoom: 1, panX: 0, panY: 0 };
    applyTransform(true);
  }

  // ---------- opening a photo ----------

  /** @param {Photo} item @param {HTMLElement} bodyEl */
  function open(item, bodyEl) {
    flushTurns();
    stopMotion();
    closeMenu();
    S.seq += 1;
    const seq = S.seq;
    S.item = item;
    S.meta = null;
    S.marks = null;
    S.insights = null;
    host.setOcrText?.('');
    S.people = null;
    S.dims = null;
    S.deferred = false;
    S.hdr = false;
    S.view = { zoom: 1, panX: 0, panY: 0 };
    S.rotation = 0;
    S.flip = false;
    S.source = 'screen';
    dropTiles();
    ensureStage(bodyEl);
    showTools();
    const img = /** @type {HTMLImageElement} */ (S.img);
    img.classList.remove('is-hdr');
    img.dataset.edited = '0';
    delete img.dataset.triedOriginal;
    img.alt = item.name;
    img.src = screenUrl(item, screenMaxDim()); // usually already in the browser: preloaded with the last photo
    hideHint();
    applyTransform(false);
    syncGalleryUi();
    loadExtras(seq);
    preloadNeighbours();
  }

  function showTools() {
    const o = host.overlay;
    const tools = $(o, '#quicklook-image-tools');
    if (tools) tools.style.display = 'flex';
    const info = $(o, '#ql-info-toggle');
    if (info) info.style.display = 'inline-flex';
    const film = $(o, '#ql-filmstrip-toggle');
    if (film) film.style.display = host.gallery().length > 1 ? 'inline-flex' : 'none';
    const fav = $(o, '#ql-fav-btn');
    if (fav) fav.hidden = !(hasFeature('meta') && S.marks); // only once the photo's marks have loaded
    const tl = $(o, '#ql-timeline-btn');
    if (tl) tl.hidden = !hasFeature('timeline');
  }

  /** Counter, strip, arrows, the announcement for screen readers: after any change of photo or list. */
  function syncGalleryUi() {
    const g = host.gallery();
    const i = host.index();
    const many = g.length > 1;
    const body = S.body;
    if (!body) return;
    const prev = $(body, '#ql-nav-prev');
    const next = $(body, '#ql-nav-next');
    if (prev) prev.hidden = !many;
    if (next) next.hidden = !many;
    const pill = $(host.overlay, '#quicklook-counter-pill');
    if (pill && many) {
      pill.textContent = `${i + 1} / ${g.length}`;
      pill.style.display = 'inline-block';
    }
    const stripEl = $(body, '#quicklook-filmstrip');
    if (stripEl) {
      stripEl.hidden = !many;
      if (many && !S.strip) S.strip = createFilmstrip(stripEl, { items: g, index: i, onPick: (n) => host.go(n) });
      else if (many && S.strip) S.strip.setIndex(i);
    }
    const live = $(body, '#iv-live');
    if (live && S.item) {
      live.textContent = many
        ? t('iv.position', '{n} of {total}: {name}', { n: i + 1, total: g.length, name: S.item.name })
        : S.item.name;
    }
    renderBadges();
  }

  function preloadNeighbours() {
    const g = host.gallery();
    if (g.length < 2) return;
    for (const d of [1, -1]) {
      const it = g[(host.index() + d + g.length) % g.length];
      if (!it) continue;
      const pre = new Image();
      pre.decoding = 'async';
      pre.src = screenUrl(it, screenMaxDim());
    }
  }

  function loadExtras(/** @type {number} */ seq) {
    const item = /** @type {Photo} */ (S.item);
    loadFormats();
    loadLabels().then(() => seq === S.seq && renderInfo());
    getMeta(item.path)
      .then((m) => {
        if (seq !== S.seq) return;
        S.marks = m && typeof m === 'object' ? m : null;
        showTools();
        syncFav();
        renderInfo();
        if (S.marks && (S.marks.edited || S.marks.edit) && S.img) {
          // a saved crop/straighten: show the edited picture (the file itself is untouched)
          S.img.dataset.edited = '1';
          S.img.src = imageUrl(item, 'screen', true);
        }
      })
      .catch(() => {});
    getInsights(item.path)
      .then((ins) => {
        if (seq !== S.seq || !ins || typeof ins !== 'object') return;
        S.insights = ins;
        host.setOcrText?.(typeof ins.ocr_text === 'string' ? ins.ocr_text : '');
        if (ins.caption && S.img) S.img.alt = String(ins.caption);
        if (ins.hdr) useHdr();
        renderInfo();
        loadPeople(item, seq);
      })
      .catch(() => {});
    const folder = dirOf(item.path);
    if (S.pairsFolder !== folder) {
      S.pairsFolder = folder;
      S.pairs = new Map();
      getPairs(folder)
        .then((list) => seq === S.seq && applyPairs(list))
        .catch(() => {});
    }
  }

  /** The people Photos found in a photo Kib's index knows, as Photos' viewer shows them (same rules). */
  function loadPeople(/** @type {Photo} */ item, /** @type {number} */ seq) {
    import('../photos-app/faces-block.js')
      .then(async (m) => {
        const found = await m.peopleAt(item.path);
        if (seq !== S.seq || !found.people.length) return;
        S.people = { html: m.facesHtml(found.people, found.fileId || ''), paint: m.paintFaces };
        renderInfo();
      })
      .catch(() => {});
  }

  /** A crop/straighten is saved for the shown photo (the file itself is untouched). */
  function isEdited() {
    return Boolean(S.marks && (S.marks.edited || S.marks.edit));
  }

  /** @param {any} res the /api/fs/preview answer */
  function details(res) {
    if (!S.item) return;
    S.meta = res;
    // width/height are as shown (turned by the orientation); raw_width/raw_height as stored
    S.dims =
      res.width > 0 && res.height > 0 ? { w: Number(res.width), h: Number(res.height) } : parseDims(res.dimensions);
    S.deferred = Boolean(res.metadata_deferred);
    if (S.deferred && S.img && S.img.complete && S.img.naturalWidth) askDetailsAgain();
    const size = res.size !== undefined ? ` • ${formatBytes(res.size, { decimals: 2 })}` : '';
    host.setMeta(`${t('ql.image', 'Image')}${size}${res.dimensions ? ` • ${res.dimensions}` : ''}`);
    if (res.hdr) useHdr();
    renderInfo();
    applyTransform(false);
  }

  function detailsFailed(/** @type {any} */ err) {
    host.setMeta(t('iv.details_failed', 'Details unavailable: {error}', { error: (err && err.message) || '' }));
    renderInfo();
  }

  /** An HDR photo on an HDR screen: the original file (the WebP screen copy is SDR). */
  function useHdr() {
    const item = S.item;
    const img = S.img;
    if (S.hdr || !item || !img) return;
    const hdrScreen = typeof matchMedia === 'function' && matchMedia('(dynamic-range: high)').matches;
    const ext = extOf(item.name);
    const browserShows =
      ['.jpg', '.jpeg', '.avif', '.png', '.jxl'].includes(ext) || (IS_SAFARI && ['.heic', '.heif'].includes(ext));
    if (!hdrScreen || !browserShows) return;
    S.hdr = true;
    img.classList.add('is-hdr');
    img.src = originalUrl(item.path);
    S.source = 'original';
    applyTransform(false);
  }

  // ---------- details panel and marks ----------

  function renderInfo() {
    const el = $(host.overlay, '#quicklook-inspector-content');
    const item = S.item;
    if (!el || !item) return;
    renderInspector(el, {
      meta: S.meta || { path: item.path, name: item.name, size: item.size },
      insights: S.insights,
      people: S.people,
      marks: S.marks,
      label: labelOf(item.path),
      canMark: hasFeature('meta') && Boolean(S.marks),
      pair: S.pairs.get(item.path),
      onMark: (change) => mark(change),
      onLabel: (colour) => setLabel(item.path, colour).then((ok) => ok && renderInfo()),
      onLookalikes: () => openPanel('lookalikes'),
    });
  }

  function syncFav() {
    const fav = $(host.overlay, '#ql-fav-btn');
    if (!fav) return;
    const on = Boolean(S.marks && S.marks.favourite);
    fav.setAttribute('aria-pressed', String(on));
    fav.classList.toggle('is-on', on);
  }

  /** Saves a mark to the photo's sidecar; shown at once, put back if the save fails. */
  async function mark(/** @type {any} */ change) {
    const item = S.item;
    if (!item) return;
    if (!hasFeature('meta') || !S.marks) {
      showToast(t('iv.marks_unavailable', "This server can't save favourites and stars yet."), 'info');
      return;
    }
    const before = { ...S.marks };
    S.marks = { ...S.marks, ...change };
    syncFav();
    renderInfo();
    try {
      const saved = await putMeta(item.path, change);
      if (saved && typeof saved === 'object' && S.item === item) S.marks = { ...S.marks, ...saved };
      if ('rating' in change)
        showToast(
          t('iv.rated', '{n, plural, =0 {Stars removed} one {# star} other {# stars}}', { n: change.rating }),
          'success'
        );
      if ('favourite' in change)
        showToast(
          change.favourite ? t('iv.fav_added', 'Added to favourites') : t('iv.fav_removed', 'Removed from favourites'),
          'success'
        );
    } catch (err) {
      if (S.item === item) S.marks = before;
      showToast(
        t('iv.mark_failed', "Couldn't save: {error}", { error: /** @type {any} */ (err)?.message || '' }),
        'error'
      );
    }
    if (S.item === item) {
      syncFav();
      renderInfo();
    }
  }

  // ---------- pairs (RAW+JPEG, Live, bursts) ----------

  function badgeOf(/** @type {any} */ pair) {
    if (pair.kind === 'raw_jpeg') return 'RAW';
    if (pair.kind === 'burst') return `×${pair.members.length}`;
    return t('iv.pair_live', 'Live');
  }

  /** Folds each pair into one item: the other files of a pair leave the list, the main one gets a badge. */
  function applyPairs(/** @type {any[]|null} */ list) {
    if (!list || !list.length || !S.item) return;
    const hide = new Set();
    for (const p of list) {
      if (p.members.length < 2 && p.kind !== 'motion') continue; // a Motion Photo's clip is inside it
      S.pairs.set(p.primary, p);
      for (const m of p.members) if (m !== p.primary) hide.add(m);
    }
    const g = host.gallery();
    const cur = S.item;
    const items = g
      .filter((it) => !hide.has(it.path) || it.path === cur.path)
      .map((it) => (S.pairs.has(it.path) ? { ...it, badge: badgeOf(S.pairs.get(it.path)) } : it));
    const i = Math.max(
      0,
      items.findIndex((it) => it.path === cur.path)
    );
    host.setGallery(items, i, false);
    S.strip?.setItems(items, i);
    syncGalleryUi();
    renderInfo();
  }

  function renderBadges() {
    const el = S.body && $(S.body, '#iv-badges');
    if (!el || !S.item) return;
    const pair = S.pairs.get(S.item.path);
    el.innerHTML = badgesHtml(pair, pair ? pairWord(pair.kind) : '');
  }

  function onBadgeClick(/** @type {Event} */ e) {
    const btn = /** @type {HTMLElement|null} */ (/** @type {HTMLElement} */ (e.target).closest('[data-badge]'));
    if (!btn || !S.item) return;
    e.stopPropagation();
    const pair = S.pairs.get(S.item.path);
    if (!pair) return;
    if (btn.dataset.badge === 'burst') expandBurst(pair);
    // a keyboard press (Enter/Space) plays it once; pointers play it while held or pointed at
    if (btn.dataset.badge === 'live' && /** @type {MouseEvent} */ (e).detail === 0) playMotion(pair);
  }

  /** Shows every photo of a burst in the list, after the main one. */
  function expandBurst(/** @type {any} */ pair) {
    const g = host.gallery();
    const at = g.findIndex((it) => it.path === pair.primary);
    if (at < 0) return;
    const have = new Set(g.map((it) => it.path));
    const extra = pair.members
      .filter((/** @type {string} */ m) => !have.has(m))
      .map((/** @type {string} */ m, /** @type {number} */ n) => ({
        path: m,
        name: nameOf(m),
        badge: `${n + 2}/${pair.members.length}`,
      }));
    if (!extra.length) return;
    const items = [...g.slice(0, at + 1), ...extra, ...g.slice(at + 1)];
    host.setGallery(items, host.index(), false);
    S.strip?.setItems(items, host.index());
    syncGalleryUi();
    showHint(
      t('iv.burst_shown', 'All {n, plural, one {# photo} other {# photos}} of the burst are in the strip now.', {
        n: pair.members.length,
      })
    );
  }

  /** A Live photo's short video, over the picture while the button is held or hovered. */
  function playMotion(/** @type {any} */ pair) {
    if (S.motion || !S.viewport) return;
    S.view = { zoom: 1, panX: 0, panY: 0 };
    applyTransform(false);
    const v = document.createElement('video');
    v.className = 'iv-motion';
    v.muted = true;
    v.playsInline = true;
    v.setAttribute('playsinline', '');
    v.src = motionUrl(pair.primary);
    v.addEventListener('ended', stopMotion);
    v.addEventListener('error', stopMotion);
    S.viewport.appendChild(v);
    S.motion = v;
    v.play()?.catch(() => stopMotion());
  }

  function stopMotion() {
    S.motion?.remove();
    S.motion = null;
  }

  // ---------- turning the file ----------

  /** @param {number} delta +1 = a quarter turn right, -1 = left */
  function turn(delta) {
    S.rotation = (S.rotation + delta * 90 + 360) % 360;
    S.pending.turns += delta;
    S.view = { zoom: 1, panX: 0, panY: 0 }; // the turned photo is fitted to the screen again
    applyTransform(true);
    queueSave();
  }

  function mirror() {
    S.flip = !S.flip;
    S.pending.flip = !S.pending.flip;
    applyTransform(true);
    queueSave();
  }

  function queueSave() {
    clearTimeout(S.saveTimer);
    S.saveTimer = setTimeout(saveTurns, 900); // a few quick presses become one save
  }

  function flushTurns() {
    if (!S.saveTimer) return;
    clearTimeout(S.saveTimer);
    saveTurns();
  }

  /** Saves what the screen shows: mirrored first (flip), then turned clockwise `turns` times. */
  function saveTurns() {
    S.saveTimer = 0;
    const item = S.item;
    const turns = ((S.pending.turns % 4) + 4) % 4;
    const flip = S.pending.flip;
    S.pending = { turns: 0, flip: false };
    if (!item || (!turns && !flip)) return;
    rotateFile(item.path, turns, flip)
      .then((res) => {
        if (res === null) {
          if (!S.viewOnlyTold)
            showToast(t('iv.rotate_view_only', "Turned for viewing only: this server can't save turns yet."), 'info');
          S.viewOnlyTold = true;
          return;
        }
        const r = /** @type {any} */ (res);
        const token = r && r.undo && r.undo.token;
        if (S.item === item && r && r.width > 0 && r.height > 0) S.dims = { w: Number(r.width), h: Number(r.height) };
        afterFileChanged(item);
        // a file too large to keep a copy of has no Undo
        if (token)
          showActionToast(t('iv.rotated', 'Turned and saved.'), t('fm.undo', 'Undo'), () => undoTurn(item, token));
        else showToast(t('iv.rotated', 'Turned and saved.'), 'success');
      })
      .catch((err) => turnRefused(item, turns, flip, err));
  }

  /**
   * The server didn't change the file: the picture is shown as it is again, with the server's own
   * sentence. A format it can't turn without loss can take the turn as an edit beside the photo.
   */
  function turnRefused(
    /** @type {Photo} */ item,
    /** @type {number} */ turns,
    /** @type {boolean} */ flip,
    /** @type {any} */ err
  ) {
    if (S.item === item) {
      S.rotation = (((S.pending.turns % 4) + 4) % 4) * 90;
      S.flip = S.pending.flip;
      applyTransform(true);
    }
    const why = (err && err.message) || '';
    if (err && err.error === 'photo_edit_instead' && turns && hasFeature('edit')) {
      showActionToast(why, t('iv.edit_instead', 'Edit instead'), () => editInstead(item, turns));
      return;
    }
    showToast(t('iv.rotate_failed', "The turn wasn't saved: {error}", { error: why }), 'error');
  }

  /** Opens Crop and straighten with the turn already made: Save keeps it beside the photo. */
  function editInstead(/** @type {Photo} */ item, /** @type {number} */ turns) {
    if (S.item !== item) return;
    const edit = (S.marks && typeof S.marks.edit === 'object' && S.marks.edit) || {};
    // a crop is measured in the turned picture, so a new turn starts it again
    openPanel('editor', { ...edit, rotate: ((editTurns(edit) + turns) % 4) * 90, crop: null });
  }

  async function undoTurn(/** @type {Photo} */ item, /** @type {string} */ token) {
    if (!token) return;
    try {
      await undoRotate(item.path, token);
      afterFileChanged(item);
      showToast(t('iv.rotate_undone', 'The turn is undone.'), 'success');
    } catch (err) {
      showToast(
        t('iv.rotate_failed', "The turn wasn't saved: {error}", { error: /** @type {any} */ (err)?.message || '' }),
        'error'
      );
    }
  }

  /** The file changed on the server: fresh addresses, and the new picture once it has loaded. */
  function afterFileChanged(/** @type {Photo} */ item) {
    bumpVersion(item.path);
    S.strip?.setItems(host.gallery(), host.index()); // its thumbnail too
    if (S.item !== item || !S.img) return;
    const seq = S.seq;
    const edited = isEdited();
    const src = edited ? imageUrl(item, 'screen', true) : screenUrl(item, screenMaxDim());
    const pre = new Image();
    pre.onload = () => {
      if (seq !== S.seq || !S.img) return;
      dropTiles();
      S.source = 'screen';
      S.img.dataset.edited = edited ? '1' : '0';
      S.img.src = src;
      // what is still waiting to be saved stays shown; the rest is in the picture now
      S.rotation = (((S.pending.turns % 4) + 4) % 4) * 90;
      S.flip = S.pending.flip;
      S.view = { zoom: 1, panX: 0, panY: 0 };
      applyTransform(false);
    };
    pre.onerror = () => {
      // no edited copy from this server: the plain picture
      if (edited && seq === S.seq && S.img) {
        S.img.dataset.edited = '0';
        S.img.src = screenUrl(item, screenMaxDim());
      }
    };
    pre.src = src;
  }

  // ---------- moving around ----------

  function step(/** @type {number} */ dir) {
    const g = host.gallery();
    const n = g.length;
    if (n <= 1) return;
    const next = host.index() + dir;
    if (next < 0 || next >= n) {
      const now = Date.now();
      if (slideshow.running || (S.edge && S.edge.dir === dir && now - S.edge.at < 5000)) {
        S.edge = null;
        host.go((next + n) % n);
        return;
      }
      S.edge = { dir, at: now };
      showHint(
        dir > 0
          ? t('iv.end_hint', 'That was the last photo here. Press again to start from the first.')
          : t('iv.start_hint', 'This is the first photo here. Press again to go to the last.')
      );
      return;
    }
    S.edge = null;
    host.go(next);
  }

  function showHint(/** @type {string} */ text) {
    const el = S.body && $(S.body, '#iv-hint');
    if (!el) return;
    el.textContent = text;
    el.hidden = false;
    clearTimeout(S.hintTimer);
    S.hintTimer = setTimeout(hideHint, 4000);
  }

  function hideHint() {
    const el = S.body && $(S.body, '#iv-hint');
    if (el) el.hidden = true;
  }

  function zoomBy(/** @type {number} */ f) {
    S.view = zoomAt(S.view, f, 0, 0, box());
    applyTransform(true);
  }

  function fit() {
    S.view = { zoom: 1, panX: 0, panY: 0 };
    applyTransform(true);
  }

  /** One photo pixel per CSS pixel; loads the detail it needs. */
  function actualSize() {
    const d = originalDims();
    const img = S.img;
    const b = box();
    const turned = S.rotation % 180 !== 0;
    const natural = d ? (turned ? d.h : d.w) : img ? (turned ? img.naturalHeight : img.naturalWidth) : 0;
    S.view = { zoom: oneToOne(natural, b.fitW), panX: 0, panY: 0 };
    applyTransform(true);
    ensureDetail();
  }

  function toggleFitActual() {
    if (Math.abs(S.view.zoom - 1) < 0.05) actualSize();
    else fit();
  }

  // ---------- file actions ----------

  async function binCurrent() {
    const item = S.item;
    if (!item) return;
    const at = host.index();
    const ids = await moveToBin([item.path]);
    if (!ids.length) return;
    KibotoEventBus.emit('fm:refresh');
    offerBinUndo(ids, () => {
      KibotoEventBus.emit('fm:refresh');
      if (!host.overlay.isConnected) return;
      const g = host.gallery().slice();
      g.splice(Math.min(at, g.length), 0, item);
      S.strip = null;
      host.setGallery(g, Math.min(at, g.length - 1), true);
    });
    leaveCurrent(item);
  }

  /** The photo left this folder (bin, move): show the next one, or close when none is left. */
  function leaveCurrent(/** @type {Photo} */ item) {
    const g = host.gallery();
    const at = host.index();
    const rest = g.filter((it) => it.path !== item.path);
    if (!rest.length) return host.close();
    S.strip = null; // drawn again for the shorter list
    const stripEl = S.body && $(S.body, '#quicklook-filmstrip');
    if (stripEl) stripEl.innerHTML = '';
    host.setGallery(rest, Math.min(at, rest.length - 1), true);
  }

  async function renameCurrent() {
    const item = S.item;
    if (!item) return;
    const newPath = await renamePhoto(item.path);
    if (!newPath || !host.overlay.isConnected) return;
    KibotoEventBus.emit('fm:refresh');
    const g = host
      .gallery()
      .map((it) => (it.path === item.path ? { ...it, path: newPath, name: nameOf(newPath) } : it));
    S.strip = null;
    const stripEl = S.body && $(S.body, '#quicklook-filmstrip');
    if (stripEl) stripEl.innerHTML = '';
    host.setGallery(g, host.index(), true);
    const title = $(host.overlay, '#quicklook-title-text');
    if (title) title.textContent = nameOf(newPath);
  }

  async function moveCurrent() {
    const item = S.item;
    if (!item) return;
    if (await movePhoto(item.path)) leaveCurrent(item);
  }

  function copy() {
    const item = S.item;
    if (!item) return Promise.resolve(false);
    return copyPicture(item.path, S.img, screenUrl(item, screenMaxDim()));
  }

  // ---------- panels (phase 2) ----------

  /** @param {'timeline'|'compare'|'editor'|'lookalikes'} kind @param {any} [startEdit] the editor's starting edit */
  async function openPanel(kind, startEdit) {
    closePanel();
    const item = S.item;
    if (!item || !S.body) return;
    const ctx = {
      host,
      item,
      body: S.body,
      folder: dirOf(item.path),
      edited: Boolean(S.marks && (S.marks.edited || S.marks.edit)),
      edit: startEdit || (S.marks && S.marks.edit) || null,
      onClose: () => {
        S.panel = null;
        syncOrderButton();
      },
      onEdited: (/** @type {boolean} */ edited, /** @type {any} */ saved) => {
        // the server answers the photo's marks with the edit as saved
        if (S.marks && saved && typeof saved === 'object') S.marks = { ...S.marks, ...saved, edited };
        else if (S.marks) S.marks = { ...S.marks, edited, edit: edited ? S.marks.edit || true : null };
        afterFileChanged(item);
      },
      setOrder: (/** @type {Photo[]} */ items, /** @type {number} */ i) => {
        if (S.order !== 'timeline') S.folderGallery = host.gallery().slice();
        S.order = 'timeline';
        replaceGallery(items, i);
        syncOrderButton();
      },
      removed: (/** @type {string[]} */ paths) => {
        const gone = new Set(paths);
        const g = host.gallery();
        const cur = S.item;
        const rest = g.filter((it) => !gone.has(it.path));
        if (!rest.length) return host.close();
        if (cur && gone.has(cur.path)) replaceGallery(rest, Math.min(host.index(), rest.length - 1));
        else {
          const i = Math.max(
            0,
            rest.findIndex((it) => cur && it.path === cur.path)
          );
          host.setGallery(rest, i, false);
          S.strip?.setItems(rest, i);
          syncGalleryUi();
        }
      },
      restored: () => {},
    };
    const mods = {
      timeline: () => import('./timeline.js').then((m) => m.openTimeline(ctx)),
      compare: () => import('./compare.js').then((m) => m.openCompare(ctx)),
      editor: () => import('./editor.js').then((m) => m.openEditor(ctx)),
      lookalikes: () => import('./lookalikes.js').then((m) => m.openLookalikes(ctx)),
    };
    try {
      S.panelKind = kind;
      S.panel = await mods[kind]();
      syncOrderButton();
    } catch (err) {
      showToast(
        t('iv.panel_failed', "That couldn't open: {error}", { error: /** @type {any} */ (err)?.message || '' }),
        'error'
      );
    }
  }

  function closePanel() {
    if (S.panel) {
      const p = S.panel;
      S.panel = null;
      p.close();
    }
  }

  /** Shows another list in the viewer (timeline order, a shorter folder) starting at item i. */
  function replaceGallery(/** @type {Photo[]} */ items, /** @type {number} */ i) {
    S.strip = null;
    const stripEl = S.body && $(S.body, '#quicklook-filmstrip');
    if (stripEl) stripEl.innerHTML = '';
    host.setGallery(items, i, true);
  }

  /** The header switch says which order next/previous follow: the folder, or the timeline. */
  function syncOrderButton() {
    const btn = $(host.overlay, '#ql-timeline-btn');
    if (!btn) return;
    const on = S.order === 'timeline' || Boolean(S.panel && S.panelKind === 'timeline');
    btn.setAttribute('aria-pressed', String(on));
    const label =
      S.order === 'timeline'
        ? t('iv.back_to_folder', 'Back to folder order')
        : t('iv.timeline_hint', 'Photos by date, from all folders inside this one');
    btn.title = label;
    btn.setAttribute('aria-label', label);
  }

  /** Folder -> timeline (pick a photo there) -> back to the folder's own order. */
  function toggleTimeline() {
    if (S.panel && S.panelKind === 'timeline') {
      closePanel();
      return;
    }
    if (S.order === 'timeline' && S.folderGallery) {
      const folder = S.folderGallery;
      S.folderGallery = null;
      S.order = 'folder';
      const cur = S.item;
      const i = Math.max(
        0,
        folder.findIndex((it) => cur && it.path === cur.path)
      );
      replaceGallery(folder, i);
      syncOrderButton();
      return;
    }
    openPanel('timeline');
  }

  // ---------- menu, toolbar, keys ----------

  function menuItems() {
    const g = host.gallery();
    const fav = Boolean(S.marks && S.marks.favourite);
    const edited = Boolean(S.marks && (S.marks.edited || S.marks.edit));
    const meta = hasFeature('meta') && Boolean(S.marks);
    return [
      {
        id: 'fav',
        label: t('iv.favourite', 'Favourite (F)'),
        icon: IV_ICONS.heart,
        pressed: fav,
        hidden: !meta,
        onSelect: () => mark({ favourite: !fav }),
      },
      {
        id: 'info',
        label: t('iv.details', 'Details (I)'),
        icon: IV_ICONS.layers,
        onSelect: () => host.toggleInspector(true),
      },
      {
        id: 'show',
        label: t('iv.slideshow_key', 'Slideshow (P)'),
        icon: IV_ICONS.play,
        hidden: g.length < 2,
        onSelect: () => slideshow.toggle(),
      },
      {
        id: 'timeline',
        label: t('iv.timeline', 'Timeline'),
        icon: IV_ICONS.calendar,
        hidden: !hasFeature('timeline'),
        onSelect: () => toggleTimeline(),
      },
      {
        id: 'compare',
        label: t('iv.compare', 'Compare with the next photo'),
        icon: IV_ICONS.compare,
        hidden: g.length < 2,
        onSelect: () => openPanel('compare'),
      },
      {
        id: 'edit',
        label: t('iv.edit', 'Crop and straighten'),
        icon: IV_ICONS.crop,
        hidden: !hasFeature('edit'),
        onSelect: () => openPanel('editor'),
      },
      {
        id: 'similar',
        label: t('iv.lookalikes', 'Look-alikes in this folder'),
        icon: IV_ICONS.similar,
        hidden: !hasFeature('lookalikes'),
        onSelect: () => openPanel('lookalikes'),
      },
      { id: 'ccw', label: t('iv.turn_left', 'Turn left'), icon: IV_ICONS.undo, onSelect: () => turn(-1) },
      { id: 'cw', label: t('iv.turn_right', 'Turn right'), icon: IV_ICONS.swap, onSelect: () => turn(1) },
      { id: 'flip', label: t('iv.mirror', 'Mirror'), icon: IV_ICONS.compare, onSelect: () => mirror() },
      { id: 'fit', label: t('iv.fit', 'Fit to screen'), icon: IV_ICONS.expand, onSelect: () => fit() },
      { id: 'one', label: t('iv.full_size', 'Full size (1:1)'), icon: IV_ICONS.expand, onSelect: () => actualSize() },
      { id: 'copy', label: t('preview.copy', 'Copy image'), icon: IV_ICONS.copy, onSelect: () => copy() },
      {
        id: 'dl',
        label: t('iv.download_original', 'Download original'),
        icon: IV_ICONS.download,
        onSelect: () => S.item && downloadOriginal(S.item.path),
      },
      {
        id: 'dle',
        label: t('iv.download_edited', 'Download edited'),
        icon: IV_ICONS.download,
        hidden: !edited,
        onSelect: () => S.item && downloadEdited(S.item),
      },
      {
        id: 'share',
        label: t('iv.share', 'Share link'),
        icon: IV_ICONS.link,
        onSelect: () => S.item && sharePhoto(S.item.path, $(host.overlay, '#ql-more-btn')),
      },
      { id: 'rename', label: t('iv.rename', 'Rename'), icon: IV_ICONS.pencil, onSelect: () => renameCurrent() },
      { id: 'move', label: t('fm.move_to', 'Move to…'), icon: IV_ICONS.move, onSelect: () => moveCurrent() },
      {
        id: 'full',
        label: t('iv.fullscreen', 'Full screen (M)'),
        icon: IV_ICONS.expand,
        onSelect: () => host.toggleMaximize(),
      },
      {
        id: 'bin',
        label: t('fm.move_to_bin', 'Move to Trash'),
        icon: IV_ICONS.trash,
        danger: true,
        onSelect: () => binCurrent(),
      },
    ];
  }

  /** Wires the image buttons in the header (called once per window). */
  function bindToolbar() {
    const o = host.overlay;
    const on = (/** @type {string} */ id, /** @type {() => void} */ fn) => $(o, id)?.addEventListener('click', fn);
    on('#ql-zoom-in', () => zoomBy(1.25));
    on('#ql-zoom-out', () => zoomBy(1 / 1.25));
    on('#quicklook-zoom-pill', () => toggleFitActual());
    on('#ql-actual-size', () => actualSize());
    on('#ql-rotate-cw', () => turn(1));
    on('#ql-rotate-ccw', () => turn(-1));
    on('#ql-flip-h', () => mirror());
    on('#ql-fav-btn', () => mark({ favourite: !(S.marks && S.marks.favourite) }));
    on('#ql-slideshow-btn', () => slideshow.toggle());
    on('#ql-timeline-btn', () => toggleTimeline());
    on('#ql-bin-btn', () => binCurrent());
    on('#ql-more-btn', () => {
      const btn = $(o, '#ql-more-btn');
      if (btn) openMenu(btn, menuItems(), t('iv.more', 'More'));
    });
  }

  /** @param {KeyboardEvent} e @returns {boolean} true when the viewer used the key */
  function handleKey(e) {
    if (!S.item || e.altKey) return false;
    const k = e.key;
    // a focused control keeps its own keys: Space/Enter press a button, arrows change a list
    const focused = /** @type {HTMLElement|null} */ (document.activeElement);
    if (focused && focused.closest('select')) return false;
    if (focused && (k === ' ' || k === 'Enter') && focused.closest('button, summary, a[href], [role="button"]'))
      return false;
    const mod = e.ctrlKey || e.metaKey;
    const meta = hasFeature('meta') && Boolean(S.marks);
    const b = box();
    if (mod) {
      if (k === 'c' || k === 'C') {
        copy();
        return true;
      }
      return false;
    }
    if (k === 'ArrowRight' || k === 'ArrowLeft' || k === 'ArrowUp' || k === 'ArrowDown') {
      if (canPan(S.view, b)) {
        const v = panByKey(S.view, k, b);
        if (v) S.view = v;
        applyTransform(false);
        return true;
      }
      if (k === 'ArrowRight' || k === 'ArrowLeft') {
        step(k === 'ArrowRight' ? 1 : -1);
        return true;
      }
      return false;
    }
    const keys = /** @type {Record<string, () => void>} */ ({
      PageDown: () => step(1),
      PageUp: () => step(-1),
      Home: () => host.go(0),
      End: () => host.go(host.gallery().length - 1),
      '+': () => zoomBy(1.25),
      '=': () => zoomBy(1.25),
      '-': () => zoomBy(1 / 1.25),
      _: () => zoomBy(1 / 1.25),
      z: () => toggleFitActual(),
      Z: () => toggleFitActual(),
      r: () => turn(1),
      R: () => turn(e.shiftKey ? -1 : 1),
      i: () => host.toggleInspector(),
      I: () => host.toggleInspector(),
      m: () => host.toggleMaximize(),
      M: () => host.toggleMaximize(),
      p: () => slideshow.toggle(),
      P: () => slideshow.toggle(),
      Delete: () => binCurrent(),
    });
    if (k in keys) {
      keys[k]();
      return true;
    }
    if (k === ' ' || e.code === 'Space') {
      if (slideshow.running) slideshow.togglePause();
      else host.close();
      return true;
    }
    if (k === 'f' || k === 'F') {
      if (meta) mark({ favourite: !S.marks.favourite });
      else host.toggleMaximize(); // without marks on this server, F stays full screen
      return true;
    }
    if (/^[0-5]$/.test(k)) {
      if (meta) mark({ rating: Number(k) });
      else if (k === '0') fit();
      else if (k === '1') actualSize();
      else return false;
      return true;
    }
    return false;
  }

  /** Escape closes the innermost thing first: menu, slideshow, panel. */
  function handleEscape() {
    if (slideshow.running) {
      slideshow.stop();
      return true;
    }
    if (S.panel) {
      closePanel();
      return true;
    }
    return false;
  }

  function destroy() {
    flushTurns();
    slideshow.stop();
    closeMenu();
    closePanel();
    stopMotion();
    dropTiles();
    clearTimeout(S.detailTimer);
    clearTimeout(S.hintTimer);
    S.item = null;
  }

  bindToolbar();

  return {
    open,
    details,
    detailsFailed,
    handleKey,
    handleEscape,
    copy,
    destroy,
    /** for tests */
    get state() {
      return S;
    },
  };
}
