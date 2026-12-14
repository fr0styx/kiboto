// What a video file contains (from /api/fs/media/info) and whether this browser can play it.
// Files it can't play are streamed converted to H.264/AAC (/api/fs/stream/compat).
import { t } from '../i18n.js';

const VIDEO_TYPES = {
  h264: ['video/mp4; codecs="avc1.640028"'],
  hevc: ['video/mp4; codecs="hvc1.1.6.L120.90"', 'video/mp4; codecs="hev1.1.6.L120.90"'],
  vp9: ['video/webm; codecs="vp09.00.10.08"', 'video/webm; codecs="vp9"'],
  vp8: ['video/webm; codecs="vp8"'],
  av1: ['video/mp4; codecs="av01.0.08M.08"', 'video/webm; codecs="av01.0.08M.08"'],
  mpeg4: ['video/mp4; codecs="mp4v.20.8"'],
};
// 10-bit HEVC (Main 10: most HDR films and newer phones) is a different question for the browser
const HEVC_MAIN10 = ['video/mp4; codecs="hvc1.2.4.L153.B0"', 'video/mp4; codecs="hev1.2.4.L153.B0"'];
const AV1_10BIT = ['video/mp4; codecs="av01.0.08M.10"', 'video/webm; codecs="av01.0.08M.10"'];
const VP9_10BIT = ['video/webm; codecs="vp09.02.10.10"'];
const BROWSER_AUDIO = new Set(['aac', 'mp3', 'opus', 'vorbis', 'flac']);
// sound that only some browsers play (Dolby in Safari and Edge, Apple Lossless in Safari)
const MAYBE_AUDIO = {
  ac3: 'audio/mp4; codecs="ac-3"',
  eac3: 'audio/mp4; codecs="ec-3"',
  alac: 'audio/mp4; codecs="alac"',
};
const CODEC_NAMES = {
  h264: 'H.264',
  hevc: 'HEVC (H.265)',
  vp9: 'VP9',
  vp8: 'VP8',
  av1: 'AV1',
  mpeg4: 'MPEG-4',
  prores: 'ProRes',
  mpeg2video: 'MPEG-2',
  aac: 'AAC',
  mp3: 'MP3',
  mp3float: 'MP3',
  opus: 'Opus',
  vorbis: 'Vorbis',
  flac: 'FLAC',
  ac3: 'Dolby Digital (AC-3)',
  eac3: 'Dolby Digital Plus',
  dts: 'DTS',
  truehd: 'Dolby TrueHD',
  alac: 'Apple Lossless',
  pcm_s16le: 'PCM',
};

export const mediaInfoUrl = (path) => `/api/fs/media/info?path=${encodeURIComponent(path)}`;
export const compatStreamUrl = (path, start = 0, mode = 'full') =>
  `/api/fs/stream/compat?path=${encodeURIComponent(path)}&start=${Math.max(0, start).toFixed(2)}&mode=${mode}`;
/** A converted copy the server keeps, played as a plain file (NVID-1). */
export const convertedUrl = (path, mode) => `/api/fs/video/converted?path=${encodeURIComponent(path)}&mode=${mode}`;
/** Clips up to this long are converted before they play (about a second) instead of streamed live. */
export const SHORT_CLIP_S = 120;

const newProbe = () => (typeof document !== 'undefined' ? document.createElement('video') : null);

