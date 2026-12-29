/**
 * Files' one list of actions (filesui-b). The right-click menu, a row's "···", the selection bar's
 * "⋯" and the phone's sheet all show this list, so they can't drift apart. It is short and stays
 * the same while open: a row of icons (Open, Download, Share, Rename, Delete), the main entries in
 * groups, and "More" for what is rare (checksum, Ask Kib, Bring photos home, iCloud...). Every entry
 * is known when the menu opens; none joins it afterwards. An action the server would refuse for the
 * person is not in it: nothing that changes the folder where they may only read, no link where they
 * may not write or for kids and guests.
 */
import { t } from '../i18n.js';
import { html, raw } from '../html.js';
import { fileAppActions } from './fm-file-apps.js';

/**
 * @typedef {{ act: string, icon: string, label: string, key?: string, danger?: boolean, checked?: boolean }} MenuEntry
 * @typedef {{ icons: MenuEntry[], main: MenuEntry[][], more: MenuEntry[] }} MenuList
 * @typedef {{
 *   item?: any, count?: number, mayWrite?: boolean, links?: boolean, inBin?: boolean, inImage?: boolean,
 *   canTab?: boolean, canMany?: boolean, canIndex?: boolean, canSync?: boolean, canEdit?: boolean, canApps?: boolean,
 *   canTerminal?: boolean, canKib?: boolean,
 *   user?: any, favorite?: boolean, compact?: boolean, disc?: boolean, mod?: string,
 * }} MenuContext
 */

const ZIP_RE = /\.(zip|tar|tar\.gz|tgz)$/i;
const EDITABLE_RE =
  /(\.(md|markdown|mdx|txt|text|log|json|jsonc|yaml|yml|toml|ini|cfg|conf|env|properties|sh|bash|zsh|fish|py|js|mjs|cjs|jsx|ts|mts|tsx|css|scss|html|htm|xml|svg|sql|csv|tsv|dockerfile|service|timer|socket|mount|caddyfile)|^(dockerfile|makefile|caddyfile|\.env(\..*)?|\.gitignore|\.dockerignore|\.editorconfig))$/i;

/** @param {string} act @param {string} icon @param {string} label @param {Partial<MenuEntry>} [more] */
function entry(act, icon, label, more = {}) {
  return /** @type {MenuEntry} */ ({ act, icon, label, ...more });
}

/** Drops the entries that don't apply (false, null) and the groups left empty. */
function keep(groups) {
  return groups.map((g) => g.filter(Boolean)).filter((g) => g.length);
}

/** Inside a disc image: open, download and copy out; nothing that changes it (ADR 0022). */
function imageList(item, count, mod) {
  const file = item && !item.is_dir;
  return {
    icons: [
      item?.is_dir ? entry('open', '📂', t('fm.ctx_open', 'Open'), { key: t('fm.kbd_enter', 'Enter') }) : null,
      file ? entry('preview', '👁️', t('fmiso.open_file', 'Open in a new tab')) : null,
      file ? entry('image-download', '⬇️', t('fmiso.download', 'Download')) : null,
    ].filter(Boolean),
    main: keep([
      [count > 0 && entry('copy', '📋', t('fmiso.copy', 'Copy (paste in a folder to copy out)'), { key: `${mod}+C` })],
    ]),
    more: [],
  };
}

/** A deleted item: put it back, see its details, or delete it for good. */
function binList(count) {
  return {
    icons: [
      entry('restore', '↩️', t('fm.restore', 'Restore')),
      entry('trash', '🗑️', t('fm.delete_for_good', 'Delete for good'), { danger: true }),
    ],
    main: keep([
      [count === 1 && entry('info', 'ℹ️', t('fmdet.open', 'Details'), { key: t('fmprop.kbd', 'Alt+Enter') })],
    ]),
    more: [],
  };
}

