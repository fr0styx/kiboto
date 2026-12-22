/**
 * How the player plays a file: as it is (direct), as a converted copy the server keeps (file), as a
 * live conversion that restarts on every seek (live), or as HLS (hls): natively where the browser
 * plays HLS itself, else through hls.js (hls-engine.js). Pure functions, so the choice can be tested
 * without a browser.
 */
import { t } from '../../i18n.js';
import {
  SHORT_CLIP_S,
  browserFamily,
  codecName,
  compatMode,
  compatStreamUrl,
  containerPlaysHere,
  convertedUrl,
  playReasons,
  videoTypesFor,
} from '../media-support.js';

export const QUALITIES = ['original', '1080', '720', 'phone'];

const VIDEO_EXT = /\.(mp4|m4v|mkv|webm|mov|avi|ts|m2ts|mts|wmv|mpe?g|3gp|ogv)$/i;
export const isVideoName = (name) => VIDEO_EXT.test(name || '');

export const directUrl = (path) => `/api/fs/stream?path=${encodeURIComponent(path)}`;

/** The sound tracks of a file, in order ([] when the server sends only the first one). */
export function audioTracks(info) {
  return Array.isArray(info && info.audio_streams) ? info.audio_streams.filter((a) => a && a.index != null) : [];
}

export function defaultAudio(tracks) {
  return tracks.find((a) => a.default) || tracks[0] || null;
}

/** The live conversion's address with the person's choices (sound track, surround, night mode, subtitles drawn in, size). */
export function liveUrl(path, o = {}) {
  let u = compatStreamUrl(path, o.start || 0, o.mode || 'full');
  if (o.audio != null) u += `&audio=${encodeURIComponent(o.audio)}`;
  if (o.channels) u += `&channels=${encodeURIComponent(o.channels)}`;
  if (o.night) u += '&night=1';
  if (o.burn != null) u += `&burn=${encodeURIComponent(o.burn)}`;
  if (o.q && QUALITIES.includes(o.q)) u += `&q=${o.q}`;
  if (o.sid) u += `&sid=${encodeURIComponent(o.sid)}`;
  return u;
}

/** Whether the NAS makes HLS sessions for this video (POST /api/fs/hls answers with the playlist). */
export function hlsOffered(info) {
  return Boolean(info && info.video && info.hls === true);
}

/** The playlist address of a session the NAS made (only its own /api/fs/hls/ addresses are used). */
export function hlsPlaylist(r) {
  const u = (r && r.playlist_url) || '';
  return typeof u === 'string' && u.startsWith('/api/fs/hls/') ? u : null;
}

/** POST /api/fs/hls's body for these choices (the session keeps them; another choice is another session). */
export function hlsBody(path, opts = {}) {
  /** @type {Record<string, any>} */
  const body = { path };
  if (opts.audio != null) body.audio = opts.audio;
  if (opts.channels) body.channels = opts.channels;
  if (opts.night) body.night = true;
  if (opts.burn != null) body.burn = opts.burn;
  if (opts.q && QUALITIES.includes(opts.q)) body.q = opts.q;
  if (opts.allAudio) body.all_audio = true; // every audio track as its own rendition (Videos setting)
  return body;
}

export function nativeHls(probe) {
  return Boolean(
    probe && typeof probe.canPlayType === 'function' && probe.canPlayType('application/vnd.apple.mpegurl') !== ''
  );
}

const pageMediaSource = () =>
  typeof window !== 'undefined' ? /** @type {any} */ (window).ManagedMediaSource || window.MediaSource : null;

/** Whether hls.js can play the NAS's HLS here: Media Source Extensions with H.264 and AAC. */
export function mseHls(ms = pageMediaSource()) {
  try {
    return Boolean(
      ms && typeof ms.isTypeSupported === 'function' && ms.isTypeSupported('video/mp4; codecs="avc1.42E01E,mp4a.40.2"')
    );
  } catch {
    return false;
  }
}

/** How this browser plays HLS: 'native', 'hlsjs' (Media Source Extensions) or null. */
export function hlsEngine(probe, ms = pageMediaSource()) {
  if (nativeHls(probe)) return 'native';
  return mseHls(ms) ? 'hlsjs' : null;
}

/**
 * The plan for this file and these choices.
 * choice: {audio: stream index, burn: stream index, q, channels, night, force: true after direct play failed,
 *          mode: 'full' after a copy-mode conversion failed, live: true after a kept copy or HLS failed}
 * Night mode never makes a file convert: a kept copy or the file as it is goes through the browser's
 * compressor (night.js); only a conversion made anyway carries it to the NAS.
 */
