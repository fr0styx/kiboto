// One of Kib's answers as the KibChat board draws it (kibcv-a): the spark, the reply, "From your
// files" with a card per source, the photos it found with Open all in Photos and Make an album, the
// web pages it read, then Copy, Save as a note, Good answer, Wrong answer and How Kib answered. What
// Kib used to show on top of each answer (the model, its speed, the tools it ran, how well the
// sources back it) is under How Kib answered.
import { escapeHtml } from '../../utils.js';
import { t } from '../../i18n.js';
import { signedUrl } from '../../signed-url.js';
import { ki } from '../kib-icons.js';
import { citationPage, unsupportedHtml } from './ai-formatters.js';

const esc = (s) => escapeHtml(String(s ?? ''));
/** At most this many photos are drawn; the last says how many more there are. */
export const PHOTO_CELLS = 6;

/** The folders above a file, as a person reads them: "Household › Documents › Recipes". */
export function folderTrail(path) {
  const parts = String(path || '')
    .split('/')
    .filter(Boolean);
  parts.pop();
  return parts.slice(-3).join(' › ');
}

/** The parent folder of a file. */
export function parentOf(path) {
  const p = String(path || '');
  const i = p.lastIndexOf('/');
  return i > 0 ? p.slice(0, i) : '';
}

/** "1 source" / "{n} sources", without a plural rule in the boot texts. */
function sourcesWord(n) {
  return n === 1 ? t('kibc.one_source', '1 source') : t('kibc.n_sources', '{many} sources', { many: n });
}

/** A source card: the file, the folders it is in, the part of it Kib read. */
function sourceCard(c) {
  const name = c.name || (c.path ? String(c.path).split('/').pop() : t('kibc.document', 'Document'));
  const part = [c.breadcrumb, citationPage(c)].filter(Boolean).join(' · ');
  const isPhoto = /\.(jpe?g|png|heic|heif|jxl|webp|avif|gif)$/i.test(String(c.path || ''));
  return `<button type="button" class="kibc-src ai-citation-card" data-action="open-file-preview" data-path="${esc(c.path || '')}" data-name="${esc(name)}" title="${esc(c.excerpt || name)}">
      <span class="kibc-src-ico">${ki(isPhoto ? 'photo' : 'doc', 18)}</span>
      <span class="kibc-src-words"><b>${esc(name)}</b><span>${esc(folderTrail(c.path) || '—')}</span>${part ? `<code>${esc(part)}</code>` : ''}</span>
      <span class="kibc-src-next">${ki('next', 16)}</span>
    </button>`;
}

/** "From your files · 2 sources" and its cards. */
export function sourcesHtml(citations) {
  if (!citations.length) return '';
  return `<section class="kibc-sources ai-chat-doc-citations">
      <h4>${esc(t('kibc.from_files', 'From your files'))} · ${esc(sourcesWord(citations.length))}</h4>
      <div class="kibc-src-grid">${citations.map(sourceCard).join('')}</div>
    </section>`;
}

/** The photos Kib found, with the two things to do with them. */
export function photosHtml(photos) {
  if (!photos.length) return '';
  const shown = photos.slice(0, PHOTO_CELLS);
  const more = photos.length - shown.length;
  const cells = shown
    .map((p, i) => {
      const name = p.name || t('kibc.photo', 'Photo');
      const thumb = signedUrl(p.thumbnail_url || (p.file_id ? `/api/media/thumbnail/${p.file_id}` : ''));
      // a phone shows three: the third says how many more
      const plus =
        (more > 0 && i === shown.length - 1 ? `<span class="kibc-ph-more">+${more}</span>` : '') +
        (photos.length > 3 && i === 2 ? `<span class="kibc-ph-more is-phone">+${photos.length - 3}</span>` : '');
      return `<button type="button" class="kibc-ph ai-chat-photo-card" data-action="open-file-preview" data-path="${esc(p.path || '')}" data-name="${esc(name)}" title="${esc(name)}">${
        thumb
          ? `<img src="${esc(thumb)}" alt="${esc(name)}" loading="lazy" decoding="async">`
          : `<span class="kibc-ph-none">${ki('photo', 22)}</span>`
      }${plus}</button>`;
    })
    .join('');
  // the folder most of them are in, for Photos to open on
  const counts = new Map();
  for (const p of photos) counts.set(parentOf(p.path), (counts.get(parentOf(p.path)) || 0) + 1);
  const folder = [...counts.entries()].sort((a, b) => b[1] - a[1])[0]?.[0] || '';
  const all =
    photos.length === 1
      ? t('kibc.open_one', 'Open in Photos')
      : t('kibc.open_all', 'Open all {n} in Photos', { n: photos.length });
  return `<section class="kibc-photos ai-chat-photos-grid">
      <div class="kibc-ph-grid">${cells}</div>
      <div class="kibc-ph-acts">
        <button type="button" class="kibc-act is-strong" data-kibm="photos-open" data-folder="${esc(folder)}">${ki('photo', 15)}<span>${esc(all)}</span></button>
        <button type="button" class="kibc-act" data-kibm="album">${ki('plus', 15)}<span>${esc(t('kibc.album', 'Make an album'))}</span></button>
        <span class="kibc-ph-note">${esc(t('kibc.photo_note', 'Found by what is in the picture, not by name.'))}</span>
      </div>
    </section>`;
}