/** The menu on empty space in a folder (its sort rows are added by the desktop menu). */
function folderList(c) {
  const may = c.mayWrite !== false;
  return {
    icons: [],
    main: keep([
      [
        entry('new-window', '🪟', t('fm.ctx_new_window', 'Open in a new window')),
        c.canTab && entry('new-tab', '🗂', t('fmtab.ctx_new_tab', 'Open in a new tab')),
        entry('info-here', 'ℹ️', t('fmdet.here', 'Details of this folder')),
      ],
      [may && entry('paste', '📥', t('fm.ctx_paste', 'Paste'), { key: `${c.mod}+V` })],
      [
        entry(
          'fav-toggle-here',
          c.favorite ? '☆' : '⭐',
          c.favorite ? t('fmmenu.unpin_here', 'Unpin this folder') : t('fmmenu.pin_here', 'Pin this folder')
        ),
        may && !c.compact && entry('upload-folder', '📂', t('fmup.upload_folder', 'Upload a folder…')),
      ],
    ]),
    more: [
      c.canTerminal && entry('open-terminal', '💻', t('fmmenu.open_terminal', 'Open in Terminal here')),
      c.canKib && entry('ask-kib-here', '✨', t('fmmenu.ask_kib_folder', 'Ask Kib about this folder')),
      c.canSync && entry('sync-folder', '🔄', t('fmmenu.sync_folder', 'Sync this folder…')),
      c.canIndex && entry('text-index', '🔎', t('fmmenu.text_index', 'Text search for this folder…')),
    ].filter(Boolean),
  };
}

/** The icon row: Open, Download, Share, Rename and Delete, as far as they apply. */
function iconRow(c, one, item) {
  const may = c.mayWrite !== false;
  const count = c.count || 0;
  return [
    one && item.is_dir && entry('open', '📂', t('fm.ctx_open', 'Open'), { key: t('fm.kbd_enter', 'Enter') }),
    one && !item.is_dir && entry('preview', '👁️', t('fmmenu.open', 'Open'), { key: t('fm.kbd_space', 'Space') }),
    count > 0 && entry('download', '⬇️', t('fm.download', 'Download')),
    one && c.links && may && entry('share', '🔗', t('fmmenu.share', 'Share…')),
    one && may && entry('rename', '✏️', t('fm.ctx_rename', 'Rename'), { key: 'F2' }),
    count > 1 && may && c.canMany && entry('rename-many', '✏️', t('fmren.ctx', 'Rename several…'), { key: 'F2' }),
    count > 0 &&
      may &&
      entry('trash', '🗑️', t('fmmenu.to_bin', 'Move to Trash'), { key: t('fm.kbd_delete', 'Delete'), danger: true }),
  ].filter(Boolean);
}

/**
 * The actions for what a menu was opened on.
 * @param {MenuContext} c
 * @returns {MenuList}
 */
export function actionList(c) {
  const item = c.item || null;
  const count = c.count || 0;
  const mod = c.mod || 'Ctrl';
  if (c.inImage) return imageList(item, count, mod);
  if (c.inBin && item) return binList(count);
  if (!item) return folderList({ ...c, mod });
  const may = c.mayWrite !== false;
  const one = count === 1;
  const dir = Boolean(item.is_dir);
  const name = String(item.name || '');
  return {
    icons: iconRow(c, one, item),
    main: keep([
      [
        ...(one && !dir && c.canApps !== false
          ? fileAppActions(name, c.user).map((a) => entry(a.act, a.icon, a.label))
          : []),
        one &&
          !dir &&
          c.canEdit !== false &&
          EDITABLE_RE.test(name) &&
          entry('open-editor', '📝', t('fmmenu.open_editor', 'Open in Editor')),
        one && !dir && c.disc && entry('open-image', '💿', t('fmiso.open_folder', 'Open as folder')),
        dir && entry('new-window', '🪟', t('fm.ctx_new_window', 'Open in a new window')),
        dir && c.canTab && entry('new-tab', '🗂', t('fmtab.ctx_new_tab', 'Open in a new tab')),
        item._found && entry('show-in-folder', '📂', t('fmsrch.show_in_folder', 'Show in its folder')),
        one && entry('info', 'ℹ️', t('fmdet.open', 'Details'), { key: t('fmprop.kbd', 'Alt+Enter') }),
      ],
      [
        may && entry('cut', '✂️', t('fm.ctx_cut', 'Cut'), { key: `${mod}+X` }),
        entry('copy', '📋', t('fm.ctx_copy', 'Copy'), { key: `${mod}+C` }),
        may && entry('paste', '📥', t('fm.ctx_paste', 'Paste'), { key: `${mod}+V` }),
        may && entry('duplicate', '📄', t('fm.ctx_duplicate', 'Duplicate'), { key: `${mod}+D` }),
        may && entry('move-to', '📦', t('fm.move_to', 'Move to…')),
        entry('copy-to', '📋', t('fmmenu.copy_to', 'Copy to…')),
      ],
      [
        may && entry('archive-create', '🗜️', t('fmmenu.zip', 'Make a .zip')),
        one && may && ZIP_RE.test(name) && entry('archive-extract', '📦', t('fm.ctx_unzip', 'Extract here')),
        one && entry('label', '🏷️', t('fm.ctx_label', 'Label…')),
        one &&
          dir &&
          entry(
            'fav-toggle',
            c.favorite ? '☆' : '⭐',
            c.favorite ? t('fmmenu.unpin', 'Unpin') : t('fmmenu.pin', 'Pin to the sidebar')
          ),
      ],
    ]),
    more: [
      one && entry('versions', '🕘', t('fm.versions_menu', 'Earlier versions…')),
      one && !dir && entry('checksum', '🛡️', t('fmmenu.checksum', 'Checksum (SHA-256)')),
      one &&
        entry(
          'ask-kib',
          '✨',
          dir ? t('fmmenu.ask_kib_folder', 'Ask Kib about this folder') : t('fm.ask_kib', 'Ask Kib about this')
        ),
      one && dir && c.canTerminal && entry('open-terminal', '💻', t('fmmenu.open_terminal', 'Open in Terminal here')),
      one &&
        (dir || /\.zip$/i.test(name)) &&
        entry('photo-import', '🏠', t('fm.ctx_photo_import', 'Bring photos home…')),
      one && dir && entry('icloud-photos', '☁️', t('fm.ctx_icloud_photos', 'Download from iCloud photos…')),
      one && dir && c.links && may && entry('ask-files', '📥', t('fmshr.ask_ctx', 'Ask for files…')),
      one && dir && c.canSync && entry('sync-folder', '🔄', t('fmmenu.sync_folder', 'Sync this folder…')),
      one && dir && c.canIndex && entry('text-index', '🔎', t('fmmenu.text_index', 'Text search for this folder…')),
    ].filter(Boolean),
  };
}

