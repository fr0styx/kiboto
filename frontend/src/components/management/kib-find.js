// Kib › Find photos and files (kibcv-d, the KibFind board): results only, never a written answer.
// Recent searches and the person's Immich down the left; the search field with "In:" and Search;
// the kinds as chips with their counts and the sort; what Kib looked for with the match mode; the
// results grouped as Photos, Documents, and Videos and audio; a line on sleeping drives with "Ask Kib
// about these"; and the chosen result on the right. A question typed here is offered to Ask.
// Search reads only the index on the fast drive, so no sleeping drive wakes for it.
import { api } from '../../api.js';
import { t } from '../../i18n.js';
import { escapeHtml, copyText } from '../../utils.js';
import { showToast } from '../../toast.js';
import { signedUrl, SHORT_URL_SECS } from '../../signed-url.js';
import { formatBytes, formatDateTime } from '../../format.js';
import { KibotoEventBus } from '../../event-bus.js';
import { ki } from '../kib-icons.js';
import { immichResultsHtml } from '../immich-settings.js';
import { selectedTags } from './doc-filters.js';
import { selectedPhotoFilters, hasPhotoFilters } from './photo-filters.js';
import { aiHistoryKey } from './ai-formatters.js';
import { folderTrail, parentOf } from './kib-answer.js';
import '../../styles/kib-find.css';
import { attachFilterChipBar } from '../../ui/mobile-primitives.js';

const esc = (s) => escapeHtml(String(s ?? ''));
/** Photos drawn in the grid when every kind is shown; the Photos chip shows them all. */
export const PHOTO_ROW = 10;
const HISTORY_MAX = 8;
/** What the search asks for; the server's sort words. */
export const SORTS = { relevance: 'relevance', newest: 'mtime', oldest: 'oldest' };

/** What the person chose: the kind, the match mode, the sort; the last results and the one shown. */
const S = {
  type: 'all',
  match: 'semantic',
  sort: 'relevance',
  /** @type {any[]} */ results: [],
  /** @type {any} */ last: null,
  /** @type {any} */ chosen: null,
};
let history = /** @type {string[]} */ ([]);
let historyOwner = /** @type {string | null} */ (null);

/** The search words in the field. */
export function findQuery() {
  const el = /** @type {HTMLInputElement | null} */ (document.getElementById('ai-rag-query-input'));
  return String(el?.value || '').trim();
}

/** The kind of a result: photos, documents, videos, audio or folders. */
export function kindOf(item) {
  const c = String(item?.category_type || item?.file_category || '');
  if (c === 'images' || c === 'photos') return 'photos';
  if (c === 'videos' || c === 'audio' || c === 'folders') return c;
  if (item?.media_type === 'photo' && c !== 'documents') return 'photos';
  return 'documents';
}

/** "How do I …", "Wann ist …?": words that ask rather than name what to find. */
const ASKS =
  /^(how|what|when|where|which|who|why|can|could|does|do|did|is|are|should|will|wie|was|wann|wo|welche[rsmn]?|wer|warum|kann|ist|sind|cómo|como|qué|que|cuándo|dónde|cuál|quién|por qué|comment|quoi|quand|où|quel(le)?s?|qui|pourquoi|est-ce)\b/i;

/** True when the words read as a question for Ask rather than things to find. */
export function looksLikeQuestion(q) {
  const s = String(q || '').trim();
  if (!s) return false;
  return (
    /[?？]$/.test(s) || (ASKS.test(s) && s.split(/\s+/).length >= 3) || /^(为什么|怎么|如何|什么|哪|谁|是否)/.test(s)
  );
}

/** The results by kind, in the server's order. */
export function groupResults(items) {
  const g = { photos: [], documents: [], media: [], folders: [] };
  for (const it of items || []) {
    const k = kindOf(it);
    if (k === 'photos') g.photos.push(it);
    else if (k === 'videos' || k === 'audio') g.media.push(it);
    else if (k === 'folders') g.folders.push(it);
    else g.documents.push(it);
  }
  return g;
}

/** How many of each kind the search found, from its groups (what the chips say). */
export function kindCounts(groups) {
  const n = (v) => Number(typeof v === 'object' && v ? v.count : v) || 0;
  const c = {
    photos: n(groups?.images ?? groups?.photos),
    documents: n(groups?.documents),
    videos: n(groups?.videos),
    audio: n(groups?.audio),
    folders: n(groups?.folders),
  };
  return { all: c.photos + c.documents + c.videos + c.audio + c.folders, ...c };
}

