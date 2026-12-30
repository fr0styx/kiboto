/**
 * Singleton audio playback engine for Kiboto's first-party Music app.
 *
 * Lives independently of the Music window so playback continues seamlessly when the window is
 * minimized or closed, driving both the in-window transport bar and the persistent Dock
 * Mini-Player through `KibotoEventBus` (`music:state`).
 *
 * Features:
 * - Signed-URL streaming (`/api/music/track/{id}/stream`) with HTTP Range seek
 * - Optional ReplayGain loudness normalization (Web Audio `GainNode`, off / track / album)
 * - Queue management (play, playNext, addToQueue, reorder, remove, clear, shuffle, repeat)
 * - Media Session API (`navigator.mediaSession`) lock-screen & hardware-key integration
 * - Automatic play scrobbling (`/api/music/track/{id}/scrobble`)
 */
import { api } from '../../api.js';
import { signedUrl } from '../../signed-url.js';
import { KibotoEventBus } from '../../event-bus.js';

const RG_STORE = 'kiboto_music_rg_v1';
const VOL_STORE = 'kiboto_music_vol_v1';
const MIN_RG_DB = -18;
const MAX_RG_DB = 12;

/** @typedef {'off'|'all'|'one'} RepeatMode */
/** @typedef {'off'|'track'|'album'} ReplayGainMode */

/** @type {HTMLAudioElement | null} */
let _audio = null;
/** @type {AudioContext | null} */
let _audioCtx = null;
/** @type {GainNode | null} */
let _gainNode = null;
/** @type {boolean} */
let _graphReady = false;
/** @type {boolean} */
let _graphFailed = false;

/** @type {any[]} */
let _queue = [];
/** @type {number[]} */
let _order = [];
let _pos = -1;
let _playing = false;
let _buffering = false;
let _currentTime = 0;
let _duration = 0;
let _volume = readFloat(VOL_STORE, 0.85, 0, 1);
let _muted = false;
let _shuffle = false;
/** @type {RepeatMode} */
let _repeat = 'off';
/** @type {ReplayGainMode} */
let _rgMode = readRgMode();
let _rgAppliedDb = 0;
let _error = '';
let _scrobbledId = '';
let _lastEmitTime = 0;
let _windowVisible = false;
let _lastUserId = '';
let _authBound = false;

function bindAuthTeardown() {
  if (_authBound) return;
  _authBound = true;
  KibotoEventBus.on('auth:logout', () => {
    _lastUserId = '';
    stop();
  });
  KibotoEventBus.on('auth:required', () => {
    _lastUserId = '';
    stop();
  });
  KibotoEventBus.on('session:user', (user) => {
    const nextId = user?.id != null ? String(user.id) : '';
    if (!nextId || (_lastUserId && nextId !== _lastUserId)) {
      stop();
    }
    _lastUserId = nextId;
  });
}

function readFloat(key, fallback, min, max) {
  try {
    const raw = localStorage.getItem(key);
    const val = raw == null ? NaN : Number(raw);
    if (Number.isFinite(val)) return Math.min(max, Math.max(min, val));
  } catch {
    /* storage blocked */
  }
  return fallback;
}

function readRgMode() {
  try {
    const raw = localStorage.getItem(RG_STORE);
    if (raw === 'track' || raw === 'album' || raw === 'off') return raw;
  } catch {
    /* storage blocked */
  }
  return 'track';
}

function persist(key, value) {
  try {
    localStorage.setItem(key, String(value));
  } catch {
    /* storage blocked */
  }
}

/** Build a signed stream URL for a track. */
export function trackStreamUrl(trackId) {
  return signedUrl(`/api/music/track/${encodeURIComponent(trackId)}/stream`);
}

/** Build a signed cover URL for a cover/album/track id. */
export function coverArtUrl(coverId, size = 300) {
  if (!coverId) return '';
  return signedUrl(`/api/music/cover/${encodeURIComponent(coverId)}?size=${size}`);
}

