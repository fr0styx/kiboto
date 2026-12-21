/**
 * File Explorer: the strip above the list in an encrypted shared folder (fextras-1). It says whether
 * the folder is locked or open, with Unlock and Lock for its people and their own password; a locked
 * one says so above "couldn't be opened". Which folders are encrypted (and open) comes from
 * GET /api/storage/encrypted-shares, asked again at most every half minute, and again on entering
 * one. The strip's words and dialogs are a part of their own (encshare-extras.js), loaded only when
 * a folder shown is an encrypted one, so this module has no words.
 */
import { api } from '../api.js';
import { newStrip, paneStrip } from './fm-strip.js';

const QUIET_MS = 30_000; // how long the list stands while no folder shown is encrypted
const INSIDE_MS = 2_000; // inside one: its state is asked again on each visit, but not on every refresh
/** @type {{ list: any[], at: number } | null} */
let known = null;

/** Forget the list, so the next folder asks the server again (after a lock or an unlock). */
export function forgetEncryptedFolders() {
  known = null;
}

/** The encrypted shared folders this person may open or manage; [] when none (or the server is older). */
export async function encryptedFolders(maxAge = QUIET_MS) {
  if (known && Date.now() - known.at < maxAge) return known.list;
  let list;
  try {
    const r = await api.get('/api/storage/encrypted-shares');
    list = Array.isArray(r?.folders) ? r.folders : [];
  } catch {
    list = known?.list || [];
  }
  known = { list, at: Date.now() };
  return list;
}

/** The encrypted folder that is `path` or holds it; null for any other place. */
export function holderOf(list, path) {
  const p = String(path || '').replace(/\/+$/, '');
  return list.find((f) => f?.path && (p === f.path || p.startsWith(`${String(f.path).replace(/\/+$/, '')}/`))) || null;
}

/**
 * Shows the strip for `path` when it is in an encrypted shared folder, else hides it. Never throws.
 * @param {any} fm the File Explorer pane
 * @param {string} path the folder shown (or that could not be opened)
 */
export async function encBar(fm, path) {
  fm._encPath = path;
  try {
    let folder = holderOf(await encryptedFolders(), path);
    if (folder) folder = holderOf(await encryptedFolders(INSIDE_MS), path);
    if (fm._encPath !== path) return null; // another folder was opened meanwhile
    const { header, bar: shown } = paneStrip(fm, 'fm-enc-bar');
    if (!folder) {
      if (shown) shown.hidden = true;
      return null;
    }
    const bar = shown || (header ? newStrip(header, 'fm-enc-bar', 'status') : null);
    if (!bar) return null;
    const { fillEncBar } = await import('./encshare-extras.js');
    if (fm._encPath !== path) return null;
    fillEncBar(bar, folder, () => {
      forgetEncryptedFolders();
      fm.loadPath?.(path);
    });
    bar.hidden = false;
    return bar;
  } catch {
    return null; // the strip is a help: a folder opens with or without it
  }
}
