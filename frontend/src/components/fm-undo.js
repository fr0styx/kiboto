/**
 * Ctrl+Z in the File Explorer: undoes the last move, rename or delete made in any of its windows.
 * A delete is undone through the Recycle Bin item it made, a rename by renaming back, a move by
 * moving the items back to where they were. Only the last action is kept, as on a desktop.
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { renameBody } from './fm-helpers.js';
import { transferCenter } from './transfer-center.js';

/** @typedef {{ kind: 'rename', from: string, to: string }
 *   | { kind: 'delete', trashIds: string[] }
 *   | { kind: 'move', items: Array<{ from: string, to: string }> }
 *   | { kind: 'batch', token: string, dirs?: string[] }} UndoStep */

/** @type {UndoStep | null} */
let _last = null;

/** Remembers the action Ctrl+Z undoes next. */
export function rememberUndo(step) {
  _last = step;
}

/** The action Ctrl+Z would undo, or null. */
export function lastUndo() {
  return _last;
}

export function forgetUndo() {
  _last = null;
}

function parentOf(p) {
  return p.slice(0, p.lastIndexOf('/')) || '/';
}

function baseName(p) {
  return p.replace(/\/+$/, '').split('/').pop() || p;
}

/** What the person is told after an undo. */
function undoneText(step, count) {
  if (step.kind === 'rename') return t('fmw.undo_rename', 'Renamed back to “{name}”', { name: baseName(step.from) });
  if (step.kind === 'delete')
    return t('fmw.undo_delete', '{count, plural, one {Brought # item back} other {Brought # items back}}', { count });
  return t('fmw.undo_move', '{count, plural, one {Moving # item back} other {Moving # items back}}', { count });
}

/**
 * Undoes the remembered action. Returns { ok, text, dirs } (the folders that changed), or null
 * when there is nothing to undo.
 */
export async function undoLast() {
  const step = _last;
  if (!step) return null;
  _last = null;
  if (step.kind === 'rename') {
    await api.post('/api/fs/rename', renameBody(step.to, baseName(step.from)));
    return { ok: true, text: undoneText(step, 1), dirs: [parentOf(step.from)] };
  }
  if (step.kind === 'batch') {
    // several renamed at once (fm-batch-rename.js): the server gives them their names back
    const res = await api.post('/api/fs/rename-batch/undo', { token: step.token });
    return {
      ok: Boolean(res?.ok),
      text: t('fmren.undone', 'The old names are back.'),
      dirs: res?.dirs || step.dirs || [],
    };
  }
  if (step.kind === 'delete') {
    let back = 0;
    for (const id of step.trashIds) {
      try {
        await api.post('/api/fs/trash/restore', { item_id: id });
        back++;
      } catch (err) {
        console.warn('Undo: an item could not be brought back', err);
      }
    }
    return { ok: back > 0, text: undoneText(step, back), dirs: [] };
  }
  // a move: each item goes back to its own folder, without replacing anything there now
  const byFolder = new Map();
  for (const { from, to } of step.items) {
    const dir = parentOf(from);
    if (!byFolder.has(dir)) byFolder.set(dir, []);
    byFolder.get(dir).push(to);
  }
  for (const [dir, sources] of byFolder) {
    await transferCenter.startTransfer({ sources, destinationDir: dir, action: 'move', policy: 'skip' });
  }
  return { ok: true, text: undoneText(step, step.items.length), dirs: [...byFolder.keys()] };
}
