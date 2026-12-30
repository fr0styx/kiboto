/** The player and the device: real full screen, the system's media controls (Media Session), touch gestures. */

export function fullscreenElement(doc = document) {
  return doc.fullscreenElement || /** @type {any} */ (doc).webkitFullscreenElement || null;
}

/** Full screen on the player (controls and subtitles included); on an iPhone the video's own full screen. */
export async function toggleFullscreen(container, media, doc = document) {
  try {
    if (fullscreenElement(doc)) {
      await (doc.exitFullscreen || /** @type {any} */ (doc).webkitExitFullscreen).call(doc);
      return false;
    }
    if (container.requestFullscreen) {
      await container.requestFullscreen({ navigationUI: 'hide' });
      return true;
    }
    if (/** @type {any} */ (container).webkitRequestFullscreen) {
      /** @type {any} */ (container).webkitRequestFullscreen();
      return true;
    }
    if (media && /** @type {any} */ (media).webkitEnterFullscreen) {
      /** @type {any} */ (media).webkitEnterFullscreen(); // iPhone: only the video element can go full screen
      return true;
    }
  } catch {
    // the browser said no (no user gesture, or an iframe without allowfullscreen)
  }
  return false;
}

const SESSION_ACTIONS = [
  'play',
  'pause',
  'seekbackward',
  'seekforward',
  'seekto',
  'previoustrack',
  'nexttrack',
  'stop',
];

/** Title, artist and artwork on the lock screen and media keys; handlers {play, pause, seekBy, seekTo, prev, next}. */
export function setMediaSession(meta, h, nav = typeof navigator !== 'undefined' ? navigator : null) {
  const ms = nav && nav.mediaSession;
  if (!ms) return () => {};
  try {
    if (typeof MediaMetadata !== 'undefined') {
      ms.metadata = new MediaMetadata({
        title: meta.title || '',
        artist: meta.artist || '',
        album: meta.album || '',
        artwork: meta.artwork ? [{ src: meta.artwork, sizes: '512x512' }] : [],
      });
    }
  } catch {
    // an artwork the browser can't use: the title still shows
  }
  const set = (action, fn) => {
    try {
      ms.setActionHandler(action, fn);
    } catch {
      // this browser doesn't know the action
    }
  };
  set('play', () => h.play());
  set('pause', () => h.pause());
  set('seekbackward', (d) => h.seekBy(-((d && d.seekOffset) || 10)));
  set('seekforward', (d) => h.seekBy((d && d.seekOffset) || 10));
  set('seekto', (d) => d && Number.isFinite(d.seekTime) && h.seekTo(d.seekTime));
  set('previoustrack', h.prev ? () => h.prev() : null);
  set('nexttrack', h.next ? () => h.next() : null);
  return () => {
    SESSION_ACTIONS.forEach((a) => set(a, null));
    try {
      ms.metadata = null;
    } catch {
      // nothing to clear
    }
  };
}

export function updatePositionState(
  position,
  duration,
  rate = 1,
  nav = typeof navigator !== 'undefined' ? navigator : null
) {
  const ms = nav && nav.mediaSession;
  if (!ms || typeof ms.setPositionState !== 'function' || !duration || !Number.isFinite(duration)) return;
  try {
    ms.setPositionState({ duration, position: Math.max(0, Math.min(duration, position)), playbackRate: rate || 1 });
  } catch {
    // a position past the end while a conversion catches up
  }
}

/**
 * Touch on the picture: a tap shows or hides the controls (it doesn't pause), a double tap on the left
 * or right third skips 10 s, a swipe down leaves full screen. Mouse clicks are left to the caller.
 */
export function attachTouch(el, { onTap, onDoubleTap, onSwipeDown }, now = () => Date.now()) {
  let down = null;
  let lastTap = null;
  let tapTimer = null;
  const start = (e) => {
    if (e.pointerType === 'mouse') return;
    down = { x: e.clientX, y: e.clientY, t: now() };
  };
  const end = (e) => {
    if (e.pointerType === 'mouse' || !down) return;
    const dx = e.clientX - down.x;
    const dy = e.clientY - down.y;
    const quick = now() - down.t < 600;
    down = null;
    if (quick && dy > 80 && Math.abs(dx) < 60) {
      onSwipeDown();
      return;
    }
    if (Math.abs(dx) > 12 || Math.abs(dy) > 12) return;
    const rect = el.getBoundingClientRect();
    const rel = rect.width ? (e.clientX - rect.left) / rect.width : 0.5;
    const side = rel < 1 / 3 ? -1 : rel > 2 / 3 ? 1 : 0;
    if (lastTap && now() - lastTap.t < 300 && side !== 0 && side === lastTap.side) {
      clearTimeout(tapTimer);
      lastTap = { t: now(), side }; // a third tap keeps skipping
      onDoubleTap(side);
      return;
    }
    lastTap = { t: now(), side };
    clearTimeout(tapTimer);
    tapTimer = setTimeout(() => onTap(), side === 0 ? 0 : 280);
  };
  const cancel = () => {
    down = null;
  };
  el.addEventListener('pointerdown', start);
  el.addEventListener('pointerup', end);
  el.addEventListener('pointercancel', cancel);
  return () => {
    clearTimeout(tapTimer);
    el.removeEventListener('pointerdown', start);
    el.removeEventListener('pointerup', end);
    el.removeEventListener('pointercancel', cancel);
  };
}
