/**
 * A person's picture wherever their initial shows: the top bar, the user menu, the lock card (the
 * locked person's own only), Start, People and My account. With no picture, the first letter of the
 * name in the colour the person picked (My account). The sign-in page draws none of this.
 *
 * Imported by session.js only, which hands these on: a lazy module that imported this small file
 * itself would split it into a first-load file of its own (see the first-load budget).
 */
import { signedUrl } from '../signed-url.js';

/** The initial's colours: the names backend/services/avatars.py COLORS takes ("" is the theme's own). */
export const AVATAR_COLORS = ['teal', 'amber', 'green', 'blue', 'coral', 'gold', 'violet', 'slate'];
const PICTURE_PATH = '/api/auth/avatar/';

/** The first letter or digit of the person's name, as a capital. */
export function avatarLetter(user) {
  const name = String(user?.display_name || user?.username || '');
  const first = name.match(/[\p{L}\p{N}]/u);
  return (first ? first[0] : '?').toUpperCase();
}

/** The colour the person picked for their initial ("" for the theme's own). */
export function avatarColor(user) {
  const c = user?.avatar_color ?? user?.preferences?.avatar_color ?? '';
  return AVATAR_COLORS.includes(c) ? c : '';
}

/** The signed address of the person's picture ("" without one); small: the 64-pixel copy. */
export function avatarSrc(user, small = false) {
  const url = typeof user?.avatar_url === 'string' ? user.avatar_url : '';
  if (!url.startsWith(PICTURE_PATH)) return '';
  return signedUrl(small ? `${url}${url.includes('?') ? '&' : '?'}size=64` : url);
}

/**
 * Fills `el` with the person's picture, or their initial. `colorEl` carries the initial's colour
 * when the circle is an element around `el` (the top bar's, which also holds the status dot).
 * @param {HTMLElement | null} el
 * @param {any} user
 * @param {{ small?: boolean, colorEl?: HTMLElement | null }} [opts]
 */
export function paintAvatar(el, user, { small = false, colorEl = null } = {}) {
  if (!el) return;
  const src = avatarSrc(user, small);
  const letter = avatarLetter(user);
  const color = avatarColor(user);
  const tinted = colorEl || el;
  if (color && !src) tinted.dataset.avatarColor = color;
  else delete tinted.dataset.avatarColor;
  el.classList.add('kb-avatar');
  el.classList.toggle('has-picture', !!src);
  if (!src) {
    el.textContent = letter;
    return;
  }
  let img = /** @type {HTMLImageElement | null} */ (el.querySelector('img.kb-avatar-img'));
  if (!img) {
    el.textContent = '';
    img = document.createElement('img');
    img.className = 'kb-avatar-img';
    img.alt = '';
    img.decoding = 'async';
    el.appendChild(img);
  }
  img.dataset.letter = letter;
  if (img.getAttribute('src') !== src) img.setAttribute('src', src);
}

const ESCAPES = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ESCAPES[c]);

/**
 * The same as markup, for rows drawn from a template: a span with the caller's class (escaped here;
 * wrap the result in raw() inside html``).
 * @param {any} user
 * @param {string} cls
 * @param {boolean} [small]
 */
export function avatarHtml(user, cls, small = true) {
  const src = avatarSrc(user, small);
  const letter = avatarLetter(user);
  const color = avatarColor(user);
  const attrs = `class="${esc(cls)} kb-avatar${src ? ' has-picture' : ''}" aria-hidden="true"${
    color && !src ? ` data-avatar-color="${color}"` : ''
  }`;
  return src
    ? `<span ${attrs}><img class="kb-avatar-img" src="${esc(src)}" alt="" loading="lazy" decoding="async" data-letter="${esc(letter)}"></span>`
    : `<span ${attrs}>${esc(letter)}</span>`;
}

/** A picture that does not load (taken away meanwhile, or the address ran out) shows the initial. */
function onPictureError(e) {
  const img = e.target;
  if (!(img instanceof HTMLImageElement) || !img.classList.contains('kb-avatar-img')) return;
  const box = img.parentElement;
  if (!box) return;
  box.classList.remove('has-picture');
  box.textContent = img.dataset.letter || '';
}

if (typeof document !== 'undefined') document.addEventListener('error', onPictureError, true);
