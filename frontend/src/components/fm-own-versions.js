/**
 * File Explorer (E3): at the top of a person's own private folder, a bar offers that folder's
 * earlier versions: its snapshots, opened read-only, with "Restore a copy" back into the folder.
 * The listing says when the folder is theirs (`own_folder`, browse.own_folder).
 */
import { t } from '../i18n.js';
import { newStrip, paneStrip } from './fm-strip.js';

/** Shows or hides the bar for the listing `res`; `open()` opens the earlier versions. */
export function ownVersionsBar(fm, res, open) {
  const found = paneStrip(fm, 'fm-own-versions');
  const header = found.header;
  let bar = found.bar;
  if (!res || !res.own_folder) {
    if (bar) bar.hidden = true;
    return null;
  }
  if (!bar && header) {
    bar = newStrip(header, 'fm-own-versions');
    const note = document.createElement('span');
    note.className = 'fm-own-note';
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'btn-pill-toggle is-small fm-own-go';
    btn.addEventListener('click', () => open());
    bar.append(note, btn);
  }
  if (!bar) return null;
  bar.hidden = false;
  bar.querySelector('.fm-own-note').textContent = t(
    'fm.own_note',
    'Your private folder keeps earlier versions. Open one to get a file back.'
  );
  bar.querySelector('.fm-own-go').textContent = t('fm.own_go', 'Earlier versions');
  return bar;
}
