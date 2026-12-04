/**
 * Cast: the player's button that sends the film to a TV or speaker on the home network
 * (Chromecast and Google TV, DLNA TVs, AirPlay), and the panel that controls it from here.
 *
 * The button shows only while an administrator has casting turned on. Its menu lists what the NAS
 * found (GET /api/cast/devices, kept a minute; "Look again" asks the network again). Picking a
 * device sends the film from where it is now (POST /api/cast/sessions); the player here pauses and
 * the panel takes over: play or pause, position, the device's volume, Stop. Stopping brings the
 * player back to where the TV was. Closing the player leaves the film playing on the TV; opening
 * the same film again shows the panel again (GET /api/cast/sessions).
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { formatDuration } from '../media-support.js';
import { closeMenu, openMenu } from './menu.js';
import { registerPlayerSlot } from './slots.js';
import { PI, btn } from './ui.js';

export const POLL_MS = 2000;
const KINDS = { chromecast: 'Chromecast', dlna: 'DLNA', airplay: 'AirPlay' };

/** The panel's status line for a cast's state. */
export function castStateText(st) {
  const name = st?.device?.name || '';
  const said = {
    playing: t('cast.playing_on', 'Playing on {name}', { name }),
    paused: t('cast.paused_on', 'Paused on {name}', { name }),
    buffering: t('cast.loading_on', 'Starting on {name}…', { name }),
    ended: t('cast.ended_on', 'Finished on {name}', { name }),
    lost: t('cast.lost', '{name} does not answer', { name }),
  };
  return said[st?.state] || t('cast.stopped_on', 'Stopped on {name}', { name });
}

/** "As it is" or "Converted for this device": how the film goes to the device. */
export function castModeText(st) {
  if (!st || !st.converted) return t('cast.mode_direct', 'Sent as it is');
  return st.mode === 'copy'
    ? t('cast.mode_copy', 'Sound converted for this device')
    : t('cast.mode_full', 'Converted for this device');
}

/** The menu's sections for the devices found (and the cast running, if any). */
export function castMenuSections(devices, { video, current, onPick, onLook, onStop }) {
  const items = devices.map((d) => {
    const silent = video && !d.video;
    const hint = silent
      ? t('cast.sound_only', 'Sound only')
      : d.password && !d.paired
        ? t('cast.needs_pairing', 'Asks to be paired')
        : '';
    return {
      key: d.id,
      label: d.name,
      hint: hint || [KINDS[d.kind] || d.kind, d.model].filter(Boolean).join(' · '),
      checked: current === d.id,
      onSelect: () => onPick(d),
    };
  });
  const more = [{ key: 'look', radio: false, label: t('cast.look_again', 'Look again'), onSelect: onLook }];
  if (current) more.unshift({ key: 'stop', radio: false, label: t('cast.stop', 'Stop casting'), onSelect: onStop });
  const found = items.length
    ? items
    : [{ key: 'none', radio: false, label: t('cast.none', 'No TVs or speakers found'), onSelect: onLook }];
  return [{ title: t('cast.menu_title', 'Play on'), items: found }, { items: more }];
}

function panelHtml(st) {
  const playing = st.state === 'playing';
  const len = Number(st.duration) || 0;
  const vol = st.volume && st.volume.level != null ? st.volume.level : null;
  return html`<div class="kbp-card-title">${castStateText(st)}</div>
    <div class="kbp-card-name">${castModeText(st)}</div>
    <div class="kbp-cast-row">
      <button type="button" class="btn-pill-toggle is-small" data-cast="toggle">${playing ? t('cast.pause', 'Pause') : t('cast.play', 'Play')}</button>
      <input type="range" class="kbp-cast-pos" data-cast="pos" min="0" max="${Math.round(len)}" step="1" value="${Math.round(Number(st.position) || 0)}" aria-label="${t('cast.position', 'Position on the TV')}" data-i18n-aria-label="cast.position" ${len ? '' : 'disabled'}>
      <span class="kbp-card-count">${formatDuration(Number(st.position) || 0)} / ${len ? formatDuration(len) : '—'}</span>
    </div>
    ${
      vol != null
        ? html`<label class="kbp-cast-row kbp-card-count">${t('cast.volume', 'TV volume')}
            <input type="range" class="kbp-cast-vol" data-cast="vol" min="0" max="1" step="0.05" value="${vol}"></label>`
        : ''
    }
    <div class="kbp-card-actions">
      <button type="button" class="btn-pill-toggle kbp-primary" data-cast="stop">${t('cast.stop_here', 'Stop and watch here')}</button>
    </div>`;
}

