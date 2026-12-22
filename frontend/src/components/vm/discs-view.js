/**
 * Disc images as their boards (VMDiscs, VMDiscsPhone): the markup only. Each file on the NAS with
 * its kind in words, its size and date, the machines that use it and New machine; the official
 * downloads beside them with a plain note, their size and Download, the progress with Cancel,
 * "On this NAS", or "Try again" after a failed check. iso-manager.js owns the state and the clicks.
 */
import { html, raw } from '../../html.js';
import { t } from '../../i18n.js';
import { formatBytes, formatDate } from '../../format.js';
import { osHue, osLetter } from './card.js';
import { menuHtml } from './menu.js';
import { onShelf, shelfChipsHtml, shelfOf } from './catalog-shelves.js';

const DISK_RE = /\.(qcow2|vmdk|vhdx?|vdi|raw)$/i;
const COPY_RE = /\.(ova|ovf)$/i;

/** The catalog entry a file is, by the name it is kept under. */
export function entryOf(img, catalog) {
  const name = String(img?.name || '').toLowerCase();
  return (
    (catalog || []).find((e) => {
      const file = String(e?.filename || '').toLowerCase();
      return file && (name === file || name === file.replace(/\.(xz|gz|bz2|zip)$/, ''));
    }) || null
  );
}

/**
 * What a file is: "installer" (a disc to install from), "drivers" (the Windows driver disc),
 * "disk" (a ready-made disk), "cloud" (a cloud image), or "copy" (a machine exported from here or
 * brought from elsewhere).
 */
