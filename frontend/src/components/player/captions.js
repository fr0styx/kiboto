/**
 * "Make captions with Kib" in the subtitles menu (P1). Offered for a film without text subtitles,
 * to people who may use Kib, when Kib has a speech model on this NAS (GET /api/videos/captions says
 * so; a speech server elsewhere gets no sound, and the menu says captions are off for that). Only
 * a press starts it: the NAS makes them as a background job (also in the Jobs centre), the menu shows
 * how far it got, and when they are done they are added to the menu and turned on. Closing the
 * player does not stop the job; the captions are there the next time the film opens.
 */
import { api } from '../../api.js';
import { t } from '../../i18n.js';

const POLL_MS = 3000;
const ACTIVE = ['queued', 'running'];

export const captionsUrl = (path) => `/api/videos/captions?path=${encodeURIComponent(path)}`;

/** The server's sentence in the reader's language (as server-text.js does, without importing it). */
function saidText(how, own, fallback) {
  if (how && how.msg_key) return t(how.msg_key, own || fallback, how.params || {});
  return own || fallback;
}

export function errorText(job) {
  const fallback = t('player.cap_failed', "Kib couldn't make captions for this film.");
  if (!job || !job.error_key) return job && job.error ? job.error : fallback;
  return t(`srv.${job.error_key}`, job.error || fallback);
}

/**
 * P: the player's shared state (player.js); subs: its subtitles (subs-ui.js).
 * deps lets tests replace the requests and the polling interval.
 */
export function createCaptions(P, subs, deps = {}) {
  const get = deps.get || ((u) => api.get(u));
  const post = deps.post || ((u, b) => api.post(u, b));
  const del = deps.del || ((u) => api.delete(u));
  const poll = deps.poll || POLL_MS;
  const st = {
    available: false,
    why: '',
    job: /** @type {any} */ (null),
    timer: /** @type {any} */ (null),
    dead: false,
  };

  const running = () => Boolean(st.job && ACTIVE.includes(st.job.status));
  const notHere = () => !st.available && st.why === 'not_here';
  const shown = () => running() || ((st.available || notHere()) && !subs.hasText());
  const notHereLabel = () => t('player.cap_not_here', "Captions are off: Kib's speech server is not on this Kiboto");

  function progressLabel() {
    if (st.job.status === 'queued') return t('player.cap_waiting', 'Captions: waiting for Kib…');
    return t('player.cap_making', 'Kib is making captions… {pct}%', { pct: Math.round(Number(st.job.percent) || 0) });
  }

  function items() {
    if (running()) {
      return [
        { label: progressLabel(), radio: false, key: 'cap-progress', onSelect: () => P.announce(progressLabel()) },
        { label: t('player.cap_stop', 'Stop making captions'), radio: false, key: 'cap-stop', onSelect: () => stop() },
      ];
    }
    if (notHere()) {
      return [{ label: notHereLabel(), radio: false, key: 'cap-not-here', onSelect: () => P.announce(notHereLabel()) }];
    }
    return [
      { label: t('player.cap_make', 'Make captions with Kib'), radio: false, key: 'cap-make', onSelect: () => start() },
    ];
  }

  function schedule() {
    clearTimeout(st.timer);
    if (!st.dead && running()) st.timer = setTimeout(tick, poll);
  }

  /** A new answer from the NAS; `watched` is true when this player saw the job running. */
  function apply(r, watched) {
    st.available = Boolean(r && r.available);
    st.why = String((r && r.why) || '');
    st.job = (r && r.job) || null;
    if (watched && st.job && st.job.status === 'done' && st.job.sidecar) {
      subs.addSidecar({ ...st.job.sidecar });
      P.announce(t('player.cap_done', 'Kib made the captions. They are on now.'));
    } else if (watched && st.job && st.job.status === 'error') {
      P.announce(errorText(st.job));
    }
    schedule();
    subs.showButton();
  }

  async function load() {
    try {
      apply(await get(captionsUrl(P.path)), false);
    } catch {
      // an older NAS, or a file this person can't have captions for: nothing is offered
    }
  }

  async function tick() {
    if (st.dead) return;
    const was = running();
    try {
      apply(await get(captionsUrl(P.path)), was);
    } catch {
      schedule(); // a network blip: ask again later
    }
  }

  async function start() {
    try {
      const r = await post('/api/videos/captions', { path: P.path });
      if (st.dead) return;
      st.job = (r && r.job) || null;
      P.announce(
        t('player.cap_started', 'Kib is making captions. Keep watching: they appear here when they are ready.')
      );
      schedule();
      subs.showButton();
    } catch (err) {
      const e = /** @type {any} */ (err);
      const body = e && e.body;
      P.announce(
        saidText(
          body && body.text,
          body && body.detail,
          t('player.cap_failed', "Kib couldn't make captions for this film.")
        )
      );
    }
  }

  async function stop() {
    clearTimeout(st.timer);
    try {
      await del(captionsUrl(P.path));
    } catch {
      // it may have just finished; the next look says how it ended
    }
    st.job = st.job ? { ...st.job, status: 'cancelled' } : null;
    P.announce(t('player.cap_stopped', 'Stopped making captions.'));
    subs.showButton();
  }

  function destroy() {
    st.dead = true;
    clearTimeout(st.timer);
  }

  subs.addExtra({ items, shown });
  return {
    load,
    start,
    stop,
    destroy,
    get state() {
      return st;
    },
  };
}
