/**
 * Watch together: keeping every player at the same place in the film.
 *
 * The NAS keeps one play state per session: {playing, position, rate, at}, where the film was at the
 * server's time `at` (seconds). Each player works out where it should be now from it, using how far
 * its own clock is off the server's, and corrects its drift: a small difference is caught up by
 * playing a little faster or slower, a big one by jumping. The host (and, while the host shares
 * control, everyone) sends play, pause and seek; the host's player also says where it really is every
 * few seconds while it plays (a "tick"), so a host that stalls to load pulls the others back with it.
 *
 * Pure functions plus one small engine with injected clock, timers and player, so it is tested
 * without a browser (frontend/src/__tests__/watch_together_sync.test.js).
 */

export const HARD_S = 1.5; // further off than this: jump to the right place
export const SOFT_S = 0.2; // closer than this: leave it be
export const NUDGE = 0.06; // play 6% faster or slower to catch up
export const SEEK_JUMP_S = 2.5; // a jump of the local player this big is someone's seek
export const TICK_S = 5; // the host says where it is this often while playing
export const POLL_MS = 500;
export const SETTLE_S = 3; // after a jump, give the player this long before judging it again

/** Where the film should be at the server's time `serverNow` (never before the state's position). */
export function expectedAt(state, serverNow) {
  if (!state) return 0;
  const pos = Number(state.position) || 0;
  if (!state.playing) return pos;
  const since = Math.max(0, serverNow - (Number(state.at) || serverNow));
  return pos + since * (Number(state.rate) || 1);
}

/**
 * How far the server's clock is ahead of this one (seconds), from ping samples {sent, recv, server}:
 * the sample with the shortest round trip is the most exact, and the server answered half-way.
 */
export function clockOffset(samples) {
  const ok = (samples || []).filter((s) => s && s.recv >= s.sent && Number.isFinite(s.server));
  if (!ok.length) return 0;
  const best = ok.reduce((a, b) => (b.recv - b.sent < a.recv - a.sent ? b : a));
  return best.server - (best.sent + best.recv) / 2;
}

/** What a following player does: {seek: a second to jump to, or null; rate: the speed to play at}. */
export function correction(local, expected, playing) {
  const d = expected - local;
  if (!playing) return { seek: Math.abs(d) > 0.5 ? expected : null, rate: 1 };
  if (Math.abs(d) > HARD_S) return { seek: expected, rate: 1 };
  if (Math.abs(d) > SOFT_S) return { seek: null, rate: d > 0 ? 1 + NUDGE : 1 - NUDGE };
  return { seek: null, rate: 1 };
}

/**
 * What the person did to their own player since the last look ({playing, position, at} each, at in
 * local seconds): {action: 'play'|'pause'|'seek', position} or null. `chosen`, when a look has it,
 * is what the person asked for with their own buttons: a play or pause is read from it, so a pause
 * the system made (a locked phone, a call) is not sent; how far the film moved is read from `playing`.
 */
export function localChange(last, cur) {
  if (!last || !cur) return null;
  const was = last.chosen ?? last.playing;
  const is = cur.chosen ?? cur.playing;
  if (Boolean(is) !== Boolean(was)) {
    return { action: is ? 'play' : 'pause', position: cur.position };
  }
  const moved = last.playing ? Math.max(0, cur.at - last.at) : 0;
  if (Math.abs(cur.position - (last.position + moved)) > SEEK_JUMP_S) {
    return { action: 'seek', position: cur.position };
  }
  return null;
}

/**
 * The engine for one player.
 * player: {now(), playing(), play(), pause(), seek(s), setRate?(r), settled?(), chosen?()}; playing()
 *   says whether the film really plays (a system pause or a refused play counts), not only whether
 *   play was asked for; chosen() (a guest's page) says what was last asked with play() or pause(),
 *   so only a guest's own Pause is sent to the others, never a pause their phone made
 * send(action, position): tells the NAS (a promise; its answer may carry the new state)
 * host: true for the host's own player (it leads, never corrected)
 * canControl(): whether this person may play, pause and seek now
 * me: this person's id in the session (their own play, pause and seek coming back are not applied again)
 */