/** The chips' words. */
const KIND_WORDS = {
  all: () => t('mw.all', 'All'),
  photos: () => t('ai.stat_photos', 'Photos'),
  documents: () => t('mw.documents', 'Documents'),
  videos: () => t('mw.videos', 'Videos'),
  audio: () => t('mw.audio', 'Audio'),
  folders: () => t('mw.folders', 'Folders'),
};

/** The chips with their counts; a kind with none is greyed out (still a target, but nothing to show). */
export function setKindCounts(counts) {
  document.querySelectorAll('#ai-search-filetype-bar [data-filetype]').forEach((el) => {
    const chip = /** @type {HTMLButtonElement} */ (el);
    const kind = chip.dataset.filetype || 'all';
    const n = counts ? counts[kind] : null;
    const words = (KIND_WORDS[kind] || (() => kind))();
    chip.innerHTML = kindChipHtml(words, n);
    chip.classList.toggle('is-none', n === 0 && kind !== 'all');
  });
}

/** One chip's words and count. */
export function kindChipHtml(words, n) {
  return `<span>${esc(words)}</span>${n === null || n === undefined ? '' : `<span class="kibf-n">${esc(n)}</span>`}`;
}

/** Where a file is, as a person reads it: its last folders. */
export function placeWords(path, depth = 2) {
  const trail = folderTrail(path).split(' › ').filter(Boolean);
  return trail.slice(-depth).join(' › ');
}

/** "Strong match", "Good match" or "Loose match", from the result's score. */
export function matchWords(item) {
  const s = Number(item?.score || 0);
  if (s >= 0.6) return { key: 'strong', text: t('kfind.strong', 'Strong match') };
  if (s >= 0.35) return { key: 'good', text: t('kfind.good', 'Good match') };
  return { key: 'loose', text: t('kfind.loose', 'Loose match') };
}

/** How it was found, in words. */
export function foundBy(item) {
  if (kindOf(item) === 'photos' && (item?.meaning_match || item?.compositional_match))
    return t('kfind.by_picture', 'Found by what is in the picture, not by its name.');
  if (S.match === 'audio' || kindOf(item) === 'audio') return t('kfind.by_speech', 'Found by the words spoken in it.');
  return t('kfind.by_words', 'Found by the words in it.');
}

/** @type {Intl.DateTimeFormatOptions} */
const TAKEN_AT = {
  weekday: 'short',
  day: 'numeric',
  month: 'short',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
};
const KIND_ICON = { photos: 'photo', documents: 'doc', videos: 'video', audio: 'mic', folders: 'folder' };

/** A photo in the grid. */
function photoCell(it) {
  const name = it.name || it.file_name || '';
  const id = it.file_id || it.id;
  const src = signedUrl(it.thumbnail_url || (id ? `/api/media/thumbnail/${id}` : ''));
  return `<button type="button" class="kibf-ph ai-visual-photo-card" data-path="${esc(it.path || it.file_path)}" data-name="${esc(name)}" data-file-id="${esc(id)}" data-category="photos" aria-label="${esc(name)}" title="${esc(name)}">
      <img src="${esc(src)}" alt="" loading="lazy" decoding="async" data-img-fallback="hide"></button>`;
}

/** A document, video or song as a card: its icon, name, where it is and the line that matched. */
function fileCard(it) {
  const kind = kindOf(it);
  const name = it.name || it.file_name || '';
  const line = String(it.excerpt || '')
    .replace(/\s+/g, ' ')
    .trim();
  const said = line
    ? kind === 'audio'
      ? t('kfind.said', 'said “{words}”', { words: line.slice(0, 80) })
      : `“${line.slice(0, 80)}”`
    : '';
  const sub = [placeWords(it.path || it.file_path), said].filter(Boolean).join(' · ');
  const ext = (name.split('.').pop() || '').toLowerCase();
  return `<button type="button" class="kibf-card ai-citation-card" data-path="${esc(it.path || it.file_path)}" data-name="${esc(name)}" data-file-id="${esc(it.file_id || it.id)}" data-category="${esc(kind)}">
      <span class="kibf-card-ico is-${esc(kind)}${ext === 'pdf' ? ' is-pdf' : ''}">${ki(/** @type {any} */ (KIND_ICON[kind]) || 'doc', 18)}</span>
      <span class="kibf-card-words"><b>${esc(name)}</b><span>${esc(sub)}</span></span>
    </button>`;
}

/** A group's head: its name, how many, and what to do with all of them. */
function groupHead(title, n, extra = '') {
  return `<div class="kibf-group-h"><h3>${esc(title)}</h3><span class="kibf-group-n">${esc(n)}</span>${extra}</div>`;
}

