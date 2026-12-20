/**
 * "Add photos" on a phone (ADR 0023): the photo library or the Files picker, into the person's own
 * "Phone uploads" folder unless they choose this folder (remembered per person on this device),
 * with "Sort into year and month folders" as a tick that follows the person (off unless ticked).
 * Unfinished uploads are counted for this person so they can choose the same files
 * again and they carry on. A short guide names the apps that back up a camera by themselves.
 * Loaded when "Add photos" is pressed.
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { showActionToast, showToast } from '../toast.js';
import { currentUser } from './fm-view-prefs.js';
import { pendingUploadCount, uploadOwner as who } from './fm-upload-resume.js';
import { isImagePath } from './fm-disc-image.js';
import '../styles/fm-extras-lazy.css';

// The last finished selection in this Files window only. Never store the photos or their names.
const receipts = new WeakMap();
const DEST_KEY = 'kb.phoneDest';
export const WEBDAV_PORT = 8084;

/** Where this person sends photos from this device: 'phone' (their Phone uploads) or 'here'. */
export function savedDestination(path) {
  try {
    return path && localStorage.getItem(`${DEST_KEY}:${who()}`) === 'here:' + path ? 'here' : 'phone';
  } catch {
    return 'phone';
  }
}

/** @param {'phone' | 'here'} choice */
export function saveDestination(choice, path) {
  try {
    localStorage.setItem(`${DEST_KEY}:${who()}`, choice === 'here' && path ? 'here:' + path : 'phone');
  } catch {
    /* a private window remembers nothing */
  }
}

/** Whether the person sorts uploaded photos into year/month folders (off unless they ticked it). */
export function sortsByDate() {
  const u = currentUser();
  const prefs = (u && (u.preferences || u.user?.preferences)) || {};
  return Boolean(prefs.uploads && prefs.uploads.sort_by_date);
}

/** Keeps the tick in the person's account. @param {boolean} on */
export async function saveSortByDate(on) {
  const u = currentUser();
  try {
    await api.put('/api/auth/me/preferences', { uploads: { sort_by_date: Boolean(on) } });
    if (u) {
      const holder = u.preferences ? u : u.user || u;
      holder.preferences = { ...(holder.preferences || {}), uploads: { sort_by_date: Boolean(on) } };
    }
    return true;
  } catch (err) {
    showToast(t('fmph.pref_failed', "The setting couldn't be saved: {error}", { error: err.message }), 'error');
    return false;
  }
}

/** The person's Phone uploads folder (made on first use). */
export async function phoneFolder() {
  const res = await api.get('/api/fs/phone-uploads');
  return String(res?.path || '');
}

/** @param {string} tag @param {string} [cls] @param {string} [text] */
function el(tag, cls = '', text = '') {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text) e.textContent = text;
  return e;
}

/** @param {string} accept @param {(files: File[]) => void} onFiles */
function picker(accept, onFiles) {
  const input = /** @type {HTMLInputElement} */ (el('input', 'fph-input'));
  input.type = 'file';
  input.multiple = true;
  if (accept) input.accept = accept;
  input.hidden = true;
  input.addEventListener('change', () => {
    const files = [...(input.files || [])];
    input.remove();
    if (files.length) onFiles(files);
  });
  document.body.appendChild(input);
  input.click();
  return input;
}

/** @param {HTMLDialogElement} dlg */
function showDialog(dlg) {
  document.body.appendChild(dlg);
  if (typeof dlg.showModal === 'function') dlg.showModal();
  else dlg.setAttribute('open', '');
  dlg.addEventListener('close', () => dlg.remove());
  return dlg;
}

/** @param {HTMLDialogElement} dlg */
function closeDialog(dlg) {
  if (typeof dlg.close === 'function') dlg.close();
  dlg.remove();
}

/** A radio row. @param {string} name @param {string} value @param {string} label @param {string} sub */
function choice(name, value, label, sub) {
  const row = el('label', 'fph-choice');
  const input = /** @type {HTMLInputElement} */ (el('input'));
  input.type = 'radio';
  input.name = name;
  input.value = value;
  const text = el('span', 'fph-choice-text');
  text.append(el('span', '', label), el('span', 'fph-sub', sub));
  row.append(input, text);
  return { row, input };
}

function receiptText({ confirmed, total }) {
  const count = t('fmph.confirmed', 'Last upload: {confirmed} of {total} confirmed.', { confirmed, total });
  if (confirmed === total) return count;
  return count + ' ' + t('fmph.retry', 'To retry, choose the same folder and select the missing files again.');
}