export function createSync(o) {
  const { player, send } = o;
  const host = Boolean(o.host);
  const canControl = o.canControl || (() => host);
  const clock = o.clock || (() => Date.now() / 1000);
  const timers = o.timers || globalThis;
  let offset = 0;
  let remote = null;
  let last = null;
  let quietUntil = 0;
  let lastTick = 0;
  let rate = 1;
  let timer = null;
  let playTried = -Infinity; // when follow() last asked a paused player to play again
  const serverNow = () => clock() + offset;

  function look() {
    const playing = Boolean(player.playing());
    const chosen = typeof player.chosen === 'function' ? Boolean(player.chosen()) : playing;
    return { playing, chosen, position: Number(player.now()) || 0, at: clock() };
  }

  /** Asks a stopped player to play, not more than once per settle time; it is not judged until
   *  the browser had time to answer (a refusal comes a moment after play() says "playing"). */
  function askPlay() {
    if (clock() - playTried < SETTLE_S) return;
    playTried = clock();
    quietUntil = Math.max(quietUntil, clock() + SETTLE_S);
    player.play();
  }

  function setRate(r) {
    if (r === rate || typeof player.setRate !== 'function') return;
    rate = r;
    player.setRate(r);
  }

  function jump(to) {
    player.seek(to);
    quietUntil = clock() + SETTLE_S;
  }

  function follow(cur) {
    if (!remote || (typeof player.settled === 'function' && !player.settled())) return;
    if (remote.playing && !cur.playing) {
      // A player the system paused (a locked phone, a call, iOS full screen) or whose play the
      // browser refused is asked again, not more than once per settle time (a refusal shows "Start
      // watching", watch-page.js). It is not moved while it stands: a converted film would restart
      // its conversion on the NAS at each jump. Once it plays, one jump puts it in place.
      askPlay();
      return;
    }
    if (!remote.playing && cur.playing) player.pause();
    if (clock() < quietUntil) return;
    const c = correction(cur.position, expectedAt(remote, serverNow()), remote.playing);
    if (c.seek !== null) jump(c.seek);
    setRate(c.rate);
  }

  function lead(cur) {
    // right after a jump only seek detection waits (the jump itself is not someone's seek); a play
    // or pause made meanwhile is still sent
    const found = localChange(last, cur);
    const change = found && (found.action !== 'seek' || clock() >= quietUntil) ? found : null;
    if (change) {
      remote = { playing: cur.chosen, position: cur.position, rate: 1, at: serverNow() };
      send(change.action, change.position);
      lastTick = cur.at;
    } else if (host && cur.playing && cur.at - lastTick >= TICK_S) {
      send('tick', cur.position);
      lastTick = cur.at;
    }
  }

  function step() {
    const cur = look();
    if (canControl()) lead(cur);
    if (!host) follow(cur);
    last = look();
  }

  return {
    get offset() {
      return offset;
    },
    get remote() {
      return remote;
    },
    setOffset(v) {
      offset = Number(v) || 0;
    },
    /** A play state from the NAS (the first one, or anyone's play, pause or seek). */
    receive(state) {
      if (!state) return;
      const before = remote;
      remote = state;
      if (host && state.action === 'tick') return; // the host's own report of where it is
      if (o.me && state.who === o.me && state.action) return; // this player's own change, back from the NAS
      const cur = look();
      const want = expectedAt(state, serverNow());
      // asked to play before and still not playing (refused, or paused by the system): asked again
      // now and then, but never moved by a host's tick (follow() puts it in place once it plays)
      const stalled = Boolean(state.playing && before?.playing && !cur.playing);
      if (stalled) {
        askPlay();
        last = look();
        return;
      }
      if (Boolean(state.playing) !== cur.playing) {
        if (state.playing) {
          playTried = clock();
          player.play();
        } else player.pause();
      }
      if (Math.abs(cur.position - want) > HARD_S) jump(want);
      else quietUntil = Math.max(quietUntil, clock() + 0.6);
      last = { playing: Boolean(state.playing), position: want, at: clock() };
    },
    step,
    start() {
      last = look();
      timers.clearInterval(timer);
      timer = timers.setInterval(step, POLL_MS);
    },
    stop() {
      timers.clearInterval(timer);
      timer = null;
      setRate(1);
    },
  };
}
