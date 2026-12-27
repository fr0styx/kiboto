/**
 * Restart, shut down or restart only Kiboto, asked for by the person in front of this page, and the
 * full-screen page shown from their "yes" until Kiboto is back (design c13). The page says only what it
 * knows: Kiboto still answers (closing down), it no longer answers (starting up), it answers again as a
 * new start (health's `run`). Back with the same version it goes away and everything is as it was; with
 * another version the page loads again. Turning off promises no return. A proxy in between can give up
 * waiting while Kiboto still closes virtual machines: its error is no refusal, and "did not start" goes
 * away again when Kiboto stops answering after all.
 *
 * Loaded before anything is asked, words and styles included: nothing can be fetched while Kiboto is away.
 */
import '../styles/themes/full-page.css';
import '../styles/restart-page-lazy.css';
import { api } from '../api.js';
import { isOffline, reportOnline } from '../connection.js';
import { html } from '../html.js';
import { iconHtml } from '../icons.js';
import { loadTexts, t } from '../i18n.js';
import { holdReloadOffer, loadedBuild } from '../stale-build.js';
import { showConfirmToast, showToast } from '../toast.js';
import { serverSaid } from '../server-text.js';
import { machinePicture, readMachineBays } from './kiboto-machine.js';

await loadTexts('restartpage');

const PATHS = {
  reboot: '/api/system/reboot',
  shutdown: '/api/system/shutdown',
  kiboto: '/api/system/restart-kiboto',
};
export const POLL_MS = 2000;
const OFF_POLL_MS = 10000;
const ANSWER_MS = 4000; // a health answer slower than this counts as none
const OFF_AFTER = 5; // so many in a row before "Turned off": a busy machine can miss one
const STUCK_MS = 120000; // accepted, and still running
const CLOSING_MS = 660000; // the answer got lost: virtual machines may be given ten minutes to close
const LONG_MS = 240000; // gone, and not back
const SLEPT_MS = 30000; // no look for this long: a restart can have passed unseen
const DEGRADED_MS = 30000; // back, but a part of it is not well: long enough for a start to settle

let _page = null;
/** Loading the page again; replaced in tests. */
export const nav = { reload: () => window.location.reload() };

/** What Kiboto says about itself now, or null when it does not answer. A proxy's own error is no answer,
 * also when it is JSON with a `status`; a Kiboto that is not well answers 503 and is one. */
export async function askHealth() {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), ANSWER_MS);
  try {
    const res = await window.fetch('/api/health', { cache: 'no-store', signal: ctrl.signal });
    const body = await res.json();
    return body?.status && body.version ? body : null;
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}

/** Whether something between here and Kiboto answered in its place: the request may well have arrived. */
export function answerLost(err) {
  const own = typeof err?.body?.detail === 'string' && Boolean(err.body.error);
  return err?.error === 'timeout' || (!own && /^(502|504|52\d)$/.test(String(err?.status || '')));
}

const MOOD = { ready: 'happy', long: 'unsure', stuck: 'unsure', unsure: 'unsure', failed: 'unsure' }; // else it sleeps

/** The page's picture: the machine with its own drives, as it is now. The one place to change it. */
function picture(kind, stage, bays) {
  const off = stage === 'off' || (kind === 'shutdown' && !MOOD[stage]);
  return machinePicture(MOOD[stage] || 'sleep', bays, stage === 'ready' ? 'ok' : off ? 'off' : 'wait');
}

