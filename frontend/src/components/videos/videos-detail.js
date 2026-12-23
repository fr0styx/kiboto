/**
 * A film's or episode's detail page in the Videos window (vidui-b): the cached TMDb backdrop behind
 * the top under a scrim, the poster, the title, one line of facts (year · length · age rating ·
 * genres), the plot, then ONE primary button (Resume at 41:12 / Play), at most two more (Play from
 * the start while resuming; My list) and a "⋯" with the rest (Mark watched, Family lists…, Show in
 * File Explorer, Download, Find subtitles online… and the copy to watch offline, each only when the
 * person may use it; an episode's Mark the intro…). An episode says "S2 E4 · title" and links to all
 * episodes of its show. The file's facts (file, folder, size, intro, picture, sound…) sit in a
 * collapsed Details section. With Hide
 * spoilers on, an unwatched episode's plot and its own frame stay hidden.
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
import { creditHtml, headHtml, moreButtonHtml } from './videos-meta.js';
import { offlineEntries, offlineLine } from './videos-offline.js';
import { airedText, seLabel } from './videos-show.js';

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
  return [t('vdet.plays_converted', 'This Kiboto converts it for this browser while it plays.'), ...(p.why || [])].join(
    ' '
  );
}

/**
 * What the detail page's "⋯" holds (vidui-b): Mark watched, Family lists… (only with a family list
 * the person may change), Show in File Explorer, Download, Find subtitles online… (only while a
 * subtitle account is set), Mark the intro… (episodes, vidcv-f) and the copy to watch offline (only
 * while an administrator has it on).
 */
export function detailEntries(d, lists) {
  const p = (d.item || {}).progress || null;
  const done = Boolean(p && p.finished);
  const family = (lists || []).some((l) => l.family && l.can_edit);
  return [
    done
      ? { act: 'unwatched', label: t('vmark.unwatched', 'Mark as not watched') }
      : { act: 'watched', label: t('vmark.watched', 'Mark as watched') },
    family ? { act: 'family', label: t('vlist.family_menu', 'Family lists…') } : null,
    { act: 'files', label: t('vapp.show_in_files', 'Show in Files') },
    { act: 'download', label: t('vdet.download', 'Download') },
    d.subtitles_online ? { act: 'subs', label: t('vmeta.find_subs', 'Find subtitles online…') } : null,
    (d.item || {}).kind === 'episode' ? { act: 'intro', label: t('vintro.menu', 'Mark the intro…') } : null,
    ...offlineEntries(d.offline),
  ].filter(Boolean);
}

/** The file's facts for the collapsed Details section: the NAS's records, then its tracks (awake only). */
function factsOf(d, info) {
  const it = d.item || {};
  return [
    [t('vdet.file', 'File'), it.name],
    [t('vdet.folder', 'Folder'), d.folder],
    it.size ? [t('vdet.size', 'Size'), formatBytes(it.size, { decimals: 1 })] : null,
    it.seen ? [t('vdet.added', 'Added'), formatDate(it.seen)] : null,
    d.intro ? [t('vintro.label', 'Intro'), `${clock(d.intro.start)}–${clock(d.intro.end)}`] : null,
    ...trackFacts(info),
  ].filter(Boolean);
}

/** The plot, or for an unwatched episode while Hide spoilers is on, a line saying it is hidden. */
function plotHtml(text, hidden) {
  if (hidden)
    return html`<p class="vapp-plot is-hidden" data-vapp-plot-hidden>${t('vdet.plot_hidden', 'The plot is hidden until you watch it (Hide spoilers is on).')}</p>`;
  return text ? html`<p class="vapp-plot">${text}</p>` : '';
}

/**
 * The detail page. d = GET /api/videos/item; info = /api/fs/media/info or null; plays as playsLine
 * takes; opts.open: the Details section is open; opts.spoilers: the person hides spoilers.
 */
