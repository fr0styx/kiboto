// Watch together, the guests' page (frontend/watch/index.html): no account, one film, its chat and
// nothing else. The link's token is read from the #fragment and sent once with the name the guest
// picks (the server answers with a cookie limited to /watch), then the fragment is cleared. The film
// plays as it is when the browser can, else converted by the NAS; the player follows the host's play,
// pause and seek and corrects its own drift (components/player/watch-sync.js).
import { createLiveSource } from './components/player/live.js';
import { clockOffset, createSync } from './components/player/watch-sync.js';
import { formatTime } from './format.js';
import { initI18n, t } from './i18n.js';

const $ = (id) => /** @type {any} */ (document.getElementById(id));
const NAME_KEY = 'kiboto_watch_name'; // gitleaks:allow (a storage key name)
const API = '/watch/api';
const RECONNECT_TRIES = 8; // then a note with Try again (about five minutes of asking)
const RECONNECT_MAX_S = 60;
const secs = (v) => String(Math.round(Math.max(0, Number(v) || 0) * 1000) / 1000); // for an address, not for reading

/** The link's token from the address, removed from it at once. */
export function takeToken(loc = window.location, hist = window.history) {
  const hash = String(loc.hash || '').replace(/^#/, '');
  if (hash) hist.replaceState(null, '', loc.pathname + loc.search);
  return /^zwt_[A-Za-z0-9_-]{20,120}$/.test(hash) ? hash : '';
}

/** What the server's refusal, or the end of the session, means for the guest. */
export function refusalWords(why) {
  const words = {
    unknown: t('wtg.g_unknown', "This link doesn't work any more. Ask for a new one."),
    ended: t('wtg.ended', 'The session has ended.'),
    host: t('wtg.ended', 'The session has ended.'),
    expired: t('wtg.g_expired', 'The session has ended: a link works for 24 hours at most.'),
    host_idle: t('wtg.ended', 'The session has ended.'),
    host_gone: t('wtg.ended', 'The session has ended.'),
    removed: t('wtg.g_removed', 'The host removed you from this session.'),
    outside: t('wtg.g_outside', 'This session is open only on the home network.'),
    outside_off: t('wtg.g_outside', 'This session is open only on the home network.'),
    full: t('wtg.g_full', 'This session is full.'),
    wait: t('wtg.g_wait', 'Too many tries. Wait a few minutes.'),
    no_cookie: t('wtg.g_no_cookie', 'Open the link you were given again.'),
    not_allowed: t('wtg.g_not_allowed', 'Only the host pauses and seeks.'),
  };
  return words[why] || t('wtg.g_failed', "The session couldn't be opened.");
}

/** 1:02:03 or 4:05. */
export function clockText(s) {
  const v = Math.max(0, Math.floor(Number(s) || 0));
  const h = Math.floor(v / 3600);
  const m = Math.floor((v % 3600) / 60);
  const sec = String(v % 60).padStart(2, '0');
  return h ? `${h}:${String(m).padStart(2, '0')}:${sec}` : `${m}:${sec}`;
}

export async function call(path, body, fetchImpl = globalThis.fetch) {
  /** @type {RequestInit} */
  const init =
    body === undefined
      ? { credentials: 'same-origin' }
      : {
          method: 'POST',
          credentials: 'same-origin',
          referrerPolicy: 'same-origin', // the page says no-referrer; Kiboto's same-site check needs the Origin
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body || {}),
        };
  try {
    const res = await fetchImpl(`${API}${path}`, init);
    let data = {};
    try {
      data = await res.json();
    } catch (_) {}
    return { ok: res.ok, status: res.status, data };
  } catch (_) {
    return { ok: false, status: 0, data: {} };
  }
}

/**
 * The film on the page's video element: as it is (byte ranges) first; converted by the NAS when the
 * browser can't play it. The same face as the desktop player gives watch-sync.js.
 */