/** Title and line for where it is: 'closing' | 'away' | 'ready' | 'off' | 'long' | 'stuck' | 'unsure' | 'failed'. */
export function pageWords(kind, stage, { machines = 0, error = '' } = {}) {
  const off = kind === 'shutdown';
  if (stage === 'off')
    return [
      t('rpage.off_title', 'Turned off'),
      t(
        'rpage.off_sub',
        'This Kiboto no longer answers. Give it a moment until its lights are out. Its power button turns it on again.'
      ),
    ];
  if (stage === 'long')
    return [
      t('rpage.long_title', 'This takes longer than usual'),
      kind === 'kiboto'
        ? t(
            'rpage.long_kiboto',
            'Kiboto has not answered yet. The machine and its apps keep running. This page keeps trying.'
          )
        : t(
            'rpage.long_sub',
            'Kiboto has not answered yet. Looking after the drives at the start can take a while. If the machine’s lights are off, press its power button. This page keeps trying.'
          ),
    ];
  if (stage === 'stuck')
    return [
      t('rpage.stuck_title', 'Kiboto is still running'),
      off
        ? t('rpage.stuck_off', 'It was asked to turn off, but it still answers. It may still be closing something.')
        : t('rpage.stuck_sub', 'It was asked to restart, but it still answers. It may still be closing something.'),
    ];
  if (stage === 'unsure')
    return [
      t('rpage.unsure_title', 'Kiboto answers'),
      off
        ? t('rpage.unsure_off', 'This page cannot tell whether it was turned off in between.')
        : t('rpage.unsure_sub', 'This page cannot tell whether the restart is already behind it.'),
    ];
  if (stage === 'failed')
    return [
      off ? t('rpage.fail_off', 'This Kiboto was not turned off') : t('rpage.fail_title', 'The restart did not start'),
      error,
    ];
  if (off)
    return [
      t('rpage.title_off', 'Turning off'),
      machines
        ? t('rpage.sub_off_machines', 'The virtual machines are closed first. Then the machine turns itself off.')
        : t('rpage.sub_off', 'Kiboto closes what is open. Then the machine turns itself off.'),
    ];
  return kind === 'kiboto'
    ? [
        t('rpage.title_kiboto', 'Restarting Kiboto'),
        t('rpage.sub_kiboto', 'Apps and shared folders keep running, except WebDAV. This page opens again by itself.'),
      ]
    : [t('rpage.title', 'Restarting'), t('rpage.sub', 'This page opens again by itself as soon as Kiboto answers.')];
}

/** The steps this page can really see, and which one it is at. */
export function pageSteps(kind, stage, machines = 0) {
  const names = [
    machines && kind !== 'kiboto'
      ? t('rpage.step_machines', 'Closing virtual machines')
      : t('rpage.step_close', 'Closing down'),
    ...(kind === 'shutdown'
      ? [t('rpage.step_off', 'Off')]
      : [t('rpage.step_start', 'Starting up'), t('rpage.step_ready', 'Ready')]),
  ];
  const at = {
    closing: 0,
    stuck: 0,
    unsure: 0,
    failed: 0,
    away: kind === 'shutdown' ? 0 : 1,
    long: 1,
    off: 2,
    ready: 3,
  }[stage];
  return names.map((name, i) => ({ name, state: i < at ? 'done' : i === at ? 'now' : 'wait' }));
}

const STEP_ICON = { done: 'check', now: 'refresh-cw', wait: 'clock' };

class RestartPage {
  constructor(kind, before, bays, machines, again) {
    this.kind = kind;
    this.before = before;
    this.bays = bays;
    this.machines = machines;
    this.again = again;
    this.stage = '';
    this.misses = 0;
    this.error = ''; // why it did not start, as Kiboto said
    this.lookedAt = Date.now();
    this.blind = false; // some time passed without a look
    this.stuckMs = STUCK_MS;
    this.answeredAt = 0; // when the server said yes: it may close machines for minutes before that
    this.awayAt = 0;
    this.backAt = 0;
    this.done = false;
    this.timer = 0;
    this.el = document.createElement('dialog');
    this.el.className = 'rpage';
    this.el.setAttribute('aria-labelledby', 'rpage-title');
    this.el.innerHTML = html`<div class="rpage-pic"></div><h1 class="rpage-title" id="rpage-title" tabindex="-1"></h1>
      <p class="rpage-sub" role="status"></p><ul class="rpage-steps"></ul><div class="rpage-acts"></div>`;
    this.el.addEventListener('cancel', (e) => e.preventDefault()); // Escape does not bring Kiboto back
    this.el.addEventListener('close', () => {
      if (!this.done) this.show();
    });
    this.look = () => {
      if (!document.hidden) this.tick();
    };
  }

  show() {
    if (typeof this.el.showModal === 'function') this.el.showModal();
    else this.el.setAttribute('open', '');
  }

  open() {
    holdReloadOffer(true); // this page decides whether to load again
    document.body.appendChild(this.el);
    this.draw('closing');
    this.show();
    /** @type {HTMLElement} */ (this.el.querySelector('.rpage-title')).focus();
    window.addEventListener('online', this.look);
    document.addEventListener('visibilitychange', this.look);
    this.next();
  }

  close() {
    if (this.done) return;
    this.done = true;
    clearTimeout(this.timer);
    window.removeEventListener('online', this.look);
    document.removeEventListener('visibilitychange', this.look);
    /** @type {HTMLDialogElement} */ (this.el).close?.();
    this.el.remove();
    holdReloadOffer(false);
    if (_page === this) _page = null;
  }

