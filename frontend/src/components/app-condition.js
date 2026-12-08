/**
 * How the state of an app, and of the list of apps, is said (SET-14).
 * The list had two looks: green for "running", grey for everything else. "Up 2 days (unhealthy)"
 * was green; a crashed app and one caught in a restart loop were the same quiet grey as an app
 * somebody had stopped. A chip above the list read "Docker Socket Active • Live Sync", as fixed
 * text. The server now says what state each app is in (backend/hardware/docker_condition.py)
 * and whether the list can be trusted; this module turns both into words.
 */
import { t, getLanguage } from '../i18n.js';
import { formatTime } from '../format.js';

// condition -> [look, icon, key, English]. The icons are signs the icon set draws (emoji-icons.json),
// so each state has a line icon of one weight: "■", "○", "…" and "?" stayed text of another size
const VIEWS = {
  running: ['ok', '✓', 'appst.running', 'Running'],
  starting: ['info', '⏳', 'appst.starting', 'Starting'],
  unhealthy: ['warn', '⚠', 'overview.word_look', 'Needs a look'],
  restarting: ['warn', '⚠', 'appst.restarting', 'Keeps restarting'],
  crashed: ['crit', '✕', 'appst.crashed', 'Stopped unexpectedly'],
  dead: ['crit', '✕', 'appst.crashed', 'Stopped unexpectedly'],
  stopped: ['muted', '⏹', 'appst.stopped', 'Stopped'],
  paused: ['muted', '⏸', 'appst.paused', 'Paused'],
  created: ['muted', '⏹', 'appst.created', 'Not started yet'],
  removing: ['muted', '⏳', 'appst.removing', 'Being removed'],
  unknown: ['muted', '❓', 'appst.unknown', 'Unknown'],
  // a one-shot app (exit 0, no restart policy, a short run) did its job: no warning
  finished: ['muted', '✓', 'apv.finished', 'Finished'],
};
const NEEDS_LOOK = ['unhealthy', 'restarting', 'crashed', 'dead'];
const UP = ['running', 'starting', 'unhealthy'];
// the server's condition kinds (an object per container) and the word each is drawn with
const KINDS = {
  running: 'running',
  crashed: 'crashed',
  oom: 'crashed',
  stopped_by_you: 'stopped',
  stopped_outside: 'stopped',
  finished: 'finished',
  never_started: 'created',
  unhealthy: 'unhealthy',
  restarting: 'restarting',
  paused: 'paused',
};
// worst first: the order "Status" sorts by, and the order a list that needs a look is read in
const RANK = [
  'crashed',
  'dead',
  'restarting',
  'unhealthy',
  'starting',
  'running',
  'paused',
  'removing',
  'stopped',
  'finished',
  'created',
  'unknown',
];

/** What the server says about why an app is in its state, the same shape for old and new servers:
 *  {kind, exit_code, oom, restart_count, finished_at, restart_policy, will_restart, health, one_shot,
 *  dismissed, text_key, params}. An app row carries its worst part's in `condition_detail`. */
export function condInfo(c) {
  const raw = c && typeof c.condition === 'object' && c.condition ? c.condition : c && c.condition_detail;
  if (raw && typeof raw === 'object') return { params: {}, ...raw, kind: String(raw.kind || '') };
  return {
    kind: '',
    exit_code: c?.exit_code ?? null,
    oom: c?.reason === 'out_of_memory',
    restart_count: c?.restart_count || 0,
    health: null,
    dismissed: false,
    params: {},
  };
}

/** The app's condition: the server's word, or for a server from before, what its state allows. */
export function conditionOf(c) {
  const raw = c && c.condition;
  if (raw && typeof raw === 'object') {
    if (c.state === 'paused') return 'paused';
    if (KINDS[raw.kind]) return KINDS[raw.kind];
  } else if (c && VIEWS[raw]) return raw;
  // the one word, kept as condition_word since `condition` became the object
  if (c && VIEWS[c.condition_word]) return c.condition_word;
  const state = c && c.state;
  if (state === 'running') return 'running';
  if (state === 'exited') return 'stopped'; // why it ended is not known: no alarm from a guess
  return VIEWS[state] ? state : 'unknown';
}