export function createGuestPlayer(video, o = {}) {
  const make = o.createLiveSource || createLiveSource;
  let live = null;
  let wantPlay = false; // what the element does: playing, or asked to and not refused or paused since
  let chosen = false; // what play() and pause() last asked: the guest's buttons and the sync, not the system
  let ready = false;
  const onMode = o.onMode || (() => {});

  function toLive() {
    if (live) return;
    const at = video.currentTime || 0;
    live = make({
      media: video,
      urlFor: (s) => `${API}/compat?start=${secs(s)}`,
      onStatus: (kind, detail) => {
        if (kind === 'loading') ready = false;
        if (kind === 'loading' || kind === 'offset') o.onRestart?.(); // subtitles follow the stream's clock
        if (kind === 'failed' && detail?.status === 409) o.onNoRoom?.(); // another guest has the session's conversion
        else if (kind === 'busy' || kind === 'busy_stop' || kind === 'failed') o.onTrouble?.(kind, detail || {});
      },
    });
    live.start(at, wantPlay);
    onMode('live');
  }

  video.addEventListener('error', () => {
    if (!live) toLive();
    else live.failed();
  });
  video.addEventListener('loadedmetadata', () => {
    if (!live && video.videoWidth === 0) toLive(); // the browser opened the file but can't show its picture
  });
  video.addEventListener('playing', () => {
    ready = true;
  });
  // what the element really does: the system pauses it on a locked phone, a call or in iOS full
  // screen, and the sync must see that (a src being swapped or the film's end is not a pause)
  video.addEventListener('pause', () => {
    if (video.getAttribute('src') && !video.ended) wantPlay = false;
  });
  video.addEventListener('play', () => {
    wantPlay = true;
  });
  video.addEventListener('canplay', () => {
    ready = true;
  });
  video.src = `${API}/stream`;
  onMode('direct');

  const offset = () => (live ? live.offset : 0);
  return {
    get live() {
      return Boolean(live);
    },
    offset,
    now: () => (live && !ready ? live.target : (video.currentTime || 0) + offset()),
    playing: () => wantPlay,
    chosen: () => chosen,
    settled: () => ready || video.readyState >= 2,
    play() {
      wantPlay = true;
      chosen = true;
      if (live) live.want(true);
      const p = video.play();
      if (p && typeof p.catch === 'function') {
        p.catch((err) => {
          // a new source cut the play short (it plays by itself), or a later play went through
          if (err?.name === 'AbortError' || !video.paused) return;
          // refused (autoplay rules, iOS after a system pause): the film stands, and the sync must
          // see that, or it would keep moving a frozen player and restart the NAS's conversion
          wantPlay = false;
          live?.want(false);
          o.onBlocked?.();
        });
      }
    },
    pause() {
      wantPlay = false;
      chosen = false;
      if (live) live.want(false);
      video.pause();
    },
    seek(s) {
      if (live) {
        ready = false;
        live.seek(s, wantPlay);
      } else video.currentTime = s;
    },
    setRate(r) {
      video.playbackRate = r;
    },
    /** The NAS was busy or the conversion failed: ask again now. */
    retry() {
      if (live) live.retry();
      else video.load();
    },
    destroy() {
      live?.destroy();
      video.removeAttribute('src');
    },
  };
}

function note(lines, extra) {
  const box = $('wt-note');
  box.hidden = false;
  const card = document.createElement('div');
  card.className = 'card';
  for (const line of lines) {
    const p = document.createElement('p');
    p.textContent = line;
    card.appendChild(p);
  }
  if (extra) card.appendChild(extra);
  box.replaceChildren(card);
  /** @type {HTMLElement | null} */ (box.querySelector('input, button'))?.focus();
}

/** The card that asks for a name before joining. */
export function joinCard(onJoin, storage = globalThis.localStorage) {
  const form = document.createElement('form');
  const label = document.createElement('label');
  label.htmlFor = 'wt-name';
  label.textContent = t('wtg.g_name', 'Your name, as the others see it');
  const input = document.createElement('input');
  Object.assign(input, { id: 'wt-name', type: 'text', maxLength: 40, autocomplete: 'nickname', required: true });
  try {
    input.value = storage?.getItem(NAME_KEY) || '';
  } catch (_) {}
  const go = document.createElement('button');
  go.type = 'submit';
  go.textContent = t('wtg.g_join', 'Join');
  form.append(label, input, go);
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    const name = input.value.trim();
    if (!name) return;
    try {
      storage?.setItem(NAME_KEY, name);
    } catch (_) {}
    onJoin(name);
  });
  return form;
}