/** The web pages an answer read. */
export function webHtml(webSources) {
  if (!webSources.length) return '';
  return `<section class="kibc-web-src ai-chat-web-sources">
      <h4>${ki('globe', 13)} ${esc(t('kibc.from_web', 'From the web'))}</h4>
      <div class="kibc-web-links">${webSources
        .slice(0, 5)
        .map(
          (ws) =>
            `<a href="${esc(ws.url)}" target="_blank" rel="noopener noreferrer">${esc(ws.title || ws.source || t('kibc.page', 'Page'))} ↗</a>`
        )
        .join('')}</div>
    </section>`;
}

/** A tool Kib ran, as a quiet pill under How Kib answered. */
export function toolPill(tc) {
  const kind = tc.tool === 'browse_internet' || tc.tool === 'get_weather' ? 'is-web' : 'is-nas';
  return `<span class="ai-chat-tool-pill ${kind}" data-tool-name="${esc(tc.tool)}" title="${esc(tc.summary || tc.tool)}">${esc(tc.tool)}: ${esc(tc.summary || 'OK')}</span>`;
}

/** How Kib answered: the model, where it ran, its speed, the tools and how well the sources back it. */
function howHtml(res, model, answerTime) {
  const tel = res.llm_telemetry || {};
  const used = tel.active_model || res.active_model || model;
  const accel = tel.accelerator_tier ? tel.accelerator_label || '' : ''; // not reported: not shown
  const tools = Array.isArray(res.tools_called) ? res.tools_called : [];
  const score = res.grounding_confidence_score != null ? res.grounding_confidence_score : null;
  const backed = res.grounding_detail
    ? t('ai.grounded_sentences', '{n} of {total} sentences backed by the sources', {
        n: res.grounding_detail.supported,
        total: res.grounding_detail.total,
      })
    : score !== null
      ? t('aiq.grounded', '{pct}% Grounded', { pct: score })
      : '';
  const folder = res.folder_path
    ? `<span>${esc(t('aiq.scope', 'Folder Scope:'))} <code>${esc(res.folder_path)}</code></span>`
    : '';
  return `<div class="kibc-how" hidden>
      <div class="ai-chat-llm-proof-bar">
        <span class="ai-chat-model-pill">${esc(used)}</span>
        ${accel ? `<span class="ai-chat-accel">${esc(accel)}</span>` : ''}
        <span>${esc(tel.runtime_mode || t('kibc.no_model', 'No AI model (built-in tools only)'))}</span>
        ${tel.tokens_per_sec ? `<span>${esc(tel.tokens_per_sec)} tok/s</span>` : ''}
        <span>${esc(answerTime(res.elapsed_ms || tel.elapsed_ms || 0))}</span>
      </div>
      ${folder}
      ${backed ? `<span class="kibc-backed">${esc(backed)}</span>${unsupportedHtml(res.grounding_detail)}` : ''}
      ${tools.length ? `<div class="ai-chat-tools-trace">${tools.map(toolPill).join('')}</div>` : ''}
    </div>`;
}

