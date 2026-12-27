/**
 * Disc images (VMDiscs and VMDiscsPhone boards): a page of the Virtual Machines window, opened from
 * the Machines header. The files on this NAS (newest first) with the machines that use them, New
 * machine from each, Show in Files and Delete (held while a machine has the disc in a CD drive: the
 * server refuses it too); an upload with its speed and time left, and Cancel; the official downloads
 * beside them, checked after they arrive. On a phone the two lists are tabs and a file's "…" raises a
 * sheet. The markup is in discs-view.js.
 */
import { api, pageHeaders } from '../../api.js';
import { t } from '../../i18n.js';
import { showToast, showConfirmToast } from '../../toast.js';
import { vmState } from './state.js';
import { isoDir, uptimeWords } from './words.js';
import { mayManageVms } from './rights.js';
import { openVmCreateWizard } from './create-wizard.js';
import { closeMachinePage, hideOtherPages, setLibraryHidden } from './page.js';
import { bindMenu } from './menu.js';
import { wireTablists } from '../tab-a11y.js';
import { openVmDialog } from './dialog.js';
import {
  catalogItemsHtml,
  discKind,
  entryOf,
  holders,
  pageHtml,
  sheetHtml,
  shownName,
  uploadHtml,
} from './discs-view.js';

/** What the page shows; the lists stay between visits until read again. */
const st = {
  list: /** @type {any[]} */ ([]),
  catalog: /** @type {any[]} */ ([]),
  tasks: /** @type {any[]} */ ([]),
  query: '',
  tab: 'local',
  shelf: 'all',
  catQuery: '',
  upload: /** @type {any} */ (null),
  loaded: false,
};
/** @type {XMLHttpRequest | null} */
let xhr = null;
/** @type {ReturnType<typeof setInterval> | null} */
let poll = null;

const root = () => /** @type {HTMLElement | null} */ (document.getElementById('vm-discs'));
const where = () => isoDir(vmState.telemetry);
const find = (path) => st.list.find((i) => i.path === path) || null;

/**
 * What the delete question and its toasts say: a disk image or a disc image (VM trial, 9 Dec).
 * @param {string} name
 * @param {boolean} disk
 */
export function deleteWords(name, disk) {
  if (disk) {
    return {
      title: t('viso.del_disk_title', 'Delete disk image'),
      done: t('viso.del_disk_done', 'Disk image “{name}” was deleted.', { name }),
      failed: (error) => t('viso.del_disk_failed', 'The disk image was not deleted: {error}', { error }),
    };
  }
  return {
    title: t('vmdi.del_title', 'Delete disc image'),
    done: t('vmdi.del_done', 'Disc image “{name}” was deleted.', { name }),
    failed: (error) => t('vmdi.del_failed', 'The disc image was not deleted: {error}', { error }),
  };
}

/** Reads the files (with who uses them), the catalog and the downloads under way. */
async function load() {
  const [listed, catalog, tasks, tel] = await Promise.all([
    api.get('/api/vms/isos?with_disks=true').catch(() => null),
    api.get('/api/vms/catalog').catch(() => null),
    api.get('/api/vms/catalog/tasks').catch(() => null),
    // the real installer folder, when the window has not read it yet
    vmState.telemetry?.iso_dir ? null : api.get('/api/vms/telemetry').catch(() => null),
  ]);
  if (tel?.iso_dir) vmState.telemetry = { ...(vmState.telemetry || {}), ...tel };
  // a server that does not know the longer list still gives the discs
  const all = Array.isArray(listed) ? listed : await api.get('/api/vms/isos').catch(() => null);
  if (Array.isArray(all)) {
    st.list = all;
    // the installer lists elsewhere (the new machine's choices) keep only the discs and the disks
    vmState.isos = all.filter((i) => !i.disk_image);
    vmState.diskImages = all.filter((i) => i.disk_image && !/\.ova$/i.test(String(i.name || '')));
  }
  if (Array.isArray(catalog)) st.catalog = catalog;
  if (Array.isArray(tasks)) st.tasks = tasks;
  st.loaded = true;
}

