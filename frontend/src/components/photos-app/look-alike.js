// Photos that look the same (D3): photos Kib's index found to look alike (the same picture
// re-saved, resized or copied), as sets with their thumbnails. The person keeps one of each set
// and moves the others to their folder's Recycle Bin, as File Explorer's Free up space does for
// identical files; the server checks each copy again before it moves. It reads only the index,
// so no drive wakes.
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { api } from '../../api.js';
import { formatBytes } from '../../format.js';
import { setHtml, keptIn, confirmMove, withoutMoved } from '../dup-sets.js';
import { emptyHtml } from './grid.js';
import { errorText } from './api.js';

/** A group from /api/media/duplicates as a set File Explorer's sets are drawn like. */
export function asSet(g) {
  const times = g.files.map((f) => f.mtime_ns || 0);
  return {
    id: g.id,
    kind: 'photo-alike',
    size: 0, // re-saved copies differ in size: each copy says its own
    wasted: g.wasted_bytes || 0,
    files: g.files.map((f) => ({
      path: f.path,
      name: f.name,
      dir: f.path.slice(0, f.path.lastIndexOf('/')) || '/',
      size: f.size,
      file_id: f.file_id,
      mtime: (f.mtime_ns || 0) / 1e9,
      newest: (f.mtime_ns || 0) === Math.max(...times),
      oldest: (f.mtime_ns || 0) === Math.min(...times),
    })),
  };
}

function draw(box, sets, total, canMove) {
  const head = html`<div class="pa-head"><h2 class="pa-title">${t('fsp.look_alike', 'Photos that look the same')}</h2></div>`;
  if (!sets.length) {
    box.innerHTML = html`${head}${emptyHtml(t('phsame.none', 'No photos that look the same. Kib finds them as it reads your photos.'))}`;
    return;
  }
  const saves = sets.reduce((n, s) => n + s.wasted, 0);
  box.innerHTML = html`${head}<div class="pa-same">
    <p>${t('phsame.summary', 'Sets: {n}; {size} could be freed.', { n: total, size: formatBytes(saves) })}</p>
    ${sets.map((s) => setHtml(s, undefined, { canMove }))}
  </div>`;
}

/** Draws the view in Photos' main area; `ctx` is Photos' (photos-app.js). */
export async function renderLookAlike(ctx) {
  const my = ctx.turn();
  const box = ctx.main;
  box.innerHTML = html`<p class="pa-note">${t('photos.loading', 'Reading…')}</p>`;
  let data;
  try {
    data = await api.get('/api/media/duplicates?kind=photo&limit=200');
  } catch (err) {
    if (ctx.isCurrent(my)) box.innerHTML = html`<p class="pa-note" role="alert">${errorText(err)}</p>`;
    return;
  }
  if (!ctx.isCurrent(my)) return;
  let sets = (data.groups || []).map(asSet).filter((s) => s.files.length > 1);
  let total = data.total_groups || sets.length;
  const canMove = ctx.overview?.can_album !== false; // a guest reads but moves nothing
  const show = () => {
    draw(box, sets, total, canMove);
    box.querySelector('.pa-same')?.addEventListener('click', (e) => {
      const b = /** @type {HTMLElement} */ (e.target).closest('[data-dup-move]');
      const chosen = b ? sets.filter((s) => s.id === b.getAttribute('data-dup-move')) : [];
      if (!chosen.length) return;
      confirmMove('photos', chosen, keptIn(box, chosen), (results) => {
        const before = sets.length;
        sets = withoutMoved(sets, results);
        total = Math.max(0, total - (before - sets.length));
        if (ctx.isCurrent(my)) show();
      });
    });
  };
  show();
}
