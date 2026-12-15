// The Photos viewer's Details (viewer.js): the caption, the people found in the photo (an unnamed one
// can be named here), the place with a small map drawn on this NAS (only when the photo has a
// location), the camera on one line, the file, its folder with "Show in Files", and the albums that
// hold it (those the person sees in Albums: polish-b, the PhotosViewer board). Each part is
// drawn when its answer arrives; a caption being typed is never drawn over.
import { html, raw } from '../../html.js';
import { t } from '../../i18n.js';
import { formatBytes } from '../../format.js';
import { showToast } from '../../toast.js';
import { worldMapSvg } from '../image-viewer/world-map.js';
import { coverUrl, errorText, photosApi } from './api.js';
import { faceFit } from './people.js';
import { isRaw } from '../image-viewer/formats.js';

/**
 * What the panel shows of one photo, as each answer arrives.
 * @typedef {{item: any, meta?: any, marks?: any, insights?: any, people?: any[]|null,
 *   albums?: {id: string, title: string}[], canMark?: boolean, canName?: boolean}} InfoData
 */

const X_ICON = raw(
  '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true" focusable="false"><path d="M6 6l12 12M18 6L6 18"/></svg>'
);

/** Where the photo was taken: the index's place, else the photo's own GPS; null without either. */
export function placeOf(/** @type {InfoData} */ d) {
  const place = d.insights?.place;
  const gps = d.meta?.exif?.gps;
  const num = (/** @type {any} */ v) => (Number.isFinite(v) ? v : null);
  const lat = num(place?.lat) ?? num(gps?.lat);
  const lon = num(place?.lon) ?? num(gps?.lon);
  const name = place ? [place.name, place.country].filter(Boolean).join(', ') : d.item?.place || '';
  if (lat === null || lon === null) return name ? { name, lat: null, lon: null } : null;
  return { name, lat, lon };
}

/** The world map drawn here, cut to the area around the place (no map service is asked). */
export function placeMapSvg(/** @type {number} */ lat, /** @type {number} */ lon) {
  // the map is 360 × 180 units, one per degree; show 60 × 24 degrees around the place
  const vx = Math.round(Math.min(300, Math.max(0, lon + 180 - 30)));
  const vy = Math.round(Math.min(156, Math.max(0, 90 - lat - 12)));
  return worldMapSvg(lat, lon)
    .replace('viewBox="0 0 360 180"', `viewBox="${vx} ${vy} 60 24"`)
    .replace('preserveAspectRatio="xMidYMid meet"', 'preserveAspectRatio="xMidYMid slice"')
    .replace('r="9"', 'r="1.8"')
    .replace('r="3.6"', 'r="0.9"');
}

/** "iPhone 15 · 24 mm · f/1.8 · 1/250 s": the camera and the shot on one line. */
export function cameraLine(/** @type {any} */ exif) {
  if (!exif) return '';
  return [exif.camera, exif.focal_length, exif.aperture, exif.shutter_speed].filter(Boolean).join(' · ');
}

/** "IMG_4821.HEIC · 3.2 MB · 4032 × 3024". */
export function fileLine(/** @type {any} */ item, /** @type {any} */ meta) {
  const w = Number(item.width) || 0;
  const h = Number(item.height) || 0;
  const size = Number(meta?.size || item.size) || 0;
  return [item.name, size ? formatBytes(size) : '', meta?.dimensions || (w && h ? `${w} × ${h}` : '')]
    .filter(Boolean)
    .join(' · ');
}

/** The folder, short: its last three parts ("Photos/2026/October"). */
export function shortFolder(/** @type {string} */ path) {
  const parts = String(path || '')
    .split('/')
    .filter(Boolean)
    .slice(0, -1);
  return parts.slice(-3).join('/') || '/';
}

const fact = (/** @type {string} */ k, /** @type {any} */ v, cls = '') =>
  v ? html`<div class="pa-vi-fact"><span class="pa-vi-k">${k}</span><span class="pa-vi-v${cls}">${v}</span></div>` : '';

/** The panel's frame; the parts are drawn into its slots. */
export function infoHtml() {
  return html`<div class="pa-vi-head">
      <h2 class="pa-vi-title">${t('toast.details', 'Details')}</h2>
      <button type="button" class="pa-vw-icon" data-vi-close data-i18n-title="common.close" data-i18n-aria-label="common.close" title="${t('common.close', 'Close')}" aria-label="${t('common.close', 'Close')}">${X_ICON}</button>
    </div>
    <div data-vi="caption"></div>
    <div data-vi="people"></div>
    <div data-vi="place"></div>
    <div data-vi="facts"></div>`;
}