/** Draws the page, keeping the search field's focus while it is typed in. */
function draw() {
  const el = root();
  if (!el || el.hidden) return;
  const typing = /** @type {HTMLElement | null} */ (document.activeElement)?.dataset?.di;
  el.innerHTML = String(pageHtml({ ...st, where: where(), manage: mayManageVms() }));
  wireTablists(el); // On this NAS and Get one by the arrow keys too (A11-UX-24)
  el.querySelectorAll('.vmdi-more .vmx-menu-wrap').forEach((w) => {
    const path = /** @type {HTMLElement | null} */ (w.closest('[data-disc]'))?.dataset.disc || '';
    bindMenu(/** @type {HTMLElement} */ (w), (cmd) => act(cmd, find(path)));
  });
  fillBars(el);
  if (typing === 'search' || typing === 'cat-search') {
    const box = /** @type {HTMLInputElement | null} */ (el.querySelector(`[data-di="${typing}"]`));
    box?.focus();
    box?.setSelectionRange(box.value.length, box.value.length);
  }
}

/** A download's button fills to its percent (a custom property: no inline style in the markup). */
function fillBars(el) {
  el.querySelectorAll('[data-pct]').forEach((b) =>
    /** @type {HTMLElement} */ (b).style.setProperty('--pct', `${/** @type {HTMLElement} */ (b).dataset.pct}%`)
  );
}

function drawCatalog() {
  const box = root()?.querySelector('.is-catalog .vmdi-list');
  if (!box) return;
  box.innerHTML = String(catalogItemsHtml(st, mayManageVms()));
  fillBars(/** @type {HTMLElement} */ (box));
}

/** "Get one" after its search or shelf changed: the entries, the chips and the no-match note. */
function drawShelf() {
  drawCatalog();
  const col = root()?.querySelector('.is-catalog');
  col
    ?.querySelectorAll('[data-di-shelf]')
    .forEach((b) =>
      b.setAttribute('aria-pressed', String(/** @type {HTMLElement} */ (b).dataset.diShelf === st.shelf))
    );
  const none = /** @type {HTMLElement | null} */ (col?.querySelector('.vmdi-cat-none') || null);
  if (none) none.hidden = !!col?.querySelector('.vmdi-list')?.children.length || !st.catalog.length;
}

function drawUpload() {
  const row = root()?.querySelector('[data-upload]');
  if (row && st.upload) row.outerHTML = String(uploadHtml(st.upload));
  else draw();
}

/** A new machine from a file: an installer boots it, a ready-made disk is copied, a machine copy is
 *  imported, a file from the catalog takes the catalog's own way (Home Assistant, a cloud image). */
export function startFrom(img, catalog = st.catalog) {
  if (!img) return;
  const kind = discKind(img, catalog);
  const entry = entryOf(img, catalog);
  if (kind === 'copy') return openVmCreateWizard({ importPath: img.path });
  if (entry && (kind === 'cloud' || kind === 'disk')) return openVmCreateWizard({ pick: entry.id });
  if (kind === 'disk') return openVmCreateWizard({ diskImagePath: img.path });
  return openVmCreateWizard({ isoPath: img.path });
}

function showInFiles(img) {
  const folder = String(img.path).slice(0, String(img.path).lastIndexOf('/')) || '/';
  const w = /** @type {any} */ (window);
  if (typeof w.openFileManager === 'function') w.openFileManager(folder);
}

function deleteImg(img) {
  const held = holders(img);
  if (held.length) {
    showToast(
      t(
        'vmdi.rule',
        'A disc a machine still uses can’t be deleted. Take it out of the machine’s CD drive first: Devices on the machine’s page.'
      ),
      'warning'
    );
    return;
  }
  const name = shownName(img, st.catalog);
  const said = deleteWords(name, !!img.disk_image);
  showConfirmToast(
    said.title,
    t('viso.delete_q', 'Delete “{name}” from storage? This can’t be undone.', { name }),
    async () => {
      try {
        await api.delete(`/api/vms/isos?path=${encodeURIComponent(img.path)}`);
        showToast(said.done, 'info');
        await load();
        draw();
        document.getElementById('fm-refresh-btn')?.click();
      } catch (err) {
        showToast(said.failed(err.message || err.detail), 'error');
      }
    }
  );
}

