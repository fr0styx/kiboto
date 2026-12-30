/**
 * My account's Edit profile dialog: the person's display name, their e-mail address (adults; a new
 * one takes the current password), their picture (an upload or one of their own photos cut to a
 * circle, one of Kiboto's ready-made pictures, or none) and the colour of their initial.
 * The server checks every rule again (backend/api/my_profile.py, backend/api/avatars.py).
 */
import { api, ApiError, signedUrl } from '../api.js';
import { t } from '../i18n.js';
import { html, raw } from '../html.js';
import { AVATAR_COLORS, avatarHtml } from './session.js';
import { openCropper } from './avatar-cropper.js';
import { openCanvasDialog, closeCanvasDialog } from './kb-dialog.js';
import { addLateIcons } from '../icons/late-icons.js';
addLateIcons();

/** Roles whose own e-mail address is an adult's to change (backend/api/my_profile.py NO_EMAIL). */
export const NO_EMAIL = ['kid'];
/** The largest upload the server takes (backend/services/avatars.py MAX_UPLOAD_BYTES). */
export const MAX_UPLOAD = 20 * 1024 * 1024;
const NAME_MAX = 64;

const COLOR_NAMES = {
  '': () => t('myac.color_theme', "The theme's own"),
  teal: () => t('myac.color_teal', 'Teal'),
  amber: () => t('myac.color_amber', 'Amber'),
  green: () => t('myac.color_green', 'Green'),
  blue: () => t('myac.color_blue', 'Blue'),
  coral: () => t('myac.color_coral', 'Coral'),
  gold: () => t('myac.color_gold', 'Gold'),
  violet: () => t('myac.color_violet', 'Violet'),
  slate: () => t('myac.color_slate', 'Slate'),
};

/** The server's reason, in the reader's language when it is one of ours. */
export function problemText(err) {
  const code = err?.body?.error || err?.error || '';
  const known = {
    bad_name: () => t('myac.err_name', 'Enter a name of 1 to 64 characters, without control characters.'),
    bad_email: () => t('myac.err_email', "This doesn't look like an e-mail address."),
    invalid_credentials: () => t('myac.err_password', 'Enter your current password to change your e-mail address.'),
    too_large: () => t('myac.err_too_large', 'This picture is too large (at most 20 MB).'),
    not_a_picture: () => t('myac.err_not_picture', "This file isn't a picture Kiboto can read."),
    too_many_pixels: () => t('myac.err_pixels', 'This picture has too many pixels.'),
    no_access: () => t('myac.err_no_access', "You can't open this photo."),
  };
  return known[code] ? known[code]() : err?.message || t('myac.err_generic', "Your profile couldn't be saved.");
}