/** Compute the ReplayGain dB & linear gain for a track under the chosen mode. */
export function computeReplayGain(track, mode) {
  if (!track || mode === 'off') return { db: 0, linear: 1 };
  const rg = track.replay_gain;
  if (!rg || typeof rg !== 'object') return { db: 0, linear: 1 };
  const rawDb = mode === 'album' ? (rg.albumGain ?? rg.trackGain) : (rg.trackGain ?? rg.albumGain);
  if (typeof rawDb !== 'number' || !Number.isFinite(rawDb)) return { db: 0, linear: 1 };
  const db = Math.min(MAX_RG_DB, Math.max(MIN_RG_DB, rawDb));
  let linear = Math.pow(10, db / 20);
  const peak = mode === 'album' ? (rg.albumPeak ?? rg.trackPeak) : (rg.trackPeak ?? rg.albumPeak);
  if (typeof peak === 'number' && Number.isFinite(peak) && peak > 0 && linear * peak > 1) {
    linear = 1 / peak;
  }
  return { db: Math.round(db * 10) / 10, linear };
}

function ensureAudioGraph(audio) {
  if (_graphReady || _graphFailed) return;
  const Ctx = /** @type {any} */ (window).AudioContext || /** @type {any} */ (window).webkitAudioContext;
  if (typeof Ctx !== 'function') {
    _graphFailed = true;
    return;
  }
  try {
    _audioCtx = new Ctx();
    const src = _audioCtx.createMediaElementSource(audio);
    _gainNode = _audioCtx.createGain();
    src.connect(_gainNode);
    _gainNode.connect(_audioCtx.destination);
    _graphReady = true;
  } catch {
    if (_audioCtx && typeof _audioCtx.close === 'function') {
      _audioCtx.close().catch(() => {});
    }
    _audioCtx = null;
    _gainNode = null;
    _graphFailed = true;
  }
}

function applyGain(track) {
  const { db, linear } = computeReplayGain(track, _rgMode);
  _rgAppliedDb = db;
  if (_gainNode && _audioCtx) {
    _gainNode.gain.setValueAtTime(linear, _audioCtx.currentTime);
  }
}

function ensureAudio() {
  if (_audio) return _audio;
  const audio = document.createElement('audio');
  audio.preload = 'metadata';
  audio.crossOrigin = 'anonymous';
  audio.volume = _volume;
  audio.muted = _muted;

  audio.addEventListener('play', () => {
    _playing = true;
    _error = '';
    if (_audioCtx && _audioCtx.state === 'suspended') {
      _audioCtx.resume().catch(() => {});
    }
    syncMediaSession();
    emit(true);
  });
  audio.addEventListener('pause', () => {
    _playing = false;
    _buffering = false;
    syncMediaSession();
    emit(true);
  });
  audio.addEventListener('waiting', () => {
    _buffering = true;
    emit(true);
  });
  audio.addEventListener('playing', () => {
    _buffering = false;
    emit(true);
  });
  audio.addEventListener('loadedmetadata', () => {
    if (Number.isFinite(audio.duration) && audio.duration > 0) {
      _duration = audio.duration;
    }
    syncPositionState();
    emit(true);
  });
  audio.addEventListener('timeupdate', () => {
    _currentTime = audio.currentTime || 0;
    if (Number.isFinite(audio.duration) && audio.duration > 0) _duration = audio.duration;
    maybeScrobble();
    emit(false);
  });
  audio.addEventListener('ended', () => {
    handleEnded();
  });
  audio.addEventListener('error', () => {
    _playing = false;
    _buffering = false;
    _error = 'playback_error';
    emit(true);
  });

  _audio = audio;
  bindMediaSessionHandlers();
  return audio;
}