export function detailHtml(d, info, plays, lists, opts = /** @type {{open?: boolean, spoilers?: boolean}} */ ({})) {
  const it = d.item || {};
  const det = { ...(info && info.details ? info.details : {}), ...(d.details || {}) };
  const p = it.progress || null;
  const at = resumeAt(p);
  const done = Boolean(p && p.finished);
  const episode = it.kind === 'episode';
  const secret = Boolean(opts.spoilers && episode && !done);
  const inLists = new Set((d.lists || []).map(String));
  const mine = (lists || []).find((l) => l.id === 'mine');
  const familyIn = (lists || []).filter((l) => l.family && inLists.has(String(l.id))).map((l) => listName(l));
  const poster = det.poster_url || it.poster_url;
  const actions = html`<button type="button" class="vapp-hbtn is-primary" data-vapp-play="${at ? 'resume' : 'start'}"><svg class="zi" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-play"/></svg>${
    at ? t('vdet.resume_at', 'Resume at {time}', { time: clock(at) }) : t('vdet.play', 'Play')
  }</button>
    ${at ? html`<button type="button" class="vapp-hbtn" data-vapp-play="start">${t('vdet.from_start', 'Play from the start')}</button>` : ''}
    ${
      mine
        ? html`<button type="button" class="vapp-hbtn" data-vapp-list="mine" data-vapp-list-act="${inLists.has('mine') ? 'remove' : 'add'}" aria-pressed="${inLists.has('mine') ? 'true' : 'false'}"><svg class="zi" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-${inLists.has('mine') ? 'check' : 'plus'}"/></svg>${
            inLists.has('mine') ? t('vlist.in_mine', 'In My list') : t('vlist.add_mine', 'Add to My list')
          }</button>`
        : ''
    }
    ${moreButtonHtml('data-vapp-detail-more')}`;
  const facts = factsOf(d, info);
  const v = info && info.video;
  const resSize =
    det.resolution ||
    (v && v.width
      ? Math.max(v.width, v.height || 0) >= 3600
        ? '4K'
        : Math.max(v.width, v.height || 0) >= 2400
          ? '1440p'
          : Math.max(v.width, v.height || 0) >= 1800
            ? '1080p'
            : Math.max(v.width, v.height || 0) >= 1200
              ? '720p'
              : 'SD'
      : '');
  return html`<article class="vapp-detail">
    ${headHtml({
      backdrop: det.backdrop_url,
      poster,
      art: det.poster_url ? 'poster' : it.art,
      blur: secret && it.art !== 'poster',
      title: (episode ? it.show : '') || det.title || it.title || it.name,
      line: episode ? [seLabel(it), it.title && it.title !== it.name ? it.title : ''].filter(Boolean).join(' · ') : '',
      facts: [
        episode ? airedText(det.aired) || det.year || it.year : det.year || it.year,
        lengthText((info && info.duration) || (p && p.duration)),
        done ? t('vapp.watched', 'Watched') : '',
      ],
      rating: it.rating,
      size: resSize,
      genres: det.genres,
      extra:
        episode && it.show_key
          ? html`<button type="button" class="vapp-link vapp-head-link" data-vapp-show="${it.show_key}">${t('vdet.all_episodes', 'All episodes of {show}', { show: it.show })}</button>`
          : '',
      plot: plotHtml(det.plot, secret && Boolean(det.plot)),
      actions,
      after: offlineLine(d.offline),
    })}
    ${familyIn.length ? html`<p class="vapp-note">${t('vlist.in_family', 'In: {names}', { names: familyIn.join(', ') })}</p>` : ''}
    <details class="vapp-details" data-vapp-facts ${opts.open ? 'open' : ''}>
      <summary class="vapp-details-sum">${t('vmark.details', 'Details')}</summary>
      <dl class="vapp-facts">${facts.map(([k, v]) => html`<div class="vapp-fact"><dt>${k}</dt><dd>${v}</dd></div>`)}</dl>
      <p class="vapp-plays${plays.asleep ? ' is-asleep' : ''}" data-vapp-plays aria-live="polite">${playsLine(plays)}</p>
    </details>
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
