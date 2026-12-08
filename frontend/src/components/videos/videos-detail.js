/**
 * A film's or episode's detail page in the Videos window: poster, title, year, season and
 * episode, the plot Kib read from its .nfo, the file's name, folder, size and the date Kiboto first
 * saw it, and the buttons (Play or Resume, Play from the start, Mark watched, Add to a list, Show in
 * File Explorer, Download, Find subtitles online, and Save for offline when an administrator turned
 * copies to watch offline on: videos-offline.js). With the household's online details on, TMDb's
 * backdrop, poster, plot, genres and age rating show too (from the NAS's cache; the .nfo wins).
 *
 * GET /api/videos/item reads only the NAS's records. The file's tracks (picture, sound, subtitles,
 * chapters) and whether it plays here as it is or is converted come from /api/fs/media/info, which
 * reads the file: it is asked only when the NAS says the drive is awake. A sleeping drive's page says
 * so instead, and Play wakes it.
 */
import { currentLocale, formatBytes, formatDate } from '../../format.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { listName } from './videos-actions.js';
import { bannerHtml, creditHtml, tagsHtml } from './videos-meta.js';
import { offlineHtml } from './videos-offline.js';
import { seLabel } from './videos-show.js';
import { signedUrl } from '../../signed-url.js';

export function clock(secs) {
  const s = Math.max(0, Math.floor(Number(secs) || 0));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const r = String(s % 60).padStart(2, '0');
  return h ? `${h}:${String(m).padStart(2, '0')}:${r}` : `${m}:${r}`;
}

/** Where to resume (0 when it starts from the top), as the player decides it. */
export function resumeAt(p) {
  if (!p || p.finished) return 0;
  const at = Number(p.position) || 0;
  const len = Number(p.duration) || 0;
  if (at < 15 || (len && (at > len - 15 || at > len * 0.95))) return 0;
  return at;
}

function lengthText(secs) {
  if (!secs) return '';
  const m = Math.round(secs / 60);
  return m >= 60
    ? t('vdet.hours', '{h} h {m} min', { h: Math.floor(m / 60), m: m % 60 })
    : t('vdet.minutes', '{n} min', { n: m });
}

const LANGS = (code) => {
  try {
    const name = new Intl.DisplayNames([currentLocale()], { type: 'language' }).of(code);
    return name && name !== code ? name : code;
  } catch {
    return code;
  }
};

function langList(list) {
  const names = [...new Set((list || []).map((s) => s.language || s.label).filter((l) => l && l !== 'und'))];
  return names.map(LANGS).join(', ');
}

/** The facts the file's own tracks give (only while its drive is awake). */
export function trackFacts(info) {
  if (!info) return [];
  const out = [];
  if (info.duration) out.push([t('vdet.length', 'Length'), lengthText(info.duration)]);
  const v = info.video;
  if (v && v.width) {
    out.push([
      t('vdet.picture', 'Picture'),
      `${v.width}×${v.height} · ${String(v.codec || '').toUpperCase()}${info.hdr ? ' · HDR' : ''}`,
    ]);
  }
  const audio = info.audio_streams || [];
  if (audio.length) out.push([t('vdet.sound', 'Sound'), langList(audio) || String(audio.length)]);
  const subs = [...(info.subtitle_streams || []), ...(info.sidecar_subtitles || [])];
  if (subs.length) out.push([t('vdet.subtitles', 'Subtitles'), langList(subs) || String(subs.length)]);
  if ((info.chapters || []).length) out.push([t('vdet.chapters', 'Chapters'), String(info.chapters.length)]);
  return out;
}

/**
 * The line that says how it will play here: data = {asleep, checking, plays: {kind, why: [lines]} | null}.
 */
export function playsLine(data) {
  if (data.asleep)
    return t(
      'vdet.asleep',
      'Its drive is asleep. Details about the picture and sound appear once it is awake; Play wakes it.'
    );
  if (data.checking) return t('vdet.checking', 'Checking how it plays here…');
  const p = data.plays;
  if (!p) return '';
  if (p.kind === 'direct') return t('vdet.plays_direct', 'Plays in this browser as it is.');
  return [t('vdet.plays_converted', 'The NAS converts it for this browser while it plays.'), ...(p.why || [])].join(
    ' '
  );
}

