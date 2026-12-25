// The Photos app's server calls (backend/api/photos_app.py) and the addresses of its pictures.
// Thumbnails come from Kib's index (/api/media/thumbnail/<id>), so showing them wakes no drive.
import { api } from '../../api.js';
import { signedUrl, SHORT_URL_SECS } from '../../signed-url.js';
import { t } from '../../i18n.js';

export const PAGE = 300;
const enc = encodeURIComponent;

/** A query string of the values that are set. */
export function query(/** @type {Record<string, any>} */ params) {
  return Object.entries(params)
    .filter(([, v]) => v !== undefined && v !== null && v !== '')
    .map(([k, v]) => `${k}=${enc(String(v))}`)
    .join('&');
}

const albumUrl = (/** @type {string} */ id, part = '') => `/api/photos/shared-albums/${enc(id)}${part}`;
const smartUrl = (/** @type {string} */ id) => `/api/photos/smart-albums/${enc(id)}`;

export const photosApi = {
  overview: () => api.get('/api/photos/overview'),
  // `group` "day" for the Timeline's Days zoom; left out, the person's own "Group photos by"
  timeline: (offset = 0, limit = PAGE, group = '') =>
    api.get(`/api/photos/timeline?${query({ offset, limit, group })}`),
  months: () => api.get('/api/photos/timeline/months'),
  // `year`: that year alone, with every photo of the day (a memory opened in the viewer)
  onThisDay: (date = '', /** @type {string|number} */ year = '') =>
    api.get(`/api/photos/on-this-day?${query({ date, year })}`),
  // a month at one place, a birthday, a themed set (photo_memories.py); a memory's photos by its key
  memories: () => api.get('/api/photos/memories'),
  memoryPhotos: (/** @type {string} */ key, offset = 0) =>
    api.get(`/api/photos/memories/photos?${query({ key, offset, limit: PAGE })}`),
  albums: () => api.get('/api/photos/albums'),
  // `folder`: a map of one folder (its photos and the folders below it)
  album: (/** @type {string} */ kind, /** @type {string} */ key, offset = 0, folder = '') =>
    api.get(`/api/photos/album?${query({ kind, key, offset, limit: PAGE, folder })}`),
  map: (folder = '') => api.get(`/api/photos/map${folder ? `?${query({ folder })}` : ''}`),
  favourites: (offset = 0) => api.get(`/api/photos/favourites?${query({ offset, limit: PAGE })}`),
  search: (/** @type {string} */ q, offset = 0) => api.get(`/api/photos/search?${query({ q, offset, limit: PAGE })}`),
  faces: () => api.get('/api/photos/faces'),
  setFaces: (/** @type {any} */ body) => api.put('/api/photos/faces', body),
  // faces, people and names only: the face model goes with its own Delete (deleteModel)
  forgetFaces: () => api.post('/api/photos/faces/forget', { delete_model: false }),
  fetchModel: () => api.post('/api/photos/faces/model', {}),
  cancelModel: () => api.post('/api/photos/faces/model/cancel', {}),
  deleteModel: () => api.delete('/api/photos/faces/model'),
  // the people found in one photo (the viewer's Details); none while people grouping is off
  photoPeople: (/** @type {number} */ id) => api.get(`/api/photos/photo-people?${query({ file_id: id })}`),
  // the same for the Files picture viewer, by the photo's path (the answer names its file_id)
  photoPeopleAt: (/** @type {string} */ path) => api.get(`/api/photos/photo-people?${query({ path })}`),
  people: (hidden = false) => api.get(`/api/photos/people${hidden ? '?hidden=true' : ''}`),
  person: (/** @type {number} */ id, offset = 0) =>
    api.get(`/api/photos/people/${enc(id)}?${query({ offset, limit: PAGE })}`),
  setPerson: (/** @type {number} */ id, /** @type {any} */ body) => api.put(`/api/photos/people/${enc(id)}`, body),
  invitees: () => api.get('/api/photos/invitees'),
  shared: () => api.get('/api/photos/shared-albums'),
  // the albums this person sees that hold one photo (the viewer's Details)
  inAlbums: (/** @type {string} */ path) => api.get(`/api/photos/in-albums?${query({ path })}`),
  sharedOne: (/** @type {string} */ id) => api.get(albumUrl(id)),
  newShared: (/** @type {any} */ body) => api.post('/api/photos/shared-albums', body),
  changeShared: (/** @type {string} */ id, /** @type {any} */ body) => api.put(albumUrl(id), body),
  deleteShared: (/** @type {string} */ id) => api.delete(albumUrl(id)),
  addToShared: (/** @type {string} */ id, /** @type {string[]} */ paths) =>
    api.post(albumUrl(id, '/photos'), { paths }),
  removeFromShared: (/** @type {string} */ id, /** @type {string[]} */ paths) =>
    api.post(albumUrl(id, '/photos/remove'), { paths }),
  linkShared: (/** @type {string} */ id, /** @type {any} */ body) => api.post(albumUrl(id, '/link'), body),
  // smart albums (photo_smart_albums.py): rules read against the person's own library each time;
  // `bare` lists them without reading any (the sidebar's count)
  smart: (bare = false) => api.get(`/api/photos/smart-albums${bare ? '?bare=true' : ''}`),
  smartChoices: () => api.get('/api/photos/smart-albums/choices'),
  smartOne: (/** @type {string} */ id, offset = 0) => api.get(`${smartUrl(id)}?${query({ offset, limit: PAGE })}`),
  newSmart: (/** @type {any} */ body) => api.post('/api/photos/smart-albums', body),
  changeSmart: (/** @type {string} */ id, /** @type {any} */ body) => api.put(smartUrl(id), body),
  deleteSmart: (/** @type {string} */ id) => api.delete(smartUrl(id)),
  settings: () => api.get('/api/photos/settings'),
  setMine: (/** @type {any} */ body) => api.put('/api/photos/settings/me', body),
  setHousehold: (/** @type {any} */ body) => api.put('/api/photos/settings/household', body),
  scanNow: () => api.post('/api/photos/settings/scan', {}),
  // the one folder list Kib, Photos and Videos share; `apps` says which app shows a folder
  folderList: (/** @type {any} */ body) => api.post('/api/ai/folders', { target: 'watched', ...body }),
  folders: (path = '', offset = 0) => api.get(`/api/photos/folders?${query({ path, offset, limit: PAGE })}`),
  // the viewer's star, kept in the photo's sidecar and the person's own list (File Explorer's route)
  favourite: (/** @type {string} */ path, on = true) =>
    api.put(`/api/fs/photo/meta?${query({ path })}`, { favourite: on }),
  // to the Recycle Bin, as File Explorer deletes: each photo on its own, every refusal said
  toBin: (/** @type {string[]} */ paths) => api.post('/api/fs/delete', { paths }),
};