function captionHtml(/** @type {InfoData} */ d) {
  const text = String(d.marks?.caption || '');
  if (!d.canMark) return text ? fact(t('iv.caption', 'Caption'), text) : '';
  return html`<label class="pa-vi-field"><span class="pa-vi-k">${t('iv.caption', 'Caption')}</span>
    <input type="text" class="pa-input pa-vi-caption" maxlength="2000" value="${text}" placeholder="${t('pv.add_caption', 'Add a caption')}" data-i18n-placeholder="pv.add_caption" /></label>`;
}

function peopleHtml(/** @type {InfoData} */ d) {
  const people = d.people || [];
  if (!people.length) return '';
  const fileId = d.item?.file_id || '';
  return html`<section class="pa-vi-sec"><h3 class="pa-vi-k">${t('photos.nav_people', 'People')}</h3>
    <ul class="pa-vi-people" role="list">${people.map((p) => {
      const face = html`<span class="pa-vi-face" data-vi-face="${fileId}" data-box="${(p.box || []).join(',')}" aria-hidden="true"></span>`;
      return p.name || !d.canName
        ? html`<li class="pa-vi-person">${face}<span class="pa-vi-pname">${p.name || t('photos.unnamed', 'Unnamed')}</span></li>`
        : html`<li class="pa-vi-person"><button type="button" class="pa-vi-name-btn" data-vi-name="${p.person_id}">${face}<span class="pa-vi-pname">${t('photos.name_person', 'Add a name')}</span></button></li>`;
    })}</ul></section>`;
}

function placeHtml(/** @type {InfoData} */ d) {
  const place = placeOf(d);
  if (!place) return '';
  const map =
    place.lat !== null && place.lon !== null
      ? html`<div class="pa-vi-map" role="img" aria-label="${place.name || t('iv.place', 'Place')}">${raw(placeMapSvg(place.lat, /** @type {number} */ (place.lon)))}</div>`
      : '';
  return html`<section class="pa-vi-sec"><h3 class="pa-vi-k">${t('iv.place', 'Place')}</h3>${map}${place.name ? html`<span class="pa-vi-v">${place.name}</span>` : ''}</section>`;
}

/** A RAW + JPEG pair's two files with their sizes ("IMG_4821.JPG · 3.2 MB"), one a line. */
export function pairLines(/** @type {any} */ item, /** @type {any} */ meta) {
  const rawFile = item?.raw;
  if (!rawFile) return '';
  const line = (/** @type {string} */ name, /** @type {number} */ size) =>
    html`<span class="pa-vi-line">${[name, size ? formatBytes(size) : ''].filter(Boolean).join(' · ')}</span>`;
  return html`${line(item.name, Number(meta?.size || item.size) || 0)}${line(rawFile.name, Number(rawFile.size) || 0)}`;
}

/** The RAW file of the photo (its own, or its pair's), for "Download as JPEG"; null for others. */
export const rawFileOf = (/** @type {any} */ item) => item?.raw || (item && isRaw(item.name) ? item : null);

function factsHtml(/** @type {InfoData} */ d) {
  const path = String(d.item?.path || '');
  const file = d.item?.raw
    ? fact(t('rawp.files', 'Files'), pairLines(d.item, d.meta), ' is-mono')
    : fact(t('vdet.file', 'File'), fileLine(d.item || {}, d.meta), ' is-mono');
  const jpeg = rawFileOf(d.item)
    ? html`<div class="pa-vi-fact"><button type="button" class="btn-pill-toggle is-small pa-vi-files" data-vi-jpeg>${t('rawd.download', 'Download as JPEG')}</button></div>`
    : '';
  return html`${fact(t('pv.camera', 'Camera'), cameraLine(d.meta?.exif))}
    ${file}${jpeg}
    <div class="pa-vi-fact"><span class="pa-vi-k">${t('vdet.folder', 'Folder')}</span>
      <span class="pa-vi-v is-mono" title="${path}">${shortFolder(path)}</span>
      <button type="button" class="btn-pill-toggle is-small pa-vi-files" data-vi-files>${t('vapp.show_in_files', 'Show in Files')}</button>
    </div>
    ${fact(t('phb.albums', 'Albums'), (d.albums || []).map((a) => a.title).join(', '))}`;
}