/** The detail page. d = GET /api/videos/item; info = /api/fs/media/info or null; plays as playsLine takes. */
export function detailHtml(d, info, plays, lists) {
  const it = d.item || {};
  const det = { ...(info && info.details ? info.details : {}), ...(d.details || {}) };
  const p = it.progress || null;
  const at = resumeAt(p);
  const done = Boolean(p && p.finished);
  const title = (it.kind === 'episode' ? it.show : '') || det.title || it.title || it.name;
  const sub = [
    it.kind === 'episode'
      ? [seLabel(it), it.title && it.title !== it.name ? it.title : ''].filter(Boolean).join(' · ')
      : '',
    det.year || it.year,
    info && info.duration ? lengthText(info.duration) : '',
    done ? t('vapp.watched', 'Watched') : '',
  ].filter(Boolean);
  const facts = [
    [t('vdet.file', 'File'), it.name],
    [t('vdet.folder', 'Folder'), d.folder],
    it.size ? [t('vdet.size', 'Size'), formatBytes(it.size, { decimals: 1 })] : null,
    it.seen ? [t('vdet.added', 'Added'), formatDate(it.seen)] : null,
    ...trackFacts(info),
  ].filter(Boolean);
  const inLists = new Set((d.lists || []).map(String));
  const mine = (lists || []).find((l) => l.id === 'mine');
  const family = (lists || []).filter((l) => l.family && l.can_edit);
  const familyIn = (lists || []).filter((l) => l.family && inLists.has(String(l.id))).map((l) => listName(l));
  return html`<article class="vapp-detail">
    ${bannerHtml(det.backdrop_url)}
    <div class="vapp-hero">
      <span class="vapp-poster is-hero" aria-hidden="true">
        ${det.poster_url || it.poster_url ? html`<img class="vapp-img" src="${signedUrl(det.poster_url || it.poster_url)}" alt="" decoding="async">` : ''}
        <svg class="vapp-ph" viewBox="0 0 24 24"><use href="#i-video"/></svg>
      </span>
      <div class="vapp-hero-text">
        <h3 class="vapp-title">${title}</h3>
        ${sub.length ? html`<p class="vapp-sub">${sub.join(' · ')}</p>` : ''}
        ${tagsHtml(it.rating, det.genres)}
        ${it.kind === 'episode' && it.show_key ? html`<button type="button" class="btn-pill-toggle is-ghost is-small" data-vapp-show="${it.show_key}">${t('vdet.all_episodes', 'All episodes of {show}', { show: it.show })}</button>` : ''}
        ${det.plot ? html`<p class="vapp-plot">${det.plot}</p>` : html`<div class="vapp-plot-slot" data-vapp-plot-slot></div>`}
        <div class="vapp-actions">
          <button type="button" class="btn-pill-toggle is-primary" data-vapp-play="${at ? 'resume' : 'start'}">${
            at ? t('vdet.resume_at', 'Resume at {time}', { time: clock(at) }) : t('vdet.play', 'Play')
          }</button>
          ${at ? html`<button type="button" class="btn-pill-toggle" data-vapp-play="start">${t('vdet.from_start', 'Play from the start')}</button>` : ''}
          <button type="button" class="btn-pill-toggle" data-vapp-mark="${done ? 'unwatched' : 'watched'}">${
            done ? t('vmark.unwatched', 'Mark as not watched') : t('vmark.watched', 'Mark as watched')
          }</button>
          ${
            mine
              ? html`<button type="button" class="btn-pill-toggle" data-vapp-list="mine" data-vapp-list-act="${inLists.has('mine') ? 'remove' : 'add'}" aria-pressed="${inLists.has('mine') ? 'true' : 'false'}">${
                  inLists.has('mine') ? t('vlist.in_mine', 'In My list') : t('vlist.add_mine', 'Add to My list')
                }</button>`
              : ''
          }
          ${family.length ? html`<button type="button" class="btn-pill-toggle" data-vapp-lists-menu aria-haspopup="menu">${t('vlist.family_menu', 'Family lists…')}</button>` : ''}
          <button type="button" class="btn-pill-toggle is-ghost" data-vapp-files="${d.folder}">${t('vapp.show_in_files', 'Show in File Explorer')}</button>
          <button type="button" class="btn-pill-toggle is-ghost" data-vapp-download>${t('vdet.download', 'Download')}</button>
          ${d.subtitles_online ? html`<button type="button" class="btn-pill-toggle is-ghost" data-vapp-subs aria-haspopup="dialog">${t('vmeta.find_subs', 'Find subtitles online…')}</button>` : ''}
        </div>
        ${offlineHtml(d.offline)}
        <p class="vapp-plays${plays.asleep ? ' is-asleep' : ''}" data-vapp-plays aria-live="polite">${playsLine(plays)}</p>
      </div>
    </div>
    <dl class="vapp-facts">${facts.map(([k, v]) => html`<div class="vapp-fact"><dt>${k}</dt><dd>${v}</dd></div>`)}</dl>
    ${familyIn.length ? html`<p class="vapp-note">${t('vlist.in_family', 'In: {names}', { names: familyIn.join(', ') })}</p>` : ''}
    ${creditHtml(det.source)}
  </article>`;
}

/**
 * The file's tracks and how it plays here, read only while its drive is awake (else nothing is
 * asked and the page says it sleeps). Returns {info, plays}.
 */
export async function loadInfo(d, get) {
  if (d.asleep) return { info: null, plays: { asleep: true, plays: null } };
  try {
    const info = await get(`/api/fs/media/info?path=${encodeURIComponent(d.item.path)}`);
    const { choosePlan, whyLines } = await import('../player/plan.js');
    const plan = choosePlan(info, d.item.name, d.item.path, {}, document.createElement('video'));
    return {
      info,
      plays: { asleep: false, plays: { kind: plan.kind, why: whyLines(plan.reasons || [], d.item.name) } },
    };
  } catch {
    return { info: null, plays: { asleep: false, plays: null } };
  }
}
