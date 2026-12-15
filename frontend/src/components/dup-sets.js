// Sets of copies with one to keep (D3): File Explorer's Free up space (identical files of every
// kind) and Photos' Look-alikes draw them as the same cards. A card shows its copies side by side
// (a picture's small picture, else its kind's icon), each with its size, pixel size, date and
// folder (the last two parts; the whole path as its title) and what sets it apart (Larger, Older;
// Newest, Oldest). One is kept: the one Kiboto suggests (Photos: the most pixels, then the oldest;
// Free up space: the oldest) until the person picks another. Its others go to their folder's
// Recycle Bin after one plain question, with Undo, never deleted for good; the server checks each
// copy again just before it moves (POST /api/fs/duplicates/bin) and says why one stays.
import { api } from '../api.js';
import { t } from '../i18n.js';
import { html, raw } from '../html.js';
import { formatBytes, formatDate } from '../format.js';
import { signedUrl } from '../signed-url.js';
import { showToast, showActionToast, showConfirmToast } from '../toast.js';
import { restoreFromBin } from './image-viewer/actions.js';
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
const KIND_ICONS = {
  video: 'clapperboard',
  photo: 'image',
  audio: 'music',
  document: 'file-text',
  archive: 'file-archive',
  disk_image: 'package',
  backup: 'save',
};
const MAX_SETS = 200; // sets in one request to the server
const MAX_MOVES = 1000; // copies in one request

const icon = (/** @type {string} */ name, cls = 'dup-ic') =>
  raw(`<svg class="zi ${cls}" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-${name}" /></svg>`);

/** The copy a set keeps until the person picks another: the server's suggestion, else the oldest. */
export function defaultKeep(set) {
  if (set.keep && set.files.some((f) => f.path === set.keep)) return set.keep;
  return (set.files.find((f) => f.oldest) || set.files[0])?.path || '';
}

/** "Holidays/2025": a folder's last two parts (its whole path is the title). */
export function shortFolder(/** @type {string} */ dir) {
  const parts = String(dir || '')
    .split('/')
    .filter(Boolean);
  return parts.slice(-2).join('/') || '/';
}

const pixels = (f) => (f.width || 0) * (f.height || 0);
const when = (f) => String(f.taken_at || '').slice(0, 19) || (f.mtime ? new Date(f.mtime * 1000).toISOString() : '');

/** What sets each copy apart: in a look-alike set the largest picture and the oldest one (only
 *  where they differ); identical files say Newest and Oldest. */
export function marksOf(set) {
  if (set.kind !== 'photo-alike')
    return set.files.map((f) => [
      f.newest && !f.oldest ? t('fsp.newest', 'Newest') : '',
      f.oldest && !f.newest ? t('fsp.oldest', 'Oldest') : '',
    ]);
  const px = set.files.map(pixels);
  const times = set.files.map(when).filter(Boolean);
  const first = times.length ? times.reduce((a, b) => (b < a ? b : a)) : '';
  const sameTime = new Set(times).size < 2;
  return set.files.map((f, i) => [
    px[i] && px[i] === Math.max(...px) && new Set(px).size > 1 ? t('dup.larger', 'Larger') : '',
    !sameTime && when(f) === first ? t('dup.older', 'Older') : '',
  ]);
}

/** Whether moving the copies other than `keep` would move any (the person may change their folder). */
export function anyToMove(set, keep) {
  return set.files.some((f) => f.path !== keep && f.may_move !== false);
}

function picHtml(f, set, photos) {
  if (f.file_id && f.thumb !== false) {
    const v = f.thumb_edge ? `?v=${f.thumb_edge}` : '';
    const img = html`<img src="${signedUrl(`/api/media/thumbnail/${f.file_id}${v}`)}" alt="" loading="lazy" decoding="async">`;
    return photos
      ? html`<span class="dup-pic is-open" data-dup-open="${f.path}">${img}</span>`
      : html`<span class="dup-pic">${img}</span>`;
  }
  return html`<span class="dup-pic is-icon">${icon(KIND_ICONS[set.kind] || (set.kind === 'photo-alike' ? 'image' : 'files'), 'dup-kind')}</span>`;
}

