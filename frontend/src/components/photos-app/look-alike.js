// Look-alikes (D3): photos Kib's index found to look alike (the same picture re-saved, resized or
// copied), as cards of sets (dup-sets.js), the most space to free first, a page at a time. Kiboto
// suggests the one to keep in each set (the most pixels, then the oldest); the person may pick
// another. Keep this one moves the set's others to their folder's Recycle Bin after one plain
// question, with Undo; the header's button does it for every set. Not look-alikes hides a set from
// this person for good (Undo in the toast); Open shows the set in Photos' viewer. Only pictures the
// person may change move; the server checks each again before it moves. It reads only the index,
// so no drive wakes until a picture is opened.
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { api } from '../../api.js';
import { formatBytes } from '../../format.js';
import { showToast, showActionToast } from '../../toast.js';
import { watchSideScroll } from '../../side-scroll.js';
import { setHtml, confirmMove, withoutMoved, pick, defaultKeep } from '../dup-sets.js';
import { emptyHtml, openPhoto } from './grid.js';
import { errorText } from './api.js';

const PAGE = 30; // sets per page
const ALL_PAGE = 200; // sets per request when every set is wanted

/** A group from /api/media/duplicates?kind=photo as a set the cards are drawn from. */
export function asSet(g) {
  const times = g.files.map((f) => f.mtime_ns || 0);
  return {
    id: g.id,
    kind: 'photo-alike',
    size: 0, // re-saved copies differ in size: each copy says its own
    wasted: g.wasted_bytes || 0,
    keep: g.keep || '',
    files: g.files.map((f) => ({
      path: f.path,
      name: f.name,
      dir: f.path.slice(0, f.path.lastIndexOf('/')) || '/',
      size: f.size,
      file_id: f.file_id,
      thumb: f.thumb,
      thumb_edge: f.thumb_edge || 0,
      width: f.width || 0,
      height: f.height || 0,
      taken_at: f.taken_at || null,
      asleep: Boolean(f.asleep),
      may_move: f.may_move,
      mtime: (f.mtime_ns || 0) / 1e9,
      newest: (f.mtime_ns || 0) === Math.max(...times),
      oldest: (f.mtime_ns || 0) === Math.min(...times),
    })),
  };
}

const url = (/** @type {number} */ offset, /** @type {number} */ limit) =>
  `/api/media/duplicates?kind=photo&offset=${offset}&limit=${limit}`;

function headHtml(S, canMove) {
  const line = t('phsame.summary', 'Sets: {n} · {size} can be freed', { n: S.total, size: formatBytes(S.wasted) });
  return html`<div class="pa-head pa-la-head">
    <h2 class="pa-title">${t('phb.look_alikes', 'Look-alikes')} <span class="pa-al-sum pa-la-line">${line}</span></h2>
    ${canMove ? html`<button type="button" class="btn-pill-toggle is-primary" data-la-all>${t('phsame.keep_all', 'Keep the suggested ones in all sets')}</button>` : ''}
  </div>`;
}

/** What a set keeps: the person's pick, else Kiboto's suggestion. */
const keepOf = (S, s) => S.picks[s.id] || defaultKeep(s);

function draw(box, S, canMove) {
  if (!S.sets.length) {
    box.innerHTML = html`<div class="pa-la-view"><div class="pa-head pa-la-head"><h2 class="pa-title">${t('phb.look_alikes', 'Look-alikes')}</h2></div>${emptyHtml(t('phsame.none', 'No photos that look the same. Kib finds them as it reads your photos.'))}</div>`;
    return;
  }
  const more =
    S.total > S.sets.length
      ? html`<button type="button" class="btn-pill-toggle pa-more" data-la-more>${t('fsp.more', 'Show more ({shown} of {total})', { shown: S.sets.length, total: S.total })}</button>`
      : '';
  box.innerHTML = html`<div class="pa-la-view">${headHtml(S, canMove)}<div class="pa-la">
    ${S.sets.map((s) => setHtml(s, keepOf(S, s), { canMove, photos: true }))}
  </div>${more}</div>`;
  for (const row of box.querySelectorAll('.dup-strip')) watchSideScroll(/** @type {HTMLElement} */ (row));
}