function maybeScrobble() {
  const tr = currentTrack();
  if (!tr || _scrobbledId === tr.id) return;
  const dur = _duration || tr.duration || 0;
  const threshold = dur > 0 ? Math.min(30, dur * 0.5) : 30;
  if (_currentTime >= Math.max(5, threshold)) {
    _scrobbledId = tr.id;
    api.post(`/api/music/track/${encodeURIComponent(tr.id)}/scrobble`, { submission: true }).catch(() => {});
  }
}

function handleEnded() {
  if (_repeat === 'one' && _pos >= 0) {
    seek(0);
    _audio?.play?.().catch(() => {});
    return;
  }
  if (_pos + 1 < _order.length) {
    playOrderPos(_pos + 1);
  } else if (_repeat === 'all' && _order.length > 0) {
    playOrderPos(0);
  } else {
    _playing = false;
    _currentTime = 0;
    syncMediaSession();
    emit(true);
  }
}

function buildOrder(len, keepQueueIdx = -1) {
  const indices = Array.from({ length: len }, (_, i) => i);
  if (!_shuffle) return indices;
  const rest = indices.filter((i) => i !== keepQueueIdx);
  for (let i = rest.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [rest[i], rest[j]] = [rest[j], rest[i]];
  }
  return keepQueueIdx >= 0 ? [keepQueueIdx, ...rest] : rest;
}

export function currentTrack() {
  if (_pos < 0 || _pos >= _order.length) return null;
  return _queue[_order[_pos]] || null;
}

export function getState() {
  const track = currentTrack();
  return {
    track,
    queue: _order.map((idx) => _queue[idx]).filter(Boolean),
    queueIndex: _pos,
    playing: _playing,
    buffering: _buffering,
    currentTime: _currentTime,
    duration: _duration || track?.duration || 0,
    volume: _volume,
    muted: _muted,
    shuffle: _shuffle,
    repeat: _repeat,
    replayGainMode: _rgMode,
    replayGainDb: _rgAppliedDb,
    error: _error,
    windowVisible: _windowVisible,
  };
}

function emit(immediate = true) {
  const now = Date.now();
  if (!immediate && now - _lastEmitTime < 220) return;
  _lastEmitTime = now;
  KibotoEventBus.emit('music:state', getState());
}

function syncMediaSession() {
  const ms = navigator.mediaSession;
  if (!ms) return;
  const tr = currentTrack();
  if (!tr) {
    ms.metadata = null;
    ms.playbackState = 'none';
    return;
  }
  if (typeof globalThis.MediaMetadata === 'function') {
    const art = tr.cover_id ? [{ src: coverArtUrl(tr.cover_id, 512), sizes: '512x512', type: 'image/jpeg' }] : [];
    ms.metadata = new globalThis.MediaMetadata({
      title: tr.title || '',
      artist: tr.artist || '',
      album: tr.album || '',
      artwork: art,
    });
  }
  ms.playbackState = _playing ? 'playing' : 'paused';
  syncPositionState();
}

function syncPositionState() {
  const ms = navigator.mediaSession;
  if (!ms || typeof ms.setPositionState !== 'function') return;
  const dur = _duration || currentTrack()?.duration || 0;
  if (dur > 0 && Number.isFinite(_currentTime)) {
    try {
      ms.setPositionState({ duration: dur, playbackRate: 1, position: Math.min(dur, Math.max(0, _currentTime)) });
    } catch {
      /* browser rejected transient duration */
    }
  }
}

function bindMediaSessionHandlers() {
  const ms = navigator.mediaSession;
  if (!ms || typeof ms.setActionHandler !== 'function') return;
  const handlers = {
    play: () => togglePlay(true),
    pause: () => pause(),
    previoustrack: () => prev(),
    nexttrack: () => next(),
    seekbackward: (d) => seekBy(-(d?.seekOffset || 10)),
    seekforward: (d) => seekBy(d?.seekOffset || 10),
    seekto: (d) => {
      if (typeof d?.seekTime === 'number') seek(d.seekTime);
    },
    stop: () => stop(),
  };
  for (const [action, fn] of Object.entries(handlers)) {
    try {
      ms.setActionHandler(/** @type {MediaSessionAction} */ (action), fn);
    } catch {
      /* unsupported action */
    }
  }
}