/** Every entry of a list in its order, for a phone's sheet: the icon row first, then More's. */
export function flatList(list) {
  return [...list.icons, ...list.main.flat(), ...list.more];
}

/** One entry of the desktop menu as markup: its icon, its name and its key. */
export function entryHtml(e, iconOnly = false) {
  const cls = `fm-ctx-item${iconOnly ? ' fm-ctx-icon' : ''}${e.danger ? ' text-danger' : ''}`;
  if (iconOnly)
    return html`<div class="${cls}" data-act="${e.act}" role="menuitem" tabindex="-1" title="${e.label}" aria-label="${e.label}"><span aria-hidden="true">${e.icon}</span></div>`;
  const key = e.key ? html` <span class="fm-ctx-key" aria-hidden="true">${e.key}</span>` : '';
  return html`<div class="${cls}" data-act="${e.act}" role="menuitem" tabindex="-1"><span aria-hidden="true">${e.icon}</span> ${e.label}${key}</div>`;
}

/**
 * The desktop menu's markup: the icon row, the groups, `extra` (the sort rows on empty space) and
 * "More", whose entries are in the menu from the start and shown when it is opened.
 * @param {MenuList} list
 * @param {string} [extra] trusted markup put after the groups
 */
export function menuHtml(list, extra = '') {
  const line = raw('<div class="fm-ctx-divider" role="separator"></div>');
  const parts = [];
  if (list.icons.length)
    parts.push(
      html`<div class="fm-ctx-icons" role="group" aria-label="${t('fmmenu.quick', 'Quick actions')}" data-i18n-aria-label="fmmenu.quick">${list.icons.map((e) => entryHtml(e, true))}</div>`
    );
  for (const g of list.main)
    parts.push(html`<div class="fm-ctx-group" role="group">${g.map((e) => entryHtml(e))}</div>`);
  if (extra) parts.push(raw(extra));
  if (list.more.length) {
    const more = t('fm.m_more', 'More');
    parts.push(
      html`<div class="fm-ctx-group fm-ctx-more-box" role="group"><div class="fm-ctx-item fm-ctx-more-toggle" data-act="more-toggle" role="menuitem" tabindex="-1" aria-expanded="false"><span aria-hidden="true">⋯</span> ${more}<span class="fm-ctx-key" aria-hidden="true">›</span></div><div class="fm-ctx-more" hidden>${list.more.map((e) => entryHtml(e))}</div></div>`
    );
  }
  return parts.map(String).join(String(line));
}