  /** Under way. lost: nobody said so, the answer never came. */
  accepted(lost = false) {
    this.answeredAt ||= Date.now();
    if (lost && this.machines) this.stuckMs = CLOSING_MS;
  }

  fail(error) {
    this.answeredAt = 0;
    this.error = error;
    this.draw('failed', error);
  }

  draw(stage, error = '') {
    if (stage === this.stage && !error) return;
    this.stage = stage;
    this.el.dataset.stage = stage;
    /** @type {HTMLElement} */ (this.el.querySelector('.rpage-pic')).innerHTML = picture(this.kind, stage, this.bays);
    const [title, sub] = pageWords(this.kind, stage, { machines: this.machines, error });
    /** @type {HTMLElement} */ (this.el.querySelector('.rpage-title')).textContent = title;
    /** @type {HTMLElement} */ (this.el.querySelector('.rpage-sub')).textContent = sub;
    const steps = /** @type {HTMLElement} */ (this.el.querySelector('.rpage-steps'));
    steps.hidden = ['failed', 'off', 'unsure'].includes(stage);
    steps.replaceChildren(
      ...pageSteps(this.kind, stage, this.machines).map(({ name, state }) => {
        const li = document.createElement('li');
        li.className = `is-${state}`;
        if (state === 'now') li.setAttribute('aria-current', 'step');
        li.innerHTML = iconHtml(STEP_ICON[state]);
        li.append(name);
        return li;
      })
    );
    this.drawButtons();
  }

  drawButtons() {
    const asks = this.stage === 'failed' || this.stage === 'stuck';
    const acts = /** @type {HTMLElement} */ (this.el.querySelector('.rpage-acts'));
    const button = (label, cls, run) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = `btn-pill-toggle ${cls}`;
      b.textContent = label;
      b.addEventListener('click', run);
      return b;
    };
    acts.replaceChildren(
      ...(asks || this.stage === 'long'
        ? [
            button(t('rpage.again', 'Try again'), 'is-primary', async (e) => {
              const b = /** @type {HTMLButtonElement} */ (e.currentTarget);
              if (asks) {
                this.close();
                await this.again();
                return;
              }
              b.disabled = true;
              b.textContent = t('rpage.checking', 'Checking…');
              await this.tick();
              b.disabled = false;
              b.textContent = t('rpage.again', 'Try again');
            }),
          ]
        : []),
      // never a dead end: Kiboto may answer at another address now, or only a fresh page gets through
      ...(['long', 'off', 'unsure'].includes(this.stage)
        ? [
            button(t('rpage.load', 'Load the page again'), this.stage === 'long' ? 'is-ghost' : 'is-primary', () => {
              this.done = true;
              nav.reload();
            }),
          ]
        : []),
      ...(asks ? [button(t('rpage.stay', 'Back to Kiboto'), 'is-ghost', () => this.close())] : [])
    );
  }

  next() {
    clearTimeout(this.timer);
    if (this.done) return;
    this.timer = window.setTimeout(() => this.tick(), this.stage === 'off' ? OFF_POLL_MS : POLL_MS);
  }

  async tick() {
    if (this.asking || this.done) return;
    this.asking = true;
    const h = await askHealth();
    this.asking = false;
    if (this.done) return;
    this.heard(h, Date.now());
    this.next();
  }

  /** One look at Kiboto: `h` is its health, or null when it did not answer. */
  heard(h, now) {
    const gap = now - this.lookedAt; // a phone that slept, or a tab in the background, looked at nothing
    this.lookedAt = now;
    if (gap > SLEPT_MS) this.blind = true;
    if (!h) {
      this.misses += 1;
      if (this.misses < 2) return; // one lost answer is no restart
      this.awayAt ||= now;
      if (this.kind === 'shutdown') this.draw(this.misses >= OFF_AFTER ? 'off' : 'away');
      else this.draw(now - this.awayAt > LONG_MS ? 'long' : 'away');
      return;
    }
    // the look before the question failed: until Kiboto has said yes, this is still the start it was
    if (!this.before && !this.answeredAt && !this.awayAt && !this.blind) this.before = h;
    const known = Boolean(h.run && this.before?.run);
    const started = known ? h.run !== this.before.run : Boolean(this.awayAt);
    this.misses = 0;
    if (started) {
      this.backAt ||= now;
      if (h.status !== 'degraded' || now - this.backAt > DEGRADED_MS) this.back(h);
      return;
    }
    this.awayAt = 0; // it was only slow to answer
    if (this.error) {
      if (this.stage !== 'failed') this.draw('failed', this.error);
      return;
    }
    const stuck = this.answeredAt && now - this.answeredAt > this.stuckMs;
    if (!known && (stuck || this.blind)) this.draw('unsure');
    else if (known || this.stage !== 'unsure') this.draw(stuck ? 'stuck' : 'closing');
  }

  back(h) {
    this.draw('ready');
    const was = loadedBuild() || this.before?.build || '';
    const other = was && h.build ? h.build !== was : Boolean(this.before?.version) && h.version !== this.before.version;
    if (other) {
      this.done = true;
      nav.reload();
      return;
    }
    this.close();
    if (isOffline()) reportOnline(); // it says "Reconnected", and what listens for that asks again
    else {
      window.dispatchEvent(new CustomEvent('kiboto:online'));
      showToast(t('rpage.returned', 'Kiboto is back.'), 'success');
    }
  }
}

