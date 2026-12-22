/**
 * Subtitles: the choices a file offers (files next to it, text tracks inside it, picture tracks the
 * NAS can draw in) and what each is made of, WebVTT parsing, and putting cues on a text track at the right time. A converted
 * stream starts at the second it was asked for, so its cues are moved by that start (the sync bug).
 */
import { t } from '../../i18n.js';
import { srtToVtt } from '../viewer-kit.js';

// ISO 639-2 codes (MKV tracks) to the two-letter ones Intl.DisplayNames knows
const LANG3 = {
  eng: 'en',
  ger: 'de',
  deu: 'de',
  fre: 'fr',
  fra: 'fr',
  spa: 'es',
  ita: 'it',
  jpn: 'ja',
  chi: 'zh',
  zho: 'zh',
  por: 'pt',
  rus: 'ru',
  kor: 'ko',
  dut: 'nl',
  nld: 'nl',
  swe: 'sv',
  nor: 'no',
  nob: 'nb',
  dan: 'da',
  fin: 'fi',
  pol: 'pl',
  tur: 'tr',
  ara: 'ar',
  hin: 'hi',
  ces: 'cs',
  cze: 'cs',
  hun: 'hu',
  gre: 'el',
  ell: 'el',
  heb: 'he',
  tha: 'th',
  ukr: 'uk',
  vie: 'vi',
  ind: 'id',
};

/** 'eng', 'en', 'en-US' -> 'en'; '' for unknown. */
export function normLang(code) {
  const c = String(code || '')
    .toLowerCase()
    .split(/[-_]/)[0];
  if (!c || c === 'und' || c === 'unk') return '';
  return LANG3[c] || c;
}

export function langName(code, ui = (typeof document !== 'undefined' && document.documentElement.lang) || 'en') {
  const c = normLang(code);
  if (!c) return '';
  try {
    return new Intl.DisplayNames([ui || 'en'], { type: 'language' }).of(c) || c;
  } catch {
    return c;
  }
}

/** Subtitle files next to a video, found by name (movie.srt, movie.en.srt …), when the server doesn't list them. */
export function sidecarsFromNames(names, videoPath) {
  const dir = videoPath.slice(0, videoPath.lastIndexOf('/')) || '/';
  const base = videoPath.slice(videoPath.lastIndexOf('/') + 1).replace(/\.[^.]+$/, '');
  return (names || [])
    .filter((n) => n.startsWith(base + '.') && /\.(vtt|srt)$/i.test(n))
    .slice(0, 8)
    .map((n) => {
      const lang = n.replace(/\.(vtt|srt)$/i, '').slice(base.length + 1);
      return {
        path: `${dir === '/' ? '' : dir}/${n}`,
        language: /^[a-z]{2,3}$/i.test(lang) ? lang.toLowerCase() : '',
        label: lang,
        format: n.split('.').pop().toLowerCase(),
        local: true, // read as a file, not through /api/fs/subtitles
      };
    });
}

/** A subtitle file's choice: one saved from OpenSubtitles into Kiboto's data folder has the video's
 *  path and its own saved name. */
export function sidecarChoice(s) {
  const id = s.saved ? `saved:${s.saved}` : s.picture ? `pic:${s.path}#${s.track || 0}` : `side:${s.path}`;
  return { id, kind: 'side', ...s, language: s.language || '' };
}

/** A picture subtitle file beside the video (.sup, .idx+.sub): the page draws it (picture-subs.js). */
export function isPictureFile(c) {
  return Boolean(c && c.kind === 'side' && c.picture === true);
}

/** The address the NAS gives a picture subtitle file's pictures at, as PGS ('' for anything else). */
export function pictureUrl(c) {
  const u = isPictureFile(c) ? c.picture_url : '';
  return typeof u === 'string' && u.startsWith('/api/fs/subtitles/picture?') ? u : '';
}