/**
 * Opens "Add photos". `fm` is the File Explorer window: its folder is the other place to send
 * to, and its uploadFiles(files, dir, opts) sends them.
 * @param {any} fm
 */
export async function openPhoneUpload(fm) {
  const owner = who();
  let phone = '';
  try {
    phone = await phoneFolder();
  } catch (err) {
    phone = '';
    console.warn('[Files] no Phone uploads folder:', err);
  }
  if (who() !== owner) return null;
  const here = fm.currentPath;
  const hereOk = fm.canWrite !== false && !isImagePath(here) && !fm._inBin;
  const dlg = /** @type {HTMLDialogElement} */ (el('dialog', 'fph-dialog'));
  dlg.setAttribute('aria-labelledby', 'fph-title');
  const title = el('h2', 'fph-title', t('fmph.title', 'Add photos'));
  title.id = 'fph-title';
  dlg.append(title);

  const openLabel = t('icon.open_folder', 'Open folder');
  const openFolder = (/** @type {string} */ dir) => {
    if (who() === owner) fm.loadPath(dir);
  };
  const last = receipts.get(fm);
  if (owner && last?.owner === owner) {
    const receipt = el('div', 'fph-resume', receiptText(last));
    const buttons = el('div', 'fph-actions');
    const open = el('button', 'btn-pill-toggle fph-review', openLabel);
    open.addEventListener('click', () => {
      closeDialog(dlg);
      openFolder(last.dir);
    });
    buttons.append(open);
    receipt.append(buttons);
    dlg.append(receipt);
  }

  const waiting = await pendingUploadCount();
  if (who() !== owner) return null;
  if (waiting) {
    dlg.append(
      el(
        'p',
        'fph-resume',
        t(
          'fmph.resume',
          '{count, plural, one {# unfinished upload} other {# unfinished uploads}}. If a transfer stopped, choose the same files and folder to continue.',
          { count: waiting }
        )
      )
    );
  }

  const where = el('fieldset', 'fph-where');
  where.append(el('legend', '', t('fmph.save_into', 'Save into')));
  const toPhone = choice(
    'fph-dest',
    'phone',
    t('fmph.dest_phone', 'Phone uploads'),
    t('fmph.dest_phone_sub', 'A folder of your own in your home')
  );
  const toHere = choice('fph-dest', 'here', t('fmph.dest_here', 'This folder'), here.split('/').pop() || here);
  toHere.input.disabled = !hereOk;
  toPhone.input.disabled = !phone;
  // A failed lookup must never redirect personal photos into a shared folder.
  if (phone && savedDestination(here) === 'here' && hereOk) toHere.input.checked = true;
  else if (phone) toPhone.input.checked = true;
  if (!phone)
    where.append(
      el(
        'p',
        'fph-note',
        t('fmph.no_home', 'Phone uploads is unavailable. Check who can see this folder before choosing it.')
      )
    );
  where.append(toPhone.row, toHere.row);
  dlg.append(where);

  const sortRow = el('label', 'fph-check');
  const sort = /** @type {HTMLInputElement} */ (el('input'));
  sort.type = 'checkbox';
  sort.checked = sortsByDate();
  sort.addEventListener('change', () => saveSortByDate(sort.checked));
  sortRow.append(sort, el('span', '', t('fmph.sort', 'Sort into year and month folders by the date taken')));
  dlg.append(sortRow);

  const dest = () => (toHere.input.checked && hereOk ? here : toPhone.input.checked ? phone : '');
  const send = async (/** @type {File[]} */ files) => {
    const dir = dest();
    if (!dir || who() !== owner) return null;
    saveDestination(toHere.input.checked ? 'here' : 'phone', here);
    closeDialog(dlg);
    const res = await fm.uploadFiles(files, dir, { sortByDate: sort.checked });
    if (!res || who() !== owner) return null;
    const confirmed = (res.uploaded || 0) + (res.already || 0);
    const receipt = { owner, dir, confirmed, total: files.length };
    if (owner) receipts.set(fm, receipt);
    showActionToast(receiptText(receipt), openLabel, () => openFolder(dir));
    return res;
  };

  const actions = el('div', 'fph-actions');
  const photos = /** @type {HTMLButtonElement} */ (
    el('button', 'btn-pill-toggle is-primary fph-photos', t('fmph.choose_photos', 'Choose photos'))
  );
  photos.type = 'button';
  photos.addEventListener('click', () => picker('image/*,video/*', send));
  const files = /** @type {HTMLButtonElement} */ (
    el('button', 'btn-pill-toggle fph-files', t('fmph.choose_files', 'Choose from Files'))
  );
  files.type = 'button';
  files.addEventListener('click', () => picker('', send));
  const refresh = () => {
    photos.disabled = files.disabled = !dest();
  };
  where.addEventListener('change', refresh);
  refresh();
  actions.append(photos, files);
  dlg.append(actions);
  dlg.append(
    el(
      'p',
      'fph-note',
      t(
        'fmph.iphone_note',
        'An iPhone may hand over converted copies (JPEG instead of HEIC, smaller videos). Choose from Files to send the originals.'
      )
    )
  );

  const foot = el('div', 'fph-foot');
  const guide = /** @type {HTMLButtonElement} */ (
    el('button', 'btn-pill-toggle is-small fph-guide-btn', t('fmph.guide_open', 'Back up the camera by itself…'))
  );
  guide.type = 'button';
  guide.addEventListener('click', () => {
    closeDialog(dlg);
    openUploadGuide(phone);
  });
  const close = /** @type {HTMLButtonElement} */ (
    el('button', 'btn-pill-toggle is-small fph-close', t('fmph.close', 'Close'))
  );
  close.type = 'button';
  close.addEventListener('click', () => closeDialog(dlg));
  foot.append(guide, close);
  dlg.append(foot);
  return showDialog(dlg);
}