/** An unexpected stop the person said is fine: drawn quietly, not counted above the list. */
export const isDismissed = (c) => Boolean(condInfo(c).dismissed);
export const needsLook = (c) => NEEDS_LOOK.includes(conditionOf(c)) && !isDismissed(c);
/** Where an app stands when the list is sorted by status: the ones that need a look first. */
export function conditionRank(c) {
  const cond = conditionOf(c);
  const at = RANK.indexOf(isDismissed(c) && NEEDS_LOOK.includes(cond) ? 'stopped' : cond);
  return at < 0 ? RANK.length : at;
}
/** What a row offers: Stop for everything that runs or tries to, Resume for a paused app, else Start. */
export const canStop = (c) => [...UP, 'restarting', 'paused'].includes(conditionOf(c));
export const canRestart = (c) => UP.includes(conditionOf(c));
export const canResume = (c) => conditionOf(c) === 'paused';
export const canStart = (c) => !canStop(c) && conditionOf(c) !== 'removing';

/** Why, in a sentence, where the server knows: under the word, and read out with it. */
function reasonOf(c, condition) {
  // the server's text_key (apc.cond.*) names the state in a word; the sentence why is said here
  const info = condInfo(c);
  const values = { code: info.exit_code ?? '', count: info.restart_count || 1, ...(info.params || {}) };
  const said = (key, english) => t(key, english, values);
  if (info.kind === 'finished')
    return said('apv.why_finished', 'It did its job and ended. That is normal for this app.');
  if (info.kind === 'stopped_by_you') return said('apv.why_by_you', 'You stopped it.');
  if (condition === 'unhealthy') return said('appst.why_unhealthy', 'It runs, but its own health check fails.');
  if (condition === 'restarting') {
    return said(
      'appst.why_restarting',
      'It stops and is started again, {count, plural, one {# time} other {# times}} so far.'
    );
  }
  if (condition === 'crashed' || condition === 'dead') {
    if (info.oom || info.kind === 'oom' || c.reason === 'out_of_memory')
      return said('appst.why_memory', 'It was ended for using more memory than it may.');
    if (info.exit_code != null) return said('appst.why_exit', 'It ended by itself with error {code}.');
    return said('appst.why_ended', 'It ended without anyone stopping it.');
  }
  if (condition === 'stopped' && (c.reason === 'stopped_outside' || info.kind === 'stopped_outside'))
    return said('appst.why_outside', 'It was stopped outside Kiboto.');
  return '';
}

const DOCKER_UNITS = {
  second: 'second',
  minute: 'minute',
  hour: 'hour',
  day: 'day',
  week: 'week',
  month: 'month',
  year: 'year',
};

/** Docker's own duration ("9 minutes", "About an hour", "Less than a second") as [n, unit], or null. */
function dockerDuration(text) {
  const s = String(text || '')
    .trim()
    .toLowerCase();
  if (s === 'less than a second') return [1, 'second'];
  let m = s.match(/^about an? (\w+?)s?$/);
  if (m && DOCKER_UNITS[m[1]]) return [1, DOCKER_UNITS[m[1]]];
  m = s.match(/^(\d+) (\w+?)s?$/);
  if (m && DOCKER_UNITS[m[2]]) return [Number(m[1]), DOCKER_UNITS[m[2]]];
  return null;
}

/** "9 minutes ago" in the person's language (German "vor 9 Minuten"). */
function agoIn(n, unit) {
  try {
    return new Intl.RelativeTimeFormat(getLanguage(), { numeric: 'always' }).format(-n, unit);
  } catch {
    return `${n} ${unit}s ago`;
  }
}

/** Docker's status line ("Up 9 minutes (healthy)", "Exited (1) 2 hours ago", "Restarting (1) 5 seconds
 *  ago") in the person's language: when it started, or how long ago it stopped or was restarted. It
 *  was shown as Docker wrote it, English on every page; anything Docker words otherwise ("Removal In
 *  Progress", "Dead") is left out, as the word beside it already says the state. The raw line stays
 *  in the state's tooltip and in the details window. */
export function statusText(raw) {
  const s = String(raw || '').trim();
  if (!s) return '';
  const healthy = /\(healthy\)\s*$/i.test(s);
  const body = s.replace(/\s*\((healthy|unhealthy|health: starting|paused)\)\s*$/i, '');
  let m = body.match(/^up (.+)$/i);
  if (m) {
    const d = dockerDuration(m[1]);
    if (!d) return '';
    const started = t('dks.started', 'Started {ago}', { ago: agoIn(d[0], d[1]) });
    return healthy ? `${started} · ${t('dks.healthy', 'health check OK')}` : started;
  }
  // the word beside it already says how it stopped, or that it keeps restarting
  m = body.match(/^(?:exited|restarting) \((-?\d+)\) (.+) ago$/i);
  const d = m && dockerDuration(m[2]);
  return d ? agoIn(d[0], d[1]) : '';
}

