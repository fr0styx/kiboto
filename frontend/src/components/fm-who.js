/**
 * "Who can open" in a few words (filescv-a, the boards FilesHome and FilesFolder): the chip beside a
 * folder's name, the column of the list and the line on a pinned folder. In the person's own folder
 * it is "Only you" (nobody else opens it; administrators can reach it, as the details say). In a
 * shared folder an administrator sees the people it is opened to ("You and Sam", "Everyone at
 * home"), read from the same lists as the details panel; everyone else is told only their own
 * folder, as the details panel tells them (an administrator can see who else can open it).
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { KibotoEventBus } from '../event-bus.js';
import { getPlaces } from './fm-places.js';
import { currentUser } from './fm-view-prefs.js';
import { isAdmin, shareOf } from './fm-details.js';

const TTL_MS = 60000;
/** @type {{ at: number, shares: any[], who: any[] } | null} */
let known = null;
/** @type {Promise<any> | null} */
let asking = null;

/** Forgets what was read (a test, or a change of who can open a shared folder). */
export function forgetWho() {
  known = null;
  asking = null;
}

/**
 * Reads the shared folders and who can open each (administrators only; nothing for anyone else),
 * once a minute at most; tells the windows ("fm:who") when it has them.
 * @param {boolean} [again] read them now even when they are fresh
 */
export function loadWho(again = false) {
  if (!isAdmin()) return Promise.resolve(null);
  if (!again && known && Date.now() - known.at < TTL_MS) return Promise.resolve(known);
  if (asking) return asking;
  asking = Promise.all([api.get('/api/storage/share-access'), api.get('/api/storage/share-access/who')])
    .then(([access, who]) => {
      known = { at: Date.now(), shares: access?.shares || [], who: who?.shares || [] };
      KibotoEventBus.emit('fm:who');
      return known;
    })
    .catch(() => null)
    .finally(() => {
      asking = null;
    });
  return asking;
}

/** True for a path in the person's own folder. */
export function inOwnFolder(path) {
  const home = String(getPlaces()?.home?.path || '').replace(/\/+$/, '');
  const p = String(path || '');
  return Boolean(home) && (p === home || p.startsWith(`${home}/`));
}

/**
 * The people who can open the shared folder `path` is in, without the person themself:
 * { share, others: [{ name, level }], everyone } or null when it is not known here.
 * @param {string} path
 */
export function peopleOf(path) {
  if (!known) return null;
  const share = shareOf(known.shares, path);
  if (!share) return { share: null, others: [], everyone: false };
  const people = (known.who.find((s) => s.name === share.name)?.people || []).filter(Boolean);
  const me = String(currentUser()?.username || currentUser()?.user?.username || '').toLowerCase();
  // an encrypted folder opens only for the people on its own list (off_list: not on it), admins too
  const can = people.filter((p) => !p.off_list && (p.admin || p.level === 'read' || p.level === 'write'));
  const others = can
    .filter((p) => String(p.username || '').toLowerCase() !== me)
    .map((p) => ({ name: String(p.name || p.username || ''), level: p.admin ? 'write' : p.level }));
  return { share, others, everyone: people.length > 2 && can.length === people.length };
}

/**
 * "Who can open" `path` in a few words, or '' where this page may not know.
 * @param {string} path
 * @returns {string}
 */
export function whoShort(path) {
  if (inOwnFolder(path)) return t('fmwho.only_you', 'Only you');
  if (!isAdmin()) return '';
  const found = peopleOf(path);
  if (!found) {
    loadWho();
    return '';
  }
  if (!found.share) return t('fmwho.admins', 'Administrators only');
  const names = found.others.map((o) => o.name);
  if (found.everyone) return t('fmwho.everyone', 'Everyone at home');
  if (!names.length) return t('fmwho.only_you', 'Only you');
  if (names.length === 1) return t('fmwho.you_and', 'You and {name}', { name: names[0] });
  if (names.length === 2) return t('fmwho.you_two', 'You, {a} and {b}', { a: names[0], b: names[1] });
  return t('fmwho.you_n', '{n, plural, one {You and # other} other {You and # others}}', { n: names.length });
}

/** Whether the words for `path` are "Only you" (the chip then shows a lock, not people). */
export function onlyYou(path) {
  return whoShort(path) === t('fmwho.only_you', 'Only you');
}
