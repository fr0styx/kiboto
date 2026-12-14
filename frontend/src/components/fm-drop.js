/**
 * Whether a drag in Files moves or copies (filesui-b): it moves within one place (a shared folder,
 * My files, a pool) and copies to another, as on a computer's own drives, unless the person chose
 * "Dragging to another drive: Moves" or "Asks" in Files' Settings (filescv-c). Shift moves and Alt
 * copies whatever the places. The folder under the pointer says which it will be.
 */
import { t } from '../i18n.js';
import { placeOf } from './fm-places.js';
import { filesChoices } from './fm-view-prefs.js';

/** The place a path is in: its named place, else its first two folders ("/mnt/disk1"). */
export function placeKey(path) {
  const p = String(path || '');
  const named = placeOf(p);
  if (named) return named.path;
  return `/${p.split('/').filter(Boolean).slice(0, 2).join('/')}`;
}

/**
 * 'move', 'copy' or 'ask' (the person chose to be asked) for items dragged from `sources` onto `target`.
 * @param {string[]} sources
 * @param {string} target
 * @param {{ shiftKey?: boolean, altKey?: boolean }} [keys] the keys held at the drop
 * @param {string} [started] 'copy' when Alt was held as the drag started
 * @param {string} [other] what a drag onto another drive does: the person's choice
 */
export function dropAction(sources, target, keys = {}, started = '', other = filesChoices().drag_other) {
  if (keys.shiftKey) return 'move';
  if (keys.altKey || started === 'copy') return 'copy';
  const to = placeKey(target);
  if ((sources || []).every((s) => placeKey(s) === to)) return 'move';
  return other === 'move' || other === 'ask' ? other : 'copy';
}

/** "Move here", "Copy here" or "Move or copy?", for the folder under the pointer. */
export function dropWord(action) {
  if (action === 'ask') return t('fmdrop.ask', 'Move or copy?');
  return action === 'copy' ? t('fmdrop.copy', 'Copy here') : t('fmdrop.move', 'Move here');
}

/**
 * The question for a drop onto another drive when the person chose to be asked: resolves 'move',
 * 'copy', or null when they close it.
 * @param {number} count how many items were dropped
 * @returns {Promise<'move' | 'copy' | null>}
 */
export async function askDrop(count) {
  const { openFmDialog, dlgButton } = await import('./fm-dialog.js');
  return new Promise((done) => {
    let answer = null;
    const dlg = openFmDialog({ id: 'fm-drop-ask', title: dropWord('ask'), onClose: () => done(answer) });
    const p = document.createElement('p');
    p.className = 'fm-dlg-note';
    p.textContent = t('fmdrop.ask_note', 'Items: {n}. They go to another drive.', { n: count });
    dlg.body.append(p);
    for (const action of /** @type {const} */ (['copy', 'move'])) {
      const b = dlgButton(dropWord(action), action === 'move' ? 'is-primary' : '');
      b.dataset.drop = action;
      b.addEventListener('click', () => {
        answer = action;
        dlg.close();
      });
      dlg.actions.append(b);
    }
    /** @type {HTMLElement} */ (dlg.actions.lastElementChild)?.focus();
  });
}

/** The drop's action, asked when the person chose to be asked; null when they closed the question. */
export async function settleDrop(action, count) {
  return action === 'ask' ? askDrop(count) : action;
}

/**
 * Marks `el` (a folder row, the list) with what a drop there does; returns the action.
 * @param {HTMLElement | null} el
 * @param {{ paths?: string[], action?: string } | null} drag the drag going on, if from Files
 * @param {string} target
 * @param {{ shiftKey?: boolean, altKey?: boolean }} keys
 */
export function markDrop(el, drag, target, keys) {
  if (!drag || !Array.isArray(drag.paths) || !drag.paths.length) {
    el?.removeAttribute('data-drop');
    return keys.altKey ? 'copy' : 'move';
  }
  const action = dropAction(drag.paths, target, keys, drag.action);
  el?.setAttribute('data-drop', dropWord(action));
  return action === 'ask' ? 'copy' : action; // the pointer shows a copy while the question waits
}