/** Puts the photo's own small picture in each face's circle, zoomed to the face. */
function paintFaces(/** @type {HTMLElement} */ box) {
  box.querySelectorAll('[data-vi-face]').forEach((el) => {
    const e = /** @type {HTMLElement} */ (el);
    const id = e.dataset.viFace || '';
    if (!id) return;
    const parts = (e.dataset.box || '').split(',').filter(Boolean).map(Number);
    const fit = faceFit(parts.length === 4 ? parts : null);
    e.style.setProperty('background-image', `url("${coverUrl(id, e.dataset.box || '')}")`);
    e.style.setProperty('background-size', fit.size);
    e.style.setProperty('background-position', fit.pos);
  });
}

/**
 * Draws the parts of the panel `box` (made by infoHtml) from `d`; `parts` says which.
 * @param {HTMLElement} box @param {InfoData} d
 * @param {{onCaption: (text: string) => void, onNamed: () => void, onFiles: (folder: string) => void,
 *   onJpeg?: (file: any) => void}} on
 * @param {string[]} [parts]
 */
export function drawInfo(box, d, on, parts = ['caption', 'people', 'place', 'facts']) {
  const slot = (/** @type {string} */ k) => /** @type {HTMLElement|null} */ (box.querySelector(`[data-vi="${k}"]`));
  const caption = slot('caption');
  // a caption being typed stays as it is
  if (parts.includes('caption') && caption && !caption.contains(document.activeElement)) {
    caption.innerHTML = captionHtml(d);
    const input = /** @type {HTMLInputElement|null} */ (caption.querySelector('.pa-vi-caption'));
    input?.addEventListener('change', () => on.onCaption(input.value.trim()));
  }
  const people = slot('people');
  if (parts.includes('people') && people && !people.querySelector('form')) {
    people.innerHTML = peopleHtml(d);
    paintFaces(people);
    people
      .querySelectorAll('[data-vi-name]')
      .forEach((b) =>
        b.addEventListener('click', () =>
          askName(/** @type {HTMLElement} */ (b), Number(/** @type {HTMLElement} */ (b).dataset.viName), on.onNamed)
        )
      );
  }
  const place = slot('place');
  if (parts.includes('place') && place) place.innerHTML = placeHtml(d);
  const facts = slot('facts');
  if (parts.includes('facts') && facts) {
    facts.innerHTML = factsHtml(d);
    const path = String(d.item?.path || '');
    facts
      .querySelector('[data-vi-files]')
      ?.addEventListener('click', () => on.onFiles(path.slice(0, path.lastIndexOf('/')) || '/'));
    facts.querySelector('[data-vi-jpeg]')?.addEventListener('click', () => on.onJpeg?.(rawFileOf(d.item)));
  }
}

/** "Add a name" for a face nobody named: the name is the household's, as in People. */
function askName(/** @type {HTMLElement} */ btn, /** @type {number} */ pid, /** @type {() => void} */ done) {
  const li = btn.closest('li');
  const sec = btn.closest('section');
  if (!li || !sec || sec.querySelector('form')) return;
  sec.insertAdjacentHTML(
    'beforeend',
    html`<form class="pa-name-form pa-vi-name-form">
      <input type="text" maxlength="60" class="pa-input" data-i18n-aria-label="photos.name_label" aria-label="${t('photos.name_label', 'Name for everyone on this NAS')}"
        placeholder="${t('photos.name_label', 'Name for everyone on this NAS')}" />
      <button type="submit" class="btn-pill-toggle is-primary is-small">${t('photos.save', 'Save')}</button>
      <button type="button" class="btn-pill-toggle is-ghost is-small" data-name-cancel>${t('photos.cancel', 'Cancel')}</button>
    </form>`
  );
  const form = /** @type {HTMLFormElement} */ (sec.querySelector('form'));
  const input = /** @type {HTMLInputElement} */ (form.querySelector('input'));
  const close = () => {
    form.remove();
    btn.focus();
  };
  input.focus();
  form.querySelector('[data-name-cancel]')?.addEventListener('click', close);
  form.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape') return;
    e.preventDefault();
    e.stopPropagation(); // the viewer stays open
    close();
  });
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    try {
      const res = await photosApi.setPerson(pid, { name: input.value });
      if (res?.merged) showToast(t('photos.merged', 'Put together with {name}.', { name: res.name }), 'success');
    } catch (err) {
      showToast(errorText(err), 'error');
    }
    form.remove();
    done();
  });
}