/** The choices whose words can be shown as text (files and tracks of words, not of pictures). */
export function textChoices(choices) {
  return choices.filter((c) => (c.kind === 'side' && !isPictureFile(c)) || c.kind === 'text');
}

/** Every subtitle choice, 'off' first. */
export function subtitleChoices(info, sidecars) {
  const out = [{ id: 'off', kind: 'off' }];
  for (const s of sidecars || []) out.push(sidecarChoice(s));
  const streams = Array.isArray(info && info.subtitle_streams) ? info.subtitle_streams : [];
  for (const s of streams) {
    if (!s || s.index == null) continue;
    const image = s.kind === 'image';
    out.push({ id: `${image ? 'img' : 'emb'}:${s.index}`, kind: image ? 'image' : 'text', ...s });
  }
  return out;
}

export function choiceLabel(c) {
  if (c.kind === 'off') return t('player.subs_off', 'Off');
  const name = langName(c.language) || c.label || '';
  const extra = c.title || c.label || '';
  const code = String(c.language || '').toLowerCase();
  // a file named Film.en.srt has the label "en": the language's name already says it
  const parts = [name, extra && extra !== name && extra.toLowerCase() !== code ? extra : ''].filter(Boolean);
  let label = parts.join(' · ') || t('player.subs_track', 'Track {n}', { n: (c.index ?? 0) + 1 });
  if (c.forced) label += ` (${t('player.forced', 'forced')})`;
  if (c.kind === 'side') label += ` · ${t('player.subs_file', 'file')}`;
  return label;
}

/** The address of a choice's ASS/SSA as written (styles and all), or '' when it has none. */
export function styledUrl(c) {
  const u = c && c.raw_url;
  return typeof u === 'string' && u.startsWith('/api/fs/subtitles?') ? u : '';
}

/** What a choice is made of: 'styled' (ASS/SSA), 'picture' (PGS, VobSub: a track the NAS draws in, or
 *  a file the page draws), 'text' (SRT, WebVTT, words only) or '' for off. */
export function subtitleKind(c) {
  if (!c || c.kind === 'off') return '';
  if (c.kind === 'image' || isPictureFile(c)) return 'picture';
  const fmt = String(c.format || c.codec || '').toLowerCase();
  return styledUrl(c) || fmt === 'ass' || fmt === 'ssa' ? 'styled' : 'text';
}

/** The kind, as the subtitles menu shows it beside each choice. */
export function kindLabel(c) {
  const kind = subtitleKind(c);
  if (kind === 'styled') return t('player.kind_styled', 'Styled');
  if (kind === 'picture') return t('player.kind_picture', 'Picture');
  return kind ? t('player.kind_text', 'Plain text') : '';
}

/** Where the WebVTT for a choice comes from: the address the NAS gave, else one made from the path. */
export function subtitleUrl(path, c) {
  if (typeof c.url === 'string' && c.url.startsWith('/api/fs/subtitles?')) return c.url;
  if (c.kind === 'side') {
    if (c.local) return `/api/fs/download?path=${encodeURIComponent(c.path)}`;
    return `/api/fs/subtitles?path=${encodeURIComponent(c.path)}`;
  }
  return `/api/fs/subtitles?path=${encodeURIComponent(path)}&stream=${encodeURIComponent(c.index)}`;
}

function sameLang(c, lang) {
  return Boolean(lang) && normLang(c.language) === normLang(lang);
}

/** Which choice to show first: the person's pick for this sound language, their last pick, a forced
 *  track, a default-flagged track, a file next to the video, else off. Picture tracks and picture files
 *  never start on their own. */