function personLine(p, me) {
  const li = document.createElement('li');
  li.className = p.online ? '' : 'away';
  const parts = [p.name];
  if (p.host) parts.push(t('wtg.host', 'host'));
  if (p.id === me) parts.push(t('wtg.g_you', 'you'));
  li.textContent = parts.length > 1 ? `${parts[0]} (${parts.slice(1).join(', ')})` : parts[0];
  return li;
}

function chatLine(m) {
  const li = document.createElement('li');
  const who = document.createElement('b');
  if (m.host) who.className = 'host';
  who.textContent = `${m.name}: `;
  li.append(who, document.createTextNode(m.text));
  return li;
}

/** The session on the page: player, controls, people and chat, kept in step with the NAS. */
export function startSession(view, deps = {}) {
  const fetchImpl = deps.fetch || globalThis.fetch;
  const ES = deps.EventSource || globalThis.EventSource;
  const video = $('wt-video');
  const timers = deps.timers || globalThis;
  let refreshSubs = () => {};
  let noRoom = false;
  let over = false;
  let passing = ''; // a note with one button: 'tap' or 'trouble' (playing takes them away), 'channel'
  let pinger = null;
  let recheck = null;
  let tries = 0; // reconnects since the channel last worked
  const player = (deps.createGuestPlayer || createGuestPlayer)(video, {
    onBlocked: () => showTapToPlay(),
    onRestart: () => refreshSubs(),
    onNoRoom: () => {
      noRoom = true;
      drawControls();
    },
    onTrouble: (kind, d) => showTrouble(kind, d),
  });
  let session = view;
  let source = null;
  const samples = [];
  const sync = createSync({
    player,
    me: view.me,
    canControl: () => Boolean(session.can_control),
    send: (action, position) => call('/control', { action, position }, fetchImpl),
    timers: deps.timers,
  });

  function drawPeople() {
    $('wt-people').replaceChildren(...session.people.map((p) => personLine(p, session.me)));
  }
  function drawControls() {
    const can = Boolean(session.can_control);
    $('wt-play').hidden = !can;
    $('wt-seek').hidden = !can;
    $('wt-retry').hidden = !noRoom;
    $('wt-who').textContent = noRoom
      ? t(
          'wtg.g_no_room_one',
          "Your browser can't play this film as it is, and this Kiboto converts it once per session. Someone else in the session has that now."
        )
      : can
        ? ''
        : t('wtg.g_host_controls', 'The host pauses and seeks');
  }
  /** A note with one button; it goes away by itself once the film plays. */
  function passingNote(kind, lines, words, act) {
    const go = document.createElement('button');
    go.type = 'button';
    go.textContent = words;
    go.addEventListener('click', () => {
      passing = '';
      $('wt-note').hidden = true;
      act();
    });
    passing = kind;
    note(lines, go);
  }
  function showTapToPlay() {
    if (over || passing === 'tap') return; // already asked: a second refusal does not redraw under the finger
    passingNote(
      'tap',
      [t('wtg.g_blocked', 'Your browser waits for a tap before it plays the film.')],
      t('wtg.g_tap', 'Start watching'),
      () => player.play()
    );
  }
  /** The NAS is busy converting other videos, or couldn't convert this film: say so, with Try again. */
  function showTrouble(kind, d) {
    if (over) return;
    let lines;
    if (kind === 'busy')
      lines = [t('player.busy_retry', 'This Kiboto is busy with other videos. Trying again in {n} s…', { n: d.inS })];
    else if (kind === 'busy_stop')
      lines = [
        t('player.busy_title', 'This Kiboto is busy converting other videos'),
        t('player.busy_text', 'This video plays as soon as a conversion slot is free.'),
      ];
    else lines = [t('wtg.g_cant_convert', "This Kiboto couldn't convert this film for your browser.")];
    passingNote('trouble', lines, t('player.try_again', 'Try again'), () => player.retry?.());
  }
  video.addEventListener('playing', () => {
    if (over) return;
    if (noRoom) {
      noRoom = false; // the conversion came free (the guest's player asks again by itself)
      drawControls();
    }
    if (!passing || passing === 'channel') return; // a channel note stays until the channel is back
    passing = '';
    $('wt-note').hidden = true;
  });
  function stop(why) {
    if (over) return;
    over = true;
    passing = '';
    timers.clearInterval(pinger);
    globalThis.clearTimeout(recheck);
    sync.stop();
    source?.close();
    player.destroy();
    note([refusalWords(why)]);
  }
  /** The channel works again: the next loss starts waiting from the shortest time. */
  function channelBack() {
    tries = 0;
    if (passing === 'channel') {
      passing = '';
      $('wt-note').hidden = true;
    }
  }
  /** Asks again after 3, 6, 12 … 60 s; after RECONNECT_TRIES tries a note says so, with Try again. */
  function again(fn) {
    if (tries >= RECONNECT_TRIES) {
      passingNote(
        'channel',
        [t('wtg.g_channel_lost', "This Kiboto doesn't answer this page now.")],
        t('player.try_again', 'Try again'),
        () => {
          tries = 0;
          lost();
        }
      );
      return;
    }
    recheck = globalThis.setTimeout(fn, Math.min(RECONNECT_MAX_S, 3 * 2 ** tries) * 1000);
    tries += 1;
  }
  /**
   * The channel closed for good (the session ended or this guest was removed while the phone slept):
   * ask the NAS why and say it; while the NAS can't be reached or is busy (5xx, or 429: too many
   * requests from one home), ask again later, waiting longer each time.
   */
  async function lost() {
    if (over) return;
    const r = await call('/state', undefined, fetchImpl);
    if (over) return;
    if (r.ok) again(connect);
    else if (r.status === 0 || r.status === 429 || r.status >= 500) again(lost);
    else stop(r.data?.why || 'ended');
  }

  async function ping() {
    const sent = Date.now() / 1000;
    const r = await call('/ping', {}, fetchImpl);
    if (r.ok && Number.isFinite(r.data.now)) {
      samples.push({ sent, recv: Date.now() / 1000, server: r.data.now });
      if (samples.length > 8) samples.shift();
      sync.setOffset(clockOffset(samples));
    }
  }

  const handlers = {
    hello: (d) => {
      session = { ...session, ...d };
      drawPeople();
      drawControls();
      sync.receive(d.state);
    },
    state: (d) => sync.receive(d.state),
    people: (d) => {
      session.people = d.people;
      drawPeople();
    },
    chat: (d) => $('wt-chat').appendChild(chatLine(d.message)),
    settings: () => drawControls(), // guests watch only: no setting hands them control
    ended: (d) => stop(d.why || 'ended'),
    removed: () => stop('removed'),
  };

  function connect() {
    if (!ES || over) return;
    const es = new ES(`${API}/events`);
    source = es;
    for (const [type, fn] of Object.entries(handlers)) {
      es.addEventListener(type, (e) => {
        if (es === source) channelBack();
        fn(JSON.parse(e.data));
      });
    }
    es.addEventListener('open', () => es === source && channelBack());
    // a dropped connection reconnects by itself (CONNECTING); CLOSED means the NAS refused it
    es.addEventListener('error', () => {
      if (es === source && es.readyState === 2) lost();
    });
  }

  $('wt-title').textContent = view.film || 'Kiboto';
  $('wt-sub').textContent = t('wtg.button', 'Watch together');
  $('wt-left').textContent = t('wtg.g_until', 'Until {time}', { time: formatTime(Number(view.expires_at) * 1000) });
  $('wt-chat').replaceChildren(...(view.chat || []).map(chatLine));
  $('wt-retry').textContent = t('player.try_again', 'Try again');
  $('wt-retry').addEventListener('click', () => player.retry?.());
  refreshSubs = wireControls(
    video,
    player,
    () => session,
    fetchImpl,
    () => stop('left')
  );
  drawPeople();
  drawControls();
  document.querySelector('main').hidden = false;
  $('wt-note').hidden = true;
  sync.setOffset((Number(view.now) || Date.now() / 1000) - Date.now() / 1000);
  sync.receive(view.state);
  sync.start();
  connect();
  ping().then(ping).then(ping);
  pinger = timers.setInterval(ping, 60000);
  return {
    sync,
    player,
    handlers,
    stop() {
      stop('left');
    },
  };
}

