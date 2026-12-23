// Contacts' "Use a photo from Photos" (the ContactsFacePhoto boards): inside a contact's edit form, the
// people in Photos' People the person may open photos of, then one person's faces; the face picked
// becomes the contact's photo (a square cut by the server from the index's small picture, saved with the
// contact like an uploaded photo, so phones get it). "Link to this person in Photos" keeps the person's id
// in the contact, and the contact then opens their photos. Loaded with its own words when first opened.
import { api } from '../../api.js';
import { html, raw } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { signedUrl } from '../../signed-url.js';
import '../../styles/contact-face-lazy.css';

await loadTexts('ctface');

/** How a face fills a round picture: background size and position from its box (fractions). */
export function faceFit(/** @type {number[]|null|undefined} */ box) {
  if (!Array.isArray(box) || box.length !== 4) return { size: 'cover', pos: '50% 50%' };
  const [x, y, w, h] = box.map(Number);
  const zoom = Math.max(1, Math.min(8, 1 / (Math.max(w, h, 0.01) * 1.6)));
  const at = (/** @type {number} */ c) =>
    zoom <= 1 ? 50 : Math.round(Math.min(1, Math.max(0, (c * zoom - 0.5) / (zoom - 1))) * 100);
  return { size: `${Math.round(zoom * 100)}%`, pos: `${at(x + w / 2)}% ${at(y + h / 2)}%` };
}

/** The index's small picture of a photo, signed for the browser (as Photos' faces use it). */
const pictureUrl = (/** @type {number} */ fileId, /** @type {number[]|undefined} */ box) =>
  signedUrl(
    `/api/media/thumbnail/${encodeURIComponent(String(fileId))}?v=${encodeURIComponent((box || []).join(','))}`
  );

/**
 * @typedef {{step: 'people'|'faces', people: any[]|null, person: any, faces: any[]|null, link: boolean,
 *   busy: boolean, error: string}} PickState
 * @typedef {{linked?: number, onPick: (dataUrl: string, link: number|null) => void, onClose: () => void}} PickOpts
 */

/** The picker's markup for its state. */
export function pickerHtml(/** @type {PickState} */ s) {
  const head =
    s.step === 'faces' && s.person
      ? html`<button type="button" class="ct-btn is-sm is-quiet" data-cf-back>${t('ctf.all_people', 'All people')}</button>
        <h3 class="ct-card-title ct-cf-title">${s.person.name || t('ctf.unnamed', 'Unnamed')}</h3>`
      : html`<h3 class="ct-card-title ct-cf-title">${t('ctf.title', 'Use a photo from Photos')}</h3>`;
  const close = html`<button type="button" class="ct-btn is-sm is-quiet" data-cf-close>${t('ctf.cancel', 'Cancel')}</button>`;
  let body;
  if (s.error) body = html`<p class="ct-cf-note is-error" role="alert">${s.error}</p>`;
  else if (s.step === 'people' && !s.people)
    body = html`<p class="ct-cf-note">${t('ctf.loading', 'Looking for people…')}</p>`;
  else if (s.step === 'people' && !s.people?.length)
    body = html`<p class="ct-cf-note">${t('ctf.none', 'No people in photos you can open yet. People in Photos groups faces once an administrator turns it on.')}</p>`;
  else if (s.step === 'people')
    body = html`<ul class="ct-cf-grid" role="list">${(s.people || []).map(
      (p) => html`<li><button type="button" class="ct-cf-person" data-cf-person="${String(p.person_id)}">
        <span class="ct-cf-face" data-cf-pic="${String(p.cover?.file_id || '')}" data-cf-box="${(p.cover?.box || []).join(',')}" aria-hidden="true"></span>
        <span class="ct-cf-name">${p.name || t('ctf.unnamed', 'Unnamed')}</span>
        <span class="ct-cf-count">${t('ctf.photos_n', 'Photos: {n}', { n: p.count || 0 })}</span></button></li>`
    )}</ul>`;
  else if (!s.faces) body = html`<p class="ct-cf-note">${t('ctf.loading_faces', 'Finding their faces…')}</p>`;
  else
    body = html`<p class="ct-cf-note" aria-live="polite">${s.busy ? t('ctf.making', 'Making the photo…') : t('ctf.pick_face', 'Pick a face. The photo is cut square around it.')}</p>
      <ul class="ct-cf-grid is-faces" role="list">${s.faces.map(
        (
          f,
          i
        ) => html`<li><button type="button" class="ct-cf-pick" data-cf-face="${String(f.file_id)}" aria-label="${t('ctf.face_n', 'Face {n}', { n: i + 1 })}">
          <span class="ct-cf-face" data-cf-pic="${String(f.file_id)}" data-cf-box="${f.box.join(',')}" aria-hidden="true"></span></button></li>`
      )}</ul>
      <label class="ct-cf-link"><input type="checkbox" data-cf-link ${s.link ? raw('checked') : raw('')} />
        <span>${t('ctf.link', 'Link to this person in Photos')}<span class="ct-cf-sub">${t('ctf.link_note', 'The contact then opens their photos.')}</span></span></label>`;
  return html`<section class="ct-cf" aria-label="${t('ctf.title', 'Use a photo from Photos')}">
    <div class="ct-cf-head">${head}<span class="ct-cf-gap"></span>${close}</div>${body}</section>`;
}

