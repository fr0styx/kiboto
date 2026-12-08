// Sets of copies with one to keep (D3): File Explorer's Free up space (identical files of every
// kind) and Photos' Photos that look the same draw them the same way. Each set shows its copies
// with their folder, date and size, Newest and Oldest, and a Keep choice (the oldest at first);
// its other copies go to their folder's Recycle Bin, never deleted for good. The server checks
// each copy again just before it moves (POST /api/fs/duplicates/bin) and says why one stays.
import { api } from '../api.js';
import { t } from '../i18n.js';
import { html } from '../html.js';
import { formatBytes, formatDate } from '../format.js';
import { signedUrl } from '../signed-url.js';
import { showToast, showConfirmToast } from '../toast.js';
import '../styles/63-duplicates.css';

const KIND_NAMES = {
  video: () => t('space.kind_video', 'Videos'),
  photo: () => t('space.kind_photo', 'Photos'),
  audio: () => t('space.kind_audio', 'Music and audio'),
  document: () => t('space.kind_document', 'Documents'),
  archive: () => t('space.kind_archive', 'Archives'),
  disk_image: () => t('space.kind_disk_image', 'Disk images'),
  backup: () => t('space.kind_backup', 'Backups'),
  other: () => t('space.kind_other', 'Other'),
};

/** The copy a set keeps until the person picks another: the oldest (the first one made). */
export function defaultKeep(set) {
  return (set.files.find((f) => f.oldest) || set.files[0])?.path || '';
}

function fileRow(f, set, keep) {
  const id = `dupk-${set.id}`;
  const size = f.size ?? set.size;
  return html`<li class="dup-file">
    <label class="dup-keep"><input type="radio" name="${id}" value="${f.path}" data-dup-keep="${set.id}" ${f.path === keep ? 'checked' : ''}> ${t('fsp.keep', 'Keep')}</label>
    <span class="dup-where">${f.file_id ? html`<img class="dup-thumb" src="${signedUrl(`/api/media/thumbnail/${f.file_id}`)}" alt="" loading="lazy">` : ''}<strong>${f.name}</strong><span class="kb-muted">${f.dir}</span></span>
    <span class="kb-muted">${formatDate((f.mtime || 0) * 1000)}${size ? ` · ${formatBytes(size)}` : ''}</span>
    <span class="kb-muted">${f.newest ? t('fsp.newest', 'Newest') : f.oldest ? t('fsp.oldest', 'Oldest') : ''}</span>
  </li>`;
}

/** One set: what it is, the space its other copies take, its copies, and its button (left out
 *  for someone who may move nothing, as a guest in Photos). */
export function setHtml(set, keep = defaultKeep(set), { canMove = true } = {}) {
  const kind =
    set.kind === 'photo-alike'
      ? t('fsp.look_alike', 'Photos that look the same')
      : (KIND_NAMES[set.kind] || KIND_NAMES.other)();
  const each = set.size ? t('fsp.each', '{size} each', { size: formatBytes(set.size) }) : '';
  return html`<section class="dup-group" data-dup-set="${set.id}">
    <div class="kb-row kb-row--between"><strong>${kind}${each ? ` · ${each}` : ''}</strong><span class="kb-muted">${t('dup.saves', '{size} to free', { size: formatBytes(set.wasted) })}</span></div>
    <ul class="dup-files">${set.files.map((f) => fileRow(f, set, keep))}</ul>
    ${canMove ? html`<div class="kb-row"><button type="button" class="btn-pill-toggle is-small" data-dup-move="${set.id}">${t('fsp.move_set', 'Move the other copies to the recycle bin')}</button></div>` : ''}
  </section>`;
}

/** The copy kept in each set shown, as the person picked it (or the default). */
export function keptIn(root, sets) {
  const out = {};
  for (const s of sets) {
    const picked = /** @type {HTMLInputElement|null} */ (
      root.querySelector(`input[data-dup-keep="${CSS.escape(s.id)}"]:checked`)
    );
    out[s.id] = picked?.value || defaultKeep(s);
  }
  return out;
}

/** What the server is asked to move: per set, the copy kept and the others. */
export function plan(sets, kept) {
  return sets.map((s) => ({ keep: kept[s.id], move: s.files.map((f) => f.path).filter((p) => p !== kept[s.id]) }));
}

const REASONS = {
  not_in_set: () => t('fsp.r_not_in_set', "This isn't a copy in your last search, so it stays. Search again."),
  kept: () => t('fsp.r_kept', 'You chose to keep this copy, so it stays.'),
  in_bin: () => t('fsp.r_in_bin', 'This is in a recycle bin already.'),
  keep_changed: () =>
    t('fsp.r_keep_changed', 'The copy you keep changed or is gone since the search, so the others stay. Search again.'),
  same_file: () => t('fsp.r_same_file', 'This is the copy you keep, seen from another folder, so it stays.'),
  changed: () => t('fsp.r_changed', 'This changed since the search, so it stays. Search again before moving it.'),
};

/** Why a copy stayed, in the reader's language when the server named the reason. */
export function reasonText(item) {
  return REASONS[item.error]?.() || item.text || item.detail || '';
}

/** Takes the moved copies out of the sets shown; a set left with one copy is done. */
export function withoutMoved(sets, results) {
  const gone = new Set(results.filter((r) => r.ok).map((r) => r.path));
  return sets
    .map((s) => {
      const files = s.files.filter((f) => !gone.has(f.path));
      const left = files.length;
      const wasted = s.size
        ? s.size * (left - 1)
        : files.reduce((n, f) => n + (f.size || 0), 0) - Math.max(0, ...files.map((f) => f.size || 0));
      return { ...s, files, wasted };
    })
    .filter((s) => s.files.length > 1);
}

/**
 * Asks first, then moves the other copies of `sets` to the Recycle Bin. `done(results)` gets the
 * server's answer per copy; a toast says how much was freed and why any copy stayed.
 */
export function confirmMove(source, sets, kept, done) {
  const steps = plan(sets, kept).filter((p) => p.move.length);
  const n = steps.reduce((sum, p) => sum + p.move.length, 0);
  if (!n) return;
  showConfirmToast(
    t('dup.confirm_title', 'Move to recycle bin?'),
    t(
      'fsp.confirm_msg',
      'Copies to move: {n}. Each goes to the recycle bin of its folder, where you can restore it for 30 days. The copy you keep in each set stays.',
      { n }
    ),
    async () => {
      let body;
      try {
        body = await api.post('/api/fs/duplicates/bin', { source, sets: steps });
      } catch (e) {
        showToast(t('dup.failed', "Couldn't move it: {error}", { error: e?.message || '' }), 'error');
        return;
      }
      const stayed = (body.results || []).filter((r) => !r.ok);
      if (body.moved)
        showToast(
          t('fsp.moved', 'Moved to the recycle bin: {size} is freed when the bin is emptied', {
            size: formatBytes(body.freed_bytes || 0),
          }),
          'success'
        );
      if (stayed.length)
        showToast(
          t('fsp.stayed', '{name} stayed: {why}', {
            name: stayed[0].path.split('/').pop(),
            why: reasonText(stayed[0]),
          }),
          'info'
        );
      done(body.results || []);
    },
    null,
    { okText: t('dup.to_bin', 'Move to recycle bin') }
  );
}