/** The sort in words for the photo group's head. */
function sortWords() {
  if (S.sort === 'newest') return t('kfind.newest_first', 'newest first');
  if (S.sort === 'oldest') return t('kfind.oldest_first', 'oldest first');
  return t('kfind.best_first', 'best match first');
}

/** The folder most of the photos are in, for Photos to open on. */
export function photosFolder(photos) {
  const counts = new Map();
  for (const p of photos)
    counts.set(parentOf(p.path || p.file_path), (counts.get(parentOf(p.path || p.file_path)) || 0) + 1);
  return [...counts.entries()].sort((a, b) => b[1] - a[1])[0]?.[0] || '';
}

/**
 * The results as the board groups them.
 * @param {any[]} items
 * @param {ReturnType<typeof kindCounts>} counts
 * @param {string} type the chosen kind
 */
export function resultsHtml(items, counts, type = 'all') {
  const g = groupResults(items);
  const parts = [];
  if (g.photos.length) {
    const shown = type === 'all' ? g.photos.slice(0, PHOTO_ROW) : g.photos;
    const n = counts?.photos || g.photos.length;
    const all = n === 1 ? t('kibc.open_one', 'Open in Photos') : t('kibc.open_all', 'Open all {n} in Photos', { n });
    parts.push(`<section class="kibf-group is-photos" aria-label="${esc(t('ai.stat_photos', 'Photos'))}">
        ${groupHead(t('ai.stat_photos', 'Photos'), `${n} · ${sortWords()}`, `<button type="button" class="kibw-link kibf-all" data-kibf="photos-open" data-folder="${esc(photosFolder(g.photos))}">${esc(all)}</button>`)}
        <div class="kibf-ph-grid">${shown.map(photoCell).join('')}</div></section>`);
  }
  if (g.documents.length)
    parts.push(`<section class="kibf-group" aria-label="${esc(t('mw.documents', 'Documents'))}">
        ${groupHead(t('mw.documents', 'Documents'), counts?.documents || g.documents.length)}
        <div class="kibf-cards">${g.documents.map(fileCard).join('')}</div></section>`);
  if (g.media.length)
    parts.push(`<section class="kibf-group" aria-label="${esc(t('kfind.media', 'Videos and audio'))}">
        ${groupHead(t('kfind.media', 'Videos and audio'), (counts?.videos || 0) + (counts?.audio || 0) || g.media.length)}
        <div class="kibf-cards">${g.media.map(fileCard).join('')}</div></section>`);
  if (g.folders.length)
    parts.push(`<section class="kibf-group" aria-label="${esc(t('mw.folders', 'Folders'))}">
        ${groupHead(t('mw.folders', 'Folders'), counts?.folders || g.folders.length)}
        <div class="kibf-cards">${g.folders.map(fileCard).join('')}</div></section>`);
  return parts.join('');
}

/** What Kib understood from the words: the things and colours it looked for. */
export function lookedForHtml(intent) {
  const colours = Array.isArray(intent?.auto_colors) ? intent.auto_colors : [];
  const scenes = Array.isArray(intent?.auto_scenes) ? intent.auto_scenes : [];
  const words = scenes.length
    ? scenes
    : (Array.isArray(intent?.tokens) ? intent.tokens : []).filter((w) => !colours.includes(w)).slice(0, 4);
  const chips = [
    ...words.map((w) => `<span class="kibf-word">${esc(w)}</span>`),
    ...colours.map((c) => `<span class="kibf-word"><i class="kibf-dot" data-colour="${esc(c)}"></i>${esc(c)}</span>`),
  ];
  return chips.length
    ? `<span class="kibf-looked-h">${ki('spark', 14)}<span>${esc(t('kfind.looked_for', 'Looked for'))}</span></span>${chips.join('')}`
    : '';
}

/** The folders Kib reads that wait for their drive, by name. */
function asleepFolders(status) {
  const watched = new Set(status?.watched_paths || []);
  return (status?.available_folders || [])
    .filter((f) => f?.in_standby && (!watched.size || watched.has(f.path)))
    .map(
      (f) =>
        String(f.path || '')
          .split('/')
          .filter(Boolean)
          .pop() || ''
    );
}