/** The line under an app's state word: a whole app's own words ("2 of 3 parts running.", app-rows.js),
 *  else Docker's status line in the person's language. */
export function statusLine(c) {
  if (c && c.__app) return String(c.status || '');
  return statusText(c && c.status);
}

/** One app as the list draws it: {condition, look, icon, word, why}. */
export function conditionView(c) {
  const condition = conditionOf(c);
  const [look, icon, key, english] = VIEWS[condition];
  const dismissed = NEEDS_LOOK.includes(condition) && isDismissed(c);
  return {
    condition,
    look: dismissed ? 'muted' : look,
    icon,
    word: t(key, english),
    why: reasonOf(c || {}, condition),
    dismissed,
  };
}

/** The sentence above the list, from what is true: {look, text}. `docker` is the server's
 *  docker_state; `failed` says that the list itself could not be read. */
export function appsSummary(list, docker = null, failed = '') {
  const apps = Array.isArray(list) ? list : [];
  if (failed)
    return {
      look: 'crit',
      text: t('appst.sum_failed', 'The list of apps could not be read: {error}', { error: failed }),
    };
  if (docker && docker.available === false) {
    return { look: 'muted', text: t('appst.sum_no_docker', 'Apps cannot run on this server: Docker was not found.') };
  }
  if (docker && docker.answering === false) {
    const time = docker.as_of ? formatTime(docker.as_of, undefined, '') : '';
    return {
      look: 'crit',
      text:
        docker.stale && time
          ? t('appst.sum_stale', 'Docker is not answering. This list is from {time} and may be out of date.', { time })
          : t('appst.sum_silent', 'Docker is not answering, so the apps cannot be listed right now.'),
    };
  }
  if (!apps.length) return { look: 'muted', text: t('appst.sum_none', 'No apps yet.') };
  // `count`: how many apps the "Needs a look" filter shows; the sentence is then a button to them
  const look = apps.filter(needsLook).length;
  const ended = apps.filter((c) => needsLook(c) && ['crashed', 'dead'].includes(conditionOf(c))).length;
  if (ended)
    return {
      look: 'crit',
      count: look,
      text: t(
        'appst.sum_ended',
        '{count, plural, one {# app stopped unexpectedly.} other {# apps stopped unexpectedly.}}',
        { count: ended }
      ),
    };
  if (look)
    return {
      look: 'warn',
      count: look,
      text: t('appst.sum_look', '{count, plural, one {# app needs a look.} other {# apps need a look.}}', {
        count: look,
      }),
    };
  const running = apps.filter((c) => UP.includes(conditionOf(c))).length;
  if (running === apps.length)
    return {
      look: 'ok',
      text: t('appst.sum_all', '{count, plural, one {The app is running.} other {All # apps are running.}}', {
        count: running,
      }),
    };
  return {
    look: 'ok',
    text: t(
      'appst.sum_some',
      '{running} of {total, plural, one {# app} other {# apps}} are running; the others are stopped.',
      { running, total: apps.length }
    ),
  };
}

// what an action on one app says: [while it runs, when it worked, when it failed]
const SAID = {
  start: [
    ['appact.start_doing', 'Starting {name}…'],
    ['appact.start_done', '{name} is running.'],
    ['appact.start_failed', '{name} could not be started: {error}'],
  ],
  stop: [
    ['appact.stop_doing', 'Stopping {name}…'],
    ['appact.stop_done', '{name} is stopped.'],
    ['appact.stop_failed', '{name} could not be stopped: {error}'],
  ],
  restart: [
    ['appact.restart_doing', 'Restarting {name}…'],
    ['appact.restart_done', '{name} was restarted.'],
    ['appact.restart_failed', '{name} could not be restarted: {error}'],
  ],
  pause: [
    ['appact.pause_doing', 'Pausing {name}…'],
    ['appact.pause_done', '{name} is paused.'],
    ['appact.pause_failed', '{name} could not be paused: {error}'],
  ],
  unpause: [
    ['appact.resume_doing', 'Resuming {name}…'],
    ['appact.resume_done', '{name} runs again.'],
    ['appact.resume_failed', '{name} could not be resumed: {error}'],
  ],
};

