/**
 * The path as breadcrumbs: each folder is a button, a › between two folders opens a menu of the
 * folders inside the one before it, and a click on the empty part of the bar types a path. The
 * path was monospace text over an invisible box: no button look, no keyboard, no menus.
 */
import { api } from '../api.js';
import { KibotoEventBus } from '../event-bus.js';
import { t } from '../i18n.js';
import { canOpen, currentUser } from '../route-access.js';
import { shownFolderName } from './file-kind.js';
import { fmHome, onMenuKeys } from './file-manager-helpers.js';
import { crumbName, imageListing, isImagePath } from './fm-disc-image.js';
import { FM_HOME, FM_SHARED, homesDir, placeOf } from './fm-places.js';

const MENU_ID = 'fm-crumb-menu';
const MAX_ITEMS = 300;

/**
 * The crumbs of a path: [{ name, path }]. Inside a named place (My files, a shared folder, a pool)
 * the place's name comes first and the folders above it are left out ("My files › Holidays", never
 * "/mnt/user/homes/sam"); elsewhere the top ("/") comes first.
 */
export function crumbParts(path) {
  const at = placeOf(path);
  /** @type {Array<{ name: string, path: string, place: boolean }>} */
  let out;
  if (at) {
    const rest = String(path).slice(at.path.length).split('/').filter(Boolean);
    out = [
      { name: at.name, path: at.path, place: true },
      ...rest.map((name, i) => ({
        name: crumbName(name),
        path: `${at.path}/${rest.slice(0, i + 1).join('/')}`,
        place: false,
      })),
    ];
  } else {
    const parts = String(path || '')
      .split('/')
      .filter(Boolean);
    out = [
      { name: '/', path: '/', place: false },
      ...parts.map((name, i) => ({ name: crumbName(name), path: `/${parts.slice(0, i + 1).join('/')}`, place: false })),
    ];
  }
  // the folder of everyone's own folders says what it is, not "homes"
  const homes = homesDir();
  for (const part of out) if (homes && part.path === homes) part.name = t('fm.place_people', 'People’s folders');
  return out;
}

/** A folder's name as Files says it in a title or a button: the place's name, "Home", "Recycle Bin". */
export function folderLabel(path) {
  if (path === FM_HOME) return t('fmhome.home', 'Home');
  if (path === FM_SHARED) return t('fm.shared_by_me', 'Shared by me');
  const parts = crumbParts(path);
  return shownFolderName(parts[parts.length - 1]?.name || '/');
}

/** Where a folder is, in place names: "Shared folders › Documents", not "/mnt/user/Documents"; a
 *  folder in no named place keeps its path. */
export function wherePath(dir) {
  const parts = crumbParts(dir);
  if (!parts[0]?.place) return String(dir || '/');
  return parts.map((part) => shownFolderName(part.name)).join(' › ');
}

/** Where a click on "/" goes when the server does not show "/" itself. */
export function rootTarget(path) {
  const roots = /** @type {any} */ (window)._fmRoots;
  if (path !== '/' || (Array.isArray(roots) && roots.includes('/'))) return path;
  return Array.isArray(roots) && roots.includes('/mnt') ? '/mnt' : fmHome();
}

function closeMenu(refocus = false) {
  const menu = /** @type {any} */ (document.getElementById(MENU_ID));
  if (!menu) return;
  menu._cleanup?.();
  menu.remove();
  if (refocus && menu._anchor?.isConnected) menu._anchor.focus();
}

/** For tests and window close: the open crumb menu, if any. */
export function crumbMenu() {
  return document.getElementById(MENU_ID);
}

function placeMenu(menu, anchor) {
  const r = anchor.getBoundingClientRect();
  const w = menu.offsetWidth || 240;
  menu.style.left = `${Math.max(8, Math.min(r.left, window.innerWidth - w - 8))}px`;
  menu.style.top = `${r.bottom + 4}px`;
}