/** The dialog's markup for this person. */
export function dialogHtml(user) {
  const color = AVATAR_COLORS.includes(user?.avatar_color) ? user.avatar_color : '';
  const letterOf = (c) => avatarHtml({ ...user, avatar_url: '', avatar_color: c }, 'myac-swatch-dot');
  const swatches = ['', ...AVATAR_COLORS].map(
    (c) => html`<label class="myac-swatch" title="${COLOR_NAMES[c]()}"
      ><input type="radio" name="myac-color" value="${c}" ${c === color ? raw('checked') : ''} />${raw(letterOf(c))}<span
        class="sr-only"
        >${COLOR_NAMES[c]()}</span
      ></label
    >`
  );
  const email = NO_EMAIL.includes(user?.role_id)
    ? ''
    : html`<label class="myac-field"
          ><span>${t('myac.email', 'E-mail address')}</span
          ><input id="myac-email" class="myac-input" type="email" maxlength="254" autocomplete="email" value="${user?.email || ''}"
        /></label>
        <label class="myac-field" id="myac-pwd-row" hidden
          ><span>${t('myac.current_password', 'Current password (for a new e-mail address)')}</span
          ><input id="myac-pwd" class="myac-input" type="password" autocomplete="current-password"
        /></label>`;
  return html`<header class="kb-dialog-head">
      <span class="kb-dialog-icon" aria-hidden="true"><svg class="ic" aria-hidden="true"><use href="#i-user"/></svg></span>
      <div class="kb-dialog-titles">
        <h2 class="kb-dialog-title" id="myac-title">${t('myac.edit', 'Edit profile')}</h2>
      </div>
      <button type="button" class="kb-dialog-close" data-dialog-close aria-label="${t('common.close', 'Close')}" data-i18n-aria-label="common.close">×</button>
    </header>
    <form method="dialog" class="kb-dialog-form myac-form" novalidate>
      <div class="kb-dialog-body myac-body">
        <div class="myac-pic">
          <span id="myac-preview" class="myac-preview" aria-hidden="true"></span>
          <div class="myac-pic-actions" role="group" aria-label="${t('myac.picture', 'Picture')}" data-i18n-aria-label="myac.picture">
            <button type="button" class="btn-pill-toggle" data-pick="upload">${t('myac.upload', 'Upload')}</button>
            <button type="button" class="btn-pill-toggle" data-pick="photos">${t('myac.from_photos', 'From Photos')}</button>
            <button type="button" class="btn-pill-toggle" data-pick="presets">${t('myac.ready_made', 'Ready-made')}</button>
            <button type="button" class="btn-pill-toggle" data-pick="remove">${t('myac.remove', 'Remove')}</button>
            <input type="file" id="myac-file" accept="image/*" hidden />
          </div>
        </div>
        <div id="myac-panel" class="myac-panel" aria-live="polite" hidden></div>
        <div class="myac-colors" role="group" aria-labelledby="myac-colors-label">
          <div id="myac-colors-label" class="myac-colors-label">${t('myac.initial_color', 'Colour of your initial, without a picture')}</div>
          <div class="myac-swatches">${swatches}</div>
        </div>
        <label class="myac-field"
          ><span>${t('myac.display_name', 'Display name')}</span
          ><input id="myac-name" class="myac-input" type="text" maxlength="${NAME_MAX}" autocomplete="nickname" required value="${user?.display_name || ''}"
        /></label>
        ${email}
        <p class="myac-error" id="myac-error" role="alert" hidden></p>
      </div>
      <footer class="kb-dialog-foot myac-buttons">
        <button type="button" class="btn-pill-toggle" id="myac-cancel">${t('common.cancel', 'Cancel')}</button>
        <button type="submit" class="btn-pill-toggle is-primary" id="myac-save">${t('common.save', 'Save')}</button>
      </footer>
    </form>`;
}

/**
 * What the person chose for their picture, until Save.
 * kind: upload (with file), photo (with path), preset (with id) or remove; cropper: the circle's.
 * @typedef {{kind: string, file?: File, path?: string, id?: string, cropper?: any} | null} Choice
 */

/** Sends the picture choice; resolves with the new address ("" for none). */
export async function sendPicture(choice) {
  if (!choice) return null;
  if (choice.kind === 'remove') return (await api.delete('/api/auth/me/avatar')).avatar_url;
  if (choice.kind === 'preset') return (await api.post('/api/auth/me/avatar', { preset: choice.id })).avatar_url;
  const crop = choice.cropper?.crop();
  const q = crop ? `?x=${crop.x}&y=${crop.y}&s=${crop.s}` : '';
  if (choice.kind === 'photo')
    return (await api.post(`/api/auth/me/avatar${q}`, { photo_path: choice.path })).avatar_url;
  const type =
    choice.file.type && choice.file.type !== 'application/json' ? choice.file.type : 'application/octet-stream';
  const res = await api.postRaw(`/api/auth/me/avatar${q}`, choice.file, { headers: { 'Content-Type': type } });
  if (!res.ok) throw await ApiError.from(res);
  return (await res.json()).avatar_url;
}