/**
 * Why Docker could not start an app, in words (P1-2): the server's `start_error` in the details, or
 * `why` beside a refused start. {lead, fix}, or null for a cause without words of its own.
 * @param {any} why {kind: 'port_in_use'|'folder_missing'|'other', port, holder, path, text}
 */
export function startErrorWords(why) {
  if (!why || typeof why !== 'object') return null;
  if (why.kind === 'port_in_use') {
    const port = why.port ?? '';
    const holder = String(why.holder || '');
    return holder
      ? {
          lead: t('apv.start_port_app', 'Port {port} is already used by {holder}.', { port, holder }),
          fix: t('apv.start_port_fix_app', 'Give this app another port, or stop {holder} first.', { holder }),
        }
      : {
          lead: t('apv.start_port_other', 'Port {port} is already used by another program on this machine.', { port }),
          fix: t('apv.start_port_fix', 'Give this app another port, or stop the program that uses it.'),
        };
  }
  if (why.kind === 'folder_missing')
    return {
      lead: t('apv.start_folder', 'The folder {path} it uses is not there.', { path: String(why.path || '') }),
      fix: t('apv.start_folder_fix', 'Make the folder, or pick another one for this app.'),
    };
  return null;
}

/** A refused action's error in words: the start error's own sentence when the server sent one. */
export function actionError(err) {
  const words = startErrorWords(err?.body?.why);
  return words ? `${words.lead} ${words.fix}` : String(err?.message || '');
}

/** The message for an action on an app. The raw action word was pasted into every language:
 *  'Container "jellyfin" successfully stoped.', "jellyfin: stop erledigt". */
export function actionSaid(action, phase, name, error = '') {
  const texts = SAID[action] || SAID.restart;
  const [key, english] = texts[{ doing: 0, done: 1, failed: 2 }[phase] ?? 0];
  return t(key, english, { name, error });
}

// the same for a selection of apps
const BULK = {
  start: [
    ['appbulk.start_doing', 'Starting {count, plural, one {# app} other {# apps}}…'],
    ['appbulk.start_done', '{successful} of {total} started.'],
  ],
  stop: [
    ['appbulk.stop_doing', 'Stopping {count, plural, one {# app} other {# apps}}…'],
    ['appbulk.stop_done', '{successful} of {total} stopped.'],
  ],
  restart: [
    ['appbulk.restart_doing', 'Restarting {count, plural, one {# app} other {# apps}}…'],
    ['appbulk.restart_done', '{successful} of {total} restarted.'],
  ],
  pause: [
    ['appbulk.pause_doing', 'Pausing {count, plural, one {# app} other {# apps}}…'],
    ['appbulk.pause_done', '{successful} of {total} paused.'],
  ],
  unpause: [
    ['appbulk.resume_doing', 'Resuming {count, plural, one {# app} other {# apps}}…'],
    ['appbulk.resume_done', '{successful} of {total} resumed.'],
  ],
};

/** The message for an action on several apps: 'Executing bulk stop on 3 containers…' pasted the
 *  action word into every language. */
export function bulkSaid(action, phase, values = {}) {
  if (phase === 'failed') return t('appbulk.failed', 'That did not work: {error}', values);
  const [key, english] = (BULK[action] || BULK.restart)[phase === 'done' ? 1 : 0];
  return t(key, english, values);
}

// and for the apps of one stack
const STACK = {
  start: [
    ['stkact.start_doing', 'Starting the apps of this stack…'],
    ['stkact.start_done', 'The apps of this stack are running.'],
    ['stkact.start_failed', 'The apps of this stack could not be started'],
  ],
  stop: [
    ['stkact.stop_doing', 'Stopping the apps of this stack…'],
    ['stkact.stop_done', 'The apps of this stack are stopped.'],
    ['stkact.stop_failed', 'The apps of this stack could not be stopped'],
  ],
  restart: [
    ['stkact.restart_doing', 'Restarting the apps of this stack…'],
    ['stkact.restart_done', 'The apps of this stack were restarted.'],
    ['stkact.restart_failed', 'The apps of this stack could not be restarted'],
  ],
};

/** The message for an action on a stack: 'Stack action \'redeploy\' completed!' and '“stop”
 *  failed' pasted the action word into every language. */
export function stackSaid(action, phase, error = '') {
  const texts = STACK[action] || STACK.restart;
  const [key, english] = texts[{ doing: 0, done: 1, failed: 2 }[phase] ?? 0];
  const said = t(key, english);
  return phase === 'failed' ? (error ? `${said}: ${error}` : `${said}.`) : said;
}