/** The line under the results: search reads only what Kib has read, and what waits for a drive. */
export function footWords(res, status) {
  const waiting =
    Number(res?.standby_guard?.deferred_queue_count ?? status?.index_stats?.deferred_queue_count ?? 0) || 0;
  const lead = t('kfind.foot', 'Searches only what Kib has read, so sleeping drives stay asleep.');
  if (!waiting) return lead;
  const asleep = asleepFolders(status);
  const more =
    asleep.length === 1
      ? t('kfind.foot_one', '{folder} is asleep: {many} of its files wait to be read.', {
          folder: asleep[0],
          many: waiting,
        })
      : t('kfind.foot_many', '{many} files on sleeping drives wait to be read.', { many: waiting });
  return `${lead} ${more}`;
}

/** The right-hand panel: the chosen result, how it matched, where else it is, and what to do with it. */
export function previewHtml(it) {
  const kind = kindOf(it);
  const name = it.name || it.file_name || '';
  const id = it.file_id || it.id;
  const pic = kind === 'photos' || kind === 'videos';
  const src = pic ? signedUrl(it.thumbnail_url || (id ? `/api/media/thumbnail/${id}` : '')) : '';
  const when = it.taken_at
    ? t('kfind.taken', 'Taken {when}', { when: formatDateTime(Number(it.taken_at) * 1000, TAKEN_AT) })
    : it.mtime
      ? t('kfind.changed', 'Changed {when}', { when: formatDateTime(Number(it.mtime) * 1000, { dateStyle: 'medium' }) })
      : '';
  const size = it.size_bytes ? formatBytes(Number(it.size_bytes)) : '';
  const m = matchWords(it);
  const said = it.caption
    ? `<p>${esc(t('kfind.kib_says', 'Kib’s description: “{words}”', { words: it.caption }))}</p>`
    : it.excerpt
      ? `<p>“${esc(String(it.excerpt).replace(/\s+/g, ' ').trim().slice(0, 200))}”</p>`
      : '';
  const also =
    Array.isArray(it.also_at) && it.also_at.length
      ? `<div class="kibf-also"><b>${esc(pic ? t('kfind.also_photo', 'The same photo is also in') : t('kfind.also_file', 'The same file is also in'))}</b>${it.also_at
          .slice(0, 4)
          .map(
            (p) =>
              `<button type="button" class="kibw-link" data-kibf="also" data-path="${esc(p)}">${esc(placeWords(p) || p)}</button>`
          )
          .join('')}</div>`
      : '';
  const fav = Boolean(it.is_favorite);
  const btn = (act, icon, words, cls = '') =>
    `<button type="button" class="kibf-btn${cls}" data-kibf="${act}">${icon ? ki(icon, 15) : ''}<span>${esc(words)}</span></button>`;
  return `<button type="button" class="kibw-ico kibf-close" data-kibf="close" aria-label="${esc(t('diagnostics.close_btn', 'Close'))}" title="${esc(t('diagnostics.close_btn', 'Close'))}">${ki('close', 16)}</button>
    ${pic ? `<div class="kibf-pv-img"><img src="${esc(src)}" alt="${esc(name)}" decoding="async" data-img-fallback="hide"></div>` : `<div class="kibf-pv-img is-file">${ki(/** @type {any} */ (KIND_ICON[kind]) || 'doc', 40)}</div>`}
    <h3 class="kibf-pv-name" title="${esc(name)}">${esc(name)}</h3>
    <p class="kibf-pv-where">${esc(folderTrail(it.path || it.file_path) || '/')}</p>
    ${when || size ? `<p class="kibf-pv-where">${esc([when, size].filter(Boolean).join(' · '))}</p>` : ''}
    <div class="kibf-match is-${m.key}"><b><i class="kibf-dot"></i>${esc(m.text)}</b>${said}<p class="kibf-soft">${esc(foundBy(it))}</p></div>
    ${also}
    <div class="kibf-acts">
      ${btn('open', '', t('gs.open', 'Open'), ' is-strong')}${btn('folder', '', t('kfind.show_folder', 'Show in folder'))}
      ${btn('download', '', t('preview.download', 'Download'))}${btn('share', '', t('fmmenu.share', 'Share…'))}
      ${btn('favourite', 'star', fav ? t('aiq.favorited', 'Favorited') : t('aiq.favorite', 'Favorite'), fav ? ' is-on' : '')}${btn('ask', 'spark', t('kfind.ask_about', 'Ask about it'), ' is-ask')}
    </div>`;
}