/** Saves what changed, in order: names, colour, picture; `done` after each step that was saved.
 * Throws the first refusal. */
export async function saveProfile(user, form, choice, done = () => {}) {
  const name = form.name.trim();
  const body = { display_name: name };
  if (form.email !== null && form.email.trim() !== (user.email || '')) {
    body.email = form.email.trim();
    body.current_password = form.password;
  }
  if (name !== (user.display_name || '') || 'email' in body) {
    await api.put('/api/auth/me/profile', body);
    done();
  }
  if (form.color !== (user.avatar_color || '')) {
    await api.put('/api/auth/me/preferences', { avatar_color: form.color });
    done();
  }
  if (choice) {
    await sendPicture(choice);
    done();
  }
}

/** The person's own photos from Photos, as buttons (the newest first; only what they may open). */
async function photosPanel(panel, pick) {
  panel.textContent = t('common.loading', 'Loading…');
  const { photosApi, thumbUrl } = await import('./photos-app/api.js');
  const items = await photosApi
    .timeline(0)
    .then((page) => (page.days || []).flatMap((d) => d.items || []).filter((p) => thumbUrl(p)))
    .catch(() => []);
  if (!items.length) {
    panel.textContent = t('myac.no_photos', 'No photos in Photos yet. Upload a picture instead.');
    return;
  }
  panel.innerHTML = html`<div class="myac-grid" role="list">
    ${items.slice(0, 120).map(
      (p, i) =>
        html`<button type="button" class="myac-thumb" role="listitem" data-photo="${i}" aria-label="${p.name || ''}"
          ><img src="${thumbUrl(p)}" alt="" loading="lazy" decoding="async"
        /></button>`
    )}
  </div>`;
  panel.querySelectorAll('[data-photo]').forEach((b) => {
    b.addEventListener('click', () => pick(items[Number(/** @type {HTMLElement} */ (b).dataset.photo)]));
  });
}

/** Kiboto's ready-made pictures, as buttons. */
async function presetsPanel(panel, pick) {
  panel.textContent = t('common.loading', 'Loading…');
  const presets = await api
    .get('/api/auth/avatar-presets')
    .then((r) => r.presets || [])
    .catch(() => []);
  panel.innerHTML = html`<div class="myac-grid is-presets" role="list">
    ${presets.map(
      (p, i) =>
        html`<button
          type="button"
          class="myac-thumb"
          role="listitem"
          data-avatar-preset="${p.id}"
          aria-label="${t('myac.preset_n', 'Ready-made picture {n}', { n: i + 1 })}"
          ><img src="${signedUrl(p.url)}" alt="" loading="lazy" decoding="async"
        /></button>`
    )}
  </div>`;
  panel.querySelectorAll('[data-avatar-preset]').forEach((b) => {
    b.addEventListener('click', () =>
      pick(/** @type {HTMLElement} */ (b).dataset.avatarPreset, b.querySelector('img')?.getAttribute('src') || '')
    );
  });
}

/**
 * Opens the dialog. Resolves true once something was saved, false when closed without saving.
 * @param {any} user the signed-in person, as /api/auth/me gave them
 */
