/**
 * The person's own order of the Apps list: folders (tags), apps pinned to the top, and an order
 * changed by dragging or with Alt + the arrow keys. The server keeps it for everyone on this
 * Kiboto (GET/PUT /api/docker/apps/layout: {folders: [{name, apps}], pinned, order}); without
 * that route the folder bar stays hidden and the list keeps its usual order.
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { html } from '../html.js';
import { iconSvg } from './apps-icons.js';
import { showToast, showPromptToast } from '../toast.js';
import { openAppMenu } from './app-menu.js';

/** @typedef {{ folders: Array<{ name: string, apps: string[] }>, pinned: string[], order: string[] }} Layout */

/** @type {Layout} */
let _layout = { folders: [], pinned: [], order: [] };
let _supported = false;
/** '' = every app, '__pinned' = the pinned ones, else a folder's name */
let _active = '';
let _saveTimer = null;
export const PINNED = '__pinned';

/** The name an app is kept under: a stack's containers follow their app. */
export const appKey = (c) => String((c && (c.__app ? c.stack : c.stack || c.name)) || '');

/** @returns {Layout} */
export function normalizeLayout(d) {
  const names = (v) => (Array.isArray(v) ? v.map(String).filter(Boolean) : []);
  const folders = (Array.isArray(d?.folders) ? d.folders : [])
    .filter((f) => f && String(f.name || '').trim())
    .map((f) => ({ name: String(f.name).trim(), apps: names(f.apps) }));
  return { folders, pinned: names(d?.pinned), order: names(d?.order) };
}

/** Reads the layout; false (and nothing shown) when this server has no such route. */
export async function loadLayout() {
  try {
    _layout = normalizeLayout(await api.get('/api/docker/apps/layout'));
    _supported = true;
  } catch {
    _supported = false;
  }
  if (_active && _active !== PINNED && !_layout.folders.some((f) => f.name === _active)) _active = '';
  return _supported;
}

export const layoutSupported = () => _supported;
export const activeFolder = () => _active;
export const getLayout = () => _layout;

export function _setLayoutForTesting(layout, supported = true, active = '') {
  _layout = normalizeLayout(layout);
  _supported = supported;
  _active = active;
}

function save() {
  if (!_supported) return Promise.resolve(false);
  clearTimeout(_saveTimer);
  return new Promise((resolve) => {
    _saveTimer = setTimeout(async () => {
      try {
        await api.put('/api/docker/apps/layout', _layout);
        resolve(true);
      } catch (err) {
        showToast(t('apv.layout_not_saved', 'Your order was not saved: {error}', { error: err.message }), 'error');
        resolve(false);
      }
    }, 300);
  });
}

export const isPinned = (key) => _layout.pinned.includes(key);
export const folderOf = (key) => _layout.folders.find((f) => f.apps.includes(key))?.name || '';

export function togglePin(key) {
  _layout.pinned = isPinned(key) ? _layout.pinned.filter((k) => k !== key) : [..._layout.pinned, key];
  return save();
}

/** Puts an app in a folder (made when new), or in none with ''. An app is in one folder at most. */
export function moveToFolder(key, folder) {
  for (const f of _layout.folders) f.apps = f.apps.filter((k) => k !== key);
  const name = String(folder || '').trim();
  if (name) {
    let f = _layout.folders.find((x) => x.name === name);
    if (!f) _layout.folders.push((f = { name, apps: [] }));
    f.apps.push(key);
  }
  return save();
}

export function removeFolder(name) {
  _layout.folders = _layout.folders.filter((f) => f.name !== name);
  if (_active === name) _active = '';
  return save();
}

export function renameFolder(from, to) {
  const name = String(to || '').trim();
  const f = _layout.folders.find((x) => x.name === from);
  if (!f || !name || _layout.folders.some((x) => x.name === name)) return Promise.resolve(false);
  f.name = name;
  if (_active === from) _active = name;
  return save();
}

/** Whether an app shows in the chosen folder. */
export function inActiveFolder(c) {
  if (!_supported || !_active) return true;
  const key = appKey(c);
  if (_active === PINNED) return isPinned(key);
  return _layout.folders.find((f) => f.name === _active)?.apps.includes(key) || false;
}

const orderAt = (key) => {
  const i = _layout.order.indexOf(key);
  return i < 0 ? Number.MAX_SAFE_INTEGER : i;
};

/** Pinned apps first, then the person's order, then `fallback` (stacks, then names). */
export function layoutCompare(fallback) {
  return (a, b) => {
    const ka = appKey(a);
    const kb = appKey(b);
    if (ka !== kb) {
      const pa = isPinned(ka) ? 0 : 1;
      const pb = isPinned(kb) ? 0 : 1;
      if (pa !== pb) return pa - pb;
      const oa = orderAt(ka);
      const ob = orderAt(kb);
      if (oa !== ob) return oa - ob;
    }
    return fallback(a, b);
  };
}