/** Shows the chosen result on the right (a page over the results on a phone). */
export function renderFindPreview(item) {
  const pane = document.getElementById('ai-preview-inspector-pane');
  if (!pane || !item) return;
  S.chosen = item;
  pane.hidden = false;
  pane.style.display = '';
  pane.innerHTML = previewHtml(item);
  document.getElementById('mgmt-pane-ai-rag')?.classList.add('has-preview');
  document.querySelectorAll('#ai-visual-results-grid [data-path]').forEach((el) => {
    const on = /** @type {HTMLElement} */ (el).dataset.path === String(item.path || item.file_path || '');
    el.classList.toggle('is-chosen', on);
    if (el.matches('.kibf-ph, .kibf-card')) el.setAttribute('aria-pressed', on ? 'true' : 'false');
  });
}

/** Closes the panel. */
function closePreview() {
  const pane = document.getElementById('ai-preview-inspector-pane');
  if (pane) pane.hidden = true;
  S.chosen = null;
  document.getElementById('mgmt-pane-ai-rag')?.classList.remove('has-preview');
  document.querySelectorAll('#ai-visual-results-grid .is-chosen').forEach((el) => el.classList.remove('is-chosen'));
}

/** Opens a file in the preview window, from the index alone. */
function openFile(it) {
  const path = it.path || it.file_path;
  const id = it.file_id || it.id;
  /** @type {any} */ (window).openFilePreviewModal?.(path, it.name || it.file_name, {
    standbySafe: true,
    fileId: id,
    excerpt: it.excerpt || '',
    thumbnailUrl: id ? `/api/media/thumbnail/${id}` : null,
  });
}

/** Opens Ask with the words filled in, and a file or folder to ask about. */
export async function handToAsk(words, focus = null) {
  const kw = await import('../kib-window.js');
  kw.showKibPane('mgmt-pane-ai-chat');
  const ai = await import('./ai.js');
  if (focus) ai.setAiChatFocus(focus.path, focus.name || '');
  const input = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('ai-chat-input'));
  if (input) {
    if (words) input.value = words;
    input.focus();
  }
}

/** The folder every shown result is in, when there is one (what "Ask Kib about these" asks about). */
export function commonFolder(items) {
  const dirs = (items || []).map((it) => parentOf(it.path || it.file_path)).filter(Boolean);
  if (!dirs.length) return '';
  let common = dirs[0].split('/');
  for (const d of dirs.slice(1)) {
    const p = d.split('/');
    let i = 0;
    while (i < common.length && common[i] === p[i]) i += 1;
    common = common.slice(0, i);
  }
  const folder = common.join('/');
  return folder.split('/').filter(Boolean).length >= 3 ? folder : ''; // not /mnt/user itself
}

/** What the panel's buttons do. */
async function previewAct(act, el) {
  const it = S.chosen;
  if (!it && act !== 'close') return;
  const path = String(it?.path || it?.file_path || '');
  const name = it?.name || it?.file_name || path.split('/').pop() || '';
  if (act === 'close') return closePreview();
  if (act === 'open') return openFile(it);
  if (act === 'folder' || act === 'also') {
    const dir = act === 'also' ? parentOf(el.dataset.path || '') : parentOf(path);
    if (typeof (/** @type {any} */ (window).openFileManager) === 'function')
      /** @type {any} */ (window).openFileManager(dir);
    else KibotoEventBus.emit('window:open', { id: 'files', path: dir });
    return;
  }
  if (act === 'download') {
    const a = Object.assign(document.createElement('a'), {
      href: signedUrl(`/api/fs/download?path=${encodeURIComponent(path)}`, SHORT_URL_SECS),
      download: name,
    });
    document.body.appendChild(a);
    a.click();
    a.remove();
    return;
  }
  if (act === 'share') {
    try {
      const m = await import('../fm-share-dialog.js');
      m.openShareLinkModal(path, name, el);
    } catch {
      await copyText(signedUrl(`${window.location.origin}/api/fs/download?path=${encodeURIComponent(path)}`)).catch(
        () => {}
      );
      showToast(t('toast.share_path', 'Share path: {fPath}', { fPath: path }), 'info');
    }
    return;
  }
  if (act === 'favourite') {
    try {
      const r = await api.post('/api/media/favorites', { file_path: path });
      it.is_favorite = Boolean(r?.is_favorite);
      renderFindPreview(it);
      showToast(
        it.is_favorite
          ? t('aiq.fav_added', 'Added "{name}" to favorites', { name })
          : t('aiq.fav_removed', 'Removed "{name}" from favorites', { name }),
        'success'
      );
    } catch (err) {
      showToast(
        t('toast.failed_to_toggle_favorite', 'Failed to toggle favorite: {error}', { error: err.message }),
        'error'
      );
    }
    return;
  }
  if (act === 'ask') await handToAsk('', { path, name });
}