export function discKind(img, catalog = []) {
  const name = String(img?.name || '');
  const e = entryOf(img, catalog);
  if (e?.kind === 'drivers' || e?.id === 'virtio-win' || /virtio-win/i.test(name)) return 'drivers';
  if (e?.kind === 'cloud') return 'cloud';
  if (COPY_RE.test(name) || /\/exports\//.test(String(img?.path || ''))) return 'copy';
  if (e?.kind === 'disk' || img?.disk_image || DISK_RE.test(name)) return 'disk';
  return 'installer';
}

/** A kind in words. */
export function kindWords(kind) {
  return (
    {
      drivers: t('vmdi.k_drivers', 'VirtIO drivers'),
      disk: t('vmdi.k_disk', 'Ready-made disk'),
      cloud: t('vmdi.k_disk', 'Ready-made disk'),
      copy: t('vmdi.k_copy', 'Machine copy'),
    }[kind] || t('vmdi.k_installer', 'Installer disc')
  );
}

/** How one machine uses a file, in words. */
function useWords(u) {
  if (u.how === 'cd') return t('vmdi.in_cd', '{name}, in its CD drive', { name: u.name });
  if (u.how === 'drivers') return t('vmdi.in_cd2', '{name}, second CD drive', { name: u.name });
  return t('vmdi.a_copy', '{name} (a copy)', { name: u.name });
}

/** "Windows 11, in its CD drive", "… and 2 more", or "Nothing yet". */
export function usedWords(usedBy) {
  const list = Array.isArray(usedBy) ? usedBy : [];
  if (!list.length) return t('vmdi.nothing', 'Nothing yet');
  const first = useWords(list[0]);
  return list.length > 1 ? `${first} ${t('vbp.top_more', 'and {n} more', { n: list.length - 1 })}` : first;
}

/** The names of the machines with the file in a CD drive (it can't be deleted then). */
export const holders = (img) =>
  (Array.isArray(img?.used_by) ? img.used_by : []).filter((u) => u.how !== 'copy').map((u) => u.name);

/** A file's shown name: the catalog's name for a file from it, else the file's own. */
export const shownName = (img, catalog) => entryOf(img, catalog)?.name || String(img?.name || '');

const sizeOf = (img) => (img?.size_bytes ? formatBytes(img.size_bytes) : String(img?.size_formatted || ''));

/** "Installer disc · 5.4 GB · added Sat 28 Nov". */
export function discMeta(img, catalog) {
  const parts = [kindWords(discKind(img, catalog)), sizeOf(img)];
  const at = Number(img?.mtime) * 1000;
  if (at)
    parts.push(
      t('vmdi.added', 'added {date}', {
        date: formatDate(at, { weekday: 'short', day: 'numeric', month: 'short' }, ''),
      })
    );
  return parts.filter(Boolean).join(' · ');
}

const ICONS = {
  disc: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z M12 9.5a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5z',
  disk: 'M4 5h16v11H4z M8 20h8 M12 16v4',
  upload: 'M12 16V5 M7 10l5-5 5 5 M5 19h14',
  back: 'M15 18l-6-6 6-6',
  search: 'M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14z M20 20l-4-4',
  info: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z M12 11v5 M12 8h0',
  folder: 'M3 6h6l2 2h10v11H3z',
  trash: 'M4 7h16 M9 7V4h6v3 M6 7l1 13h10l1-13',
  plus: 'M12 5v14 M5 12h14',
};
export const icon = (k, size = 18) =>
  raw(
    `<svg viewBox="0 0 24 24" width="${size}" height="${size}" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${ICONS[k]}"/></svg>`
  );

const DOTS = raw(
  '<svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="2"/><circle cx="12" cy="12" r="2"/><circle cx="19" cy="12" r="2"/></svg>'
);

/** The badge of a file: a disc, or a disk for the ready-made ones and copies. */
function badge(img, catalog) {
  const kind = discKind(img, catalog);
  const disc = kind === 'installer' || kind === 'drivers';
  return html`<span class="vmdi-ico" data-hue="${osHue({ name: shownName(img, catalog) })}" data-kind="${disc ? 'disc' : 'disk'}">${icon(disc ? 'disc' : 'disk', 20)}</span>`;
}

/** True when a file can start a new machine from this page (a driver disc can't). */
export const canStart = (img, catalog) => discKind(img, catalog) !== 'drivers';

/** The "…" of a file: Show in Files and Delete (held while a machine has it in a CD drive). */
export function rowMenuItems(img) {
  const held = holders(img);
  return [
    { cmd: 'files', label: t('vapp.show_in_files', 'Show in Files') },
    {
      cmd: 'delete',
      label: t('vm.delete', 'Delete'),
      danger: true,
      disabled: held.length > 0,
      hint: held.length ? t('vmdi.held', 'In {name}’s CD drive', { name: held[0] }) : '',
    },
  ];
}

/** One file of "On this NAS" (desktop row; the phone shows the same markup as a card). */
export function discRowHtml(img, catalog, manage, i) {
  const used = Array.isArray(img.used_by) && img.used_by.length;
  const name = shownName(img, catalog);
  return html`<li class="vmdi-row" data-disc="${img.path}">
    ${badge(img, catalog)}
    <div class="vmdi-main">
      <strong class="vmdi-name">${name}</strong>
      <span class="vmdi-meta">${discMeta(img, catalog)}</span>
      <span class="vmdi-used-phone">${used ? t('vmdi.used_by_one', 'Used by {name}', { name: img.used_by[0].name }) : t('vmdi.not_used', 'Not used yet')}</span>
    </div>
    <div class="vmdi-used">
      <span>${t('vmdi.used_by', 'Used by')}</span>
      <strong>${usedWords(img.used_by)}</strong>
    </div>
    <span class="vmdi-new">${manage && canStart(img, catalog) ? html`<button type="button" class="btn-pill-toggle is-small" data-di="new">${t('vmcv.new', 'New machine')}</button>` : ''}</span>
    ${
      manage
        ? html`<span class="vmdi-more">${menuHtml({ id: `vmdi-menu-${i}`, label: DOTS, icon: true, items: rowMenuItems(img), aria: t('vmdi.more', 'More for {name}', { name }) })}</span>
          <button type="button" class="btn-pill-toggle is-small is-icon vmdi-more-phone" data-di="sheet" aria-label="${t('vmdi.more', 'More for {name}', { name })}">${DOTS}</button>`
        : ''
    }
  </li>`;
}

/** The upload under way: its name, a bar, the percent, speed and time left, and Cancel. */
export function uploadHtml(up) {
  if (!up) return '';
  const pct = Math.max(0, Math.min(100, Math.round(up.pct || 0)));
  const parts = [t('vmdi.uploading', 'Uploading {pct}%', { pct })];
  if (up.speed) parts.push(`${up.speed} MB/s`);
  if (up.left) parts.push(t('vmdi.left', '{time} left', { time: up.left }));
  return html`<li class="vmdi-row is-upload" data-upload>
    <span class="vmdi-ico" data-kind="disc">${icon('disc', 20)}</span>
    <div class="vmdi-main">
      <strong class="vmdi-name">${up.name}</strong>
      <span class="vmdi-meta">${kindWords(discKind({ name: up.name }))}${up.size ? ` · ${formatBytes(up.size)}` : ''}</span>
    </div>
    <div class="vmdi-up">
      <progress class="vmdi-bar" max="100" value="${pct}" aria-label="${up.name}"></progress>
      <span class="vmdi-up-words" role="status">${parts.join(' · ')}</span>
    </div>
    <button type="button" class="btn-pill-toggle is-small vmdi-cancel" data-di="cancel-up">${t('common.cancel', 'Cancel')}</button>
    <p class="vmdi-keep">${t('vmdi.keep_open', 'Keep this page open until it is done.')}</p>
  </li>`;
}

/** A catalog entry's state: its download task, and whether its file is here. */
export function entryState(e, task) {
  if (task?.status === 'downloading' || task?.status === 'cancelling') return 'downloading';
  if (task?.status === 'checksum_mismatch' || task?.status === 'failed') return 'failed';
  if (e?.downloaded) return 'here';
  return 'get';
}

function entryNote(e, task, state) {
  if (state === 'downloading') {
    const speed = task?.speed_mb_s ? ` · ${task.speed_mb_s} MB/s` : '';
    return html`<span class="vmdi-meta">${t('ui.downloading', 'Downloading…')}${speed}</span>`;
  }
  if (state === 'failed')
    return html`<span class="vmdi-meta is-crit">${
      task?.status === 'checksum_mismatch'
        ? t('vmdi.no_match', 'Did not match the original. Not kept.')
        : t('viso.failed', 'Failed: {error}', { error: task?.error || '' })
    }</span>`;
  return html`<span class="vmdi-meta">${e.description || ''}</span>`;
}

function entryAction(e, task, state, manage) {
  if (state === 'here') return html`<span class="vmdi-here">${t('viso.in_storage', 'On this Kiboto')}</span>`;
  if (!manage) return '';
  if (state === 'downloading') {
    const pct = Math.max(0, Math.min(100, Math.round(task?.progress_pct || 0)));
    return html`<button type="button" class="btn-pill-toggle is-small vmdi-dl is-going" data-di="cancel-dl" data-task="${task?.task_id || ''}" data-pct="${pct}">${t('vmdi.dl_cancel', '{pct}% · Cancel', { pct })}</button>`;
  }
  if (e.guided_url)
    return html`<a class="btn-pill-toggle is-small vmdi-dl" href="${e.guided_url}" target="_blank" rel="noopener noreferrer">${t('vmdi.from_ms', 'From Microsoft')}</a>`;
  if (state === 'failed')
    return html`<button type="button" class="btn-pill-toggle is-small vmdi-dl" data-di="download">${t('vmdi.again', 'Try again')}</button>`;
  return html`<button type="button" class="btn-pill-toggle is-small vmdi-dl is-get" data-di="download">${t('viso.download', 'Download')}</button>`;
}

/** One entry of "Get one". */
export function catalogRowHtml(e, task, manage) {
  const state = entryState(e, task);
  const who = { name: e.distribution || e.name };
  return html`<li class="vmdi-get${state === 'failed' ? ' is-failed' : ''}" data-entry="${e.id}">
    <span class="vmx-os vmdi-letter" data-hue="${osHue(who)}" aria-hidden="true">${osLetter(who)}</span>
    <div class="vmdi-main">
      <strong class="vmdi-name">${e.name}</strong>
      ${entryNote(e, task, state)}
    </div>
    <span class="vmdi-size">${e.size_formatted || ''}</span>
    ${entryAction(e, task, state, manage)}
  </li>`;
}

/**
 * The catalog under its chosen shelf and its own search ("Get one"), with each entry's latest task.
 * @param {{ catalog: any[], tasks: any[], shelf?: string, catQuery?: string }} st
 */
export function shownCatalog(st) {
  const task = (e) => (st.tasks || []).filter((x) => x.catalog_id === e.id).at(-1) || null;
  return onShelf(st.catalog, st.shelf || 'all', st.catQuery || '').map((e) => ({ e, task: task(e) }));
}

/** The entries of "Get one" (the page draws them again alone while downloads run). */
export function catalogItemsHtml(st, manage) {
  return html`${shownCatalog(st).map(({ e, task }) => catalogRowHtml(e, task, manage))}`;
}

/** "Get one" when nothing matches: the person's own disc is the way on. */
export function catalogNoneHtml(st, manage) {
  return html`<div class="vmdi-cat-none" role="status" ${shownCatalog(st).length || !(st.catalog || []).length ? html`hidden` : ''}>
    <p><strong>${t('vmcat.none', 'No match.')}</strong> ${t('vmcat.none_own', 'You can also add your own disc image from a file.')}</p>
    ${manage ? html`<button type="button" class="btn-pill-toggle is-small" data-di="choose">${t('vmdi.choose', 'Choose a file…')}</button>` : ''}
  </div>`;
}

/** The search and the shelves at the top of "Get one". */
function catalogBarHtml(st) {
  const shelves = [...new Set((st.catalog || []).map(shelfOf))];
  return html`<div class="vmdi-catbar">
    <label class="vmx-search vmdi-cat-search">${icon('search', 15)}<input type="search" data-di="cat-search" value="${st.catQuery || ''}" placeholder="${t('vmcat.search', 'Search systems, like Mint or Omarchy')}" aria-label="${t('vmcat.search_label', 'Search the official downloads')}" data-i18n-aria-label="vmcat.search_label" autocomplete="off" /></label>
    ${shelfChipsHtml(shelves, st.shelf || 'all', 'data-di-shelf')}
  </div>`;
}

/**
 * The whole page. The search at the top finds files on this NAS; "Get one" has its own search and
 * shelves for the official downloads.
 * @param {{ list: any[], catalog: any[], tasks: any[], query: string, tab: string, upload: any,
 *   where: string, manage: boolean, loaded: boolean, shelf?: string, catQuery?: string }} st
 */
export function pageHtml(st) {
  const q = String(st.query || '').toLowerCase();
  const hit = (name) => !q || String(name).toLowerCase().includes(q);
  const list = [...(st.list || [])]
    .sort((a, b) => (Number(b.mtime) || 0) - (Number(a.mtime) || 0))
    .filter((img) => hit(`${img.name} ${shownName(img, st.catalog)}`));
  const total = (st.list || []).reduce((n, i) => n + (Number(i.size_bytes) || 0), 0);
  return html`<div class="vmdi-top">
      <button type="button" class="btn-pill-toggle is-small vmset-back" data-di="back" aria-label="${t('vmhs.back', 'Back to Machines')}" data-i18n-aria-label="vmhs.back" title="${t('vmhs.back', 'Back to Machines')}" data-i18n-title="vmhs.back">${icon('back')}<span class="vmdi-back-word">${t('vmcv.title', 'Machines')}</span></button>
      <div class="vmdi-title">
        <h3 id="vmdi-title" tabindex="-1">${t('vmcv.discs', 'Disc images')}</h3>
        <p class="vmdi-sub">${t('vmdi.sub', 'Installers and ready-made disks for new machines')}<span class="vmdi-sub-more"> · ${t('vmdi.count', '{n} here, {size} · kept in {where}', { n: (st.list || []).length, size: formatBytes(total), where: st.where })}</span></p>
      </div>
      <label class="vmx-search vmdi-search">${icon('search', 15)}<input type="search" data-di="search" value="${st.query || ''}" placeholder="${t('vmdi.search', 'Search disc images')}" aria-label="${t('vmdi.search', 'Search disc images')}" data-i18n-aria-label="vmdi.search" /></label>
      ${st.manage ? html`<button type="button" class="btn-pill-toggle is-small is-primary vmdi-upload" data-di="upload" aria-label="${t('vmdi.upload', 'Upload')}" data-i18n-aria-label="vmdi.upload">${icon('upload', 16)}<span>${t('vmdi.upload', 'Upload')}</span></button>` : ''}
      <input type="file" class="vmdi-file" data-di="file" accept=".iso,.img" hidden />
    </div>
    <div class="vmdi-tabs" role="tablist">
      <button type="button" role="tab" class="vmdi-tab" data-di-tab="local" aria-controls="vmdi-local" aria-selected="${String(st.tab !== 'catalog')}">${t('viso.in_storage', 'On this Kiboto')} <span class="vmdi-n">${(st.list || []).length}</span></button>
      <button type="button" role="tab" class="vmdi-tab" data-di-tab="catalog" aria-controls="vmdi-get" aria-selected="${String(st.tab === 'catalog')}">${t('vmdi.get', 'Get one')}</button>
    </div>
    <div class="vmdi-cols" data-tab="${st.tab === 'catalog' ? 'catalog' : 'local'}">
      <section class="vmdi-col is-local" id="vmdi-local" aria-labelledby="vmdi-h-local">
        <h4 class="vmdi-h" id="vmdi-h-local">${t('viso.in_storage', 'On this Kiboto')} <span>${t('vmdi.newest', 'Newest first')}</span></h4>
        <ul class="vmdi-list">
          ${uploadHtml(st.upload)}
          ${list.map((img, i) => discRowHtml(img, st.catalog, st.manage, i))}
        </ul>
        ${!st.loaded ? html`<p class="vmx-muted">${t('common.loading', 'Loading…')}</p>` : !list.length && !st.upload ? html`<p class="vmx-muted">${t('vmdi.none', 'No disc images here yet.')}</p>` : ''}
        ${
          st.manage
            ? html`<div class="vmdi-drop" data-di="drop">
              <span class="vmdi-ico" data-kind="up">${icon('upload', 18)}</span>
              <div class="vmdi-main"><strong>${t('vmdi.drop', 'Drop disc images here to upload them')}</strong><span class="vmdi-meta">${t('viso.types', '.iso and .img files up to 50 GB')}</span></div>
              <button type="button" class="btn-pill-toggle is-small" data-di="choose">${t('vmdi.choose', 'Choose a file…')}</button>
            </div>`
            : ''
        }
        <p class="vmdi-rule">${icon('info', 16)}<span>${t('vmdi.rule', 'A disc a machine still uses can’t be deleted. Take it out of the machine’s CD drive first: Devices on the machine’s page.')}</span></p>
      </section>
      <section class="vmdi-col is-catalog" id="vmdi-get" aria-labelledby="vmdi-h-get">
        <h4 class="vmdi-h" id="vmdi-h-get">${t('vmdi.get', 'Get one')} <span>${t('vmdi.get_sub', 'Official downloads, checked after they arrive')}</span></h4>
        ${catalogBarHtml(st)}
        <ul class="vmdi-list">${catalogItemsHtml(st, st.manage)}</ul>
        ${catalogNoneHtml(st, st.manage)}
      </section>
    </div>`;
}

/** The phone's sheet for one file: New machine from it, Show in Files, and Delete with what it frees. */
export function sheetHtml(img, catalog, where) {
  const held = holders(img);
  const used = Array.isArray(img.used_by) && img.used_by.length;
  const line = [
    kindWords(discKind(img, catalog)),
    sizeOf(img),
    used ? usedWords(img.used_by) : t('vmdi.no_use', 'no machine uses it'),
  ];
  return html`<div class="vmdi-sheet">
    <div class="vmdi-sheet-head">${badge(img, catalog)}<span><strong>${shownName(img, catalog)}</strong><span class="vmdi-meta">${line.join(' · ')}</span></span></div>
    ${canStart(img, catalog) ? html`<button type="button" class="btn-pill-toggle is-primary vmdi-sheet-main" data-di="new">${icon('plus', 18)}<span>${t('vmdi.new_from', 'New machine from it')}</span></button>` : ''}
    <button type="button" class="vmsh-row" data-di="files">${icon('folder', 20)}<span><strong>${t('vapp.show_in_files', 'Show in Files')}</strong><span class="vmx-muted">${where}</span></span></button>
    <button type="button" class="vmsh-row is-danger" data-di="delete" ${held.length ? html`aria-disabled="true"` : ''}>${icon('trash', 20)}<span><strong>${t('vmdi.delete', 'Delete…')}</strong><span class="vmx-muted">${
      held.length
        ? t('vmdi.held', 'In {name}’s CD drive', { name: held[0] })
        : t('vmdi.frees', 'Frees {size}. Asks first.', { size: sizeOf(img) })
    }</span></span></button>
  </div>`;
}
