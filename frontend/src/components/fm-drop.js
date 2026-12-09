/**
 * Whether a drag in Files moves or copies (filesui-b): it moves within one place (a shared folder,
 * My files, a pool) and copies to another, as on a computer's own drives. Shift moves and Alt
 * copies whatever the places. The folder under the pointer says which it will be.
 */
import { t } from '../i18n.js';
import { placeOf } from './fm-places.js';

/** The place a path is in: its named place, else its first two folders ("/mnt/disk1"). */
export function placeKey(path) {
  const p = String(path || '');
  const named = placeOf(p);
  if (named) return named.path;
  return `/${p.split('/').filter(Boolean).slice(0, 2).join('/')}`;
}

/**
 * 'move' or 'copy' for items dragged from `sources` onto `target`.
 * @param {string[]} sources
 * @param {string} target
 * @param {{ shiftKey?: boolean, altKey?: boolean }} [keys] the keys held at the drop
 * @param {string} [started] 'copy' when Alt was held as the drag started
 */
export function dropAction(sources, target, keys = {}, started = '') {
  if (keys.shiftKey) return 'move';
  if (keys.altKey || started === 'copy') return 'copy';
  const to = placeKey(target);
  return (sources || []).every((s) => placeKey(s) === to) ? 'move' : 'copy';
}

/** "Move here" or "Copy here", for the folder under the pointer. */
export function dropWord(action) {
  return action === 'copy' ? t('fmdrop.copy', 'Copy here') : t('fmdrop.move', 'Move here');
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
  return action;
}