function act(cmd, img) {
  if (!img) return;
  if (cmd === 'new') return startFrom(img);
  if (cmd === 'files') return showInFiles(img);
  if (cmd === 'delete') return deleteImg(img);
}

/** A file's sheet on a phone: New machine from it, Show in Files, Delete. */
function openSheet(img) {
  if (!img) return;
  const { modal, close } = openVmDialog({
    id: 'modal-vm-disc',
    title: shownName(img, st.catalog),
    body: sheetHtml(img, st.catalog, where()),
    sheet: true,
  });
  modal.addEventListener('click', (e) => {
    const btn = /** @type {HTMLElement | null} */ (
      /** @type {HTMLElement} */ (e.target).closest('.vmdi-sheet [data-di]')
    );
    if (!btn || btn.getAttribute('aria-disabled') === 'true') return;
    close();
    act(btn.dataset.di || '', img);
  });
}

/** "9 s", "3 min", "1 h 5 min". */
export function leftWords(seconds) {
  const s = Math.max(0, Math.round(Number(seconds) || 0));
  return s < 60 ? t('vmdi.secs', '{n} s', { n: s }) : uptimeWords(s);
}

/** Uploads one file into the installer folder, with its percent, speed and time left. */
export function upload(file) {
  if (!file) return;
  if (xhr) {
    showToast(t('vmdi.one_upload', 'One upload at a time: wait for this one, or cancel it.'), 'info');
    return;
  }
  st.upload = { name: file.name, size: file.size, pct: 0, speed: '', left: '' };
  st.tab = 'local';
  draw();
  const req = new XMLHttpRequest();
  xhr = req;
  let last = { at: Date.now(), loaded: 0 };
  req.upload.onprogress = (e) => {
    if (!e.lengthComputable || !st.upload) return;
    st.upload.pct = (e.loaded / e.total) * 100;
    const now = Date.now();
    const dt = (now - last.at) / 1000;
    if (dt >= 0.5) {
      const rate = (e.loaded - last.loaded) / dt;
      st.upload.speed = String(Math.round(rate / (1024 * 1024)));
      st.upload.left = rate > 0 ? leftWords((e.total - e.loaded) / rate) : '';
      last = { at: now, loaded: e.loaded };
    }
    drawUpload();
  };
  const end = async (ok, error = '') => {
    xhr = null;
    st.upload = null;
    if (ok) showToast(t('vmdi.up_done', '“{name}” was uploaded.', { name: file.name }), 'success');
    else if (error) showToast(t('toast.upload_failed', 'Upload failed: {errDetail}', { errDetail: error }), 'error');
    await load();
    draw();
    document.getElementById('fm-refresh-btn')?.click();
  };
  req.onload = () => {
    if (req.status >= 200 && req.status < 300) return void end(true);
    let detail;
    try {
      detail = JSON.parse(req.responseText)?.detail || '';
    } catch (_) {
      detail = '';
    }
    end(false, detail || String(req.status));
  };
  req.onerror = () => end(false, t('ui.network_error', 'Network error'));
  req.onabort = () => end(false);
  req.open('POST', '/api/vms/isos/upload');
  req.setRequestHeader('x-filename', file.name);
  for (const [name, value] of Object.entries(pageHeaders())) req.setRequestHeader(name, value);
  req.withCredentials = true;
  req.send(file);
}

/** Starts a catalog download, then follows it. */
async function download(id) {
  try {
    const res = await api.post(`/api/vms/catalog/${encodeURIComponent(id)}/download`);
    if (res?.status === 'already_present') await load();
    else st.tasks = [...st.tasks, { task_id: res?.task_id, catalog_id: id, status: 'downloading', progress_pct: 0 }];
  } catch (err) {
    showToast(
      t('toast.failed_to_initiate_download', 'Failed to initiate download: {error}', {
        error: err.message || err.detail,
      }),
      'error'
    );
  }
  drawCatalog();
  follow();
}