/** The keys of a list in its drawn order, each once. */
export const keysOf = (rows) => [...new Set(rows.map(appKey).filter(Boolean))];

/** The new order after moving `key` by `delta` places among the shown apps; apps not shown keep their place. */
export function moveBy(shown, key, delta) {
  const at = shown.indexOf(key);
  const to = Math.max(0, Math.min(shown.length - 1, at + delta));
  if (at < 0 || to === at) return null;
  if (isPinned(shown[to]) !== isPinned(key)) return null; // pinned apps stay above the others
  const next = shown.slice();
  next.splice(at, 1);
  next.splice(to, 0, key);
  return next;
}

/** The new order after dropping `key` just before `target`. */
export function moveBefore(shown, key, target) {
  if (key === target || !shown.includes(key) || !shown.includes(target)) return null;
  if (isPinned(key) !== isPinned(target)) return null; // pin it (or unpin it) to move it across
  const next = shown.filter((k) => k !== key);
  next.splice(next.indexOf(target), 0, key);
  return next;
}

/** Keeps a new order of the shown apps; the apps not shown stay where they were in the old one. */
export function setOrder(shownOrder) {
  const shown = new Set(shownOrder);
  const rest = _layout.order.filter((k) => !shown.has(k));
  _layout.order = [...shownOrder, ...rest];
  return save();
}

/**
 * The folder bar above the list: All, Pinned, each folder with its count, New folder, and for the
 * chosen folder Rename and Remove. Hidden without the layout route.
 * @param {HTMLElement | null} bar
 * @param {any[]} rows the apps the list would show in "All"
 * @param {() => void} onChange
 */
export function renderFolderBar(bar, rows, onChange, { list = false } = {}) {
  if (!bar) return;
  bar.hidden = !_supported;
  if (!_supported) return;
  // each count is what the list shows when the chip is chosen: with the Docker details a stack is
  // several rows, so "All apps 29" stood beside the filter's "All 56" for the same list
  const rowKeys = rows.map(appKey);
  const count = (apps) => {
    const inIt = new Set(apps);
    return rowKeys.filter((k) => inIt.has(k)).length;
  };
  const pinnedCount = count(_layout.pinned);
  // the sidebar's list (appcv-a, the Installed board): a folder sign, the name and the count
  const chip = (id, label, n) =>
    list
      ? html`<button type="button" class="aps-folder${id === _active ? ' active' : ''}" data-folder="${id}" aria-pressed="${id === _active}">${iconSvg(id === PINNED ? 'pin' : 'folder', 'aps-folder-ic')}<span class="aps-folder-name">${label}</span><span class="aps-folder-n">${n}</span></button>`
      : html`<button type="button" class="btn-pill-toggle is-small cw-folder-chip${id === _active ? ' active' : ''}" data-folder="${id}" aria-pressed="${id === _active}">${label}<span class="docker-count-badge">${n}</span></button>`;
  // the sidebar's list has no "All apps": Installed itself is all of them, and the folder chosen
  // again goes back to it
  const chips = list ? [] : [chip('', t('apv.folder_all', 'All apps'), rows.length)];
  if (pinnedCount || _active === PINNED) chips.push(chip(PINNED, t('apv.folder_pinned', 'Pinned'), pinnedCount));
  for (const f of _layout.folders) chips.push(chip(f.name, f.name, count(f.apps)));
  const own = _active && _active !== PINNED;
  if (list) {
    bar.innerHTML = html`${chips}
      <button type="button" class="aps-folder aps-folder-new" data-folder-act="new">${iconSvg('plus', 'aps-folder-ic')}<span class="aps-folder-name">${t('apv.folder_new', 'New folder')}</span></button>
      ${own ? html`<span class="aps-folder-acts"><button type="button" class="aps-link-btn" data-folder-act="rename">${t('apv.folder_rename', 'Rename')}</button><button type="button" class="aps-link-btn is-danger" data-folder-act="remove">${t('apv.folder_remove', 'Remove folder')}</button></span>` : ''}`;
  } else
    bar.innerHTML = html`${chips}
    <button type="button" class="btn-pill-toggle is-small cw-folder-new" data-folder-act="new">${t('apv.folder_new', 'New folder')}</button>
    ${own ? html`<button type="button" class="btn-pill-toggle is-small" data-folder-act="rename">${t('apv.folder_rename', 'Rename')}</button>` : ''}
    ${own ? html`<button type="button" class="btn-pill-toggle is-small is-danger" data-folder-act="remove">${t('apv.folder_remove', 'Remove folder')}</button>` : ''}`;
  if (bar.dataset.bound) return;
  bar.dataset.bound = '1';
  bar.addEventListener('click', (e) => {
    const el = /** @type {HTMLElement} */ (e.target).closest('button');
    if (!el) return;
    if (el.dataset.folder !== undefined) {
      const folder = el.dataset.folder || '';
      _active = list && folder === _active ? '' : folder;
      onChange();
      return;
    }
    const act = el.dataset.folderAct;
    if (act === 'new')
      askFolderName('', (name) => {
        if (!_layout.folders.some((f) => f.name === name)) _layout.folders.push({ name, apps: [] });
        _active = name;
        save();
        onChange();
      });
    else if (act === 'rename') askFolderName(_active, (name) => renameFolder(_active, name).then(() => onChange()));
    else if (act === 'remove') removeFolder(_active).then(() => onChange());
  });
}