/** What is running that the server named, or '' when nothing was sent. */
function busyNames(body) {
  const items = Array.isArray(body?.busy) ? body.busy : [];
  return items.map((it) => serverSaid(it.text ? { text: it.text } : null, String(it.name || ''))).join('; ');
}

function askAnyway(kind, body) {
  const now = t('rpage.busy_now', 'Still running: {items}.', { items: busyNames(body) });
  const ask = {
    reboot: () => t('rpage.busy_reboot', 'Restart this machine anyway?'),
    shutdown: () => t('rpage.busy_off', 'Turn this machine off anyway?'),
    kiboto: () => t('rpage.busy_kiboto', 'Restart Kiboto anyway?'),
  }[kind]();
  const okText = kind === 'shutdown' ? t('rpage.busy_off_ok', 'Turn off anyway') : t('rpage.busy_ok', 'Restart anyway');
  return new Promise((resolve) =>
    showConfirmToast(
      t('rpage.busy_title', 'Some work is still running'),
      `${now} ${ask}`,
      () => resolve(true),
      () => resolve(false),
      { okText }
    )
  );
}

/**
 * Asks the server for it (which has the person confirm first) and shows the page from their yes on.
 * @param {'reboot' | 'shutdown' | 'kiboto'} kind
 * @param {{ machines?: number, body?: object, confirmed?: boolean }} [opts] machines: how many virtual
 *   machines run now; body and confirmed: the same request once more, after "anyway"
 * @returns {Promise<boolean>} whether it is under way
 */
export async function askPower(kind, { machines = 0, body = {}, confirmed = false } = {}) {
  if (_page?.el.isConnected) return false;
  const [before, bays] = await Promise.all([askHealth(), readMachineBays()]); // while it still answers
  /** @type {RestartPage | null} */
  let page = null;
  const show = () => {
    if (page) return page;
    // asked anew each time: what did not start then may have happened since
    const again = () => askPower(kind, { machines });
    page = new RestartPage(kind, before, bays, machines, again);
    _page = page;
    page.open();
    return page;
  };
  try {
    await api.post(PATHS[kind], body, { confirmed, onConfirmed: show });
    show().accepted();
    return true;
  } catch (e) {
    const err = /** @type {any} */ (e);
    if (err?.error === 'cancelled') return false;
    const shown = /** @type {RestartPage | null} */ (page);
    if (err?.error === 'busy_jobs') {
      shown?.close(); // nothing began: the question is asked over Kiboto, not over the restart page
      if (!(await askAnyway(kind, err.body))) return false;
      return askPower(kind, { machines, body: { ...body, anyway: true }, confirmed: confirmed || Boolean(shown) });
    }
    const said = err instanceof Error ? err.message : String(err);
    if (!shown) {
      showToast(t('rpage.nothing', 'Nothing was restarted or turned off: {error}', { error: said }), 'error');
      return false;
    }
    // no answer, or a proxy's: it may be closing virtual machines or already going down
    const lost = answerLost(err);
    const refused = !lost && Boolean(err?.body?.error);
    const now = lost || refused ? null : await askHealth();
    if (refused || (now && (!now.run || now.run === shown.before?.run))) {
      shown.fail(said);
      return false;
    }
    shown.accepted(true);
    return true;
  }
}