function playOrderPos(orderPos) {
  if (orderPos < 0 || orderPos >= _order.length) return;
  _pos = orderPos;
  const track = currentTrack();
  if (!track) return;
  bindAuthTeardown();
  const audio = ensureAudio();
  const rg = computeReplayGain(track, _rgMode);
  if (_rgMode !== 'off' && rg.linear !== 1) ensureAudioGraph(audio);
  applyGain(track);
  if (_audioCtx && _audioCtx.state === 'suspended') {
    _audioCtx.resume().catch(() => {});
  }
  _currentTime = 0;
  _duration = track.duration || 0;
  _scrobbledId = '';
  _error = '';
  _buffering = true;
  audio.src = trackStreamUrl(track.id);
  audio.load();
  const p = audio.play();
  if (p && typeof p.catch === 'function') {
    p.catch(() => {
      _playing = false;
      _buffering = false;
      emit(true);
    });
  }
  api.post(`/api/music/track/${encodeURIComponent(track.id)}/scrobble`, { submission: false }).catch(() => {});
  syncMediaSession();
  emit(true);
}

/** Replace queue with `tracks` and start playing at `startIndex`. */
export function playTracks(tracks, startIndex = 0, { shuffle = null } = {}) {
  const list = Array.isArray(tracks) ? tracks.filter(Boolean) : [];
  if (!list.length) return;
  if (typeof shuffle === 'boolean') _shuffle = shuffle;
  _queue = list.map((t) => ({ ...t }));
  const safeStart = Math.min(Math.max(0, startIndex), _queue.length - 1);
  _order = buildOrder(_queue.length, _shuffle ? safeStart : -1);
  const startOrderPos = _shuffle ? 0 : safeStart;
  playOrderPos(startOrderPos);
}

/** Append one or more tracks to the end of the queue (starts playing if queue was empty). */
export function addToQueue(tracks) {
  const list = (Array.isArray(tracks) ? tracks : [tracks]).filter(Boolean);
  if (!list.length) return;
  const wasEmpty = _order.length === 0;
  for (const t of list) {
    const idx = _queue.length;
    _queue.push({ ...t });
    _order.push(idx);
  }
  if (wasEmpty) playOrderPos(0);
  else emit(true);
}

/** Insert track right after the currently playing track. */
export function playNext(track) {
  if (!track) return;
  if (_order.length === 0) {
    playTracks([track], 0);
    return;
  }
  const idx = _queue.length;
  _queue.push({ ...track });
  _order.splice(_pos + 1, 0, idx);
  emit(true);
}

export function playQueuePosition(orderPos) {
  playOrderPos(orderPos);
}

export function removeFromQueue(orderPos) {
  if (orderPos < 0 || orderPos >= _order.length) return;
  const removingCurrent = orderPos === _pos;
  _order.splice(orderPos, 1);
  if (_order.length === 0) {
    stop();
    return;
  }
  if (orderPos < _pos) {
    _pos -= 1;
    emit(true);
  } else if (removingCurrent) {
    playOrderPos(Math.min(_pos, _order.length - 1));
  } else {
    emit(true);
  }
}

export function moveInQueue(fromPos, toPos) {
  if (fromPos === toPos || fromPos < 0 || toPos < 0 || fromPos >= _order.length || toPos >= _order.length) return;
  const curVal = _order[_pos];
  const [moved] = _order.splice(fromPos, 1);
  _order.splice(toPos, 0, moved);
  _pos = _order.indexOf(curVal);
  emit(true);
}

export function clearQueue() {
  stop();
}