// ---------------------------------------------------------------- recent searches (only yours)

function loadHistory() {
  const key = aiHistoryKey();
  if (key === historyOwner) return;
  historyOwner = key;
  history = [];
  try {
    localStorage.removeItem('kiboto_ai_search_history'); // the old shared list: whose it was is unknown
    const saved = key ? JSON.parse(localStorage.getItem(key) || '[]') : [];
    if (Array.isArray(saved)) history = saved.slice(0, HISTORY_MAX);
  } catch {
    /* storage off: no history */
  }
}

/** Keeps a search at the top of the person's recent searches. */
export function recordSearch(query) {
  const clean = String(query || '').trim();
  if (!clean) return;
  loadHistory();
  history = [clean, ...history.filter((q) => q.toLowerCase() !== clean.toLowerCase())].slice(0, HISTORY_MAX);
  try {
    const key = aiHistoryKey();
    if (key) localStorage.setItem(key, JSON.stringify(history));
  } catch {
    /* storage off: kept for this page only */
  }
  renderFindHistory();
}

/** Forgets the person's recent searches. */
export function clearHistory() {
  loadHistory();
  history = [];
  try {
    const key = aiHistoryKey();
    if (key) localStorage.removeItem(key);
  } catch {
    /* storage off */
  }
  renderFindHistory();
}

/** The list of recent searches, the current one marked. */
export function historyHtml(list, current = '') {
  return list
    .map(
      (q) =>
        `<li><button type="button" class="kibf-recent ai-history-chip${q.toLowerCase() === current.toLowerCase() ? ' is-on' : ''}" data-query="${esc(q)}">${ki('clock', 15)}<span>${esc(q)}</span></button></li>`
    )
    .join('');
}

export function renderFindHistory() {
  loadHistory();
  const list = document.getElementById('ai-history-chips');
  const clear = /** @type {HTMLButtonElement | null} */ (document.getElementById('btn-ai-clear-history'));
  if (!list) return;
  list.innerHTML = historyHtml(history, findQuery());
  if (clear) clear.hidden = !history.length;
  const none = document.getElementById('kibf-recent-none');
  if (none) none.hidden = history.length > 0;
}

// ---------------------------------------------------------------- the search

/** What the tab does, before anyone searched. */
export function emptyHtml() {
  return `<div class="kibf-empty ai-rag-initial-placeholder">${ki('search', 28)}
      <b data-i18n="ai.onboarding_title">${esc(t('ai.onboarding_title', 'Search your files and photos'))}</b>
      <span data-i18n="ai.onboarding_desc">${esc(t('ai.onboarding_desc', 'Ask a question or browse indexed photos and documents. Search reads only the index on this Kiboto, so sleeping drives stay asleep.'))}</span></div>`;
}

/** A line in place of the results: waiting, nothing found, or what went wrong. */
const lineHtml = (cls, words, role = 'status') => `<p class="${cls}" role="${role}">${esc(words)}</p>`;

/** Before anyone searched: what the tab does, in words. */
export function renderFindEmpty() {
  const grid = document.getElementById('ai-visual-results-grid');
  if (grid) grid.innerHTML = emptyHtml();
  const looked = document.getElementById('ai-visual-intent-banner');
  if (looked) looked.innerHTML = '';
  const q = document.getElementById('kibf-question');
  if (q) q.hidden = true;
  setKindCounts(null);
  closePreview();
  S.results = [];
  S.last = null;
}

/** Says, above the results, that the words read as a question, with the way to Ask. */
function markQuestion(q) {
  const box = document.getElementById('kibf-question');
  if (box) box.hidden = !looksLikeQuestion(q);
}

/** The status Kib last reported, for the line on sleeping drives (read from the index only). */
let statusCache = null;
async function kibStatus() {
  if (statusCache) return statusCache;
  statusCache = await api.get('/api/media/status').catch(() => null);
  setTimeout(() => {
    statusCache = null;
  }, 60000);
  return statusCache;
}

/**
 * Searches the index and draws the results.
 * @param {string | null} [rawQuery] the words; the field's when not given
 */
