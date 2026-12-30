/**
 * The video and audio player inside the file viewer (loaded the first time a video or song opens).
 *
 * It plays a file as it is when the browser can (MKV in Chromium and Firefox is tried first, Dolby
 * sound in Safari too), else as a converted stream from the NAS, and says why. It keeps the place
 * (resume, Continue watching), offers subtitles, sound tracks and quality, real full screen, the
 * system media controls, and plays the next episode or song at the end.
 */
import { api, pageHeaders } from '../../api.js';
import { signedUrl } from '../../signed-url.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { codecName, describeMedia, formatDuration, mediaInfoUrl } from '../media-support.js';
import { audioMenu, chaptersMenu, initialAudio, qualityMenu } from './av-menus.js';
import './cast.js'; // fills the "cast" slot
import { attachTouch, fullscreenElement, setMediaSession, toggleFullscreen, updatePositionState } from './device.js';
import { createLiveSource } from './live.js';
import { closeMenu, menuOpen } from './menu.js';
import { clampAudioDelayMs, createNight, nightPath } from './night.js';
import {
  audioTracks,
  choosePlan,
  decodesSmoothly,
  hlsBody,
  hlsPlaylist,
  isVideoName,
  liveUrl,
  whyLines,
} from './plan.js';
import { loadPrefs, savePrefs } from './prefs.js';
import { createProgressSaver, loadProgress, nextItem, resumePoint } from './progress.js';
import { createSubtitles } from './subs-ui.js';
import { createCaptions } from './captions.js';
import { attachSlots } from './slots.js';
import { chapterMarks, chaptersOf, introAt, parseThumbVtt, thumbAt, chapterAt } from './timeline.js';
import './together-slot.js'; // fills the "together" slot
import { PI, audioMarkup, nextCard, resumeCard, unplayable, videoMarkup } from './ui.js';

const HUD_TOUCH_MS = 5000;

// the browser's own cast pickers fill the "pickers" slot: their module only where the browser has one
if (
  typeof HTMLMediaElement !== 'undefined' &&
  ('webkitShowPlaybackTargetPicker' in HTMLMediaElement.prototype || 'remote' in HTMLMediaElement.prototype)
)
  import('./cast-pickers.js').catch((err) => console.warn('The cast pickers could not be added:', err));

const AUDIO_EXT = /\.(mp3|wav|ogg|oga|flac|aac|m4a|opus|alac|aiff?|wma)$/i;
export const isAudioName = (n) => AUDIO_EXT.test(n || '');
const SPEEDS = [0.5, 0.75, 1.0, 1.25, 1.5, 2.0];
const NEXT_COUNTDOWN = 10;

/** 1:02:03 / 4:05: the current second rounded down, the length rounded like the file details. */
export function clockText(s) {
  const v = Math.max(0, Math.floor(Number(s) || 0));
  return formatDuration(v);
}

// the NAS's own addresses only, signed for the browser to load by itself (ADR 0025)
const localUrl = (u) => (typeof u === 'string' && u.startsWith('/') && !u.startsWith('//') ? signedUrl(u) : '');

function titleOf(info, name) {
  const d = (info && (info.details || info.tags)) || {};
  return d.title || String(name || '').replace(/\.[^.]+$/, '');
}

/** "S01E02", "1999" … the small line under a title. */
function subtitleLine(info) {
  const d = (info && info.details) || {};
  const tags = (info && info.tags) || {};
  const ep =
    d.season != null && d.episode != null
      ? `S${String(d.season).padStart(2, '0')}E${String(d.episode).padStart(2, '0')}`
      : '';
  return [ep, d.year, d.artist || tags.artist, d.album || tags.album].filter(Boolean).join(' · ');
}

/**
 * ctx: {path, name, kind: 'video'|'audio', res (from /api/fs/preview), metaEl, gallery, index,
 *       navigate(dir), openIndex(i), openPath(path, name), download(), addGalleryNav(el), stale(),
 *       from: 'start' | 'resume' | undefined (the Videos app's buttons; otherwise it asks)}
 * Returns the controller the viewer keeps ({media, handleKey, destroy}) or null.
 */
export async function renderMediaPlayer(container, ctx) {
  let info = null;
  try {
    info = await api.get(mediaInfoUrl(ctx.path));
  } catch (err) {
    console.warn('Media details unavailable:', err);
  }
  if (ctx.stale()) return null;
  if (info && typeof info !== 'object') info = null;
  const probe = document.createElement('video');
  const prefs = loadPrefs();
  const video = ctx.kind === 'video';
  setMetaLine(ctx, info, video);

  const progressP = loadProgress(ctx.path, (u) => api.get(u));
  const smooth = video
    ? await Promise.race([decodesSmoothly(info), new Promise((r) => setTimeout(() => r(null), 600))])
    : null;
  const prog = await progressP;
  if (ctx.stale()) return null;
  return createPlayer(container, ctx, { info, probe, prefs, video, smooth, prog });
}

function setMetaLine(ctx, info, video) {
  if (!ctx.metaEl) return;
  const size = ctx.res && ctx.res.size !== undefined ? ` • ${ctx.sizeText(ctx.res.size)}` : '';
  const dur = info && info.duration ? ` • ${formatDuration(info.duration)}` : '';
  let line;
  if (video && info && info.video) {
    const v = info.video;
    line = `${t('ql.video', 'Video')}${size} • ${v.width}×${v.height} • ${codecName(v.codec)}${dur}`;
  } else if (!video && info && info.audio) {
    line = `${t('ql.audio', 'Audio')}${size} • ${codecName(info.audio.codec)}${dur}`;
  } else {
    line = `${video ? t('ql.video', 'Video') : t('ql.audio', 'Audio')}${size}`;
  }
  ctx.metaEl.textContent = line;
  ctx.metaEl.title = line; // the whole line on hover when a narrow title bar cuts it short
}

