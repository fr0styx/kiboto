// Kiboto's own music server, music-5: how the library keeps up with the Music folders. Drawn for
// administrators into the spot music-own.js leaves in Settings › Apps › Music ([data-mwatch]), once its
// words (their own part, muswatch) have loaded:
// - whether changes are seen as they happen (the folders watched), or the hourly look does the work and
//   why (no folder watches here or none left, too many folders, a network drive, a sleeping drive);
// - that every song is checked again each night, the last change brought in and the last look.
// GET /api/music/own's watch and walked_at (backend/services/music_watch.py).
import { formatDateTime, formatNumber } from '../format.js';
import { html } from '../html.js';
import { loadTexts, t } from '../i18n.js';

await loadTexts('muswatch');

/** Why the hourly look does the work, as a sentence; '' when there is no reason. w = o.watch. */
export function whyText(w) {
  if (w.reason === 'unsupported') return t('mwatch.why_unsupported', 'This system can’t watch folders for changes.');
  if (w.reason === 'no_watches')
    return t('mwatch.why_no_watches', 'The system’s folder watches are used up (fs.inotify.max_user_watches).');
  if (w.reason === 'too_many')
    return t('mwatch.why_too_many', 'The Music folders hold more folders ({wanted}) than Kiboto may watch ({cap}).', {
      wanted: formatNumber(w.wanted || 0),
      cap: formatNumber(w.cap || 0),
    });
  if (w.reason === 'network')
    return t('mwatch.why_network', 'A Music folder is on a network drive, where changes made elsewhere are not seen.');
  if (w.reason === 'asleep')
    return t('mwatch.why_asleep', 'A Music folder’s drive is asleep; it is watched once the drive is awake.');
  return '';
}

/** The administrators' row (no control: it says how the library keeps up). o = GET /api/music/own. */
export function watchHtml(o) {
  const w = o.watch || {};
  const state =
    w.state === 'watching'
      ? t(
          'mwatch.on',
          'Changes are seen as they happen: new songs show up about a minute after they are copied. Folders watched: {folders}',
          { folders: formatNumber(w.folders || 0) }
        )
      : t('mwatch.hourly', 'Kiboto looks for changes every hour.');
  const unwatched =
    w.state === 'watching' && (w.unwatched || []).length
      ? t('mwatch.unwatched', 'Looked through every hour instead: {folders}', { folders: w.unwatched.join(', ') })
      : '';
  const why = whyText(w);
  const when = [];
  if (w.changed_at)
    when.push(t('mwatch.changed', 'Last change brought in: {when}', { when: formatDateTime(w.changed_at * 1000) }));
  if (o.walked_at)
    when.push(t('mwatch.walked', 'Last look for changes: {when}', { when: formatDateTime(o.walked_at * 1000) }));
  return html`<div class="mus-row"><span class="mus-row-text">
    <span class="mus-row-l">${t('mwatch.title', 'Keeping up with the folders')}</span>
    <span class="mus-row-n" data-mwatch-state>${state}</span>
    ${unwatched ? html`<span class="mus-row-n">${unwatched}</span>` : ''}
    ${why ? html`<span class="mus-row-n" data-mwatch-why>${why}</span>` : ''}
    <span class="mus-row-n">${t('mwatch.night', 'Each night every song is checked again, to catch songs whose tags were changed.')}</span>
    ${when.map((line) => html`<span class="mus-row-n">${line}</span>`)}
  </span></div>`;
}

/**
 * Draws every spot inside root (administrators only).
 * @param {ParentNode} root
 * @param {any} o
 */
export function fill(root, o) {
  if (!o || !o.admin) return;
  for (const spot of /** @type {NodeListOf<HTMLElement>} */ (root.querySelectorAll('[data-mwatch]')))
    spot.innerHTML = String(watchHtml(o));
}