export async function runFind(rawQuery = null) {
  const q = (rawQuery !== null && rawQuery !== undefined ? String(rawQuery) : findQuery()).trim();
  const grid = document.getElementById('ai-visual-results-grid');
  if (!grid) return null;
  if (!q && !selectedTags().length && !hasPhotoFilters()) {
    renderFindEmpty();
    return { status: 'ok', results: [] };
  }
  if (q) recordSearch(q);
  markQuestion(q);
  grid.innerHTML = lineHtml('kibf-wait', t('player.searching', 'Searching…'));
  const scope =
    /** @type {HTMLSelectElement | null} */ (document.getElementById('ai-rag-scope-select'))?.value || 'all';
  const type = S.type === 'all' && scope !== 'all' ? scope : S.type;
  try {
    const res = await api.post('/api/media/search', {
      query: q,
      modality: type === 'all' ? 'photo' : type,
      file_type: type || 'all',
      match_tab: S.match || 'semantic',
      sort_by: SORTS[S.sort] || 'relevance',
      tags: selectedTags().length ? selectedTags() : undefined, // document filters (B8)
      ...Object.fromEntries(Object.entries(selectedPhotoFilters()).filter(([, v]) => v)), // AI-24
      limit: 48,
    });
    S.last = res;
    const counts = res?.category_groups ? kindCounts(res.category_groups) : null;
    setKindCounts(counts);
    const looked = document.getElementById('ai-visual-intent-banner');
    if (looked) {
      looked.innerHTML = q ? lookedForHtml(res?.parsed_intent) : '';
      // a colour Kib looked for is drawn in that colour (a plain colour word from the server only)
      looked.querySelectorAll('.kibf-dot[data-colour]').forEach((d) => {
        const c = /** @type {HTMLElement} */ (d).dataset.colour || '';
        if (/^[a-z]{3,12}$/.test(c)) /** @type {HTMLElement} */ (d).style.background = c;
      });
    }
    showDegraded(grid, Boolean(res?.degraded));
    const results = res?.results || res?.items || [];
    S.results = results;
    const immich = document.getElementById('ai-immich-strip');
    if (immich) immich.innerHTML = immichResultsHtml(res?.immich_results);
    if (!results.length) {
      const words = q || t('aiq.current_filter', 'current filter');
      grid.innerHTML = lineHtml(
        'kibf-none',
        t('kfind.none', 'Nothing Kib has read matches “{words}”. Try other words, or By words.', { words })
      );
      closePreview();
    } else {
      grid.innerHTML = resultsHtml(results, counts, S.type);
      const still = S.chosen && results.find((r) => (r.path || r.file_path) === (S.chosen.path || S.chosen.file_path));
      if (still) renderFindPreview(still);
      else closePreview();
    }
    const foot = document.getElementById('kibf-foot-words');
    if (foot) foot.textContent = footWords(res, await kibStatus());
    return res;
  } catch (err) {
    const error = err.message || String(err);
    grid.innerHTML = lineHtml(
      'kibf-none is-error',
      t('kfind.failed', 'The search did not work: {error}', { error }),
      'alert'
    );
    return null;
  }
}

/** "The AI search model didn't answer": the results match words only (AI-4). */
function showDegraded(grid, on) {
  let note = document.getElementById('ai-search-degraded');
  if (on && !note) {
    note = Object.assign(document.createElement('p'), { id: 'ai-search-degraded', className: 'ai-search-degraded' });
    note.setAttribute('role', 'status');
    grid.parentNode?.insertBefore(note, grid);
  }
  if (!note) return;
  note.textContent = t(
    'ai.search_degraded',
    "The AI search model didn't answer, so these results match words only. Try again in a moment."
  );
  note.hidden = !on;
}

/** Back to nothing chosen: the field, the kind, the mode and the sort. */
export function clearFind() {
  S.type = 'all';
  S.match = 'semantic';
  S.sort = 'relevance';
  const input = /** @type {HTMLInputElement | null} */ (document.getElementById('ai-rag-query-input'));
  if (input) input.value = '';
  const sort = /** @type {HTMLSelectElement | null} */ (document.getElementById('ai-search-sort-select'));
  if (sort) sort.value = 'relevance';
  markChosen();
  renderFindEmpty();
  renderFindHistory();
  input?.focus();
}

/** Marks the chosen kind and match mode. */
function markChosen() {
  document.querySelectorAll('#ai-search-filetype-bar [data-filetype]').forEach((c) => {
    const on = /** @type {HTMLElement} */ (c).dataset.filetype === S.type;
    c.classList.toggle('active', on);
    c.setAttribute('aria-pressed', on ? 'true' : 'false');
  });
  document.querySelectorAll('#ai-search-match-tabs [data-match-tab]').forEach((b) => {
    const on = /** @type {HTMLElement} */ (b).dataset.matchTab === S.match;
    b.classList.toggle('active', on);
    b.setAttribute('aria-checked', on ? 'true' : 'false');
  });
}

