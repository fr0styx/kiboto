/**
 * The browser's own cast pickers, beside the player's Cast button: AirPlay where Safari offers it (a
 * Mac, an iPhone or an iPad) and Remote Playback where Chrome offers it (Android: a Chromecast or a
 * Google TV nearby). The browser lists the devices and sends the film; Kiboto only gives it an address
 * the device can fetch without the person's sign-in: a short-lived link of the film (POST
 * /api/cast/link, the same kind of address Play on a TV or speaker uses, home network only), which the
 * player plays while the device has it. Stopping there plays the film here again from the same second.
 *
 * Each button shows only where the browser has that picker and says a device is there, while an
 * administrator has casting turned on, and for a film the device can play without converting; it
 * stays hidden everywhere else. Its words are a part of their own ("vidpick").
 */
import { api } from '../../api.js';
import { loadTexts, t } from '../../i18n.js';
import { registerPlayerSlot } from './slots.js';
import { PI, btn } from './ui.js';

// this module's words, before anything of it draws (frontend/scripts/locale-parts.mjs "vidpick")
await loadTexts('vidpick');

/** The picker this browser has for `media`: 'airplay' (Safari), 'remote' (Remote Playback) or ''. */
export function pickerOf(media, g = globalThis) {
  const m = /** @type {any} */ (media);
  if (!m) return '';
  if (
    typeof m.webkitShowPlaybackTargetPicker === 'function' &&
    typeof g.WebKitPlaybackTargetAvailabilityEvent === 'function'
  )
    return 'airplay';
  const r = m.remote;
  if (r && typeof r.prompt === 'function' && typeof r.watchAvailability === 'function') return 'remote';
  return '';
}

/** The button's words for a picker. */
export function pickerLabel(which) {
  return which === 'airplay'
    ? t('vidpick.airplay', 'Send with AirPlay')
    : t('vidpick.remote', 'Cast from this browser');
}

/** A link the NAS gave for the picker: only its own /api/cast/media/ addresses are played. */
export function linkUrl(r) {
  const u = r && r.url;
  return typeof u === 'string' && u.startsWith('/api/cast/media/') ? u : '';
}

/**
 * opts: {media, path, now(), useSource(url|null, at), announce(text)}
 * Returns {button, destroy()} or null where the browser has no picker.
 */
export function attachPicker(opts) {
  const { media } = opts;
  const which = pickerOf(media);
  if (!which) return null;
  const m = /** @type {any} */ (media);
  const label = pickerLabel(which);
  const wrap = document.createElement('span');
  wrap.innerHTML = btn(
    which === 'airplay' ? 'kbp-airplay-btn' : 'kbp-remote-btn',
    'quicklook-vctrl-btn',
    label,
    which === 'airplay' ? PI.airplay : PI.remote,
    'hidden'
  );
  const button = /** @type {HTMLButtonElement} */ (wrap.firstElementChild);
  const S = {
    available: false, // the browser says a device is there
    allowed: /** @type {boolean | null} */ (null), // casting on and the film plays there as it is (asked once)
    asking: false,
    link: /** @type {any} */ (null),
    busy: false,
    over: false,
    watch: /** @type {any} */ (null),
  };

  function show() {
    button.hidden = !(S.link || (S.available && S.allowed));
    button.classList.toggle('active', Boolean(S.link));
  }

  /** Whether casting is on and this film can go to the device as it is (asked once, when a device is there). */
  async function ask() {
    if (S.allowed !== null || S.asking) return;
    S.asking = true;
    try {
      const r = await api.get('/api/cast/devices?look=false');
      S.allowed =
        r && r.enabled
          ? Boolean(await api.post('/api/cast/link', { path: opts.path, picker: which, check: true }))
          : false;
    } catch {
      S.allowed = false; // casting off, away from home, or a film that needs converting: no button
    } finally {
      S.asking = false;
    }
    if (!S.over) show();
  }

  function onAvailable(yes) {
    S.available = Boolean(yes);
    show();
    if (S.available) ask();
  }

  async function makeLink() {
    const r = await api.post('/api/cast/link', { path: opts.path, picker: which });
    const url = linkUrl(r);
    if (!url) throw new Error(t('vidpick.failed', 'The film could not be sent from this browser.'));
    return { id: r.id, url };
  }

  /** The device has the film no more: the link ends and the film plays here again from where it was. */
  function backHere(say = true) {
    const link = S.link;
    if (!link) return;
    S.link = null;
    api.delete(`/api/cast/sessions/${encodeURIComponent(link.id)}`).catch(() => {});
    if (!S.over) {
      opts.useSource(null, opts.now());
      if (say) opts.announce(t('vidpick.here_again', 'Playing here again'));
      show();
    }
  }

  async function startLink() {
    S.busy = true;
    button.setAttribute('aria-busy', 'true');
    try {
      S.link = await makeLink();
      if (S.over) return backHere(false);
      opts.useSource(S.link.url, opts.now());
      show();
    } catch (e) {
      opts.announce(
        /** @type {Error} */ (e).message || t('vidpick.failed', 'The film could not be sent from this browser.')
      );
      throw e;
    } finally {
      S.busy = false;
      button.removeAttribute('aria-busy');
    }
  }

  // Safari: its list opens at once (it needs the click); when a device is picked, it gets the link
  const onAirplayList = (e) => {
    S.available = e.availability === 'available';
    show();
    if (S.available) ask();
  };
  const onWireless = () => {
    if (m.webkitCurrentPlaybackTargetIsWireless) {
      if (!S.link && !S.busy) startLink().catch(() => {});
    } else backHere();
  };
  // Chrome: the link is played first, so the device is sent the link; giving up plays the film here again
  const onDisconnect = () => backHere();

  const onClick = async (e) => {
    e.stopPropagation();
    if (which === 'airplay') {
      m.webkitShowPlaybackTargetPicker();
      return;
    }
    if (S.busy) return;
    if (S.link) {
      m.remote.prompt().catch(() => {}); // the browser's own sheet, with its Stop casting
      return;
    }
    try {
      await startLink();
      await m.remote.prompt();
    } catch {
      if (m.remote.state !== 'connected') backHere(false); // the person closed the list
    }
  };

  button.addEventListener('click', onClick);
  if (which === 'airplay') {
    media.addEventListener('webkitplaybacktargetavailabilitychanged', onAirplayList);
    media.addEventListener('webkitcurrentplaybacktargetiswirelesschanged', onWireless);
  } else {
    m.remote.addEventListener('disconnect', onDisconnect);
    m.remote
      .watchAvailability(onAvailable)
      .then((id) => {
        S.watch = id;
      })
      .catch(() => {}); // this film's source can't be sent (a converted stream): no button
  }

  return {
    button,
    destroy() {
      S.over = true;
      backHere(false);
      button.removeEventListener('click', onClick);
      if (which === 'airplay') {
        media.removeEventListener('webkitplaybacktargetavailabilitychanged', onAirplayList);
        media.removeEventListener('webkitcurrentplaybacktargetiswirelesschanged', onWireless);
      } else {
        m.remote.removeEventListener('disconnect', onDisconnect);
        if (S.watch != null) m.remote.cancelWatchAvailability(S.watch).catch(() => {});
      }
      button.remove();
    },
  };
}

// Every player where the browser has a picker offers it (player.js loads this module only there)
registerPlayerSlot('pickers', (slot, player) => {
  const picker = attachPicker({
    media: player.media,
    path: player.path,
    now: player.now,
    useSource: player.useSource,
    announce: player.announce,
  });
  if (!picker) return;
  slot.append(picker.button);
  return () => picker.destroy();
});