export function choosePlan(info, name, path, choice = {}, probe, family, ms = pageMediaSource()) {
  const direct = { kind: 'direct', src: directUrl(path), reasons: [], tryDirect: false };
  if (!info || !info.video) return direct;
  const reasons = playReasons(info, name, probe, family);
  const def = defaultAudio(audioTracks(info));
  const altAudio = choice.audio != null && Boolean(def) && choice.audio !== def.index;
  if (choice.force && !reasons.length) reasons.push({ kind: 'browser' });
  if (altAudio) reasons.push({ kind: 'audio_track' });
  if (choice.burn != null) reasons.push({ kind: 'burn' });
  const smaller = Boolean(choice.q && choice.q !== 'original');
  if (smaller) reasons.push({ kind: 'quality' });
  if (!reasons.length) {
    return { ...direct, tryDirect: containerPlaysHere(info, name, probe, family) === 'try' };
  }
  let mode = choice.mode || compatMode(info, probe);
  if (choice.burn != null || smaller) mode = 'full';
  const opts = {
    mode,
    audio: altAudio ? choice.audio : null,
    burn: choice.burn != null ? choice.burn : null,
    q: choice.q || null,
    channels: choice.channels || null,
    night: Boolean(choice.night),
    ...(choice.allAudio ? { allAudio: true } : {}), // all audio tracks in one stream, when HLS plays it
  };
  // keep: false — a video in an encrypted folder: the NAS keeps no converted copy of it
  const plain = !altAudio && choice.burn == null && !choice.q && !choice.channels && info.keep !== false;
  if (plain && !choice.live) {
    const kept = Boolean(info.converted && info.converted[mode]);
    if (kept || (info.duration || 0) <= SHORT_CLIP_S) {
      return { kind: 'file', src: convertedUrl(path, mode), mode, reasons, opts };
    }
  }
  // HLS: Safari always (it can't play a live MP4 stream it can't seek in), others when the picture
  // is converted anyway, natively or through hls.js. A sound-only conversion stays a live stream (it
  // keeps the picture as it is; the NAS's HLS converts the picture too). The session is made when it plays.
  const engine = hlsEngine(probe, ms);
  const hlsHere = engine && ((family || browserFamily()) === 'safari' || mode === 'full');
  if (!choice.live && hlsOffered(info) && hlsHere) {
    return { kind: 'hls', engine, mode: 'full', reasons, opts: { ...opts, mode: 'full' } };
  }
  return { kind: 'live', mode, reasons, opts, prepare: plain ? convertedUrl(path, mode) : null };
}

/** Asks MediaCapabilities whether the video decodes smoothly; null when the browser can't say. */
export async function decodesSmoothly(
  info,
  mc = typeof navigator !== 'undefined' ? navigator.mediaCapabilities : null
) {
  const v = info && info.video;
  if (!v || !mc || typeof mc.decodingInfo !== 'function') return null;
  const contentType = videoTypesFor(v)[0];
  if (!contentType) return null;
  try {
    const r = await mc.decodingInfo({
      type: 'file',
      video: {
        contentType,
        width: v.width || 1920,
        height: v.height || 1080,
        bitrate: info.bitrate || 8_000_000,
        framerate: v.fps || 30,
      },
    });
    return Boolean(r && r.supported);
  } catch {
    return null;
  }
}

const ext = (name) =>
  (
    String(name || '')
      .split('.')
      .pop() || ''
  ).toUpperCase();

/** One plain line for each reason the NAS converts, e.g. "This browser can't play DTS sound, so the NAS converts the sound." */
export function whyLines(reasons, name = '') {
  return (reasons || []).map((r) => {
    switch (r.kind) {
      case 'video':
        return t('player.why_video', "This browser can't play {codec} video, so this Kiboto converts the picture.", {
          codec: codecName(r.codec),
        });
      case 'video10':
        return t('player.why_video10', "Browsers can't play 10-bit H.264 video, so this Kiboto converts the picture.");
      case 'audio':
        return t('player.why_audio', "This browser can't play {codec} sound, so this Kiboto converts the sound.", {
          codec: codecName(r.codec),
        });
      case 'container':
        return t('player.why_container', "This browser can't open {ext} files, so this Kiboto repacks the video.", {
          ext: r.ext || ext(name),
        });
      case 'audio_track':
        return t('player.why_track', 'This Kiboto switches to the sound track you chose.');
      case 'burn':
        return t('player.why_burn', 'This Kiboto draws the subtitles into the picture.');
      case 'hdr':
        return t('player.hdr_note', 'This is an HDR video. This Kiboto converts its colours for screens without HDR.');
      case 'quality':
        return t('player.why_quality', 'This Kiboto sends a smaller copy, for a slow connection.');
      case 'night_nas':
        return t('player.why_night_nas', 'Night mode: this Kiboto evens out the sound as it converts it.');
      case 'night_browser':
        return t('player.why_night_browser', 'Night mode: this browser evens out the sound.');
      default:
        return t('player.why_browser', "This browser couldn't play the file as it is, so this Kiboto converts it.");
    }
  });
}