/** Opens the picker: returns {mount(host)}, drawn again into each new host the form draws. */
export function openPicker(/** @type {PickOpts} */ opts) {
  /** @type {PickState} */
  const s = { step: 'people', people: null, person: null, faces: null, link: false, busy: false, error: '' };
  /** @type {HTMLElement|null} */
  let host = null;
  const draw = () => {
    if (!host?.isConnected) return;
    host.innerHTML = pickerHtml(s);
    host.querySelectorAll('[data-cf-pic]').forEach((el) => {
      const e = /** @type {HTMLElement} */ (el);
      const box = (e.dataset.cfBox || '').split(',').filter(Boolean).map(Number);
      const fit = faceFit(box.length === 4 ? box : null);
      if (!e.dataset.cfPic) return;
      e.style.setProperty('background-image', `url("${pictureUrl(Number(e.dataset.cfPic), box)}")`);
      e.style.setProperty('background-size', fit.size);
      e.style.setProperty('background-position', fit.pos);
    });
    bind();
  };
  const fail = (/** @type {any} */ err) => {
    s.error = err?.message || t('ctf.failed', 'That photo could not be used. Try another face.');
    s.busy = false;
    draw();
  };
  const showPerson = async (/** @type {number} */ pid) => {
    s.person = (s.people || []).find((p) => p.person_id === pid) || { person_id: pid, name: '' };
    s.step = 'faces';
    s.faces = null;
    s.link = opts.linked === pid;
    draw();
    try {
      s.faces = /** @type {any} */ (await api.get(`/api/contacts/photo-people/${pid}`))?.faces || [];
    } catch (err) {
      return fail(err);
    }
    draw();
  };
  const pick = async (/** @type {number} */ fileId) => {
    const pid = Number(s.person?.person_id) || 0;
    if (s.busy || !pid) return;
    s.busy = true;
    draw();
    try {
      const res = /** @type {any} */ (await api.post(`/api/contacts/photo-people/${pid}/photo`, { file_id: fileId }));
      const link = s.link ? pid : opts.linked ? 0 : null; // unticked: a link the contact had goes
      s.busy = false;
      opts.onPick(String(res?.photo_data_url || ''), link);
    } catch (err) {
      fail(err);
    }
  };
  const bind = () => {
    if (!host) return;
    host.querySelector('[data-cf-close]')?.addEventListener('click', () => opts.onClose());
    host.querySelector('[data-cf-back]')?.addEventListener('click', () => {
      s.step = 'people';
      s.error = '';
      draw();
    });
    host
      .querySelectorAll('[data-cf-person]')
      .forEach((b) =>
        b.addEventListener('click', () => showPerson(Number(/** @type {HTMLElement} */ (b).dataset.cfPerson)))
      );
    host
      .querySelectorAll('[data-cf-face]')
      .forEach((b) => b.addEventListener('click', () => pick(Number(/** @type {HTMLElement} */ (b).dataset.cfFace))));
    host.querySelector('[data-cf-link]')?.addEventListener('change', (e) => {
      s.link = /** @type {HTMLInputElement} */ (e.target).checked;
    });
  };
  api
    .get('/api/contacts/photo-people')
    .then((res) => {
      s.people = /** @type {any} */ (res)?.people || [];
      draw();
    })
    .catch(fail);
  return {
    mount(/** @type {HTMLElement|null} */ el) {
      host = el;
      draw();
    },
  };
}