function itemHtml(f, i, set, keep, marks, { canMove, photos }) {
  const kept = f.path === keep;
  const size = f.size ?? set.size;
  const facts = [size ? formatBytes(size) : '', f.width && f.height ? `${f.width} × ${f.height}` : '']
    .filter(Boolean)
    .join(' · ');
  const at = when(f);
  const name = `dupn-${set.id}-${i}`;
  return html`<li class="dup-item${kept ? ' is-keep' : ''}" data-may="${f.may_move === false ? '0' : '1'}">
    ${picHtml(f, set, photos)}
    <span class="dup-marks">${marks.filter(Boolean).map((m) => html`<span class="dup-mark">${m}</span>`)}</span>
    <span class="dup-name" id="${name}">${f.name}</span>
    ${facts ? html`<span class="dup-fact">${facts}</span>` : ''}
    ${f.raw ? html`<span class="dup-fact" title="${t('rawp.tile', '{name}, with a RAW file', { name: f.name })}">RAW</span>` : ''}
    ${at ? html`<span class="dup-fact">${formatDate(at, { day: 'numeric', month: 'short', year: 'numeric' }, '')}</span>` : ''}
    <span class="dup-fact dup-folder" title="${f.dir}">${shortFolder(f.dir)}</span>
    ${canMove && f.may_move === false ? html`<span class="dup-fact dup-ro">${t('dup.read_only', 'You may not change this folder')}</span>` : ''}
    ${
      canMove
        ? html`<button type="button" class="dup-pick" data-dup-pick="${set.id}" data-path="${f.path}" aria-pressed="${kept ? 'true' : 'false'}" aria-describedby="${name}">${icon('check')}${t('fsp.keep', 'Keep')}</button>`
        : ''
    }
  </li>`;
}

function keepBtnHtml(set, keep) {
  const any = anyToMove(set, keep);
  return html`<button type="button" class="btn-pill-toggle is-primary" data-dup-move="${set.id}" title="${any ? '' : t('dup.read_only', 'You may not change this folder')}" ${any ? '' : 'disabled'}>${t('iv.la_keep_this', 'Keep this one')}</button>`;
}

/**
 * One set as a card: what it is and the space its other copies take, its copies side by side,
 * and its buttons. `canMove` false (a guest in Photos) leaves out the picks and Keep this one;
 * `photos` adds Photos' own Not look-alikes and Open.
 */
export function setHtml(set, keep = defaultKeep(set), { canMove = true, photos = false } = {}) {
  const marks = marksOf(set);
  const keptFile = set.files.find((f) => f.path === keep) || set.files[0];
  const title = photos
    ? keptFile?.name || ''
    : `${(KIND_NAMES[set.kind] || KIND_NAMES.other)()}${set.size ? ` · ${t('fsp.each', '{size} each', { size: formatBytes(set.size) })}` : ''}`;
  return html`<section class="dup-card" data-dup-set="${set.id}" aria-labelledby="dupt-${set.id}">
    <div class="dup-card-head"><h3 class="dup-card-title" id="dupt-${set.id}">${title}</h3><span class="dup-card-free">${t('dup.saves', '{size} to free', { size: formatBytes(set.wasted) })}</span></div>
    <ul class="dup-strip">${set.files.map((f, i) => itemHtml(f, i, set, keep, marks[i], { canMove, photos }))}</ul>
    <div class="dup-card-acts">
      ${canMove ? keepBtnHtml(set, keep) : ''}
      ${
        photos
          ? html`<button type="button" class="btn-pill-toggle" data-dup-notalike="${set.id}">${t('phsame.not_alike', 'Not look-alikes')}</button>
        <button type="button" class="btn-pill-toggle" data-dup-openset="${set.id}">${t('gs.open', 'Open')}</button>`
          : ''
      }
    </div>
  </section>`;
}

/** A pick pressed: that copy is the one its set keeps (the card changes in place, focus stays). */
export function pick(/** @type {HTMLElement} */ btn, sets) {
  const card = btn.closest('[data-dup-set]');
  const set = sets.find((s) => s.id === btn.dataset.dupPick);
  if (!card || !set) return;
  for (const b of card.querySelectorAll('[data-dup-pick]')) {
    const on = b === btn;
    b.setAttribute('aria-pressed', on ? 'true' : 'false');
    b.closest('.dup-item')?.classList.toggle('is-keep', on);
  }
  const move = /** @type {HTMLButtonElement|null} */ (card.querySelector('[data-dup-move]'));
  if (move) {
    const any = anyToMove(set, btn.dataset.path || '');
    move.disabled = !any;
    move.title = any ? '' : t('dup.read_only', 'You may not change this folder');
  }
}

/** The copy kept in each set, as the person picked it (or the default). */
export function keptIn(root, sets) {
  const out = {};
  for (const s of sets) {
    const picked = /** @type {HTMLElement|null} */ (
      root.querySelector(`[data-dup-pick="${CSS.escape(s.id)}"][aria-pressed="true"]`)
    );
    out[s.id] = picked?.dataset.path || defaultKeep(s);
  }
  return out;
}

