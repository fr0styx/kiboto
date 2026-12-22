// The people found in one photo, as Photos' viewer shows them in its Details (viewer-info.js) and the
// Files picture viewer in its info panel (image-viewer/viewer.js): a round face cut from the
// index's small picture of the photo, and the name ("Unnamed" while nobody named them). The list
// comes from GET /api/photos/photo-people, so both follow the same rules: only photos the person
// may open, nothing while people grouping is off, none of the people they hid.
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { coverUrl, photosApi } from './api.js';
import '../../styles/faces-lazy.css';

/**
 * How a face fills a round picture: background size and position from its box (fractions).
 * @param {number[]|null|undefined} box left, top, width, height
 */
export function faceFit(box) {
  if (!Array.isArray(box) || box.length !== 4) return { size: 'cover', pos: '50% 50%' };
  const [x, y, w, h] = box.map(Number);
  const zoom = Math.max(1, Math.min(8, 1 / (Math.max(w, h, 0.01) * 1.6)));
  const at = (/** @type {number} */ c) =>
    zoom <= 1 ? 50 : Math.round(Math.min(1, Math.max(0, (c * zoom - 0.5) / (zoom - 1))) * 100);
  return { size: `${Math.round(zoom * 100)}%`, pos: `${at(x + w / 2)}% ${at(y + h / 2)}%` };
}

/**
 * The faces as a list. `canName`: a face nobody named is a button "Add a name" (Photos' viewer,
 * for those who may name people); otherwise each face shows its name or "Unnamed".
 * @param {any[]} people @param {number|string} fileId
 */
export function facesHtml(people, fileId, canName = false) {
  return html`<ul class="pa-vi-people" role="list">${people.map((p) => {
    const face = html`<span class="pa-vi-face" data-vi-face="${fileId || ''}" data-box="${(p.box || []).join(',')}" aria-hidden="true"></span>`;
    return p.name || !canName
      ? html`<li class="pa-vi-person">${face}<span class="pa-vi-pname">${p.name || t('photos.unnamed', 'Unnamed')}</span></li>`
      : html`<li class="pa-vi-person"><button type="button" class="pa-vi-name-btn" data-vi-name="${p.person_id}">${face}<span class="pa-vi-pname">${t('photos.name_person', 'Add a name')}</span></button></li>`;
  })}</ul>`;
}

/** Puts the photo's own small picture in each face's circle, zoomed to the face. */
export function paintFaces(/** @type {HTMLElement} */ box) {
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
 * The people in the photo at `path`, for the Files picture viewer: {fileId, people}, none when the
 * index does not know the photo, the person may not open it, or people grouping is off.
 * @returns {Promise<{fileId: number|null, people: any[]}>}
 */
export async function peopleAt(/** @type {string} */ path) {
  const res = await photosApi.photoPeopleAt(path);
  const people = Array.isArray(res?.people) ? res.people : [];
  return { fileId: res?.file_id || null, people: res?.file_id ? people : [] };
}
