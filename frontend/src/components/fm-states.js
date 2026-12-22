/**
 * What a Files list says when it has no rows to show (filesui-a): a folder being read, an empty
 * folder with a way to fill it, the person's role kept in mind (no button the server would refuse).
 * A folder that couldn't be opened, and one on a sleeping drive, say so in file-manager.js.
 */
import { t } from '../i18n.js';
import { gridMessage } from './fm-helpers.js';
import { sideIcon } from './fm-icons.js';

/** A folder that is still being read says so after this long (a quick one never flashes it). */
export const LOADING_AFTER_MS = 250;

/**
 * Says "Opening the folder…" in the list if the folder is not read within LOADING_AFTER_MS.
 * @param {any} fm the window
 * @returns {() => void} call it when the folder came (or failed): the note never shows then
 */
export function loadingSoon(fm, after = LOADING_AFTER_MS) {
  const timer = setTimeout(() => {
    const list = /** @type {HTMLElement | null} */ (fm.list);
    if (!list) return;
    const box = document.createElement('div');
    box.className = 'fm-state fm-state-loading';
    box.setAttribute('role', 'status');
    const spin = document.createElement('span');
    spin.className = 'fm-state-spinner';
    spin.setAttribute('aria-hidden', 'true');
    const text = document.createElement('span');
    text.textContent = t('fmstate.loading', 'Opening the folder…');
    box.append(spin, text);
    if (fm.spacer) fm.spacer.style.height = '0px';
    list.style.transform = 'none';
    list.setAttribute('role', 'grid');
    list.dataset.mode = 'message';
    list.replaceChildren(gridMessage(box, true));
  }, after);
  return () => clearTimeout(timer);
}

/** Whether new files may be put here: the server said so, and it is not the Recycle Bin. */
function mayAdd(fm) {
  return fm.canWrite !== false && !fm.locked && !fm._inBin && !fm.atHome && !fm._atShared;
}

/** What an empty list says: a locked encrypted folder is not empty, its files are hidden. */
export function emptyWords(fm) {
  return fm.locked
    ? t('fmstate.locked', 'This encrypted folder is locked, so its files are hidden.')
    : t('fm.empty_folder', 'This folder is empty.');
}

function pill(label, onClick) {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = 'btn-pill-toggle';
  b.textContent = label;
  b.addEventListener('click', onClick);
  return b;
}

/**
 * A locked encrypted folder (the FilesEncryptedLocked board): a lock, "{name} is locked" and why
 * nothing shows. Unlock is in the strip above the list, for those who may open it.
 * @param {any} fm the window
 */
function lockedBox(fm) {
  const box = document.createElement('div');
  box.className = 'fm-state fm-state-locked';
  box.setAttribute('role', 'status');
  const name =
    String(fm.currentPath || '')
      .replace(/\/+$/, '')
      .split('/')
      .pop() || '';
  const icon = document.createElement('span');
  icon.className = 'fm-state-lock';
  icon.setAttribute('aria-hidden', 'true');
  icon.innerHTML = sideIcon('lock', 40); // our own fixed picture, no data in it
  box.append(icon);
  if (name) {
    const title = document.createElement('h3');
    title.className = 'fm-state-title';
    title.textContent = t('fmstate.locked_title', '{name} is locked', { name });
    box.append(title);
  }
  const p = document.createElement('p');
  p.className = 'fm-state-text';
  p.textContent = name
    ? t('fmstate.locked_note', 'Its files are kept encrypted until it is unlocked.')
    : emptyWords(fm);
  box.append(p);
  return box;
}

/**
 * An empty folder: the sentence, and where the person may add files, Upload and New folder buttons
 * and a hint that files can be dropped here.
 * @param {any} fm the window
 */
export function emptyFolderBox(fm) {
  if (fm.locked) return lockedBox(fm);
  const box = document.createElement('div');
  box.className = 'fm-state fm-state-empty';
  const p = document.createElement('p');
  p.className = 'fm-state-text';
  p.textContent = emptyWords(fm);
  box.append(p);
  if (!mayAdd(fm)) return box;
  const actions = document.createElement('div');
  actions.className = 'fm-state-actions';
  if (fm.uploadBtn) actions.append(pill(t('fmstate.upload', 'Upload'), () => fm.uploadBtn.click()));
  if (fm.newFolderBtn) actions.append(pill(t('fmstate.new_folder', 'New folder'), () => fm.newFolderBtn.click()));
  const hint = document.createElement('p');
  hint.className = 'fm-state-hint';
  hint.textContent = t('fmstate.drop_hint', 'Or drop files here from your computer.');
  if (actions.childElementCount) box.append(actions);
  box.append(hint);
  return box;
}