function menuItem(label, onPick, disabled = false, iconText = '📁', act = '') {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = 'fm-crumb-item';
  b.setAttribute('role', 'menuitem');
  b.tabIndex = -1;
  if (act) b.dataset.crumbAct = act;
  const icon = document.createElement('span');
  icon.setAttribute('aria-hidden', 'true');
  icon.textContent = disabled ? '' : iconText;
  const text = document.createElement('span');
  text.className = 'fm-crumb-item-name';
  text.textContent = label;
  b.append(icon, text);
  if (disabled) b.setAttribute('aria-disabled', 'true');
  else b.addEventListener('click', onPick);
  return b;
}

function appendFolderActions(menu, fm, dir, name) {
  if (!dir || isImagePath(dir)) return;
  if (menu.childElementCount > 0) {
    const sep = document.createElement('div');
    sep.className = 'fm-crumb-divider';
    sep.setAttribute('role', 'separator');
    menu.append(sep);
  }
  const resolved = rootTarget(dir);
  const labelName = name && name !== '/' ? shownFolderName(name) : resolved.split('/').filter(Boolean).pop() || '/';
  if (canOpen('terminal', currentUser())) {
    menu.append(
      menuItem(
        t('fmmenu.open_terminal', 'Open in Terminal here'),
        () => {
          closeMenu();
          KibotoEventBus.emit('app:open', { id: 'terminal', arg: { cwd: resolved } });
        },
        false,
        '💻',
        'open-terminal'
      )
    );
  }
  menu.append(
    menuItem(
      t('fmmenu.ask_kib_folder', 'Ask Kib about this folder'),
      () => {
        closeMenu();
        window.askKibAbout?.(resolved, labelName);
      },
      false,
      '✨',
      'ask-kib'
    )
  );
}

/**
 * Opens a menu under `anchor` with `rows` ({name, path}) or a note; picking a row opens it.
 * @param {any} fm the window
 */
function showMenu(fm, anchor, label, rows, note = '', actionDir = '', actionName = '') {
  closeMenu();
  const menu = /** @type {any} */ (document.createElement('div'));
  menu.id = MENU_ID;
  menu.className = 'fm-crumb-menu';
  menu.setAttribute('role', 'menu');
  menu.setAttribute('aria-label', label);
  menu._anchor = anchor;
  for (const row of rows.slice(0, MAX_ITEMS)) {
    menu.append(
      menuItem(shownFolderName(row.name), () => {
        closeMenu();
        fm.loadPath(row.path);
      })
    );
  }
  if (note) menu.append(menuItem(note, () => {}, true));
  if (actionDir) appendFolderActions(menu, fm, actionDir, actionName);
  document.body.appendChild(menu);
  placeMenu(menu, anchor);
  anchor.setAttribute('aria-expanded', 'true');
  const onOutside = (e) => {
    if (!menu.contains(e.target) && e.target !== anchor) closeMenu();
  };
  const onKey = (e) => {
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      closeMenu(true);
    } else onMenuKeys(menu, e, () => closeMenu());
  };
  const onAway = () => closeMenu();
  document.addEventListener('pointerdown', onOutside, true);
  menu.addEventListener('keydown', onKey);
  window.addEventListener('resize', onAway);
  window.addEventListener('blur', onAway);
  menu._cleanup = () => {
    document.removeEventListener('pointerdown', onOutside, true);
    window.removeEventListener('resize', onAway);
    window.removeEventListener('blur', onAway);
    anchor.setAttribute('aria-expanded', 'false');
  };
  /** @type {HTMLElement | null} */ (menu.querySelector('.fm-crumb-item:not([aria-disabled])'))?.focus({
    preventScroll: true,
  });
  return menu;
}

/**
 * The folders inside `dir`, for its › menu. Asked without waking a disk: a sleeping one is said
 * so instead of spinning it up.
 */
