/**
 * Properties of a file or folder (FM phase 2), in place of the cramped details panel: its size (a
 * folder's from /api/fs/folder-sizes, on awake disks only, never woken), how many items it holds,
 * when it changed, where it lives, who can open it in plain words (people and groups, from share
 * access) and, for administrators, its Linux permissions.
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { formatDateTime, formatNumber } from '../format.js';
import { copyTextToClipboard } from '../utils.js';
import { formatBytes } from './fm-helpers.js';
import { kindWord } from './file-kind.js';
import { currentUser } from './fm-view-prefs.js';
import { openFmDialog, dlgButton, infoRow } from './fm-dialog.js';

const PENDING_MS = 2500;
const PENDING_TRIES = 8;

/** True for a person who looks after the server (the server says so with its scopes). */
export function isAdmin(user = currentUser()) {
  const scopes = (user && (user.scopes || user.user?.scopes)) || [];
  return scopes.includes('*') || scopes.includes('system:config') || scopes.includes('shares:manage');
}

/** The folder an item is in. */
export function parentOf(path) {
  const p = String(path || '').replace(/\/+$/, '');
  return p.slice(0, p.lastIndexOf('/')) || '/';
}

/** A folder's size as words, from one answer of /api/fs/folder-sizes. */
export function sizeWords(answer) {
  if (!answer) return t('fmprop.counting', 'Counting…');
  const items = t('fmprop.items', '{n, plural, one {# item} other {# items}}', { n: Number(answer.items) || 0 });
  if (answer.state === 'ok') return `${formatBytes(answer.bytes || 0)} · ${items}`;
  if (answer.state === 'too_big')
    return t('fmprop.at_least', 'At least {what}', { what: `${formatBytes(answer.bytes || 0)} · ${items}` });
  if (answer.state === 'asleep') return t('fmprop.asleep', "Its disk is asleep, so it wasn't counted.");
  if (answer.state === 'denied') return t('fmprop.denied', "You can't see everything inside, so it wasn't counted.");
  return t('fmprop.counting', 'Counting…');
}

/** The shared folder `path` is in: the one with the longest path that holds it. */
export function shareOf(shares, path) {
  const p = String(path || '');
  let best = null;
  for (const sh of shares || []) {
    const root = String(sh?.path || '').replace(/\/+$/, '');
    if (!root || !(p === root || p.startsWith(`${root}/`))) continue;
    if (!best || root.length > String(best.path).length) best = sh;
  }
  return best;
}

/** The groups' part, in words: "Group family can change it. Group guests can view it." */
export function groupWords(groups) {
  const said = [];
  for (const [name, level] of Object.entries(groups || {})) {
    if (level === 'write') said.push(t('fmprop.group_change', 'Group {name} can change it.', { name }));
    else if (level === 'read') said.push(t('fmprop.group_view', 'Group {name} can view it.', { name }));
  }
  return said.join(' ');
}

/** The Linux permissions in words: who may read, change, open. */
export function modeWords(human, owner, group) {
  const part = (bits) => {
    const can = [];
    if (bits[0] === 'r') can.push(t('fmprop.read', 'read'));
    if (bits[1] === 'w') can.push(t('fmprop.change', 'change'));
    return can.length ? can.join(' + ') : t('fmprop.nothing', 'nothing');
  };
  const m = String(human || '');
  if (m.length < 10) return '';
  return [
    t('fmprop.owner_may', 'Owner {name}: {what}', { name: owner || '?', what: part(m.slice(1, 4)) }),
    t('fmprop.group_may', 'Group {name}: {what}', { name: group || '?', what: part(m.slice(4, 7)) }),
    t('fmprop.others_may', 'Everyone else: {what}', { what: part(m.slice(7, 10)) }),
  ].join(' · ');
}

function section(title) {
  const box = document.createElement('section');
  box.className = 'fm-prop-section';
  const h = document.createElement('h4');
  h.className = 'fm-prop-title';
  h.textContent = title;
  box.append(h);
  return box;
}

function textNode(text, cls = '') {
  const p = document.createElement('p');
  p.className = cls || 'fm-prop-text';
  p.textContent = text;
  return p;
}

/** Asks for a folder's size until it is counted (or the dialog closed); fills `out`. */
async function folderSize(path, out, isOpen, tries = PENDING_TRIES) {
  let answer;
  try {
    const res = await api.post('/api/fs/folder-sizes', { paths: [path] });
    answer = res?.sizes?.[path] || null;
  } catch (err) {
    out.textContent = err?.message || String(err);
    return null;
  }
  if (!isOpen()) return answer;
  out.textContent = sizeWords(answer);
  if (answer?.state === 'pending' && tries > 1) {
    setTimeout(() => {
      if (isOpen()) folderSize(path, out, isOpen, tries - 1);
    }, PENDING_MS);
  }
  return answer;
}