/** The address that downloads these photos: the photo itself, or one zip of several (File Explorer's). */
export function downloadUrl(/** @type {string[]} */ paths) {
  const url =
    paths.length === 1
      ? `/api/fs/download?${query({ path: paths[0] })}`
      : `/api/fs/download-zip?${paths.map((p) => `paths=${enc(p)}`).join('&')}`;
  return signedUrl(url, SHORT_URL_SECS);
}

/**
 * The small picture of a photo: the one Kib's index keeps (no drive wakes), else File Explorer's
 * thumbnail while the drive is awake, else none (a sleeping drive shows a placeholder).
 * @param {{path: string, file_id?: number|null, thumb?: boolean, asleep?: boolean, mtime?: number, thumb_edge?: number}} p
 */
export function thumbUrl(p, /** @type {number|string|undefined} */ w = undefined) {
  if (p.file_id && p.thumb) return coverUrl(p.file_id, p.thumb_edge, w);
  if (p.asleep) return '';
  return signedUrl(`/api/fs/preview/image?path=${enc(p.path)}&thumb=1${p.mtime ? `&v=${enc(String(p.mtime))}` : ''}`);
}

/**
 * The picture Kib's index keeps of a photo (a card's cover, a face), signed for the browser (ADR 0025).
 * `v` changes when the index makes the picture again (its new edge), so the browser does not keep
 * showing the older one it cached.
 */
export const coverUrl = (
  /** @type {string|number} */ id,
  /** @type {string|number|undefined} */ v = '',
  /** @type {number|string|undefined} */ w = undefined
) => {
  const isFaceCrop = typeof v === 'string' && v.includes(',');
  const width = w !== undefined ? w || '' : isFaceCrop ? '' : 256;
  const q = query({ v: v || '', w: width, hdr: hdrScreen() ? 1 : '' });
  return signedUrl(`/api/media/thumbnail/${enc(String(id))}${q ? `?${q}` : ''}`);
};

/**
 * Whether this screen shows high dynamic range: only then are HDR photos (a gain map) asked for
 * as HDR pictures (backend/services/photo_hdr.py). Elsewhere every picture is the one shown before.
 */
export function hdrScreen() {
  return Boolean(globalThis.matchMedia?.('(dynamic-range: high)')?.matches);
}

/** What went wrong, in the reader's language when the server named the reason. */
export function errorText(/** @type {any} */ err) {
  const code = err?.body?.error || err?.error || '';
  const known = {
    faces_off: () => t('photos.err_faces_off', 'People in photos is off on this Kiboto.'),
    album_not_found: () => t('photos.err_album_not_found', 'This album is not there, or you are not invited.'),
    album_not_yours: () => t('photos.err_album_not_yours', 'Only the person who made the album can do that.'),
    album_guest: () => t('photos.err_album_guest', "Guests can't make albums."),
    album_needs_title: () => t('photos.err_album_needs_title', 'Give the album a name.'),
    album_too_many: () =>
      t('photos.err_album_too_many', 'This Kiboto has as many albums as it keeps. Delete one first.'),
    album_link_role: () => t('photos.err_album_link_role', "Kids and guests can't make links for outsiders."),
    album_link_empty: () =>
      t(
        'photos.err_album_link_empty',
        'A link shows only the photos you added yourself and may change, and this album has none of them.'
      ),
    album_link_private: () =>
      t(
        'photos.err_album_link_private',
        "A link never shows photos from another person's private folder. Copy them to a shared folder, add them from there and make the link again."
      ),
    person_not_found: () => t('photos.err_person_not_found', 'This person is not in photos you can open.'),
    faces_guest: () => t('photos.err_faces_guest', "Kids and guests can't name or hide people."),
    not_a_photo_folder: () =>
      t('phs.err_not_photo_folder', 'This folder is not one Photos reads, or you may not open it.'),
    face_model_busy: () =>
      t('photos.err_face_model_busy', 'The face model download is still stopping. Try again in a moment.'),
  };
  const own = /** @type {Record<string, () => string>} */ (known)[code];
  if (own) return own();
  // the message is already in the reader's language; the server's detail is English
  return String(err?.message || err?.body?.detail || t('photos.err_unknown', 'Something went wrong.'));
}
