/**
 * When to fetch the big windows ahead of use (NPERF-5). Mission Control, the File Explorer, the
 * settings drawer and the users code are fetched while the browser is idle so they open at
 * once; that is only worth it for someone signed in at the desktop. The sign-in screen, the
 * phone layout, the front screen and a VM console page don't fetch them: a phone on mobile data
 * would download about 250 kB it may never use. Opening a window still loads it on demand.
 */

/** True when someone is signed in and the desktop (not the phone layout) is showing. */
export function desktopUser(doc = document, flags = {}) {
  if (flags.lcd || flags.console) return false;
  return !doc.documentElement.classList.contains('auth-required') && !doc.body.classList.contains('phone-shell');
}

/** True when the network connection is not constrained (Save-Data off and not 2G/slow-2g). */
export function connectionAllowsWarmup(nav = typeof navigator !== 'undefined' ? navigator : null) {
  const conn = /** @type {any} */ (nav)?.connection;
  if (conn?.saveData === true) return false;
  if (conn?.effectiveType && ['slow-2g', '2g'].includes(conn.effectiveType)) return false;
  return true;
}

/**
 * True on a signed-in phone when the connection is not constrained (Save-Data off and not 2G/slow-2g),
 * allowing lightweight idle warmup of core phone chunks (file-manager and start-phone) after first paint.
 */
export function phoneIdleWarmupOk(
  doc = document,
  flags = {},
  nav = typeof navigator !== 'undefined' ? navigator : null
) {
  if (flags.lcd || flags.console) return false;
  if (doc.documentElement.classList.contains('auth-required')) return false;
  if (!doc.body.classList.contains('phone-shell')) return false;
  return connectionAllowsWarmup(nav);
}

/**
 * Runs fn once, as soon as desktopUser() holds: now, or after signing in or leaving the phone
 * layout. Returns a function that stops waiting.
 */
export function forDesktopUser(fn, doc = document, flags = {}) {
  if (flags.lcd || flags.console) return () => {};
  if (desktopUser(doc, flags)) {
    fn();
    return () => {};
  }
  const obs = new MutationObserver(() => {
    if (!desktopUser(doc, flags)) return;
    obs.disconnect();
    fn();
  });
  obs.observe(doc.documentElement, { attributes: true, attributeFilter: ['class'] });
  obs.observe(doc.body, { attributes: true, attributeFilter: ['class'] });
  return () => obs.disconnect();
}

/**
 * Mission Control (about 190 kB with network and the chassis view) warms up after the first 10 s
 * after signing in, not inside them: at 3 s plus idle time it landed in that window on some runs
 * and not others (400 to 422 kB, budget 420; NPERF-5). Opened sooner, it loads on demand.
 */
export const MISSION_CONTROL_WARMUP_MS = 12000;

/** Runs fn once the page has settled: after `after` ms, when the browser is idle. */
export function idleLoad(fn, after = 3000, win = window) {
  const run = () => fn();
  if (typeof win.requestIdleCallback === 'function') {
    win.setTimeout(() => win.requestIdleCallback(run, { timeout: 5000 }), after);
  } else {
    win.setTimeout(run, after + 1000);
  }
}

const DEFAULT_IDLE_WARM_APPS = ['photos', 'videos', 'notes', 'contacts', 'calendar', 'papers'];

function safeReadPinList(ls, key) {
  try {
    const parsed = JSON.parse(ls?.getItem(key) || 'null');
    return Array.isArray(parsed) ? parsed.filter((x) => typeof x === 'string' && x.trim()) : [];
  } catch {
    return [];
  }
}

/** Picks up to `limit` top pinned/default app IDs for gentle idle post-boot warmup. */
export function collectIdleWarmupIds(ls = typeof localStorage !== 'undefined' ? localStorage : null, limit = 6) {
  const seen = new Set(['fm', 'management', 'kib']); // fm & management have dedicated warmups
  const out = [];
  const candidates = [
    ...safeReadPinList(ls, 'kiboto_dock_pinned_apps_v1'),
    ...safeReadPinList(ls, 'kiboto_start_pinned_v1'),
    ...DEFAULT_IDLE_WARM_APPS,
  ];
  for (const raw of candidates) {
    const id = raw === 'smart' ? 'drive-health' : raw;
    if (!id || seen.has(id)) continue;
    seen.add(id);
    out.push(id);
    if (out.length >= limit) break;
  }
  return out;
}

/**
 * Schedules gentle staggered idle warmup (~3.5 s after restoreReady settles) for top pinned/default apps.
 * Skips on constrained connections (Save-Data / 2G) and unauthenticated / direct modes.
 * @param {{
 *   restoreReady?: Promise<any> | null,
 *   prefetch: (id: string) => any,
 *   hasAuth?: () => boolean,
 *   flags?: { lcd?: boolean, console?: boolean },
 *   doc?: Document,
 *   win?: typeof window,
 *   nav?: Navigator | null,
 *   ls?: Storage | null,
 *   delayMs?: number,
 *   stepMs?: number,
 * }} opts
 */
export function scheduleIdleAppWarmup({
  restoreReady = null,
  prefetch,
  hasAuth = () => true,
  flags = {},
  doc = document,
  win = window,
  nav = typeof navigator !== 'undefined' ? navigator : null,
  ls = typeof localStorage !== 'undefined' ? localStorage : null,
  delayMs = 3500,
  stepMs = 1500,
}) {
  if (typeof prefetch !== 'function') return;
  const isLocked = () =>
    Boolean(
      doc?.documentElement?.classList?.contains('is-desktop-locked') || doc?.body?.classList?.contains('desktop-locked')
    );
  const runWarmup = () => {
    if (!desktopUser(doc, flags) || isLocked() || !connectionAllowsWarmup(nav) || !hasAuth()) return;
    const ids = collectIdleWarmupIds(ls);
    for (let i = 0; i < ids.length; i += 2) {
      const batch = ids.slice(i, i + 2);
      const runBatch = () => {
        if (!desktopUser(doc, flags) || isLocked() || !connectionAllowsWarmup(nav) || !hasAuth()) return;
        for (const id of batch) {
          try {
            Promise.resolve(prefetch(id)).catch(() => {});
          } catch {
            /* ignore warmup errors */
          }
        }
      };
      if (i === 0) runBatch();
      else win.setTimeout(runBatch, Math.floor(i / 2) * stepMs);
    }
  };
  Promise.resolve(restoreReady)
    .catch(() => {})
    .finally(() => {
      win.setTimeout(() => idleLoad(runWarmup, 1000, win), delayMs);
    });
}