function createPlayer(container, ctx, { info, probe, prefs, video, smooth, prog }) {
  const pip =
    typeof document !== 'undefined' && 'pictureInPictureEnabled' in document && document.pictureInPictureEnabled;
  container.innerHTML = video ? videoMarkup(pip) : audioMarkup();
  const root = /** @type {HTMLElement} */ (container.querySelector('#quicklook-video-container'));
  const media = /** @type {HTMLMediaElement} */ (root.querySelector(video ? 'video' : 'audio'));
  const $ = (sel) => /** @type {HTMLElement} */ (root.querySelector(sel));
  const cleanups = [];
  const tracks = audioTracks(info);
  const S = {
    plan: /** @type {any} */ ({ kind: 'direct', reasons: [] }),
    choice: /** @type {any} */ ({ audio: null, burn: null, q: null, channels: null }),
    live: null,
    audio: initialAudio(tracks, prefs),
    wantPlay: true,
    restarting: false,
    pendingSeek: 0,
    awaitingResume: false,
    destroyed: false,
    lastPointer: 'mouse',
    directChecked: false,
    nextTimer: null,
    ends: 0, // counts ends, plays and seeks: a late "next" answer after one of them is dropped
    thumbs: null,
    shownIntro: null,
    autoSkipped: '', // the intro "Skip intros by themselves" jumped over (once a film)
    hls: /** @type {string | null} */ (null), // the NAS's HLS session while one plays
    hlsSeq: 0,
    hlsJs: /** @type {import('./hls-engine.js').HlsPlayback | null} */ (null), // hls.js playing it
    hlsAudio: /** @type {number[] | null} */ (null), // the session's audio renditions (all audio tracks in one stream)
    hlsRenewed: false, // an ended session was replaced once since the film last played
    hlsAt: 0, // the second the HLS playlist was asked to start from
    fill: false,
    audioDelayMs: clampAudioDelayMs(prefs.audioDelayMs || 0),
    seekAccum: 0,
    seekSide: 0,
  };
  const sid = Math.random().toString(36).slice(2, 10); // this player's live stream: a seek replaces only it
  if (S.audio && tracks.length && S.audio !== tracks.find((a) => a.default) && S.audio !== tracks[0]) {
    S.choice.audio = S.audio.index;
  }
  const chapters = chaptersOf(info);
  const night = createNight(media); // the browser's night mode, for what the NAS doesn't convert

  const isLive = () => S.plan.kind === 'live' && S.live;
  const offset = () => (isLive() ? S.live.offset : 0);
  const now = () => (isLive() && S.restarting ? S.live.target : (media.currentTime || 0) + offset());
  const duration = () => {
    const own = Number.isFinite(media.duration) && media.duration > 0 ? media.duration : 0;
    if (S.plan.kind === 'live') return (info && info.duration) || 0;
    return own || (info && info.duration) || 0;
  };

  // ---- the shared state the menus and subtitles use
  const P = {
    path: ctx.path,
    name: ctx.name,
    info,
    media,
    root,
    probe,
    prefs,
    get plan() {
      return S.plan;
    },
    get choice() {
      return S.choice;
    },
    offset,
    now,
    seekTo,
    chapters,
    announce,
    badge,
    audioDelayMs: () => S.audioDelayMs,
    nudgeAudioDelay: (delta) => nudgeAudioDelay(delta),
    audioLang: () => (S.audio && S.audio.language) || (info && info.audio && info.audio.language) || '',
    currentAudio: () => S.audio,
    setAudio: (a) => {
      S.audio = a;
    },
    hlsAudio: (a) => switchRendition(a),
    /** Night mode on or off: a conversion restarts at the same second with the NAS's filters; the
     *  file as it is or a kept copy goes through the browser's compressor without a restart. */
    setNight: (on) => {
      S.choice = { ...S.choice, night: Boolean(on) };
      if (nightPath(S.plan) === 'nas') applyPlan(plan(), now(), S.wantPlay);
      else syncNight();
    },
    nightLine: () => nightLine(),
    replan: (changes) => {
      S.choice = { ...S.choice, ...changes };
      if (changes.audio !== undefined || changes.burn !== undefined || changes.q !== undefined) delete S.choice.live;
      applyPlan(plan(), now(), S.wantPlay);
    },
  };
  const subs = video ? createSubtitles(P) : null;
  if (subs) cleanups.push(() => subs.destroy()); // styled subtitles' worker and canvas

  function plan() {
    return choosePlan(info, ctx.name, ctx.path, S.choice, probe);
  }

  /** The browser compresses only while night mode is on and the NAS doesn't convert the sound. */
  function syncNight() {
    night?.set(Boolean(S.choice.night) && nightPath(S.plan) === 'browser');
  }

  /** Which of the two does night mode now, in words ('' while it is off). */
  function nightLine() {
    if (!S.choice.night) return '';
    return whyLines([{ kind: nightPath(S.plan) === 'nas' ? 'night_nas' : 'night_browser' }])[0];
  }

  // ---- words on screen
  let badgeTimer = null;
  function badge(text, ms = 900) {
    const el = $('#ql-video-badge');
    el.textContent = text;
    el.classList.add('show');
    clearTimeout(badgeTimer);
    badgeTimer = setTimeout(() => el.classList.remove('show'), ms);
  }
  function announce(text) {
    const el = $('.kbp-sr');
    el.textContent = '';
    setTimeout(() => {
      el.textContent = text; // a changed text is read out, also the same text twice
    }, 30);
  }
  function status(text) {
    const el = $('.kbp-status');
    el.hidden = !text;
    el.textContent = text || '';
    if (text) announce(text);
  }

  // ---- playing
  function playMedia() {
    S.wantPlay = true;
    try {
      const p = media.play();
      if (p && typeof p.catch === 'function') p.catch(playRefused);
    } catch {
      // jsdom
    }
  }
  /** The browser refused to play (autoplay rules, iOS after a system pause): the film stands, so
   *  Watch together must not report it as playing (a cut-short play, or one that went through later, is not). */
  function playRefused(err) {
    if (S.destroyed || err?.name === 'AbortError' || !media.paused) return;
    S.wantPlay = false;
    S.live?.want?.(false);
    updatePlayState(false);
  }
  function pauseMedia() {
    S.wantPlay = false;
    try {
      media.pause();
    } catch {
      // jsdom
    }
  }

  /** Ends the NAS's HLS session (its segments are removed); an idle one goes by itself after minutes. */
  function closeHls(keepalive = false) {
    S.hlsSeq++;
    const id = S.hls;
    S.hls = null;
    S.hlsAudio = null;
    S.hlsJs?.destroy();
    S.hlsJs = null;
    if (id) api.delete(`/api/fs/hls/${encodeURIComponent(id)}`, keepalive ? { keepalive: true } : {}).catch(() => {});
  }

  /** Asks the NAS for an HLS session with the person's choices and plays its playlist; a busy NAS or
   *  a refusal falls back to the live stream from the same second. */
  async function startHls(p, at) {
    const my = S.hlsSeq;
    const r = await api.post('/api/fs/hls', hlsBody(ctx.path, p.opts)).catch(() => null);
    const stale = S.destroyed || my !== S.hlsSeq || S.plan !== p;
    if (stale) {
      if (r && r.session) api.delete(`/api/fs/hls/${encodeURIComponent(r.session)}`).catch(() => {});
      return;
    }
    const src = hlsPlaylist(r);
    if (!src) {
      S.choice = { ...S.choice, live: true };
      applyPlan(plan(), at, S.wantPlay);
      return;
    }
    S.hls = r.session;
    S.hlsAudio = Array.isArray(r.audio_tracks) && r.audio_tracks.length > 1 ? r.audio_tracks : null;
    if (p.engine === 'hlsjs') {
      attachHlsJs(signedUrl(src), at, my, Boolean(S.hlsAudio));
      return;
    }
    media.src = signedUrl(src);
    if (S.wantPlay) playMedia();
  }

  /** Browsers without HLS of their own (Firefox, older Chromium) play the playlist through hls.js, loaded
   *  now; it starts at the second asked for, so the NAS makes no piece before it. A session with every
   *  audio track as its own rendition (renditions) needs hls.js's full build. */
  async function attachHlsJs(src, at, my, renditions = false) {
    /** @type {import('./hls-engine.js').HlsPlayback | null} */
    let engine = null;
    try {
      const lib = await import('./hls-engine.js');
      const more = renditions ? { load: lib.loadHlsJsFull } : {};
      engine = await lib.playHls(media, src, { at, onFatal: hlsFailed, ...more });
    } catch (err) {
      console.warn('hls.js unavailable, streaming live instead:', err);
    }
    if (S.destroyed || my !== S.hlsSeq) {
      engine?.destroy();
      return;
    }
    if (!engine) {
      hlsFailed({ status: 0 });
      return;
    }
    S.hlsJs = engine;
    if (S.pendingSeek === at) S.pendingSeek = 0; // hls.js starts there itself
    if (S.wantPlay) playMedia();
  }

  /** All audio tracks in one stream: plays the track `a` from the session's renditions at once (hls.js's
   *  audioTrack, or the browser's own audioTracks), without a new session; false when it can't. */
  function switchRendition(a) {
    const list = S.hlsAudio;
    if (S.plan.kind !== 'hls' || !list || !a || !list.includes(a.index)) return false;
    let done = false;
    if (S.hlsJs) done = S.hlsJs.setAudio(a.index);
    else if (S.plan.engine === 'native') {
      const own = /** @type {any} */ (media).audioTracks;
      done = Boolean(own && own.length === list.length);
      for (let i = 0; done && i < own.length; i++) own[i].enabled = list[i] === a.index;
    }
    if (done) S.choice = { ...S.choice, audio: a.index }; // a new session (another quality) starts with it
    return done;
  }

  /** The HLS playlist can't go on: a session that ended while the film stood (the NAS drops one after
   *  minutes unused) is made again once from the same second; anything else streams live from there. */
  function hlsFailed(e = { status: 0 }) {
    if (S.destroyed || S.plan.kind !== 'hls') return;
    const at = (media.currentTime || 0) > 0 ? now() : S.pendingSeek || S.hlsAt;
    if (e.status === 404 && !S.hlsRenewed) {
      S.hlsRenewed = true;
      applyPlan(S.plan, at, S.wantPlay);
      return;
    }
    S.choice = { ...S.choice, live: true };
    applyPlan(plan(), at, S.wantPlay);
  }

  function applyPlan(p, at, play) {
    if (S.destroyed) return;
    S.plan = p;
    S.wantPlay = play;
    S.directChecked = false;
    if (S.live) {
      S.live.destroy();
      S.live = null;
    }
    closeHls();
    if (p.kind === 'live') {
      if (p.prepare) api.get(p.prepare).catch(() => {}); // the NAS keeps a copy for next time (NVID-1)
      S.restarting = true;
      S.live = createLiveSource({
        media,
        urlFor: (s) => signedUrl(liveUrl(ctx.path, { ...p.opts, start: s, sid })),
        onStatus: liveStatus,
      });
      S.live.start(at, play);
    } else if (p.kind === 'hls') {
      S.restarting = false;
      media.removeAttribute('src');
      try {
        media.load(); // stop what played before while the NAS makes the session
      } catch {
        // jsdom: the src is gone either way
      }
      S.pendingSeek = at > 0.5 ? at : 0;
      S.hlsAt = at;
      startHls(p, at);
    } else {
      S.restarting = false;
      media.src = p.kind === 'cast' ? p.src : signedUrl(p.src); // a cast link is its own credential
      S.pendingSeek = at > 0.5 ? at : 0;
      if (play) playMedia();
    }
    syncNight();
    subs?.refresh();
    updateButtons();
    if (p.reasons && p.reasons.length && p.kind !== 'direct') {
      badge(t('video.converting', 'Converted for this browser'), 2500);
      announce(whyLines(p.reasons, ctx.name).join(' '));
    }
  }

  function liveStatus(kind, d) {
    if (S.destroyed) return;
    if (kind === 'seeking' || kind === 'loading') S.restarting = true;
    if (kind === 'seeking' || kind === 'offset') subs?.refresh();
    if (kind === 'busy')
      status(t('player.busy_retry', 'This Kiboto is busy with other videos. Trying again in {n} s…', { n: d.inS }));
    if (kind === 'busy_stop') showBusyStop();
    if (kind === 'failed') {
      if (S.plan.mode === 'copy') {
        S.choice = { ...S.choice, mode: 'full' }; // the picture can't be kept: convert it too
        applyPlan(plan(), S.live ? S.live.target : now(), S.wantPlay);
      } else {
        showUnplayable(d && d.status);
      }
    }
  }

  /** Direct play didn't work: convert from the same second. */
  function fallback() {
    if (S.plan.kind !== 'direct' || !(info && info.video)) return false;
    S.choice = { ...S.choice, force: true };
    applyPlan(plan(), now(), S.wantPlay);
    return true;
  }

  function onError() {
    if (S.destroyed || !media.getAttribute('src')) return;
    const k = S.plan.kind;
    if (k === 'direct' && fallback()) return;
    if (k === 'cast') {
      applyPlan(plan(), now(), S.wantPlay); // the link for the browser's picker failed: play here as before
      return;
    }
    if (k === 'hls') {
      if (S.hlsJs?.recover()) return; // hls.js tries a picture it couldn't decode once more
      hlsFailed();
      return;
    }
    if (k === 'file') {
      S.choice = { ...S.choice, live: true }; // the kept copy failed: stream it live
      applyPlan(plan(), now(), S.wantPlay);
      return;
    }
    if (k === 'live') {
      S.live.failed();
      return;
    }
    showUnplayable(0);
  }

  /** In Chromium and Firefox an MKV with sound the browser can't decode plays silently: switch. */
  function checkDirectSound() {
    if (S.directChecked || S.plan.kind !== 'direct' || !(info && info.video && info.audio)) return;
    if ((media.currentTime || 0) < 3) return;
    S.directChecked = true;
    const m = /** @type {any} */ (media);
    const noSound =
      ('webkitAudioDecodedByteCount' in m && m.webkitAudioDecodedByteCount === 0) || m.mozHasAudio === false;
    if (noSound) fallback();
  }

  function seekTo(seconds) {
    const len = duration();
    const target = Math.max(0, len ? Math.min(len - 0.5, seconds) : seconds);
    if (isLive()) {
      S.live.seek(target, S.wantPlay);
      S.restarting = true;
      subs?.refresh();
      drawTime(target);
      return;
    }
    media.currentTime = target;
  }

  function seekDelta(d) {
    seekTo(now() + d);
    badge(d > 0 ? t('player.skipped_fwd', '+{n} s', { n: d }) : t('player.skipped_back', '−{n} s', { n: -d }));
    showHud();
  }

  function togglePlayPause() {
    if (S.awaitingResume) return answerResume(true);
    if (isLive() && S.restarting) {
      S.wantPlay = !S.wantPlay;
      S.live.want?.(S.wantPlay);
      updatePlayState(S.wantPlay);
      return;
    }
    if (media.paused) playMedia();
    else pauseMedia();
  }

  // ---- what the controls show
  const playBtn = $('#ql-video-play-btn');
  function updatePlayState(playing) {
    root.classList.toggle('is-playing', playing);
    $('.ql-icon-play').hidden = playing;
    $('.ql-icon-pause').hidden = !playing;
    const label = `${playing ? t('video.pause', 'Pause') : t('video.play', 'Play')} (Space / K)`;
    playBtn.title = label;
    playBtn.setAttribute('aria-label', label);
    if (playing) showHud();
    else root.classList.remove('hud-hidden');
  }

  function drawTime(at = now()) {
    const len = duration();
    const ratio = len ? Math.max(0, Math.min(1, at / len)) : 0;
    if (!dragging) {
      drawRatio(ratio);
    }
    $('#ql-video-time').textContent = `${clockText(at)} / ${len ? formatDuration(len) : '0:00'}`;
    const sl = $('#ql-video-scrub-container');
    sl.setAttribute('aria-valuemax', String(Math.round(len)));
    sl.setAttribute('aria-valuenow', String(Math.round(at)));
    sl.setAttribute('aria-valuetext', `${clockText(at)} / ${formatDuration(len)}`);
  }

  function updateButtons() {
    const chBtn = root.querySelector('#kbp-chapters-btn');
    if (chBtn) chBtn.hidden = !chapters.length;
    const cc = root.querySelector('#kbp-cc-btn');
    const aBtn = $('#kbp-audio-btn');
    // a video's sound menu also holds night mode and audio sync, so it shows for one track too
    aBtn.hidden = tracks.length < 2 && !(video && (tracks.length || (info && info.audio)));
    const q = root.querySelector('#kbp-quality-btn');
    if (q) q.hidden = !(info && info.video) || S.plan.kind === 'direct';
    if (cc && subs) cc.classList.toggle('active', subs.current !== 'off');
  }

  let seekPillTimer = null;
  function showSeekPill(side, delta) {
    const pill = root.querySelector('#kbp-seek-pill');
    if (!pill) return;
    S.seekAccum = S.seekSide === side ? S.seekAccum + delta : delta;
    S.seekSide = side;
    pill.textContent = S.seekAccum > 0 ? `+${S.seekAccum}s` : `−${Math.abs(S.seekAccum)}s`;
    pill.dataset.side = side < 0 ? 'left' : 'right';
    pill.hidden = false;
    pill.classList.add('visible');
    clearTimeout(seekPillTimer);
    seekPillTimer = setTimeout(() => {
      pill.classList.remove('visible');
      pill.hidden = true;
      S.seekAccum = 0;
      S.seekSide = 0;
    }, 700);
  }

  function toggleAspect() {
    if (!video) return;
    S.fill = !S.fill;
    root.classList.toggle('is-fill', S.fill);
    const btn = root.querySelector('#kbp-aspect-btn');
    const label = S.fill ? t('player.aspect_fit', 'Fit to screen') : t('player.aspect_fill', 'Fill screen');
    if (btn) {
      btn.setAttribute('aria-pressed', String(S.fill));
      btn.title = label;
      btn.setAttribute('aria-label', label);
      btn.classList.toggle('active', S.fill);
    }
    const modeLabel = S.fill ? t('player.aspect_fill', 'Fill screen') : t('player.aspect_fit', 'Fit to screen');
    badge(modeLabel);
    announce(modeLabel);
  }

  function nudgeAudioDelay(delta) {
    const next = delta === 0 ? 0 : clampAudioDelayMs(S.audioDelayMs + delta);
    S.audioDelayMs = next;
    Object.assign(prefs, savePrefs({ audioDelayMs: next }));
    night?.setDelay?.(next);
    const text =
      next === 0
        ? t('player.audio_sync_reset', 'Audio in sync')
        : t('player.audio_sync_now', 'Audio delay {ms} ms', {
            ms: `${next > 0 ? '+' : '−'}${Math.abs(next)}`,
          });
    badge(text);
    announce(text);
  }

  let hudTimer = null;
  // after a tap the controls stay up longer than after a mouse move: a finger has to reach them
  function showHud() {
    root.classList.remove('hud-hidden');
    clearTimeout(hudTimer);
    if (!video) return;
    hudTimer = setTimeout(
      () => {
        if (
          !media.paused &&
          !menuOpen() &&
          !root.contains(document.activeElement && document.activeElement.closest('.quicklook-video-hud'))
        ) {
          root.classList.add('hud-hidden');
        }
      },
      S.lastPointer === 'mouse' ? 2800 : HUD_TOUCH_MS
    );
  }

  // ---- scrubbing, seek preview, chapters
  let dragging = false;
  let pendingRatio = null;
  let dragRaf = 0;
  let hoverRaf = 0;
  let pendingHoverX = 0;
  let dragRect = /** @type {DOMRect | null} */ (null);
  let activeScrubCleanup = /** @type {(() => void) | null} */ (null);
  const scrubEl = $('#ql-video-scrub-container');
  const progressBarEl = $('#ql-video-progress-bar');
  const scrubThumbEl = $('#ql-video-scrub-thumb');
  const ratioFromX = (clientX, rect = null) => {
    const r = rect && rect.width ? rect : scrubEl.getBoundingClientRect();
    return r.width ? Math.max(0, Math.min(1, (clientX - r.left) / r.width)) : 0;
  };
  function drawRatio(ratio, trackWidth = 0) {
    const clamped = Math.max(0, Math.min(1, ratio));
    progressBarEl.style.transform = `scaleX(${clamped})`;
    if (dragging && trackWidth > 0) {
      scrubThumbEl.style.left = '0px';
      scrubThumbEl.style.transform = `translate3d(${(clamped * trackWidth).toFixed(1)}px, -50%, 0) translateX(-50%)`;
    } else {
      scrubThumbEl.style.transform = '';
      scrubThumbEl.style.left = `${clamped * 100}%`;
    }
  }
  scrubEl.addEventListener('pointerdown', (e) => {
    if (!duration()) return;
    if (e.pointerType === 'mouse' && e.button !== 0) return;
    activeScrubCleanup?.();
    if (hoverRaf && typeof cancelAnimationFrame === 'function') {
      cancelAnimationFrame(hoverRaf);
      hoverRaf = 0;
    }
    dragging = true;
    scrubEl.classList.add('is-dragging');
    dragRect = scrubEl.getBoundingClientRect();
    const pointerId = e.pointerId;
    try {
      if (pointerId !== undefined) scrubEl.setPointerCapture?.(pointerId);
    } catch (_) {}
    let pendingClientX = e.clientX;
    let hasPendingMove = false;
    pendingRatio = ratioFromX(e.clientX, dragRect);
    drawRatio(pendingRatio, dragRect.width);
    previewAtRatio(pendingRatio);
    const applyDragFrame = () => {
      dragRaf = 0;
      if (!dragging || !hasPendingMove) return;
      hasPendingMove = false;
      pendingRatio = ratioFromX(pendingClientX, dragRect);
      drawRatio(pendingRatio, dragRect ? dragRect.width : 0);
      previewAtRatio(pendingRatio);
      if (!isLive()) seekTo(pendingRatio * duration()); // a plain file follows the finger; a conversion waits
    };
    const move = (ev) => {
      if (!dragging) return;
      if (pointerId !== undefined && ev.pointerId !== undefined && ev.pointerId !== pointerId) return;
      pendingClientX = ev.clientX;
      hasPendingMove = true;
      if (dragRaf) return;
      if (typeof requestAnimationFrame === 'function') dragRaf = requestAnimationFrame(applyDragFrame);
      else applyDragFrame();
    };
    const detach = () => {
      if (dragRaf && typeof cancelAnimationFrame === 'function') {
        cancelAnimationFrame(dragRaf);
        dragRaf = 0;
      }
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', up);
      window.removeEventListener('pointercancel', up);
      window.removeEventListener('blur', up);
      scrubEl.removeEventListener('lostpointercapture', up);
      try {
        if (pointerId !== undefined) scrubEl.releasePointerCapture?.(pointerId);
      } catch (_) {}
      activeScrubCleanup = null;
    };
    const up = (ev) => {
      if (!dragging) {
        detach();
        return;
      }
      if (dragRaf && typeof cancelAnimationFrame === 'function') {
        cancelAnimationFrame(dragRaf);
        dragRaf = 0;
      }
      if (hasPendingMove && (!ev || (ev.type !== 'pointercancel' && ev.type !== 'blur'))) {
        pendingRatio = ratioFromX(pendingClientX, dragRect);
      }
      const commitRatio = pendingRatio;
      dragging = false;
      dragRect = null;
      pendingRatio = null;
      scrubEl.classList.remove('is-dragging');
      hidePreview();
      detach();
      if (commitRatio !== null) {
        drawRatio(commitRatio);
        seekTo(commitRatio * duration());
      }
    };
    activeScrubCleanup = () => {
      dragging = false;
      dragRect = null;
      pendingRatio = null;
      scrubEl.classList.remove('is-dragging');
      detach();
    };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', up);
    window.addEventListener('pointercancel', up);
    window.addEventListener('blur', up);
    scrubEl.addEventListener('lostpointercapture', up);
  });
  scrubEl.addEventListener('pointermove', (e) => {
    if (dragging) return;
    pendingHoverX = e.clientX;
    if (hoverRaf) return;
    const run = () => {
      hoverRaf = 0;
      if (!dragging && !S.destroyed) previewAtRatio(ratioFromX(pendingHoverX));
    };
    if (typeof requestAnimationFrame === 'function') hoverRaf = requestAnimationFrame(run);
    else run();
  });
  scrubEl.addEventListener('pointerleave', () => {
    if (hoverRaf && typeof cancelAnimationFrame === 'function') {
      cancelAnimationFrame(hoverRaf);
      hoverRaf = 0;
    }
    if (!dragging) hidePreview();
  });
  cleanups.push(() => {
    activeScrubCleanup?.();
    if (hoverRaf && typeof cancelAnimationFrame === 'function') {
      cancelAnimationFrame(hoverRaf);
      hoverRaf = 0;
    }
  });
  scrubEl.addEventListener('keydown', (e) => {
    const step = { ArrowRight: 5, ArrowUp: 5, ArrowLeft: -5, ArrowDown: -5, PageUp: 60, PageDown: -60 }[e.key];
    if (step) {
      e.preventDefault();
      e.stopPropagation();
      seekDelta(step);
    } else if (e.key === 'Home' || e.key === 'End') {
      e.preventDefault();
      e.stopPropagation();
      seekTo(e.key === 'Home' ? 0 : duration());
    }
  });

  function previewAtRatio(ratio) {
    const len = duration();
    if (!len) return;
    const at = ratio * len;
    const tip = $('#ql-video-time-tooltip');
    const ch = chapterAt(chapters, at);
    tip.textContent = ch && ch.title ? `${clockText(at)} · ${ch.title}` : clockText(at);
    tip.style.left = `${ratio * 100}%`;
    if (video) showThumb(at, ratio);
  }

  async function loadThumbs() {
    S.thumbs = [];
    try {
      const r = await api.get(`/api/fs/trickplay?path=${encodeURIComponent(ctx.path)}`);
      const url = localUrl(r && r.vtt_url);
      if (!url) return;
      const res = await fetch(url, { credentials: 'same-origin', headers: pageHeaders() });
      if (res.ok) S.thumbs = parseThumbVtt(await res.text(), url);
    } catch (e) {
      // no preview pictures yet: the NAS makes them in the background (404 meanwhile); ask again later
      if (e && e.status === 404) setTimeout(() => !S.destroyed && (S.thumbs = null), 30000);
    }
  }

  function showThumb(at, ratio) {
    if (S.thumbs === null) loadThumbs();
    const c = thumbAt(S.thumbs, at);
    const el = $('.kbp-preview');
    if (!c || !c.w) {
      el.hidden = true;
      return;
    }
    el.hidden = false;
    el.style.width = `${c.w}px`;
    el.style.height = `${c.h}px`;
    el.style.backgroundImage = `url("${signedUrl(c.url).replace(/"/g, '%22')}")`;
    el.style.backgroundPosition = `-${c.x}px -${c.y}px`;
    el.style.left = `${ratio * 100}%`;
  }
  function hidePreview() {
    $('.kbp-preview').hidden = true;
  }

  function drawChapters() {
    const box = $('.kbp-marks');
    box.textContent = '';
    for (const m of chapterMarks(chapters, duration())) {
      const tick = document.createElement('span');
      tick.className = 'kbp-mark';
      tick.style.left = `${m.pct}%`;
      tick.title = m.title;
      box.appendChild(tick);
    }
  }

  function checkIntro() {
    if (!video) return;
    const intro =
      S.restarting || !root.classList.contains('has-played') ? null : introAt(chapters, now(), info && info.intro);
    const skip = $('.kbp-skip');
    skip.hidden = !intro || autoSkip(intro);
    if (skip.hidden) return;
    if (intro && S.shownIntro !== intro) {
      S.shownIntro = intro;
      announce(t('player.intro_now', 'The intro is playing. Press Skip intro to jump past it.'));
    }
  }
  /** "Skip intros by themselves" (Video settings, off unless turned on): each intro once per film, so
   *  going back into it plays it; never during Watch together, where the host seeks for everyone. */
  function autoSkip(intro) {
    const key = `${intro.start}-${intro.end}`;
    if (!prefs.autoSkip || root.dataset.together || S.autoSkipped === key) return false;
    S.autoSkipped = key;
    seekTo(intro.end);
    announce(t('player.intro_skipped', 'Intro skipped.'));
    return true;
  }
  $('.kbp-skip').addEventListener('click', (e) => {
    e.stopPropagation();
    const intro = introAt(chapters, now(), info && info.intro);
    if (intro) seekTo(intro.end);
  });

  // ---- art and details
  function drawArt() {
    const poster = localUrl(info && info.poster_url);
    const backdrop = localUrl(info && info.backdrop_url) || poster;
    if (video && poster) /** @type {HTMLVideoElement} */ (media).poster = poster;
    if (backdrop) {
      const bd = $('.kbp-backdrop');
      bd.style.backgroundImage = `url("${backdrop.replace(/"/g, '%22')}")`;
      root.classList.add('has-backdrop');
    }
    if (!video) {
      $('.kbp-audio-title').textContent = titleOf(info, ctx.name);
      $('.kbp-audio-sub').textContent = subtitleLine(info);
      if (poster) {
        const cover = $('.kbp-cover');
        cover.textContent = '';
        const img = document.createElement('img');
        img.src = poster;
        img.alt = '';
        img.addEventListener('error', () => {
          cover.innerHTML = html`<span class="kbp-cover-icon">${PI.note}</span>`;
        });
        cover.appendChild(img);
      }
    }
  }

  function infoPanel() {
    const d = (info && info.details) || {};
    const playsHere = S.plan.kind === 'direct';
    const rows = describeMedia(info, playsHere);
    const why = S.plan.kind === 'direct' ? [] : whyLines(S.plan.reasons, ctx.name);
    const hdr = info && (info.hdr || (info.video && info.video.hdr));
    const hdrLine =
      hdr && S.plan.mode === 'full' && !(S.plan.reasons || []).some((r) => r.kind === 'hdr') // else it is a why line
        ? t('player.hdr_note', 'This is an HDR video. This Kiboto converts its colours for screens without HDR.')
        : '';
    return html`<div class="kbp-info-title">${titleOf(info, ctx.name)}</div>
      ${subtitleLine(info) ? html`<div class="kbp-info-sub">${subtitleLine(info)}</div>` : ''}
      ${d.plot ? html`<p class="kbp-info-plot">${d.plot}</p>` : ''}
      ${why.length ? html`<p class="kbp-why">${why.join(' ')}</p>` : ''}
      ${hdrLine ? html`<p class="kbp-why">${hdrLine}</p>` : ''}
      ${nightLine() ? html`<p class="kbp-why">${nightLine()}</p>` : ''}
      <dl class="kbp-info-rows">${rows.map(([k, v]) => html`<dt>${k}</dt><dd>${v}</dd>`)}</dl>`;
  }
  function toggleInfo(force) {
    const panel = $('.kbp-info');
    const open = force !== undefined ? force : panel.hidden;
    if (open) panel.innerHTML = infoPanel();
    panel.hidden = !open;
    $('#kbp-info-btn').setAttribute('aria-expanded', open ? 'true' : 'false');
    $('#kbp-info-btn').classList.toggle('active', open);
  }

  // ---- resume and next
  function resumeAsk(at) {
    S.awaitingResume = true;
    const card = $('.kbp-resume');
    card.innerHTML = resumeCard(clockText(at));
    card.hidden = false;
    card.dataset.at = String(at);
    root.classList.add('is-asking');
    card.querySelector('[data-act="resume"]')?.focus();
    announce(t('player.resume_ask', 'You stopped at {time}. Resume or start over?', { time: clockText(at) }));
  }
  function answerResume(resume) {
    const card = $('.kbp-resume');
    const at = resume ? Number(card.dataset.at) || 0 : 0;
    card.hidden = true;
    root.classList.remove('is-asking');
    S.awaitingResume = false;
    if (S.plan.kind === 'live' || S.plan.kind === 'hls') applyPlan(S.plan, at, true);
    else {
      if (at) {
        if (media.readyState >= 1) media.currentTime = at;
        else S.pendingSeek = at;
      }
      playMedia();
    }
    root.focus();
  }
  $('.kbp-resume').addEventListener('click', (e) => {
    const act = /** @type {HTMLElement} */ (e.target).closest('[data-act]')?.dataset.act;
    e.stopPropagation();
    if (act) answerResume(act === 'resume');
  });

  async function atEnd() {
    saver.flush(true);
    if (media.loop) return;
    if (!video) {
      const i = nextOfKind(1, isAudioName);
      if (i !== null) ctx.openIndex(i);
      return;
    }
    // during Watch together the next film would close this one, and the session with it
    if (root.dataset.together) return;
    const ends = ++S.ends;
    const next = await nextItem(ctx.path, ctx.gallery, ctx.index, isVideoName, (u) => api.get(u));
    if (!next || S.destroyed || ends !== S.ends) return; // played or dragged back meanwhile
    cancelNext(false);
    let left = NEXT_COUNTDOWN;
    const card = $('.kbp-next');
    const draw = () => {
      card.innerHTML = nextCard(next.title || next.name, left);
    };
    draw();
    card.hidden = false;
    announce(
      t('player.next_announce', 'Up next: {name}, in {n, plural, one {# second} other {# seconds}}', {
        name: next.title || next.name,
        n: left,
      })
    );
    card.querySelector('[data-act="now"]')?.focus();
    const go = () => {
      clearInterval(S.nextTimer);
      ctx.openPath(next.path, next.name);
    };
    S.nextTimer = setInterval(() => {
      left -= 1;
      if (left <= 0) go();
      else card.querySelector('.kbp-card-count').textContent = t('player.next_in', 'Plays in {n} s', { n: left });
    }, 1000);
    card.onclick = (e) => {
      e.stopPropagation();
      const act = /** @type {HTMLElement} */ (e.target).closest('[data-act]')?.dataset.act;
      if (act === 'now') go();
      if (act === 'cancel') cancelNext();
    };
  }

  /** Stops the "Up next" countdown (Cancel, a play, a seek, or a second end); says so when it was showing. */
  function cancelNext(say = true) {
    S.ends++;
    if (!S.nextTimer) return;
    clearInterval(S.nextTimer);
    S.nextTimer = null;
    $('.kbp-next').hidden = true;
    if (say) announce(t('player.next_cancelled', 'Autoplay cancelled'));
  }

  /** Index of the next/previous file of a kind in the folder, or null. */
  function nextOfKind(dir, test) {
    const g = ctx.gallery || [];
    for (let i = ctx.index + dir; i >= 0 && i < g.length; i += dir) if (test(g[i].name)) return i;
    return null;
  }

  // ---- busy and failures
  function showBusyStop() {
    status('');
    const card = $('.kbp-resume');
    card.innerHTML = html`<div class="kbp-card-title">${t('player.busy_title', 'This Kiboto is busy converting other videos')}</div>
      <div class="kbp-card-name">${t('player.busy_text', 'This video plays as soon as a conversion slot is free.')}</div>
      <div class="kbp-card-actions"><button type="button" class="btn-pill-toggle kbp-primary" data-busy="retry">${t('player.try_again', 'Try again')}</button></div>`;
    card.hidden = false;
    announce(t('player.busy_title', 'This Kiboto is busy converting other videos'));
    card.querySelector('[data-busy]')?.addEventListener('click', (e) => {
      e.stopPropagation();
      card.hidden = true;
      S.live?.retry();
    });
  }

  function showUnplayable(httpStatus) {
    const reasons = S.plan.reasons || [];
    const why = [];
    const v = info && info.video;
    if (!video) {
      why.push(
        t('player.cant_audio', "This browser can't play {codec} sound files.", {
          codec: codecName(info && info.audio && info.audio.codec),
        })
      );
    } else if (reasons.some((r) => r.kind === 'burn')) {
      why.push(t('player.cant_burn', "This Kiboto couldn't draw these subtitles into the picture."));
    } else if (v) {
      why.push(
        t('player.cant_convert', "This Kiboto couldn't convert this {codec} video.", { codec: codecName(v.codec) })
      );
    } else {
      why.push(t('player.cant_read', "Kiboto couldn't read what is inside this file."));
    }
    if (httpStatus && httpStatus >= 400)
      why.push(t('player.server_said', 'This Kiboto answered with error {code}.', { code: httpStatus }));
    destroy(false);
    container.innerHTML = unplayable(
      video
        ? t('video.unplayable', "This video can't play in the browser")
        : t('player.unplayable_audio', "This file can't play in the browser"),
      why,
      t('player.unplayable_todo', 'Download it and open it in a player such as VLC.'),
      false
    );
    container.querySelector('#ql-unplayable-download')?.addEventListener('click', () => ctx.download());
    ctx.addGalleryNav(container);
  }

  // ---- media element events
  media.addEventListener('error', onError);
  media.addEventListener('play', () => {
    S.wantPlay = true; // also a play from the lock screen, a headset or picture-in-picture
    night?.wake();
    cancelNext();
    updatePlayState(true);
  });
  media.addEventListener('seeking', () => cancelNext()); // dragged back to watch again: no next film
  media.addEventListener('playing', () => {
    S.restarting = false;
    S.hlsRenewed = false;
    status('');
    root.classList.add('has-played');
  });
  media.addEventListener('pause', () => {
    if (S.restarting || S.destroyed) return;
    // the system paused it (a call, a locked phone): Watch together sees the film stop, not "wants to play"
    if (media.getAttribute('src') && !media.ended) S.wantPlay = false;
    updatePlayState(false);
    saver.flush();
  });
  media.addEventListener('loadedmetadata', () => {
    if (S.pendingSeek) {
      media.currentTime = S.pendingSeek;
      S.pendingSeek = 0;
    }
    if (
      video &&
      S.plan.kind === 'direct' &&
      info &&
      info.video &&
      /** @type {HTMLVideoElement} */ (media).videoWidth === 0
    ) {
      fallback(); // the browser opened the file but can't show its picture
      return;
    }
    drawChapters();
    drawTime();
  });
  media.addEventListener('timeupdate', () => {
    drawTime();
    checkIntro();
    checkDirectSound();
    if (!media.paused) saver.tick();
    updatePositionState(now(), duration(), media.playbackRate);
  });
  media.addEventListener('progress', () => {
    const len = duration();
    if (len && media.buffered && media.buffered.length) {
      const end = media.buffered.end(media.buffered.length - 1) + offset();
      $('#ql-video-buffer-bar').style.width = `${Math.min(100, (end / len) * 100)}%`;
    }
  });
  media.addEventListener('ended', () => {
    if (isLive() && now() < duration() - 30) {
      S.live.start(now(), true); // the conversion stopped early: pick up where it stopped
      return;
    }
    if (isLive() && media.loop) {
      S.live.start(0, true);
      return;
    }
    updatePlayState(false);
    atEnd();
  });
  media.addEventListener('volumechange', () => drawVolume());

  // ---- buttons
  const on = (sel, fn) =>
    root.querySelector(sel)?.addEventListener('click', (e) => {
      e.stopPropagation();
      fn(e);
    });
  on('#ql-video-center-btn', () => togglePlayPause());
  on('#ql-video-play-btn', () => togglePlayPause());
  on('#ql-video-skip-back', () => seekDelta(-10));
  on('#ql-video-skip-forward', () => seekDelta(10));
  on('#ql-video-vol-btn', () => toggleMute());
  on('#ql-video-speed-btn', () => stepSpeed(1));
  on('#ql-video-loop-btn', () => toggleLoop());
  on('#ql-video-pip-btn', () => togglePip());
  on('#ql-video-fs-btn', () => fullscreen());
  on('#kbp-info-btn', () => toggleInfo());
  on('#kbp-chapters-btn', (e) => chaptersMenu(P, e.currentTarget));
  on('#kbp-cc-btn', (e) => subs?.menu(e.currentTarget));
  on('#kbp-audio-btn', (e) => audioMenu(P, e.currentTarget));
  on('#kbp-quality-btn', (e) => qualityMenu(P, e.currentTarget));
  on('#kbp-aspect-btn', () => toggleAspect());
  on('#kbp-prev', () => {
    if ((media.currentTime || 0) > 5) return seekTo(0);
    const i = nextOfKind(-1, isAudioName);
    if (i !== null) ctx.openIndex(i);
  });
  on('#kbp-next', () => {
    const i = nextOfKind(1, isAudioName);
    if (i !== null) ctx.openIndex(i);
  });
  $('#ql-video-vol-slider').addEventListener('input', (e) => {
    const v = parseFloat(/** @type {HTMLInputElement} */ (e.target).value);
    media.volume = v;
    if (v > 0 && media.muted) media.muted = false;
    Object.assign(prefs, savePrefs({ volume: v }));
  });

  function drawVolume() {
    const muted = media.muted || media.volume === 0;
    $('.kbp-ic-vol').hidden = muted;
    $('.kbp-ic-muted').hidden = !muted;
    const label = `${muted ? t('video.unmute', 'Unmute') : t('video.mute', 'Mute')} (M)`;
    $('#ql-video-vol-btn').title = label;
    $('#ql-video-vol-btn').setAttribute('aria-label', label);
    /** @type {HTMLInputElement} */ ($('#ql-video-vol-slider')).value = String(media.muted ? 0 : media.volume);
  }
  function volumeBadge() {
    badge(
      media.muted
        ? t('player.muted', 'Muted')
        : t('player.volume_at', 'Volume {n}%', { n: Math.round(media.volume * 100) })
    );
  }
  function setVolumeDelta(d) {
    const v = Math.max(0, Math.min(1, Math.round((media.volume + d) * 100) / 100));
    media.volume = v;
    if (v > 0 && media.muted) media.muted = false;
    Object.assign(prefs, savePrefs({ volume: v }));
    drawVolume();
    volumeBadge();
    showHud();
  }
  function toggleMute() {
    media.muted = !media.muted;
    if (!media.muted && media.volume === 0) media.volume = 0.5;
    drawVolume();
    volumeBadge();
    showHud();
  }
  function stepSpeed(dir = 1) {
    let i = SPEEDS.findIndex((s) => Math.abs(s - media.playbackRate) < 0.05);
    if (i === -1) i = 2;
    i = (i + dir + SPEEDS.length) % SPEEDS.length;
    media.playbackRate = SPEEDS[i];
    if (video) Object.assign(prefs, savePrefs({ speed: SPEEDS[i] }));
    $('#ql-video-speed-btn').textContent = `${SPEEDS[i]}x`;
    badge(t('player.speed_at', 'Speed {n}×', { n: SPEEDS[i] }));
    showHud();
  }
  function toggleLoop() {
    media.loop = !media.loop;
    $('#ql-video-loop-btn').classList.toggle('active', media.loop);
    $('#ql-video-loop-btn').setAttribute('aria-pressed', media.loop ? 'true' : 'false');
    const text = media.loop ? t('player.loop_on', 'Loop on') : t('player.loop_off', 'Loop off');
    badge(text);
    announce(text);
  }
  async function togglePip() {
    try {
      if (document.pictureInPictureElement) await document.exitPictureInPicture();
      else await /** @type {HTMLVideoElement} */ (media).requestPictureInPicture?.();
    } catch {
      // not allowed right now
    }
  }
  function fullscreen() {
    toggleFullscreen(root, media);
  }
  const onFsChange = () => {
    const fs = fullscreenElement() === root;
    root.classList.toggle('is-fullscreen', fs);
    const b = root.querySelector('#ql-video-fs-btn');
    if (b) {
      const label = fs ? t('preview.restore', 'Exit fullscreen') : `${t('video.fullscreen', 'Fullscreen')} (F)`;
      b.title = label;
      b.setAttribute('aria-label', label);
      b.innerHTML = html`${fs ? PI.fsExit : PI.fs}`;
    }
  };
  document.addEventListener('fullscreenchange', onFsChange);
  document.addEventListener('webkitfullscreenchange', onFsChange);
  cleanups.push(() => {
    document.removeEventListener('fullscreenchange', onFsChange);
    document.removeEventListener('webkitfullscreenchange', onFsChange);
    if (fullscreenElement() === root) document.exitFullscreen?.().catch?.(() => {});
  });

  // ---- touch and mouse on the picture
  media.addEventListener('pointerdown', (e) => {
    S.lastPointer = e.pointerType || 'mouse';
  });
  media.addEventListener('click', () => {
    if (S.lastPointer === 'mouse') togglePlayPause();
  });
  media.addEventListener('dblclick', (e) => {
    e.preventDefault();
    if (S.lastPointer === 'mouse' && video) fullscreen();
  });
  if (video) {
    cleanups.push(
      attachTouch(media, {
        onTap: () => {
          if (root.classList.contains('hud-hidden')) showHud();
          else if (!media.paused) root.classList.add('hud-hidden');
        },
        onDoubleTap: (side) => {
          seekTo(now() + side * 10);
          showSeekPill(side, side * 10);
        },
        onSwipeDown: () => fullscreenElement() === root && toggleFullscreen(root, media),
      })
    );
  }
  // Hovering shows the controls only for a real mouse. After a finger's tap the browser also sends a
  // mousemove for older pages; it showed the controls just before the tap's own toggle hid them
  // again, so on a phone a tap never brought the controls back.
  root.addEventListener('pointermove', (e) => {
    if (e.pointerType === 'mouse') showHud();
  });
  root.addEventListener('focusin', () => showHud());
  root.addEventListener('pointerleave', (e) => {
    if (e.pointerType === 'mouse' && !media.paused && video && !menuOpen()) root.classList.add('hud-hidden');
  });

  // ---- keys (the viewer passes them on)
  function handleKey(e) {
    const tag = /** @type {HTMLElement} */ (e.target)?.tagName;
    if ((tag === 'BUTTON' || tag === 'A') && (e.key === 'Enter' || e.code === 'Space')) return false;
    if (tag === 'SELECT' || tag === 'INPUT') return false;
    const k = e.key;
    const keys = {
      ' ': togglePlayPause,
      k: togglePlayPause,
      ArrowRight: () => seekDelta(10),
      l: () => seekDelta(10),
      ArrowLeft: () => seekDelta(-10),
      j: () => seekDelta(-10),
      ArrowUp: () => setVolumeDelta(0.1),
      ArrowDown: () => setVolumeDelta(-0.1),
      m: toggleMute,
      f: () => video && fullscreen(),
      p: () => video && togglePip(),
      '[': () => stepSpeed(-1),
      ']': () => stepSpeed(1),
      c: () => subs?.toggle(),
      z: () => subs?.nudge(-0.25),
      x: () => subs?.nudge(0.25),
      i: () => toggleInfo(),
    };
    let fn = keys[e.code === 'Space' ? ' ' : k.length === 1 ? k.toLowerCase() : k];
    if (!fn && k >= '0' && k <= '9' && k.length === 1)
      fn = () => duration() && seekTo((parseInt(k, 10) / 10) * duration());
    if (!fn) return false;
    e.preventDefault();
    e.stopPropagation();
    fn();
    return true;
  }

  // ---- progress
  const saver = createProgressSaver(
    ctx.path,
    () => ({ position: now(), duration: duration() }),
    (u, b, o) => api.put(u, b, o)
  );

  // closing the tab or the phone putting the page away: keep the place too
  const onPageHide = () => saver.flush(false, true);
  window.addEventListener('pagehide', onPageHide);
  cleanups.push(() => window.removeEventListener('pagehide', onPageHide));

  // ---- system media controls
  const g = ctx.gallery || [];
  const clearSession = setMediaSession(
    {
      title: titleOf(info, ctx.name),
      artist: subtitleLine(info),
      album: (info && info.details && info.details.album) || '',
      artwork:
        localUrl(info && info.poster_url) ||
        (video ? signedUrl(`/api/fs/preview/image?path=${encodeURIComponent(ctx.path)}&max_dim=512`) : ''),
    },
    {
      play: () => playMedia(),
      pause: () => pauseMedia(),
      seekBy: (d) => seekTo(now() + d),
      seekTo: (s) => seekTo(s),
      prev:
        g.length > 1
          ? () => (video ? ctx.navigate(-1) : root.querySelector('#kbp-prev')?.dispatchEvent(new Event('click')))
          : null,
      next:
        g.length > 1
          ? () => (video ? ctx.navigate(1) : root.querySelector('#kbp-next')?.dispatchEvent(new Event('click')))
          : null,
    }
  );

  // ---- audio playlist (the folder's songs)
  if (!video) drawPlaylist();
  function drawPlaylist() {
    const list = $('.kbp-playlist');
    const items = g.map((f, i) => ({ f, i })).filter((x) => isAudioName(x.f.name));
    list.hidden = items.length < 2;
    list.innerHTML = html`${items
      .slice(0, 300)
      .map(
        ({ f, i }) =>
          html`<li><button type="button" class="kbp-pl-item${i === ctx.index ? ' is-current' : ''}" data-i="${i}" ${i === ctx.index ? html`aria-current="true"` : ''}>${f.name.replace(/\.[^.]+$/, '')}</button></li>`
      )}`;
    list.addEventListener('click', (e) => {
      const b = /** @type {HTMLElement} */ (e.target).closest('[data-i]');
      e.stopPropagation();
      if (b && Number(b.dataset.i) !== ctx.index) ctx.openIndex(Number(b.dataset.i));
    });
    list.querySelector('.is-current')?.scrollIntoView?.({ block: 'nearest' });
    const prevI = nextOfKind(-1, isAudioName);
    const nextI = nextOfKind(1, isAudioName);
    $('#kbp-next').hidden = nextI === null;
    $('#kbp-prev').hidden = prevI === null && g.length < 2;
  }

  function destroy(final = true) {
    if (S.destroyed) return;
    if (final) saver.flush(false, true);
    S.destroyed = true;
    saver.stop();
    closeMenu();
    clearInterval(S.nextTimer);
    clearTimeout(hudTimer);
    clearTimeout(badgeTimer);
    clearTimeout(seekPillTimer);
    cleanups.forEach((fn) => fn());
    clearSession();
    if (S.live) S.live.destroy();
    closeHls(true);
    night?.destroy();
    try {
      media.pause();
    } catch {
      // jsdom
    }
  }

  // ---- start
  media.volume = Math.max(0, Math.min(1, Number(prefs.volume) || 1));
  if (video && SPEEDS.includes(Number(prefs.speed)) && prefs.speed !== 1) {
    media.playbackRate = Number(prefs.speed); // the person's speed, kept with their account
    $('#ql-video-speed-btn').textContent = `${prefs.speed}x`;
  }
  drawVolume();
  drawArt();
  drawTime(0);
  const first = choosePlan(info, ctx.name, ctx.path, S.choice, probe);
  if (smooth === false && first.kind === 'direct' && info && info.video) S.choice.force = true;
  if (prefs.quality && first.kind !== 'direct') S.choice.q = prefs.quality;
  if (prefs.surround && first.kind !== 'direct') S.choice.channels = 6;
  if (prefs.night) S.choice.night = true;
  if (S.audioDelayMs) night?.setDelay?.(S.audioDelayMs);
  if (prefs.allAudio) S.choice.allAudio = true; // all audio tracks in one stream (Videos setting, off unless on)
  const startPlan = plan();
  const minLen = video ? 0 : 300; // songs start from the top; audiobooks and long mixes resume
  const resumable = (duration() || 0) >= minLen || !info ? resumePoint(prog, info && info.duration) : 0;
  // the Videos app's "Play from the start" and "Resume at …" already answered the question
  const resumeAt = ctx.from === 'start' ? 0 : resumable;
  if (resumeAt && ctx.from === 'resume') {
    applyPlan(startPlan, resumeAt, true);
  } else if (resumeAt) {
    if (startPlan.kind === 'live' || startPlan.kind === 'hls') {
      S.plan = startPlan; // nothing is converted until the answer: then it starts where it should
    } else {
      applyPlan(startPlan, 0, false);
    }
    resumeAsk(resumeAt);
  } else {
    applyPlan(startPlan, 0, true);
  }
  const subsReady = subs?.init();
  // Make captions with Kib (P1), for a film whose subtitles turned out to have no text
  const captions = subs ? createCaptions(P, subs) : null;
  if (captions) {
    cleanups.push(() => captions.destroy());
    Promise.resolve(subsReady)
      .then(() => !S.destroyed && captions.load())
      .catch(() => {});
  }
  // the Watch together and Cast buttons, when those modules are there (player/slots.js)
  cleanups.push(
    attachSlots(root, {
      path: ctx.path,
      name: ctx.name,
      kind: ctx.kind,
      media,
      root,
      now,
      duration,
      seekTo,
      playing: () => S.wantPlay,
      play: playMedia,
      pause: pauseMedia,
      announce,
      // the browser's cast pickers (cast-pickers.js): play a link the device fetches, or this film's own way again
      useSource: (src, at) => applyPlan(src ? { kind: 'cast', src, reasons: [] } : plan(), at, S.wantPlay),
    })
  );
  updateButtons();
  ctx.addGalleryNav(container);

  return {
    media,
    videoEl: media,
    handleKey,
    destroy,
    // kept for callers (and tests) that drive the player directly
    togglePlayPause,
    seekDelta,
    seekTo,
    setVolumeDelta,
    toggleMute,
    stepSpeed,
    toggleLoop,
    togglePip,
    get plan() {
      return S.plan;
    },
    get subs() {
      return subs;
    },
  };
}