export function openProfileDialog(user) {
  const dlg = document.createElement('dialog');
  dlg.className = 'kb-dialog kb-dialog--sm myac-dialog';
  dlg.setAttribute('aria-labelledby', 'myac-title');
  dlg.innerHTML = dialogHtml(user);
  document.body.appendChild(dlg);
  const $ = (sel) => /** @type {any} */ (dlg.querySelector(sel));
  const panel = $('#myac-panel');
  const preview = $('#myac-preview');
  const error = $('#myac-error');
  /** @type {Choice} */
  let choice = null;
  const showPreview = (u) => {
    preview.innerHTML = avatarHtml(u, 'myac-preview-in', false);
  };
  showPreview(user);
  const say = (text) => {
    error.textContent = text;
    error.hidden = !text;
  };
  let objectUrl = '';
  const releaseObjectUrl = () => {
    if (objectUrl && typeof URL.revokeObjectURL === 'function') URL.revokeObjectURL(objectUrl);
    objectUrl = '';
  };
  const crop = async (src, next) => {
    choice?.cropper?.destroy?.();
    panel.hidden = false;
    const cropper = await openCropper(panel, src, preview);
    if (!cropper) panel.textContent = t('myac.no_preview', "This browser can't show this picture: its middle is used.");
    choice = { ...next, cropper };
  };
  $('[data-pick="upload"]').addEventListener('click', () => $('#myac-file').click());
  $('#myac-file').addEventListener('change', async (ev) => {
    const file = ev.currentTarget?.files?.[0];
    if (!file) return;
    if (file.size > MAX_UPLOAD) return say(problemText({ error: 'too_large' }));
    if (file.type === 'image/svg+xml') return say(problemText({ error: 'not_a_picture' }));
    say('');
    releaseObjectUrl();
    objectUrl = URL.createObjectURL(file);
    await crop(objectUrl, { kind: 'upload', file });
  });
  $('[data-pick="photos"]').addEventListener('click', () => {
    panel.hidden = false;
    photosPanel(panel, (p) =>
      crop(signedUrl(`/api/fs/preview/image?path=${encodeURIComponent(p.path)}&max_dim=1024`), {
        kind: 'photo',
        path: p.path,
      })
    );
  });
  $('[data-pick="presets"]').addEventListener('click', () => {
    panel.hidden = false;
    presetsPanel(panel, (id, src) => {
      choice = { kind: 'preset', id };
      preview.innerHTML = html`<span class="myac-preview-in kb-avatar has-picture"><img class="kb-avatar-img" src="${src}" alt="" decoding="async" /></span>`;
      panel
        .querySelectorAll('[data-avatar-preset]')
        .forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.avatarPreset === id)));
    });
  });
  $('[data-pick="remove"]').addEventListener('click', () => {
    choice = { kind: 'remove' };
    panel.hidden = true;
    panel.innerHTML = '';
    showPreview({ ...user, avatar_url: '' });
  });
  const email = $('#myac-email');
  email?.addEventListener('input', () => {
    $('#myac-pwd-row').hidden = email.value.trim() === (user.email || '');
  });
  return run(dlg, user, () => choice, say, releaseObjectUrl);
}

/** Save and Cancel; the promise the caller waits on. */
function run(dlg, user, getChoice, say, onClose = null) {
  const $ = (sel) => /** @type {any} */ (dlg.querySelector(sel));
  let partly = false; // a step saved before a later one was refused: the card is drawn again anyway
  return new Promise((resolve) => {
    let settled = false;
    const finish = (saved) => {
      if (settled) return;
      settled = true;
      getChoice()?.cropper?.destroy?.();
      onClose?.();
      if (dlg.isConnected) {
        closeCanvasDialog(dlg);
        dlg.remove();
      }
      resolve(saved || partly);
    };
    $('#myac-cancel').addEventListener('click', () => finish(false));
    $('form').addEventListener('submit', async (e) => {
      e.preventDefault();
      const name = $('#myac-name').value;
      if (!name.trim()) {
        say(problemText({ error: 'bad_name' }));
        $('#myac-name').focus();
        return;
      }
      const form = {
        name,
        email: $('#myac-email') ? $('#myac-email').value : null,
        password: $('#myac-pwd')?.value || '',
        color: $('input[name="myac-color"]:checked')?.value || '',
      };
      const save = $('#myac-save');
      save.disabled = true;
      try {
        await saveProfile(user, form, getChoice(), () => {
          partly = true;
        });
        finish(true);
      } catch (err) {
        say(problemText(err));
        save.disabled = false;
      }
    });
    openCanvasDialog(dlg, {
      onClose: () => finish(false),
    });
  });
}