async function cancelDownload(taskId) {
  if (!taskId) return;
  await api.delete(`/api/vms/catalog/tasks/${encodeURIComponent(taskId)}`).catch(() => null);
  await tick();
}

/** One look at the downloads: a finished one reads the files again. */
async function tick() {
  const el = root();
  if (!el || el.hidden) return stopFollowing();
  const before = new Set(st.tasks.filter((x) => x.status === 'downloading').map((x) => x.task_id));
  const tasks = await api.get('/api/vms/catalog/tasks').catch(() => null);
  if (!Array.isArray(tasks)) return;
  st.tasks = tasks;
  const done = tasks.filter((x) => before.has(x.task_id) && x.status === 'completed');
  for (const x of done)
    showToast(t('vmdi.dl_done', '{name} is on this Kiboto.', { name: x.name || x.catalog_id }), 'success');
  if (done.length) {
    await load();
    draw();
  } else drawCatalog();
  if (!tasks.some((x) => x.status === 'downloading' || x.status === 'cancelling')) stopFollowing();
}

function follow() {
  if (!poll) poll = setInterval(tick, 1000);
}

function stopFollowing() {
  if (poll) clearInterval(poll);
  poll = null;
}

function onClick(e) {
  const target = /** @type {HTMLElement} */ (e.target);
  const tab = /** @type {HTMLElement | null} */ (target.closest('[data-di-tab]'));
  if (tab) {
    st.tab = tab.dataset.diTab || 'local';
    root()?.querySelector('.vmdi-cols')?.setAttribute('data-tab', st.tab);
    root()
      ?.querySelectorAll('[data-di-tab]')
      .forEach((b) => b.setAttribute('aria-selected', String(b === tab)));
    return;
  }
  const shelf = /** @type {HTMLElement | null} */ (target.closest('[data-di-shelf]'));
  if (shelf) {
    st.shelf = shelf.dataset.diShelf || 'all';
    return drawShelf();
  }
  const btn = /** @type {HTMLElement | null} */ (target.closest('[data-di]'));
  const what = btn?.dataset.di || '';
  const path = /** @type {HTMLElement | null} */ (btn?.closest('[data-disc]'))?.dataset.disc || '';
  const entry = /** @type {HTMLElement | null} */ (btn?.closest('[data-entry]'))?.dataset.entry || '';
  if (what === 'back') return closeDiscsPage();
  if (what === 'upload' || what === 'choose')
    return /** @type {HTMLElement | null} */ (root()?.querySelector('[data-di="file"]'))?.click();
  if (what === 'cancel-up') return xhr?.abort();
  if (what === 'download') return void download(entry);
  if (what === 'cancel-dl') return void cancelDownload(btn?.dataset.task || '');
  if (what === 'sheet') return openSheet(find(path));
  if (what === 'new') return act('new', find(path));
}

function bind(el) {
  if (el.dataset.bound) return;
  el.dataset.bound = '1';
  el.addEventListener('click', onClick);
  el.addEventListener('input', (e) => {
    const box = /** @type {HTMLInputElement} */ (e.target);
    if (box.dataset.di === 'cat-search') {
      st.catQuery = box.value;
      if (_catSearchTimer !== null) {
        clearTimeout(_catSearchTimer);
        _catSearchTimer = null;
      }
      if (!box.value) return drawShelf();
      _catSearchTimer = setTimeout(() => {
        _catSearchTimer = null;
        drawShelf(); // the field keeps its focus: only the entries are drawn again
      }, 100);
      return;
    }
    if (box.dataset.di !== 'search') return;
    st.query = box.value;
    if (_localSearchTimer !== null) {
      clearTimeout(_localSearchTimer);
      _localSearchTimer = null;
    }
    if (!box.value) return draw();
    _localSearchTimer = setTimeout(() => {
      _localSearchTimer = null;
      draw();
    }, 100);
  });
  el.addEventListener('change', (e) => {
    const input = /** @type {HTMLInputElement} */ (e.target);
    if (input.dataset.di === 'file' && input.files?.[0]) upload(input.files[0]);
  });
  el.addEventListener('dragover', (e) => {
    const zone = /** @type {HTMLElement} */ (e.target).closest?.('[data-di="drop"]');
    if (!zone) return;
    e.preventDefault();
    zone.classList.add('is-over');
  });
  el.addEventListener('dragleave', (e) =>
    /** @type {HTMLElement} */ (e.target).closest?.('[data-di="drop"]')?.classList.remove('is-over')
  );
  el.addEventListener('drop', (e) => {
    const zone = /** @type {HTMLElement} */ (e.target).closest?.('[data-di="drop"]');
    if (!zone) return;
    e.preventDefault();
    zone.classList.remove('is-over');
    upload(e.dataTransfer?.files?.[0]);
  });
}