/**
 * The addresses the guide names, from the address this page was opened at.
 * @param {string} phone the person's Phone uploads folder
 * @param {{ protocol: string, hostname: string, origin: string }} [loc]
 */
export function guideAddresses(phone, loc = window.location) {
  const folder = phone || t('fmph.your_phone_folder', 'your Phone uploads folder');
  return {
    webdavServer: `${loc.protocol}//${loc.hostname}:${WEBDAV_PORT}/`,
    webdavPath: `${loc.origin}/webdav`,
    shortcutUrl: `${loc.origin}/api/fs/upload?path=${encodeURIComponent(phone || '')}&filename=`,
    folder,
  };
}

/**
 * "Back up the camera by itself": three ways that need no app of Kiboto's, each set up by the
 * person (nothing is turned on here).
 * @param {string} phone
 */
export function openUploadGuide(phone) {
  const a = guideAddresses(phone);
  const dlg = /** @type {HTMLDialogElement} */ (el('dialog', 'fph-dialog fph-guide'));
  dlg.setAttribute('aria-labelledby', 'fph-guide-title');
  const title = el('h2', 'fph-title', t('fmph.guide_title', 'Back up your phone’s camera by itself'));
  title.id = 'fph-guide-title';
  const intro = el(
    'p',
    'fph-note',
    t('fmph.guide_intro', 'A web page can only send while it is open. These apps send new photos in the background.')
  );
  const section = (/** @type {string} */ head, /** @type {string[]} */ lines, /** @type {string} */ code = '') => {
    const box = el('section', 'fph-way');
    box.append(el('h3', '', head));
    for (const line of lines) box.append(el('p', '', line));
    if (code) box.append(el('code', 'fph-code', code));
    return box;
  };
  dlg.append(
    title,
    intro,
    section(t('fmph.guide_webdav', 'PhotoSync or another WebDAV app'), [
      t(
        'fmph.guide_webdav_how',
        'Turn on WebDAV in Settings, then add a WebDAV target in the app with your Kiboto name and password, and choose {folder} as the folder.',
        { folder: a.folder }
      ),
      t('fmph.guide_webdav_addr', 'Address: {server}, or through this page: {path}', {
        server: a.webdavServer,
        path: a.webdavPath,
      }),
    ]),
    section(t('fmph.guide_immich', 'The Immich app'), [
      t(
        'fmph.guide_immich_how',
        'When Immich runs on Kiboto (Apps), its phone app backs up photos by itself into Immich’s own library.'
      ),
    ]),
    section(
      t('fmph.guide_shortcut', 'An iPhone Shortcut'),
      [
        t(
          'fmph.guide_shortcut_token',
          'In Settings, Connections, make an API token limited to {folder}, with file rights only.',
          { folder: a.folder }
        ),
        t(
          'fmph.guide_shortcut_how',
          'Make a Shortcut that takes photos from the share sheet and, for each one, uses "Get contents of URL": method POST, header Authorization "Bearer" and the token, the photo as the body, at this address followed by the photo’s name:'
        ),
      ],
      a.shortcutUrl
    )
  );
  const close = /** @type {HTMLButtonElement} */ (
    el('button', 'btn-pill-toggle is-small fph-close', t('fmph.close', 'Close'))
  );
  close.type = 'button';
  close.addEventListener('click', () => closeDialog(dlg));
  const foot = el('div', 'fph-foot');
  foot.append(close);
  dlg.append(foot);
  return showDialog(dlg);
}