/** 'chromium', 'firefox', 'safari' or 'other': Chromium and Firefox open MKV even when they say they don't. */
export function browserFamily(nav = typeof navigator !== 'undefined' ? navigator : null) {
  const ua = String((nav && nav.userAgent) || '');
  if (/Firefox\//.test(ua)) return 'firefox';
  if (/(Chrome|Chromium|CriOS|Edg)\//.test(ua)) return 'chromium';
  if (/Safari\//.test(ua) && /Version\//.test(ua)) return 'safari';
  return 'other';
}

/** The type strings to ask the browser about for this video stream. */
export function videoTypesFor(v) {
  if (!v) return [];
  const deep = Number(v.bit_depth) > 8;
  if (v.codec === 'hevc' && deep) return HEVC_MAIN10;
  if (v.codec === 'av1' && deep) return AV1_10BIT;
  if (v.codec === 'vp9' && deep) return VP9_10BIT;
  return VIDEO_TYPES[v.codec] || [];
}

export function videoPlaysHere(v, probe = newProbe()) {
  if (!v || !probe || typeof probe.canPlayType !== 'function') return false;
  if (v.codec === 'h264' && v.bit_depth > 8) return false; // 10-bit H.264 doesn't play in browsers
  return videoTypesFor(v).some((ty) => probe.canPlayType(ty) !== '');
}

export function audioPlaysHere(codec, probe = newProbe()) {
  if (!codec) return true;
  if (BROWSER_AUDIO.has(codec)) return true;
  const ty = MAYBE_AUDIO[codec];
  return Boolean(ty && probe && typeof probe.canPlayType === 'function' && probe.canPlayType(ty) !== '');
}

/** 'yes' (the browser opens this container), 'try' (MKV in Chromium or Firefox: play it, convert on error) or 'no'. */
export function containerPlaysHere(info, name = '', probe = newProbe(), family = browserFamily()) {
  const container = String((info && info.container) || '');
  const ext = (String(name).split('.').pop() || '').toLowerCase();
  if (container.includes('mp4') || container.includes('mov')) return 'yes';
  if (container.includes('webm') && ext === 'webm') return 'yes';
  if (!container.includes('matroska')) return 'no';
  if (probe && typeof probe.canPlayType === 'function' && probe.canPlayType('video/x-matroska') !== '') return 'yes';
  return family === 'chromium' || family === 'firefox' ? 'try' : 'no';
}

/** Whether this screen says it shows HDR (CSS dynamic-range: high). A browser that can't say counts
 *  as a screen without it, so an HDR film there is tone mapped by the NAS instead of looking washed out. */
export function screenShowsHdr(w = typeof window !== 'undefined' ? window : null) {
  try {
    return Boolean(w && typeof w.matchMedia === 'function' && w.matchMedia('(dynamic-range: high)').matches);
  } catch {
    return false;
  }
}

/** An HDR film (PQ or HLG) the browser could play, on a screen that can't show HDR: the NAS converts it. */
const hdrForSdr = (v, hdrScreen) => Boolean(v && v.hdr) && !hdrScreen;

/** Why this browser can't play the file as it is: [] when it can (or may, for MKV), else what stops it. */
/** @typedef {{kind: string, codec?: string, ext?: string}} PlayReason */

/** @returns {PlayReason[]} */
export function playReasons(
  info,
  name = '',
  probe = newProbe(),
  family = browserFamily(),
  hdrScreen = screenShowsHdr()
) {
  if (!info || !info.video || !probe || typeof probe.canPlayType !== 'function') return [];
  /** @type {PlayReason[]} */
  const out = [];
  const v = info.video;
  if (!videoPlaysHere(v, probe)) {
    out.push({ kind: v.codec === 'h264' && v.bit_depth > 8 ? 'video10' : 'video', codec: v.codec });
  } else if (hdrForSdr(v, hdrScreen)) {
    out.push({ kind: 'hdr' });
  }
  if (info.audio && !audioPlaysHere(info.audio.codec, probe)) out.push({ kind: 'audio', codec: info.audio.codec });
  if (containerPlaysHere(info, name, probe, family) === 'no') {
    out.push({ kind: 'container', ext: (String(name).split('.').pop() || '').toUpperCase() });
  }
  return out;
}

/** True when this browser can play the file as it is (or should try, MKV); false means use the converted stream. */
export function canPlayHere(
  info,
  name = '',
  probe = newProbe(),
  family = browserFamily(),
  hdrScreen = screenShowsHdr()
) {
  if (!info || !info.video || !probe || typeof probe.canPlayType !== 'function') return true;
  return playReasons(info, name, probe, family, hdrScreen).length === 0;
}

/** 'copy' when this browser plays the video itself and only the audio or the container is the
 *  problem (the server then keeps the video as it is), else 'full' (NVID-1). An HDR film on a screen
 *  without HDR is 'full': the picture is tone mapped as it is converted. */
export function compatMode(info, probe = newProbe(), hdrScreen = screenShowsHdr()) {
  const v = info && info.video;
  if (!v || !probe || typeof probe.canPlayType !== 'function') return 'full';
  return videoPlaysHere(v, probe) && !hdrForSdr(v, hdrScreen) ? 'copy' : 'full';
}

/** How to play a video this browser can't play as it is: a kept or short clip as a plain file,
 *  else a live stream while the server keeps a copy for next time (NVID-1). */
export function convertedPlan(info, path, probe) {
  const mode = compatMode(info, probe);
  const kept = Boolean(info && info.converted && info.converted[mode]);
  if (kept || ((info && info.duration) || 0) <= SHORT_CLIP_S)
    return { src: convertedUrl(path, mode), live: false, mode };
  return { src: compatStreamUrl(path, 0, mode), live: true, mode, prepare: convertedUrl(path, mode) };
}

export function codecName(codec) {
  return CODEC_NAMES[codec] || String(codec || '?').toUpperCase();
}

export function formatDuration(seconds) {
  if (!seconds && seconds !== 0) return '—';
  const s = Math.round(seconds);
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const ss = String(s % 60).padStart(2, '0');
  return h ? `${h}:${String(m).padStart(2, '0')}:${ss}` : `${m}:${ss}`;
}

/** [label, value] rows for the explorer's details panel. */
export function describeMedia(info, playsHere) {
  if (!info) return [];
  const rows = [];
  if (info.duration) rows.push([t('media.duration', 'Duration'), formatDuration(info.duration)]);
  const v = info.video;
  if (v) {
    rows.push([
      t('media.resolution', 'Resolution'),
      `${v.width} × ${v.height}${v.fps ? ` · ${Math.round(v.fps * 100) / 100} fps` : ''}`,
    ]);
    const extras = [v.profile, v.bit_depth > 8 ? `${v.bit_depth}-bit` : '', v.hdr ? 'HDR' : '']
      .filter(Boolean)
      .join(', ');
    rows.push([t('media.video', 'Video'), `${codecName(v.codec)}${extras ? ` (${extras})` : ''}`]);
  }
  if (info.audio) {
    const ch =
      info.audio.channels === 1
        ? 'mono'
        : info.audio.channels === 2
          ? 'stereo'
          : info.audio.channels
            ? `${info.audio.channels} ch`
            : '';
    const rate = info.audio.sample_rate ? `${Math.round(info.audio.sample_rate / 100) / 10} kHz` : '';
    rows.push([t('media.audio', 'Audio'), [codecName(info.audio.codec), ch, rate].filter(Boolean).join(' · ')]);
  }
  if (v) {
    rows.push([
      t('media.plays_here', 'In this browser'),
      playsHere ? t('media.plays_direct', 'Plays as is') : t('media.plays_converted', 'Converted while playing'),
    ]);
  }
  return rows;
}