/** Copy, Save as a note, Good answer, Wrong answer, How Kib answered. */
function actsHtml() {
  const act = (kind, icon, key, words, extra = '') =>
    `<button type="button" class="kibc-act" data-kibm="${kind}" title="${esc(t(key, words))}"${extra}>${ki(icon, 15)}<span>${esc(t(key, words))}</span></button>`;
  const mark = (kind, icon, key, words) =>
    `<button type="button" class="kibc-act is-icon" data-kibm="${kind}" aria-pressed="false" title="${esc(t(key, words))}" aria-label="${esc(t(key, words))}">${ki(icon, 15)}</button>`;
  return `<div class="kibc-acts">
      ${act('copy', 'doc', 'kibc.copy', 'Copy')}
      ${act('note', 'pin', 'kibc.note', 'Save as a note')}
      ${act('regenerate', 'refresh', 'kibc.regenerate', 'Regenerate')}
      ${mark('good', 'good', 'kibc.good', 'Good answer')}
      ${mark('wrong', 'wrong', 'kibc.wrong', 'Wrong answer')}
      ${mark('how', 'info', 'kibc.how', 'How Kib answered').replace('aria-pressed="false"', 'aria-expanded="false"')}
    </div>`;
}

/** The spark beside an answer; on a phone it is a "Kib" label above it. */
export function avatarHtml() {
  return `<span class="kibc-av" aria-hidden="true">${ki('spark', 18)}<span class="kibc-av-name">${esc(t('kibw.title', 'Kib'))}</span></span>`;
}

/**
 * The whole answer.
 * @param {any} res the answer as the server sends it, or as a saved chat keeps it
 * @param {string} model the model asked, when the answer does not name it
 * @param {{ markdown: (md: string, src: any) => string, answerTime: (ms: number) => string, extra?: string }} parts
 */
export function answerHtml(res, model, parts) {
  const reply = res.reply || res.answer || t('kibc.no_reply', 'No answer came back.');
  const citations = Array.isArray(res.citations) ? res.citations : [];
  const photos = Array.isArray(res.photos) ? res.photos : [];
  const webSources = Array.isArray(res.web_sources) ? res.web_sources : [];
  return `${avatarHtml()}
    <div class="kibc-body">
      ${parts.extra || ''}
      <div class="ai-chat-reply-body">${parts.markdown(reply, { citations, webSources })}</div>
      ${sourcesHtml(citations)}
      ${photosHtml(photos)}
      ${webHtml(webSources)}
      ${actsHtml()}
      ${howHtml(res, model, parts.answerTime)}
    </div>`;
}

/** The answer while it streams in: the spark, the tools as they run, the words so far. */
export function streamShellHtml() {
  return `${avatarHtml()}
    <div class="kibc-body">
      <div class="ai-chat-tools-trace"></div>
      <div class="ai-chat-reply-body"><span class="kibc-typing" role="status">${esc(t('aiq.generating', 'Generating…'))}</span></div>
    </div>`;
}

/** A question as the person asked it. */
export function userBubble(text) {
  const el = document.createElement('div');
  el.className = 'ai-chat-msg ai-chat-msg-user';
  const row = document.createElement('div');
  row.className = 'kibc-user-row';
  const words = document.createElement('div');
  words.className = 'kibc-user-text';
  words.textContent = String(text ?? '');
  const editLabel = t('kibc.edit_resend', 'Edit & resend');
  const editBtn = document.createElement('button');
  editBtn.type = 'button';
  editBtn.className = 'kibc-user-edit';
  editBtn.dataset.kibu = 'edit';
  editBtn.title = editLabel;
  editBtn.setAttribute('aria-label', editLabel);
  editBtn.innerHTML = ki('edit', 14);
  row.append(words, editBtn);
  el.appendChild(row);
  return el;
}

/**
 * Shows the marks a person gave a saved chat's answers again.
 * @param {HTMLElement} list
 * @param {Record<string, number> | undefined} marks answer index → 1 good, -1 wrong
 */
export function showMarks(list, marks) {
  if (!marks) return;
  const answers = list.querySelectorAll(':scope > .ai-chat-msg-assistant');
  for (const [i, v] of Object.entries(marks)) {
    const btn = answers[Number(i)]?.querySelector(`[data-kibm="${v > 0 ? 'good' : 'wrong'}"]`);
    btn?.setAttribute('aria-pressed', 'true');
  }
}