export function togglePlay(forcePlay = null) {
  const track = currentTrack();
  if (!track) return;
  const audio = ensureAudio();
  const wantPlay = typeof forcePlay === 'boolean' ? forcePlay : audio.paused;
  if (wantPlay) {
    if (!audio.src) audio.src = trackStreamUrl(track.id);
    if (_audioCtx && _audioCtx.state === 'suspended') _audioCtx.resume().catch(() => {});
    const p = audio.play();
    if (p && typeof p.catch === 'function') p.catch(() => {});
  } else {
    audio.pause();
  }
}

export function pause() {
  _audio?.pause();
}

export function stop() {
  if (_audio) {
    _audio.pause();
    _audio.removeAttribute('src');
    _audio.load();
  }
  _queue = [];
  _order = [];
  _pos = -1;
  _playing = false;
  _buffering = false;
  _currentTime = 0;
  _duration = 0;
  _error = '';
  _rgAppliedDb = 0;
  syncMediaSession();
  emit(true);
}

export function next() {
  if (_order.length === 0) return;
  if (_pos + 1 < _order.length) playOrderPos(_pos + 1);
  else if (_repeat === 'all') playOrderPos(0);
}

export function prev() {
  if (_order.length === 0) return;
  if (_currentTime > 3) {
    seek(0);
    return;
  }
  if (_pos > 0) playOrderPos(_pos - 1);
  else if (_repeat === 'all') playOrderPos(_order.length - 1);
  else seek(0);
}

export function seek(seconds) {
  const audio = _audio;
  if (!audio || !currentTrack()) return;
  const dur = _duration || currentTrack()?.duration || 0;
  const clamped = Math.max(0, dur > 0 ? Math.min(dur, seconds) : seconds);
  audio.currentTime = clamped;
  _currentTime = clamped;
  syncPositionState();
  emit(true);
}

export function seekBy(deltaSeconds) {
  seek(_currentTime + deltaSeconds);
}

export function setVolume(vol) {
  _volume = Math.min(1, Math.max(0, Number(vol) || 0));
  _muted = _volume === 0;
  if (_audio) {
    _audio.volume = _volume;
    _audio.muted = _muted;
  }
  persist(VOL_STORE, _volume);
  emit(true);
}

export function toggleMute() {
  _muted = !_muted;
  if (_audio) _audio.muted = _muted;
  emit(true);
}

export function toggleShuffle() {
  _shuffle = !_shuffle;
  const curQueueIdx = _pos >= 0 && _pos < _order.length ? _order[_pos] : -1;
  _order = buildOrder(_queue.length, _shuffle ? curQueueIdx : -1);
  _pos = curQueueIdx >= 0 ? _order.indexOf(curQueueIdx) : -1;
  emit(true);
}

export function cycleRepeat() {
  _repeat = _repeat === 'off' ? 'all' : _repeat === 'all' ? 'one' : 'off';
  emit(true);
}

export function setReplayGainMode(mode) {
  if (mode !== 'off' && mode !== 'track' && mode !== 'album') return;
  _rgMode = mode;
  persist(RG_STORE, mode);
  const cur = currentTrack();
  if (_audio && mode !== 'off' && cur && computeReplayGain(cur, mode).linear !== 1) {
    ensureAudioGraph(_audio);
    if (_audioCtx && _audioCtx.state === 'suspended') _audioCtx.resume().catch(() => {});
  }
  applyGain(currentTrack());
  emit(true);
}

export function updateTrackStar(trackId, starred) {
  let changed = false;
  for (const t of _queue) {
    if (t.id === trackId) {
      t.starred = !!starred;
      changed = true;
    }
  }
  if (changed) emit(true);
}

export function setWindowVisible(visible) {
  _windowVisible = !!visible;
  emit(true);
}

export function _resetEngineForTesting() {
  stop();
  _audio = null;
  _audioCtx = null;
  _gainNode = null;
  _graphReady = false;
  _graphFailed = false;
  _shuffle = false;
  _repeat = 'off';
  _rgMode = 'track';
  _volume = 0.85;
  _muted = false;
  _windowVisible = false;
  _lastUserId = '';
}