/** Draws the view in Photos' main area; `ctx` is Photos' (photos-app.js). */
export async function renderLookAlike(ctx) {
  const my = ctx.turn();
  const box = ctx.main;
  box.innerHTML = html`<p class="pa-note">${t('photos.loading', 'Reading…')}</p>`;
  const S = { sets: /** @type {any[]} */ ([]), total: 0, wasted: 0, picks: /** @type {Record<string, string>} */ ({}) };
  const canMove = ctx.overview?.can_album !== false; // a guest reads but moves nothing
  const load = async (/** @type {number} */ offset, limit = PAGE) => {
    const data = await api.get(url(offset, limit));
    const got = (data.groups || []).map(asSet).filter((/** @type {any} */ s) => s.files.length > 1);
    S.sets = offset ? [...S.sets, ...got] : got;
    S.total = data.total_groups ?? S.sets.length;
    S.wasted = data.wasted_bytes ?? 0;
    return got.length;
  };
  try {
    await load(0);
  } catch (err) {
    if (ctx.isCurrent(my)) box.innerHTML = html`<p class="pa-note" role="alert">${errorText(err)}</p>`;
    return;
  }
  if (!ctx.isCurrent(my)) return;
  const show = () => {
    if (!ctx.isCurrent(my)) return;
    draw(box, S, canMove);
    box.querySelector('.pa-la-view')?.addEventListener('click', onClick); // a view drawn anew, a listener anew
  };
  const reload = () => renderLookAlike(ctx);
  const moved = (/** @type {any[]} */ results) => {
    const before = S.sets.length;
    const freed = results.filter((r) => r.ok).reduce((n, r) => n + (r.size || 0), 0);
    S.sets = withoutMoved(S.sets, results);
    S.total = Math.max(0, S.total - (before - S.sets.length));
    S.wasted = Math.max(0, S.wasted - freed);
    show();
  };
  const all = async () => {
    try {
      while (S.sets.length < S.total) if (!(await load(S.sets.length, ALL_PAGE))) break;
    } catch (err) {
      showToast(errorText(err), 'error');
      return;
    }
    if (!ctx.isCurrent(my)) return;
    const kept = Object.fromEntries(S.sets.map((s) => [s.id, keepOf(S, s)]));
    show();
    confirmMove('photos', S.sets, kept, moved, { photos: true, restored: reload });
  };
  const hide = async (/** @type {string} */ id, hidden = true) => {
    try {
      await api.post('/api/photos/look-alikes/hide', { id, hidden });
    } catch (err) {
      showToast(errorText(err), 'error');
      return false;
    }
    return true;
  };
  async function onClick(/** @type {Event} */ e) {
    const el = /** @type {HTMLElement} */ (e.target);
    const b = /** @type {HTMLElement|null} */ (
      el.closest(
        '[data-dup-pick],[data-dup-move],[data-dup-notalike],[data-dup-openset],[data-dup-open],[data-la-all],[data-la-more]'
      )
    );
    if (!b) return;
    const id = b.dataset.dupPick || b.dataset.dupMove || b.dataset.dupNotalike || b.dataset.dupOpenset || '';
    const set = S.sets.find((s) => s.id === (id || b.closest('[data-dup-set]')?.getAttribute('data-dup-set')));
    if ('dupPick' in b.dataset) {
      S.picks[id] = b.dataset.path || '';
      return pick(b, S.sets);
    }
    if ('laAll' in b.dataset) return all();
    if ('laMore' in b.dataset) {
      await load(S.sets.length).catch((err) => showToast(errorText(err), 'error'));
      return show();
    }
    if (!set) return;
    if ('dupMove' in b.dataset)
      return confirmMove('photos', [set], { [set.id]: keepOf(S, set) }, moved, { photos: true, restored: reload });
    if ('dupNotalike' in b.dataset) {
      if (!(await hide(set.id))) return;
      S.sets = S.sets.filter((s) => s !== set);
      S.total = Math.max(0, S.total - 1);
      S.wasted = Math.max(0, S.wasted - set.wasted);
      show();
      showActionToast(t('phsame.hidden', 'Hidden from your Look-alikes'), t('fm.undo', 'Undo'), async () => {
        if (await hide(set.id, false)) reload();
      });
      return;
    }
    // Open: the set in the viewer, at the picture pressed or the one kept
    const at = b.dataset.dupOpen || keepOf(S, set);
    openPhoto(
      set.files,
      Math.max(
        0,
        set.files.findIndex((f) => f.path === at)
      )
    );
  }
  show();
}
