/**
 * File Explorer: on Unraid a pool's or a disk's folder (/mnt/ark/vault/...) holds only the files kept
 * on that drive; the shared folder (/mnt/user/vault/...) has them all. Opened through the pool, a
 * folder showed a few of its files, or none, with nothing to say why. The listing names the whole
 * folder (`whole_folder`, browse.whole_folder), and this bar says so with a way there.
 */
import { t } from '../i18n.js';
import { newStrip, paneStrip } from './fm-strip.js';

/** Shows or hides the bar above the list for the listing `res`; `go(path)` opens the whole folder. */
export function partBar(fm, res, go) {
  const whole = res && res.whole_folder;
  const found = paneStrip(fm, 'fm-part-bar');
  const header = found.header;
  let bar = found.bar;
  if (!whole || !whole.path) {
    if (bar) bar.hidden = true;
    return null;
  }
  if (!bar && header) {
    bar = newStrip(header, 'fm-part-bar');
    const note = document.createElement('span');
    note.className = 'fm-part-note';
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'btn-pill-toggle is-small fm-part-go';
    btn.addEventListener('click', () => go(bar.dataset.whole || ''));
    bar.append(note, btn);
  }
  if (!bar) return null;
  bar.hidden = false;
  bar.dataset.whole = whole.path;
  bar.querySelector('.fm-part-note').textContent = t(
    'fm.part_note',
    'This is only the part of this folder kept on {drive}. The shared folder shows all of it.',
    { drive: whole.on || '' }
  );
  bar.querySelector('.fm-part-go').textContent = t('fm.part_go', 'Show the whole folder');
  return bar;
}