/** Who can open it: everyone named for administrators, the person's own access for the rest. */
async function whoCanOpen(box, path, canWrite) {
  if (!isAdmin()) {
    box.append(
      textNode(
        canWrite === false
          ? t('fmprop.you_view', 'You can open and download it, but not change it.')
          : t('fmprop.you_change', 'You can open and change it.')
      ),
      textNode(t('fmprop.ask_admin', 'An administrator can see who else can open it.'), 'fm-prop-muted')
    );
    return;
  }
  const loading = textNode(t('common.loading', 'Loading…'), 'fm-prop-muted');
  box.append(loading);
  try {
    const [access, who] = await Promise.all([
      api.get('/api/storage/share-access'),
      api.get('/api/storage/share-access/who'),
    ]);
    const share = shareOf(access?.shares, path);
    loading.remove();
    if (!share) {
      box.append(textNode(t('fmprop.no_share', 'It is not in a shared folder: only administrators reach it here.')));
      return;
    }
    const { whoSentence } = await import('./share-who.js');
    const people = (who?.shares || []).find((s) => s.name === share.name)?.people || [];
    box.append(
      textNode(t('fmprop.in_share', 'In the shared folder {name}.', { name: share.name }), 'fm-prop-muted'),
      textNode(whoSentence(people, who?.host || ''))
    );
    const groups = groupWords(share.groups);
    if (groups) box.append(textNode(groups));
  } catch (err) {
    loading.textContent = t('fmprop.who_failed', "Who can open it couldn't be read: {error}", {
      error: err?.message || String(err),
    });
  }
}

/** The Linux permissions, for administrators; "Change" opens the editor in the details panel. */
async function linuxPart(box, item, onEdit) {
  try {
    const p = await api.get(`/api/fs/permissions?path=${encodeURIComponent(item.path)}`);
    box.append(
      infoRow(t('fmprop.mode', 'Mode'), `${p.mode_octal || ''} (${p.mode_human || ''})`),
      infoRow(t('fmprop.owned_by', 'Owner and group'), `${p.owner || '?'} : ${p.group || '?'}`),
      textNode(modeWords(p.mode_human, p.owner, p.group), 'fm-prop-muted')
    );
  } catch (err) {
    box.append(textNode(err?.message || String(err), 'fm-prop-muted'));
  }
  if (onEdit) {
    const edit = dlgButton(t('fm.i_edit_perms', 'Change permissions'), 'is-small');
    edit.addEventListener('click', onEdit);
    box.append(edit);
  }
}

/**
 * Opens the Properties of `item` ({path, name, is_dir, size, mtime}).
 * @param {any} item
 * @param {{ canWrite?: boolean | null, onShowFolder?: (dir: string, path: string) => void, onEditPermissions?: () => void }} [opts]
 */
export function openProperties(item, opts = {}) {
  if (!item || !item.path) return null;
  const dlg = openFmDialog({
    id: 'fm-properties',
    title: t('fmprop.title', 'Properties of {name}', { name: item.name }),
  });
  const general = section(t('fmprop.general', 'General'));
  const sizeOut = document.createElement('span');
  sizeOut.textContent = item.is_dir ? t('fmprop.counting', 'Counting…') : formatBytes(item.size || 0);
  if (!item.is_dir && Number(item.size) >= 1024) {
    sizeOut.textContent += ` (${t('fmprop.bytes', '{exact} bytes', { exact: formatNumber(Number(item.size)) })})`;
  }
  const where = document.createElement('span');
  where.className = 'fm-prop-where';
  const dir = parentOf(item.path);
  const open = dlgButton(dir, 'is-small is-ghost');
  open.title = t('fmprop.open_folder', 'Open the folder it is in');
  open.addEventListener('click', () => {
    dlg.close();
    opts.onShowFolder?.(dir, item.path);
  });
  const copy = dlgButton(t('fmprop.copy_path', 'Copy the path'), 'is-small');
  copy.addEventListener('click', () => copyTextToClipboard(item.path));
  where.append(open, copy);
  general.append(
    infoRow(t('fmprop.kind', 'Type'), item.is_dir ? t('fm.kind_folder', 'Folder') : kindWord(item)),
    infoRow(item.is_dir ? t('fmprop.size_inside', 'Size and contents') : t('fmprop.size', 'Size'), sizeOut),
    infoRow(t('fmprop.changed', 'Changed'), item.mtime ? formatDateTime(item.mtime) : '–'),
    infoRow(t('fmprop.where', 'Where it lives'), where)
  );
  const who = section(t('fmprop.who', 'Who can open it'));
  dlg.body.append(general, who);
  if (item.is_dir) folderSize(item.path, sizeOut, dlg.isOpen);
  whoCanOpen(who, item.path, opts.canWrite ?? null);
  if (isAdmin()) {
    const linux = section(t('fmprop.linux', 'Linux permissions'));
    dlg.body.append(linux);
    linuxPart(
      linux,
      item,
      opts.onEditPermissions
        ? () => {
            dlg.close();
            opts.onEditPermissions?.();
          }
        : null
    );
  }
  const done = dlgButton(t('btn.done', 'Done'), 'is-primary');
  done.addEventListener('click', dlg.close);
  dlg.actions.append(done);
  done.focus();
  return dlg;
}