export async function subfolders(dir, showHidden = false) {
  try {
    const res = isImagePath(dir)
      ? await imageListing(dir, { background: true, dirsOnly: true })
      : await api.get(`/api/browse?path=${encodeURIComponent(dir)}&dirs_only=1`, { _confirmRetry: true });
    const rows = (res?.dirs || [])
      .filter((d) => d && d.is_dir && d.name !== '..' && (showHidden || !String(d.name).startsWith('.')))
      .map((d) => ({ name: String(d.name), path: String(d.path) }))
      .sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: 'base' }));
    return { rows, note: rows.length ? '' : t('fmw.crumb_none', 'No folders inside') };
  } catch (err) {
    console.warn('[Files] the folders inside could not be listed:', dir, err);
    const asleep = err?.status === 428;
    return {
      rows: [],
      note: asleep ? t('fmw.crumb_asleep', 'Its disk is asleep') : t('fmw.crumb_failed', "Couldn't read this folder"),
    };
  }
}

/** Opens the menu of the folders inside `dir` under the › after it. */
export async function openSubfolderMenu(fm, anchor, dir) {
  if (crumbMenu() && /** @type {any} */ (crumbMenu())._anchor === anchor) {
    closeMenu();
    return null;
  }
  const name = dir === '/' ? '/' : shownFolderName(dir.split('/').pop());
  const { rows, note } = await subfolders(dir, Boolean(fm.showHidden));
  if (!anchor.isConnected) return null;
  return showMenu(fm, anchor, t('fmw.crumb_menu', 'Folders in {name}', { name }), rows, note);
}

function crumbButton(fm, part, isLast) {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = `fm-crumb${isLast ? ' fm-crumb-last' : ''}`;
  b.textContent = part.name === '/' || part.place ? part.name : shownFolderName(part.name);
  b.dataset.path = part.path;
  b.title = part.place ? part.name : part.path;
  if (isLast) b.setAttribute('aria-current', 'location');
  b.addEventListener('click', (e) => {
    e.stopPropagation();
    if (isLast) fm.pathInput?.focus();
    else fm.loadPath(rootTarget(part.path));
  });
  b.addEventListener('contextmenu', (e) => {
    if (isImagePath(part.path)) return;
    e.preventDefault();
    e.stopPropagation();
    const label = t('fmw.crumb_actions', 'Folder actions for {name}', { name: b.textContent || part.path });
    showMenu(fm, b, label, [], '', part.path, part.name);
  });
  // drop items on a folder of the path to move them there
  b.addEventListener('dragover', (e) => {
    e.preventDefault();
    e.stopPropagation();
    b.classList.add('fm-crumb-drop-hover');
  });
  b.addEventListener('dragleave', () => b.classList.remove('fm-crumb-drop-hover'));
  b.addEventListener('drop', (e) => {
    e.preventDefault();
    e.stopPropagation();
    b.classList.remove('fm-crumb-drop-hover');
    fm.dropOnto?.(e, part.path);
  });
  return b;
}

/** True for a folder the server may list: inside one of its folders (above them it refuses). */
function listable(path) {
  const roots = /** @type {any} */ (window)._fmRoots;
  if (!Array.isArray(roots) || !roots.length) return true;
  return roots.some((r) => {
    const root = String(typeof r === 'string' ? r : r?.path || '').replace(/\/+$/, '');
    return root && (path === root || path.startsWith(`${root}/`));
  });
}

function separator(fm, part) {
  if (!listable(part.path)) {
    // above the server's folders there is nothing to list: a plain mark, not a menu
    const mark = document.createElement('span');
    mark.className = 'fm-crumb-sep is-inert';
    mark.setAttribute('aria-hidden', 'true');
    mark.textContent = '›';
    return mark;
  }
  const s = document.createElement('button');
  s.type = 'button';
  s.className = 'fm-crumb-sep';
  s.textContent = '›';
  s.setAttribute('aria-haspopup', 'menu');
  s.setAttribute('aria-expanded', 'false');
  const name = part.name === '/' || part.place ? part.name : shownFolderName(part.name);
  s.setAttribute('aria-label', t('fmw.crumb_menu', 'Folders in {name}', { name }));
  s.addEventListener('click', (e) => {
    e.stopPropagation();
    openSubfolderMenu(fm, s, part.path);
  });
  return s;
}