/** The tab's own controls, once. */
export function bindFind(root = document) {
  const pane = root.getElementById?.('mgmt-pane-ai-rag') || document.getElementById('mgmt-pane-ai-rag');
  if (!pane || pane.dataset.kibfBound) return;
  pane.dataset.kibfBound = '1';
  const input = /** @type {HTMLInputElement | null} */ (pane.querySelector('#ai-rag-query-input'));
  input?.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      runFind(input.value);
    }
  });
  pane.querySelector('#ai-search-sort-select')?.addEventListener('change', (e) => {
    S.sort = /** @type {HTMLSelectElement} */ (e.target).value || 'relevance';
    runFind();
  });
  pane.querySelector('#ai-rag-scope-select')?.addEventListener('change', () => runFind());
  const typeBar = /** @type {HTMLElement | null} */ (pane.querySelector('#ai-search-filetype-bar'));
  if (typeBar) attachFilterChipBar(typeBar);
  const matchBar = /** @type {HTMLElement | null} */ (pane.querySelector('#ai-search-match-tabs'));
  if (matchBar) attachFilterChipBar(matchBar);
  pane.addEventListener('click', (e) => {
    const el = /** @type {HTMLElement} */ (e.target);
    if (el.closest('#btn-ai-rag-ask')) return void runFind();
    if (el.closest('#btn-ai-visual-clear')) return clearFind();
    const kind = /** @type {HTMLElement | null} */ (el.closest('#ai-search-filetype-bar [data-filetype]'));
    if (kind) {
      S.type = kind.dataset.filetype || 'all';
      markChosen();
      return void runFind();
    }
    const mode = /** @type {HTMLElement | null} */ (el.closest('#ai-search-match-tabs [data-match-tab]'));
    if (mode) {
      S.match = mode.dataset.matchTab || 'semantic';
      markChosen();
      return void runFind();
    }
    const act = /** @type {HTMLElement | null} */ (el.closest('[data-kibf]'));
    if (act) return void onAct(act);
    const card = /** @type {HTMLElement | null} */ (el.closest('#ai-visual-results-grid [data-path]'));
    if (card) {
      const path = card.dataset.path || '';
      const it = S.results.find((r) => String(r.path || r.file_path) === path) || {
        path,
        name: card.dataset.name,
        file_id: card.dataset.fileId,
        category_type: card.dataset.category,
      };
      renderFindPreview(it);
    }
  });
  pane.addEventListener('dblclick', (e) => {
    const card = /** @type {HTMLElement | null} */ (
      /** @type {HTMLElement} */ (e.target).closest('#ai-visual-results-grid [data-path]')
    );
    if (card && S.chosen) openFile(S.chosen);
  });
  bindSide();
}

/** The things the tab's links and the panel's buttons do. */
async function onAct(el) {
  const act = el.dataset.kibf || '';
  if (act === 'question') return handToAsk(findQuery());
  if (act === 'ask-these') {
    const folder = commonFolder(S.results);
    return handToAsk(findQuery(), folder ? { path: folder, name: folder.split('/').pop() } : null);
  }
  if (act === 'photos-open') {
    const folder = el.dataset.folder || '';
    return import('../photos-app/photos-app.js').then((m) => m.openPhotos(folder ? { folder } : {})).catch(() => {});
  }
  return previewAct(act, el);
}

/** Recent searches in the window's left column. */
function bindSide() {
  const side = document.getElementById('kibf-side');
  if (!side || side.dataset.bound) return;
  side.dataset.bound = '1';
  side.addEventListener('click', (e) => {
    const el = /** @type {HTMLElement} */ (e.target);
    if (el.closest('#btn-ai-clear-history')) return clearHistory();
    const chip = /** @type {HTMLElement | null} */ (el.closest('.ai-history-chip'));
    if (!chip) return;
    const input = /** @type {HTMLInputElement | null} */ (document.getElementById('ai-rag-query-input'));
    if (input) input.value = chip.dataset.query || '';
    runFind(chip.dataset.query || '');
  });
}

/** The choices as they are (for tests). */
export function findState() {
  return { type: S.type, match: S.match, sort: S.sort, results: S.results, chosen: S.chosen };
}

/** Back to the defaults (for tests). */
export function _resetFind() {
  S.type = 'all';
  S.match = 'semantic';
  S.sort = 'relevance';
  S.results = [];
  S.last = null;
  S.chosen = null;
  history = [];
  historyOwner = null;
  statusCache = null;
}