/**
 * The page's Back, or its title where a phone hides that Back (the phone's own Back goes there).
 * @param {HTMLElement} el
 */
function focusTop(el) {
  const back = /** @type {HTMLElement | null} */ (el.querySelector('[data-di="back"]'));
  const shown =
    back && (typeof back.checkVisibility !== 'function' || back.checkVisibility({ visibilityProperty: true }));
  /** @type {HTMLElement | null} */ (shown ? back : el.querySelector('#vmdi-title'))?.focus();
}

/**
 * Opens Disc images in the VM window. `tab` is the list a phone shows first ("local" or "catalog").
 * @param {string} [tab]
 */
/** @type {ReturnType<typeof setTimeout> | null} */
let _catSearchTimer = null;
/** @type {ReturnType<typeof setTimeout> | null} */
let _localSearchTimer = null;

function clearDiscsSearchTimers() {
  if (_catSearchTimer !== null) {
    clearTimeout(_catSearchTimer);
    _catSearchTimer = null;
  }
  if (_localSearchTimer !== null) {
    clearTimeout(_localSearchTimer);
    _localSearchTimer = null;
  }
}

export async function openDiscsPage(tab = 'local') {
  clearDiscsSearchTimers();
  const win = document.getElementById('vm-manager-window');
  if (win && win.style.display === 'none') /** @type {any} */ (window).openVmManager?.();
  const el = root();
  if (!el) return null;
  closeMachinePage();
  hideOtherPages('vm-discs');
  st.tab = tab === 'catalog' ? 'catalog' : 'local';
  Object.assign(st, { query: '', shelf: 'all', catQuery: '' });
  el.hidden = false;
  setLibraryHidden(true);
  bind(el);
  draw();
  focusTop(el);
  await load();
  draw();
  focusTop(el);
  if (
    document.body?.classList.contains('phone-shell') &&
    !el.hidden &&
    win &&
    !win.hidden &&
    !win.classList.contains('window-minimized') &&
    win.style.display !== 'none'
  ) {
    /** @type {any} */ (window).kibotoPhoneShell?.setHeader?.({
      pageId: 'vm-manager-window',
      title: t('vmcv.discs', 'Disc images'),
      backLabel: t('vmcv.title', 'Machines'),
      onBack: () => closeDiscsPage(),
    });
  }
  if (st.tasks.some((x) => x.status === 'downloading')) follow();
  return el;
}

/** The older name the Dock and Start use. */
export const openIsoManagerModal = openDiscsPage;

/** Back to the machines. */
export function closeDiscsPage() {
  clearDiscsSearchTimers();
  stopFollowing();
  if (document.body?.classList.contains('phone-shell')) {
    /** @type {any} */ (window).kibotoPhoneShell?.clearHeader?.('vm-manager-window');
  }
  const el = root();
  if (el) {
    el.hidden = true;
    el.innerHTML = '';
  }
  setLibraryHidden(false);
  /** @type {HTMLElement | null} */ (document.getElementById('btn-vm-discs'))?.focus();
}

/** For tests: the page's state back to empty. */
export function resetDiscs() {
  clearDiscsSearchTimers();
  Object.assign(st, {
    list: [],
    catalog: [],
    tasks: [],
    query: '',
    tab: 'local',
    shelf: 'all',
    catQuery: '',
    upload: null,
    loaded: false,
  });
  xhr = null;
  stopFollowing();
}