function foldButton(fm, hiddenParts) {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = 'fm-crumb fm-breadcrumb-ellipsis';
  b.textContent = '…';
  const label = t('ui.show_intermediate_folders', 'Show intermediate folders');
  b.title = label;
  b.setAttribute('aria-label', label);
  b.setAttribute('aria-haspopup', 'menu');
  b.setAttribute('aria-expanded', 'false');
  b.addEventListener('click', (e) => {
    e.stopPropagation();
    if (crumbMenu() && /** @type {any} */ (crumbMenu())._anchor === b) closeMenu();
    else showMenu(fm, b, label, hiddenParts);
  });
  return b;
}

/**
 * Draws the breadcrumbs of `fm.currentPath` into `fm.breadcrumbs`, folding middle folders into
 * "…" only while the whole path does not fit.
 */
export function renderCrumbs(fm, path = fm.currentPath) {
  const box = /** @type {HTMLElement | null} */ (fm.breadcrumbs);
  if (!box) return;
  const syncSiblingActionsBtn = (lastPart) => {
    const parent = box.parentElement;
    if (!parent || !parent.classList.contains('fm-path-container')) return;
    let actBtn = /** @type {HTMLButtonElement | null} */ (parent.querySelector(':scope > .fm-crumb-actions-btn'));
    if (!lastPart || isImagePath(lastPart.path)) {
      actBtn?.remove();
      return;
    }
    if (!actBtn) {
      actBtn = document.createElement('button');
      actBtn.type = 'button';
      actBtn.className = 'fm-crumb-sep fm-crumb-actions-btn';
      actBtn.textContent = '⋯';
      actBtn.setAttribute('aria-haspopup', 'menu');
      actBtn.setAttribute('aria-expanded', 'false');
      box.after(actBtn);
    }
    const label = t('fmw.crumb_actions', 'Folder actions for {name}', { name: lastPart.name });
    actBtn.title = label;
    actBtn.setAttribute('aria-label', label);
    actBtn.onclick = (e) => {
      e.stopPropagation();
      if (crumbMenu() && /** @type {any} */ (crumbMenu())._anchor === actBtn) closeMenu();
      else showMenu(fm, actBtn, label, [], '', lastPart.path, lastPart.name);
    };
  };

  if (fm.atHome && path === fm.currentPath) {
    syncSiblingActionsBtn(null);
    const here = document.createElement('span');
    here.className = 'fm-crumb fm-crumb-last';
    here.setAttribute('aria-current', 'location');
    here.textContent = t('fmhome.home', 'Home');
    box.replaceChildren(here);
    fm._fitBreadcrumbs = () => {};
    return;
  }
  const parts = crumbParts(path);
  // the place's name stays; under /mnt the second folder names the place (a pool, a disk): it stays
  const keep = parts[0]?.place ? 1 : parts[1]?.name === 'mnt' && parts.length > 3 ? 3 : 2;
  const draw = (hidden) => {
    box.replaceChildren();
    parts.forEach((part, i) => {
      const isLast = i === parts.length - 1;
      if (i >= keep && i < keep + hidden) {
        if (i === keep) {
          box.append(foldButton(fm, parts.slice(keep, keep + hidden)));
          box.append(separator(fm, parts[keep + hidden - 1]));
        }
        return;
      }
      box.append(crumbButton(fm, part, isLast));
      if (!isLast && part.path !== '/') box.append(separator(fm, part)); // "/" is its own separator
    });
    syncSiblingActionsBtn(parts[parts.length - 1] || null);
  };
  const fit = () => {
    box.classList.remove('is-squeezed');
    draw(0);
    if (!box.clientWidth) return; // not laid out yet: the resize observer fits it later
    for (let hidden = 1; hidden <= parts.length - 1 - keep && box.scrollWidth > box.clientWidth; hidden++) draw(hidden);
    // folded as far as it goes and still too long: the folder's own name shortens, so nothing runs under the ▾ beside it
    box.classList.toggle('is-squeezed', box.scrollWidth > box.clientWidth);
  };
  fm._fitBreadcrumbs = fit;
  fit();
}

export { closeMenu as closeCrumbMenu };