/** Asks for a folder's name (a new one, or a new name for one). */
export function askFolderName(current, done) {
  showPromptToast(
    current ? t('apv.folder_rename_title', 'Rename the folder') : t('apv.folder_new_title', 'New folder'),
    t('apv.folder_name_msg', 'A short name, such as "Media" or "Family".'),
    current || '',
    (value) => {
      const name = String(value || '')
        .trim()
        .slice(0, 40);
      if (name) done(name);
    }
  );
}

/** The folder choice of one app, as a sheet: each folder, a new one, or none. */
export function chooseFolder(key, label, onChange) {
  const now = folderOf(key);
  /** @type {Array<{ icon: string, label: string, onClick: () => unknown }>} */
  const items = _layout.folders.map((f) => ({
    icon: f.name === now ? '✓' : '📁',
    label: f.name,
    onClick: () => moveToFolder(key, f.name).then(onChange),
  }));
  items.push({
    icon: '➕',
    label: t('apv.folder_new', 'New folder'),
    onClick: () => askFolderName('', (name) => moveToFolder(key, name).then(onChange)),
  });
  if (now)
    items.push({
      icon: '✕',
      label: t('apv.folder_none', 'In no folder'),
      onClick: () => moveToFolder(key, '').then(onChange),
    });
  openAppMenu(null, { title: t('apv.folder_for', 'Folder for {name}', { name: label }), items });
}

/**
 * Drag and keyboard reordering inside a list (the table body or the cards grid). Each item carries
 * data-drag-key; Alt + an arrow key moves the focused one. `shown()` gives the drawn order.
 * @param {HTMLElement} root
 * @param {{ shown: () => string[], enabled: () => boolean, moved: (key: string, place: number) => void }} ctx
 */
export function bindReorder(root, ctx) {
  if (!root || root.dataset.reorderBound) return;
  root.dataset.reorderBound = '1';
  let dragKey = '';
  root.addEventListener('dragstart', (e) => {
    const item = /** @type {HTMLElement} */ (e.target).closest?.('[data-drag-key]');
    if (!item || !ctx.enabled()) return;
    dragKey = item.dataset.dragKey || '';
    item.classList.add('is-dragging');
    e.dataTransfer?.setData('text/plain', dragKey);
    if (e.dataTransfer) e.dataTransfer.effectAllowed = 'move';
  });
  root.addEventListener('dragover', (e) => {
    if (!dragKey) return;
    const over = /** @type {HTMLElement} */ (e.target).closest?.('[data-drag-key]');
    if (!over) return;
    e.preventDefault();
    root.querySelectorAll('.is-drop-target').forEach((x) => x !== over && x.classList.remove('is-drop-target'));
    over.classList.add('is-drop-target');
  });
  root.addEventListener('drop', (e) => {
    const over = /** @type {HTMLElement} */ (e.target).closest?.('[data-drag-key]');
    const key = dragKey;
    dragKey = '';
    root
      .querySelectorAll('.is-dragging, .is-drop-target')
      .forEach((x) => x.classList.remove('is-dragging', 'is-drop-target'));
    if (!over || !key) return;
    e.preventDefault();
    const shown = ctx.shown();
    const next = moveBefore(shown, key, over.dataset.dragKey || '');
    if (next) {
      setOrder(next);
      ctx.moved(key, next.indexOf(key) + 1);
    }
  });
  root.addEventListener('dragend', () => {
    dragKey = '';
    root
      .querySelectorAll('.is-dragging, .is-drop-target')
      .forEach((x) => x.classList.remove('is-dragging', 'is-drop-target'));
  });
  root.addEventListener('keydown', (e) => {
    if (!e.altKey || !ctx.enabled()) return;
    const delta = { ArrowUp: -1, ArrowLeft: -1, ArrowDown: 1, ArrowRight: 1 }[e.key];
    if (!delta) return;
    const item = /** @type {HTMLElement} */ (e.target).closest?.('[data-drag-key]');
    if (!item) return;
    e.preventDefault();
    const key = item.dataset.dragKey || '';
    const next = moveBy(ctx.shown(), key, delta);
    if (!next) return;
    setOrder(next);
    ctx.moved(key, next.indexOf(key) + 1);
  });
}