function wireSubs(video, view) {
  const select = $('wt-subs');
  const subs = view.subs || [];
  select.hidden = !subs.length;
  const off = document.createElement('option');
  off.value = '';
  off.textContent = t('wtg.g_subs_off', 'Subtitles off');
  select.replaceChildren(
    off,
    ...subs.map((s) => {
      const o = document.createElement('option');
      o.value = String(s.n);
      o.textContent = s.label || s.language || `#${s.n}`;
      return o;
    })
  );
  select.setAttribute('aria-label', t('wtg.g_subs', 'Subtitles'));
  return select;
}

function wireControls(video, player, current, fetchImpl, leave) {
  const view = current();
  const seek = $('wt-seek');
  seek.max = String(view.duration || 0);
  const label = (el, text) => {
    el.textContent = text;
    el.setAttribute('aria-label', text);
  };
  label($('wt-full'), t('wtg.g_full_screen', 'Full screen'));
  label($('wt-leave'), t('wtg.g_leave', 'Leave'));
  label($('wt-send'), t('wtg.send', 'Send'));
  $('wt-people-h').textContent = t('wtg.people', 'Watching');
  $('wt-chat-h').textContent = t('wtg.chat', 'Chat');
  $('wt-say').querySelector('input').setAttribute('aria-label', t('wtg.message', 'Message'));
  $('wt-say').querySelector('input').placeholder = t('wtg.message', 'Message');
  seek.setAttribute('aria-label', t('wtg.g_position', 'Position'));
  const drawPlay = () => label($('wt-play'), player.playing() ? t('wtg.g_pause', 'Pause') : t('wtg.g_play', 'Play'));
  const drawMute = () => label($('wt-mute'), video.muted ? t('wtg.g_unmute', 'Sound on') : t('wtg.g_mute', 'Mute'));
  drawPlay();
  drawMute();
  $('wt-play').addEventListener('click', () => {
    if (player.playing()) player.pause();
    else player.play();
    drawPlay();
  });
  seek.addEventListener('change', () => player.seek(Number(seek.value) || 0));
  $('wt-mute').addEventListener('click', () => {
    video.muted = !video.muted;
    drawMute();
  });
  $('wt-full').addEventListener('click', () => {
    const el = $('wt-stage');
    if (document.fullscreenElement) document.exitFullscreen?.();
    else if (el.requestFullscreen) el.requestFullscreen().catch(() => {});
    else video.webkitEnterFullscreen?.();
  });
  $('wt-leave').addEventListener('click', async () => {
    await call('/leave', {}, fetchImpl);
    leave();
  });
  const subs = wireSubs(video, view);
  const showSubs = () => {
    for (const tr of Array.from(video.querySelectorAll('track'))) tr.remove();
    if (subs.value === '') return;
    const track = document.createElement('track');
    Object.assign(track, { kind: 'subtitles', default: true, label: subs.selectedOptions[0]?.textContent || '' });
    track.src = `${API}/subs/${encodeURIComponent(subs.value)}?offset=${secs(player.offset())}`;
    video.appendChild(track);
    if (track.track) track.track.mode = 'showing';
  };
  subs.addEventListener('change', showSubs);
  video.addEventListener('timeupdate', () => {
    const now = player.now();
    $('wt-time').textContent = `${clockText(now)} / ${clockText(view.duration)}`;
    if (document.activeElement !== seek) seek.value = String(now);
    drawPlay();
  });
  $('wt-say').addEventListener('submit', async (e) => {
    e.preventDefault();
    const input = $('wt-say').querySelector('input');
    const text = input.value.trim();
    if (!text) return;
    const r = await call('/chat', { text }, fetchImpl);
    if (r.ok) input.value = '';
    else $('wt-who').textContent = refusalWords(r.data.why);
  });
  return showSubs;
}

async function join(token, name) {
  const r = await call('/join', { token, name });
  if (!r.ok) return note([refusalWords(r.data.why)]);
  return startSession(r.data);
}

export async function boot() {
  await initI18n({ full: true });
  const token = takeToken();
  if (token) {
    note(
      [t('wtg.g_welcome', 'You are invited to watch a film together.')],
      joinCard((name) => join(token, name))
    );
    return;
  }
  const r = await call('/state'); // opened before in this browser: its cookie is the credential
  if (r.ok) {
    const go = document.createElement('button');
    go.type = 'button';
    go.textContent = t('wtg.g_join', 'Join');
    go.addEventListener('click', () => startSession(r.data));
    note([r.data.film || ''], go);
  } else note([refusalWords(r.data.why)]);
}

if (typeof document !== 'undefined' && document.getElementById('wt-video')) boot();