/**
 * opts: {root, button, path, name, video, now(), pause(), resumeAt(seconds)}
 * Returns {destroy, session()}.
 */
export function attachCast(opts) {
  const { root, button } = opts;
  const S = { session: /** @type {any} */ (null), timer: 0, destroyed: false, devices: [], busy: false, hold: false };
  if (!root || !button) return { destroy() {}, session: () => null };
  const panel = document.createElement('div');
  panel.className = 'kbp-card kbp-cast';
  panel.setAttribute('role', 'group');
  panel.setAttribute('aria-label', t('cast.panel', 'Casting'));
  panel.hidden = true;
  root.appendChild(panel);
  let noteTimer = 0;
  // read out, and shown on the film for a while: a TV that asks to be paired or does not answer says so
  const say = (text, ms = 2500) => {
    const sr = root.querySelector('.kbp-sr');
    if (sr) sr.textContent = text;
    const note = root.querySelector('#ql-video-badge');
    if (!note) return;
    note.textContent = text;
    note.classList.add('show');
    clearTimeout(noteTimer);
    noteTimer = /** @type {any} */ (setTimeout(() => note.classList.remove('show'), ms));
  };
  const ERROR_MS = 6000;

  function draw() {
    const st = S.session;
    panel.hidden = !st;
    button.classList.toggle('active', Boolean(st));
    if (!st || S.hold) return; // a slider being dragged is not drawn over
    panel.innerHTML = panelHtml(st);
  }

  function stopPolling() {
    clearInterval(S.timer);
    S.timer = 0;
  }

  async function poll() {
    if (!S.session || S.destroyed) return;
    try {
      S.session = await api.get(`/api/cast/sessions/${S.session.id}`);
    } catch (e) {
      if (/** @type {any} */ (e)?.status === 404) end(null);
      return;
    }
    draw();
  }

  function follow(session) {
    S.session = session;
    draw();
    stopPolling();
    S.timer = /** @type {any} */ (setInterval(poll, POLL_MS));
  }

  function end(position) {
    stopPolling();
    S.session = null;
    S.hold = false;
    draw();
    if (position != null) opts.resumeAt(position);
  }

  async function pick(dev) {
    if (S.busy) return;
    S.busy = true;
    button.setAttribute('aria-busy', 'true');
    say(t('cast.sending', 'Sending to {name}…', { name: dev.name }));
    try {
      const st = await api.post('/api/cast/sessions', { device: dev.id, path: opts.path, start: opts.now() });
      opts.pause();
      follow(st);
      say(castStateText(st));
    } catch (e) {
      say(/** @type {Error} */ (e).message || t('cast.failed', 'The film could not be sent.'), ERROR_MS);
    } finally {
      S.busy = false;
      button.removeAttribute('aria-busy');
    }
  }

  async function control(action, value) {
    if (!S.session) return;
    try {
      follow(await api.post(`/api/cast/sessions/${S.session.id}/control`, { action, value }));
    } catch (e) {
      say(/** @type {Error} */ (e).message || t('cast.failed_control', 'The TV did not take that.'), ERROR_MS);
    }
  }

  async function stop() {
    if (!S.session) return;
    const sid = S.session.id;
    let position = S.session.position;
    try {
      position = (await api.delete(`/api/cast/sessions/${sid}`)).position ?? position;
    } catch {
      // gone already: carry on here from where it was last seen
    }
    end(position);
    say(t('cast.stopped', 'Casting stopped'));
  }

  async function openList(refresh = false) {
    button.setAttribute('aria-busy', 'true');
    say(t('cast.looking', 'Looking for TVs and speakers…'));
    try {
      const r = await api.get(`/api/cast/devices${refresh ? '?refresh=true' : ''}`, { dedupe: false });
      S.devices = r.devices || [];
    } catch (e) {
      say(
        /** @type {Error} */ (e).message || t('cast.look_failed', 'Kiboto could not look on the home network.'),
        ERROR_MS
      );
      S.devices = [];
    } finally {
      button.removeAttribute('aria-busy');
    }
    if (S.destroyed) return;
    const sections = castMenuSections(S.devices, {
      video: opts.video,
      current: S.session?.device?.id || null,
      onPick: pick,
      onLook: () => setTimeout(() => openList(true), 0),
      onStop: stop,
    });
    closeMenu();
    openMenu(button, root, sections, t('cast.menu_title', 'Play on'));
  }

  const onButton = (e) => {
    e.stopPropagation();
    openList(false);
  };
  const onPanel = (e) => {
    e.stopPropagation();
    const el = /** @type {HTMLElement} */ (e.target).closest('[data-cast]');
    const what = el?.getAttribute('data-cast');
    if (what === 'toggle') control(S.session?.state === 'playing' ? 'pause' : 'play');
    else if (what === 'stop') stop();
  };
  const onChange = (e) => {
    S.hold = false;
    const el = /** @type {HTMLInputElement} */ (e.target);
    const what = el.getAttribute('data-cast');
    if (what === 'pos') control('seek', Number(el.value));
    else if (what === 'vol') control('volume', Number(el.value));
  };
  // Space and the arrows act on the panel, not the player here; Escape still closes the player
  const onKey = (e) => {
    if (e.key !== 'Escape') e.stopPropagation();
  };
  // only a slider being dragged holds the redraw; a button press must not freeze the panel
  const onHold = (e) => {
    S.hold = /** @type {HTMLElement} */ (e.target)?.matches?.('input[type="range"]') || false;
  };
  const onLetGo = () => {
    S.hold = false;
  };
  button.addEventListener('click', onButton);
  panel.addEventListener('click', onPanel);
  panel.addEventListener('change', onChange);
  panel.addEventListener('keydown', onKey);
  panel.addEventListener('pointerdown', onHold);
  // a mouse let go outside the panel ends the drag too
  window.addEventListener('pointerup', onLetGo, true);
  window.addEventListener('pointercancel', onLetGo, true);

  // the button shows while casting is on; a cast of this film that is still running comes back
  api
    .get('/api/cast/devices?look=false', { dedupe: false })
    .then(async (r) => {
      if (S.destroyed || !r || !r.enabled) return;
      button.hidden = false;
      const { sessions } = await api.get('/api/cast/sessions', { dedupe: false });
      const mine = (sessions || []).find((s) => s.path === opts.path);
      if (mine && !S.destroyed) follow(mine);
    })
    .catch(() => {});

  return {
    session: () => S.session,
    destroy() {
      S.destroyed = true;
      stopPolling();
      clearTimeout(noteTimer);
      window.removeEventListener('pointerup', onLetGo, true);
      window.removeEventListener('pointercancel', onLetGo, true);
      button.removeEventListener('click', onButton);
      panel.remove();
    },
  };
}

/** The button in the player's "cast" slot (player/slots.js); hidden until casting turns out to be on. */
export function castButton() {
  const label = t('cast.button', 'Play on a TV or speaker');
  const wrap = document.createElement('span');
  wrap.innerHTML = btn(
    'kbp-cast-btn',
    'quicklook-vctrl-btn',
    label,
    PI.cast,
    'aria-haspopup="menu" aria-expanded="false" hidden'
  );
  return /** @type {HTMLButtonElement} */ (wrap.firstElementChild);
}

// Every player offers it: a TV or speaker on the home network plays the film; the player here pauses meanwhile
registerPlayerSlot('cast', (slot, player) => {
  const button = castButton();
  slot.append(button);
  const cast = attachCast({
    root: player.root,
    button,
    path: player.path,
    name: player.name,
    video: player.kind === 'video',
    now: player.now,
    pause: player.pause,
    resumeAt: (at) => player.seekTo(at),
  });
  return () => {
    cast.destroy();
    button.remove();
  };
});