export function pickInitial(choices, prefs, audioLang) {
  const text = textChoices(choices);
  const byAudio = prefs && prefs.subsByAudio ? prefs.subsByAudio[normLang(audioLang) || '*'] : undefined;
  const wanted = byAudio !== undefined ? byAudio : prefs && prefs.subsLang;
  if (wanted === 'off') return 'off';
  if (wanted) {
    const hit = text.find((c) => sameLang(c, wanted) && !c.forced) || text.find((c) => sameLang(c, wanted));
    if (hit) return hit.id;
  }
  const forced = text.find((c) => c.forced && (!audioLang || sameLang(c, audioLang))) || text.find((c) => c.forced);
  if (forced) return forced.id;
  const flagged = text.find((c) => c.kind === 'text' && c.default);
  if (flagged) return flagged.id;
  const side = text.find((c) => c.kind === 'side');
  return side ? side.id : 'off';
}

const TIME = /(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})/;

function seconds(stamp) {
  const m = TIME.exec(stamp);
  if (!m) return NaN;
  return (Number(m[1]) || 0) * 3600 + Number(m[2]) * 60 + Number(m[3]) + Number(m[4].padEnd(3, '0')) / 1000;
}

/** WebVTT (or SubRip) text to [{start, end, text, settings}]. */
export function parseVtt(text) {
  const src = /^\s*WEBVTT/.test(text || '') ? text : srtToVtt(text || '');
  const blocks = String(src)
    .replace(/\r\n?/g, '\n')
    .split(/\n{2,}/);
  const cues = [];
  for (const block of blocks) {
    const lines = block.split('\n');
    const at = lines.findIndex((l) => l.includes('-->'));
    if (at < 0) continue;
    const [left, rest = ''] = lines[at].split('-->');
    const right = rest.trim().split(/\s+/);
    const start = seconds(left.trim());
    const end = seconds(right[0] || '');
    if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start) continue;
    const body = lines
      .slice(at + 1)
      .join('\n')
      .trim();
    if (body) cues.push({ start, end, text: body, settings: right.slice(1).join(' ') });
  }
  return cues;
}

/** Cue line for the person's position setting, in text lines (negative: from the bottom; null keeps
 * the cue's own). Lines, not a percentage: the browser stacks two cues shown at once only when they
 * snap to lines; at a percentage it draws them over each other (a song line over dialogue). */
export function cueLine(pos) {
  if (pos === 'top') return 1;
  if (pos === 'raised') return -4;
  return null;
}

/** The cues as they should sit on the media element's clock: file time + sync - stream start. */
export function shiftedCues(cues, shift) {
  return cues
    .map((c) => ({ ...c, start: c.start + shift, end: c.end + shift }))
    .filter((c) => c.end > 0)
    .map((c) => ({ ...c, start: Math.max(0, c.start) }));
}

function applySettings(cue, settings, line) {
  for (const part of String(settings || '').split(/\s+/)) {
    const [k, v] = part.split(':');
    if (k === 'align' && v) cue.align = v;
    if (k === 'position' && v && 'position' in cue) cue.position = parseFloat(v);
  }
  if (line != null && 'line' in cue) {
    cue.snapToLines = true;
    cue.line = line;
  }
}

/** The cues fillTrack placed on each track: a track that is switched off reports `cues` as null. */
const placed = new WeakMap();

/**
 * Replaces a text track's cues; returns how many were placed. The player switches every track off
 * before it shows the chosen one, and an off track lists no cues, so the old ones are removed from
 * what was placed here too: going by `track.cues` alone left each earlier set on the track, and
 * several sets at different shifts showed as lines stacked and drawn over each other.
 */
export function fillTrack(track, cues, shift, pos, Cue = globalThis.VTTCue) {
  if (!track || !Cue) return 0;
  const old = new Set([...(placed.get(track) || []), ...(track.cues ? Array.from(track.cues) : [])]);
  old.forEach((c) => {
    try {
      track.removeCue(c);
    } catch {
      // already gone (the browser dropped it with its track)
    }
  });
  const line = cueLine(pos);
  const mine = [];
  for (const c of shiftedCues(cues, shift)) {
    const cue = new Cue(c.start, c.end, c.text);
    applySettings(cue, c.settings, line);
    track.addCue(cue);
    mine.push(cue);
  }
  placed.set(track, mine);
  return mine.length;
}