/** What the server is asked to move: per set, the copy kept and the others the person may change. */
export function plan(sets, kept) {
  return sets.map((s) => ({
    keep: kept[s.id],
    move: s.files.filter((f) => f.path !== kept[s.id] && f.may_move !== false).map((f) => f.path),
  }));
}

/** The plan in requests the server takes: at most MAX_SETS sets and MAX_MOVES copies each. */
export function batches(steps) {
  const out = [];
  let cur = [];
  let moves = 0;
  for (const s of steps) {
    if (cur.length && (cur.length >= MAX_SETS || moves + s.move.length > MAX_MOVES)) {
      out.push(cur);
      cur = [];
      moves = 0;
    }
    cur.push(s);
    moves += s.move.length;
  }
  if (cur.length) out.push(cur);
  return out;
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

async function send(source, steps) {
  /** @type {any[]} */
  const results = [];
  let freed = 0;
  for (const part of batches(steps)) {
    let body;
    try {
      body = await api.post('/api/fs/duplicates/bin', { source, sets: part });
    } catch (e) {
      showToast(t('dup.failed', "Couldn't move it: {error}", { error: e?.message || '' }), 'error');
      break;
    }
    results.push(...(body.results || []));
    freed += body.freed_bytes || 0;
  }
  return { results, freed };
}

/** How many days the bins keep an item: the household's rule in Files' Settings (30 unless read). */
export async function binDays() {
  try {
    const s = await api.get('/api/fs/settings');
    return Number(s?.bin?.keep_days) || 30;
  } catch {
    return 30; // the rule could not be read: the server's own default
  }
}

/**
 * Asks once (how many copies, their size, and how long the Bin keeps them: the household's rule,
 * or less when it gets full, A11-UX-7), then moves the other copies of `sets` to the Recycle Bin. `done(results)` gets the server's answer per copy; a
 * toast says how much was freed, with Undo (`restored()` after it put them back), and why any
 * copy stayed. `photos` words the question for pictures.
 */
export async function confirmMove(source, sets, kept, done, { photos = false, restored = () => {} } = {}) {
  const steps = plan(sets, kept).filter((p) => p.move.length);
  const moving = new Set(steps.flatMap((p) => p.move));
  if (!moving.size) return;
  const sizes = new Map(sets.flatMap((s) => s.files.map((f) => [f.path, f.size ?? s.size ?? 0])));
  // a RAW + JPEG pair is one photo: its RAW file goes to the Bin with the JPEG (A11-QA-12)
  for (const f of sets.flatMap((s) => s.files)) {
    if (f.raw?.path && moving.has(f.path)) {
      moving.add(f.raw.path);
      sizes.set(f.raw.path, f.raw.size || 0);
    }
  }
  const n = moving.size;
  const days = await binDays();
  const size = formatBytes([...moving].reduce((sum, p) => sum + (sizes.get(p) || 0), 0));
  const msg = photos
    ? t(
        'phsame.ask',
        'Pictures to move to the Bin: {n} ({size}). The Bin keeps them for {days} days, or less if it gets full, so you can put them back. The picture you keep in each set stays.',
        { n, size, days }
      )
    : t(
        'fsp.confirm_msg',
        'Copies to move to the Bin: {n} ({size}). The Bin keeps them for {days} days, or less if it gets full, so you can put them back. The copy you keep in each set stays.',
        { n, size, days }
      );
  showConfirmToast(
    t('dup.confirm_title', 'Move to the Bin?'),
    msg,
    async () => {
      const { results, freed } = await send(source, steps);
      const ids = results.filter((r) => r.ok && r.trash_id).map((r) => r.trash_id);
      const stayed = results.filter((r) => !r.ok);
      if (results.some((r) => r.ok))
        showActionToast(
          t('fsp.moved', 'Moved to the Bin: {size} is freed when the Bin is emptied', { size: formatBytes(freed) }),
          t('fm.undo', 'Undo'),
          async () => {
            if (ids.length && (await restoreFromBin(ids))) restored();
          }
        );
      if (stayed.length)
        showToast(
          t('fsp.stayed', '{name} stayed: {why}', {
            name: stayed[0].path.split('/').pop(),
            why: reasonText(stayed[0]),
          }),
          'info'
        );
      done(results);
    },
    null,
    { okText: t('dup.to_bin', 'Move to the Bin') }
  );
}
