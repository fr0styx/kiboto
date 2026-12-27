// My apps (ADR 0010): the apps an administrator shared with this person, in a window of their own.
// Everyone sees only their apps (GET /api/apps/mine); for an app they look after they can also
// restart it, read its logs and update it. The server checks every one of those itself: this
// window only shows what it was told. People who manage every app use the Apps window instead.
import { api } from '../api.js';
import { isSwrSame, readSwr, writeSwr } from '../app-swr.js';
import { setStateHooks, applyPendingAppState } from './dock/app-state-registry.js';
import { makeDraggable, bringToFront } from './dock.js';
import { KibotoEventBus } from '../event-bus.js';
import { escapeHtml } from '../utils.js';
import { html } from '../html.js';
import { loadTexts, t } from '../i18n.js';
import { serverSaid } from '../server-text.js';
import { renderAskSection } from './my-apps-ask.js';
import '../styles/my-apps-lazy.css';
// this window's words, before anything of it draws (langsplit-a; frontend/scripts/locale-parts.mjs)
await loadTexts('myapps');

const WIN_ID = 'my-apps-window';
const POLL_MS = 2000;
const POLL_MAX = 450; // 15 minutes of an update, then the window stops asking
const OFFERED_KEY = 'kiboto_my_apps_offered_v1'; // gitleaks:allow (a storage key name)
/** @type {any[] | null} */
let _lastApps = null;
let _refreshSeq = 0;

/** The address with this page's host in place of [HOST]. */
export function openUrl(url, host = typeof window !== 'undefined' ? window.location.hostname : '') {
  const h = host.includes(':') && !host.startsWith('[') ? `[${host}]` : host;
  const out = String(url || '').replace('[HOST]', h);
  return /^https?:\/\//i.test(out) ? out : '';
}

/** One word for the app's state. */
export function stateText(state) {
  if (state === 'running') return t('myapps.running', 'Running');
  if (state === 'restarting') return t('myapps.restarting', 'Restarting');
  return t('myapps.stopped', 'Not running');
}

/** How an update went, from the job's line or the start answer. */
export function updateText(status) {
  const texts = {
    started: t('myapps.upd_started', 'Updating…'),
    waiting: t('myapps.upd_started', 'Updating…'),
    up_to_date: t('myapps.upd_none', 'It is up to date.'),
    already_updating: t('myapps.upd_busy', 'An update is running already. Try again later.'),
    updated: t('myapps.upd_done', 'Updated.'),
    rolled_back: t('myapps.upd_back', 'The new version did not start well, so it went back to the one before.'),
    skipped: t('myapps.upd_skipped', 'This update needs an administrator. Ask the person who runs this Kiboto.'),
    failed: t('myapps.upd_failed', 'The update did not work. Ask the person who runs this Kiboto.'),
  };
  return texts[status] || '';
}

function cardHtml(app) {
  // an app that does not run has no Open: its page would not answer (ui-my-apps-open-stopped)
  const running = app.state === 'running';
  const url = running ? openUrl(app.url) : '';
  const away = running && /^https:\/\//i.test(app.public_url || '') ? app.public_url : '';
  const care = (app.can || []).includes('restart');
  const name = escapeHtml(app.name);
  // the name in words ("Home Assistant"), as Start shows it; the actions keep the app's own name
  const shown = String(app.label || app.name || '');
  // every button outlined, as the board: no button stands out over the others (ui-my-apps-one-primary)
  const btn = (act, words) =>
    `<button type="button" class="btn-pill-toggle" data-ma-act="${act}" data-ma-app="${name}">${escapeHtml(words)}</button>`;
  const why =
    !running && !care
      ? `<p class="ma-help">${escapeHtml(t('myapps.stopped_help', 'It does not run now. The person who runs this Kiboto can start it.'))}</p>`
      : '';
  return `<li class="ma-card" data-ma-card="${name}">
    <div class="ma-head"><span class="ma-mark" aria-hidden="true">${escapeHtml(shown.slice(0, 1).toUpperCase())}</span>
      <span class="ma-name">${escapeHtml(shown)}</span>
      <span class="ma-state" data-state="${escapeHtml(app.state)}">${escapeHtml(stateText(app.state))}</span></div>
    ${app.sign_in && running ? `<p class="ma-help">${escapeHtml(t('myapps.sign_in', 'It asks for your Kiboto account first.'))}</p>` : ''}
    ${why}
    <div class="ma-actions">
      ${url ? `<a class="btn-pill-toggle" href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer" aria-label="${escapeHtml(t('apps.open_name', 'Open {name}', { name: shown }))}">${escapeHtml(t('myapps.open', 'Open'))}</a>` : ''}
      ${away ? `<a class="btn-pill-toggle" href="${escapeHtml(away)}" target="_blank" rel="noopener noreferrer">${escapeHtml(t('myapps.open_away', 'Open from anywhere'))}</a>` : ''}
      ${care ? btn('restart', t('myapps.restart', 'Restart')) + btn('logs', t('myapps.logs', 'Logs')) + btn('update', t('myapps.update', 'Update')) : ''}
    </div>
    <p class="ma-msg" role="status" aria-live="polite" data-ma-msg></p>
    <pre class="ma-logs" data-ma-logs hidden></pre>
  </li>`;
}

/** The window's list, or a line saying there is nothing yet. */
export function listHtml(apps) {
  if (!apps.length)
    return `<p class="ma-empty">${escapeHtml(
      t('myapps.none', 'No apps are shared with you yet. The person who runs this Kiboto can share them with you.')
    )}</p>`;
  return `<ul class="ma-list" role="list">${apps.map(cardHtml).join('')}</ul>`;
}

function hide(win, how) {
  /** @type {any} */ (window).kibotoPhoneShell?.clearHeader?.(win.id || 'my-apps-window');
  win.classList.add('window-minimized');
  win.classList.remove('open');
  win.style.setProperty('display', 'none', 'important');
  const dm = /** @type {any} */ (window).DockManager;
  if (dm) (how === 'close' ? dm.closeWindow : dm.minimize).call(dm, 'myapps');
}

function ensureWindow() {
  let win = document.getElementById(WIN_ID);
  if (win) return win;
  const ctlHtml = (act, cls, key, words) =>
    html`<button
      class="win-btn ${cls}"
      data-maw="${act}"
      title="${t(key, words)}"
      data-i18n-title="${key}"
      aria-label="${t(key, words)}"
      data-i18n-aria-label="${key}"
    ></button>`;
  document.body.insertAdjacentHTML(
    'beforeend',
    html`<div id="${WIN_ID}" class="os-window my-apps-window" role="dialog" aria-labelledby="my-apps-title">
      <div class="os-window-header">
        <div class="os-window-title">
          <svg class="ic ma-ic" aria-hidden="true"><use href="#i-chip" /></svg
          ><span id="my-apps-title">${t('myapps.title', 'My Apps')}</span>
        </div>
        <div class="os-window-controls">
          ${ctlHtml('min', 'min-btn', 'window.minimize', 'Minimize')}${ctlHtml('close', 'close-btn', 'diagnostics.close_btn', 'Close')}
        </div>
      </div>
      <div class="ma-body" data-ma-body></div>
    </div>`
  );
  win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
  win.querySelector('[data-maw="min"]')?.addEventListener('click', () => hide(win, 'min'));
  win.querySelector('[data-maw="close"]')?.addEventListener('click', () => hide(win, 'close'));
  win.addEventListener('click', (e) => onAction(/** @type {Element} */ (e.target)));
  makeDraggable(win, win.querySelector('.os-window-header'), 'myapps');
  win.addEventListener('mousedown', () => bringToFront(win));
  return win;
}

const say = (name, text) => {
  const card = document.querySelector(`#${WIN_ID} [data-ma-card="${CSS.escape(name)}"]`);
  const msg = card?.querySelector('[data-ma-msg]');
  if (msg) msg.textContent = text;
  return card;
};

const failed = (err) => {
  const e = /** @type {any} */ (err);
  return serverSaid(e?.body, e instanceof Error ? e.message : String(e));
};

const appUrl = (name, part) => `/api/apps/${encodeURIComponent(name)}/${part}`;

const logText = (l) => (typeof l === 'string' ? l : `${l?.ts || ''} ${l?.msg || ''}`.trim());

/** Asks how the update goes until its line says it ended. */
export async function followUpdate(name, jobId, wait = (ms) => new Promise((r) => setTimeout(r, ms))) {
  for (let i = 0; i < POLL_MAX; i++) {
    await wait(POLL_MS);
    const report = await api.get(appUrl(name, `update/${encodeURIComponent(jobId)}`));
    const line = (report?.apps || [])[0] || {};
    if (report?.finished) {
      say(name, updateText(line.status) || updateText('failed'));
      return line.status || '';
    }
  }
  return '';
}

async function onAction(target) {
  const btn = /** @type {HTMLButtonElement | null} */ (target.closest('[data-ma-act]'));
  if (!btn) return;
  const name = btn.dataset.maApp || '';
  const act = btn.dataset.maAct;
  btn.disabled = true;
  try {
    if (act === 'restart') {
      say(name, t('myapps.restarting', 'Restarting'));
      const res = await api.post(appUrl(name, 'restart'), {});
      say(
        name,
        res?.failed?.length ? t('myapps.restart_failed', 'It did not restart.') : t('myapps.restarted', 'Restarted.')
      );
    } else if (act === 'logs') {
      const res = await api.get(appUrl(name, 'logs?tail=200'));
      const pre = say(name, '')?.querySelector('[data-ma-logs]');
      if (pre) {
        pre.textContent = (res?.lines || []).map(logText).join('\n');
        pre.hidden = false;
      }
    } else if (act === 'update') {
      const res = await api.post(appUrl(name, 'update'), {});
      say(name, updateText(res?.status));
      if (res?.status === 'started' && res.job_id) await followUpdate(name, res.job_id);
    }
  } catch (err) {
    say(name, failed(err));
  } finally {
    btn.disabled = false;
  }
}

/** Reads the person's apps again and draws them. */
export async function refresh(opts = {}) {
  const keepCachedOnError = Boolean(opts?.keepCachedOnError);
  const body = document.querySelector(`#${WIN_ID} [data-ma-body]`);
  if (!body) return [];
  const seq = ++_refreshSeq;
  try {
    const res = await api.get('/api/apps/mine');
    if (seq !== _refreshSeq) return _lastApps || [];
    const apps = res?.apps || [];
    writeSwr('myapps:mine', res || { apps });
    const same = _lastApps !== null && isSwrSame(_lastApps, apps);
    _lastApps = apps;
    if (!same || !body.querySelector('.ma-list, .ma-empty')) {
      body.innerHTML = listHtml(apps);
    } else {
      body.querySelectorAll('.ma-ask').forEach((el) => el.remove());
    }
    await renderAskSection(body); // adults who may not install ask for an app (appui-b)
    if (seq !== _refreshSeq) return _lastApps || [];
    return apps;
  } catch (err) {
    if (seq !== _refreshSeq) return _lastApps || [];
    const status = Number(/** @type {any} */ (err)?.status || 0);
    if (keepCachedOnError && _lastApps !== null && status !== 401 && status !== 403) {
      return _lastApps;
    }
    _lastApps = null;
    body.innerHTML = html`<p class="ma-empty" role="alert">${failed(err)}</p>`;
    return [];
  }
}

/** Opens the window (from the dock, or from Apps for someone who doesn't manage every app). */
export async function openMyApps() {
  const win = ensureWindow();
  if (document.body?.classList.contains('phone-shell')) {
    /** @type {any} */ (window).kibotoPhoneShell?.setHeader?.({
      pageId: win.id || 'my-apps-window',
      title: t('myapps.title', 'My Apps'),
    });
  }
  const dm = /** @type {any} */ (window).DockManager;
  if (dm) {
    if (!dm.windows?.myapps?.el) dm.register('myapps', win, '#i-chip', t('myapps.title', 'My Apps'));
    dm.restore('myapps');
  }
  win.classList.remove('window-minimized');
  win.classList.add('open');
  win.style.removeProperty('display');
  win.style.display = 'flex';
  bringToFront(win);
  const body = win.querySelector('[data-ma-body]');
  const cached = readSwr('myapps:mine')?.data;
  const hasCached = Boolean(body && cached && Array.isArray(cached.apps));
  if (hasCached && body) {
    _lastApps = cached.apps;
    body.innerHTML = listHtml(cached.apps);
  } else if (body && !body.childElementCount) {
    body.innerHTML = html`<p class="ma-empty" data-ma-loading="1">${t('myapps.loading', 'Reading…')}</p>`;
  }
  KibotoEventBus.emit('window:open', { id: WIN_ID });
  await refresh({ keepCachedOnError: hasCached });
  applyPendingAppState('myapps');
  return win;
}

function wasOffered() {
  try {
    return localStorage.getItem(OFFERED_KEY) === '1';
  } catch {
    return true; // no storage: offering it on every start would be worse than not at all
  }
}

/**
 * For someone who doesn't manage every app: once they have an app of their own, My apps is put in
 * their dock (once; taking it out keeps it out). Returns whether it was offered now.
 */
export async function offerMyApps() {
  if (wasOffered()) return false;
  const res = await api.get('/api/apps/mine').catch(() => null);
  if (!res?.apps?.length) return false;
  try {
    localStorage.setItem(OFFERED_KEY, '1');
  } catch {
    return false;
  }
  /** @type {any} */ (window).DockManager?.pinApp?.('myapps');
  return true;
}
setStateHooks('myapps', {
  serializeState: () => {
    const win = document.getElementById(WIN_ID);
    const q =
      /** @type {HTMLInputElement | null} */ (win?.querySelector?.('input[type="search"], input[data-myapps-q]'))
        ?.value || '';
    return { v: 1, q: q.slice(0, 120) };
  },
  restoreState: (snap) => {
    if (!snap || typeof snap !== 'object' || typeof snap.q !== 'string' || !snap.q) return;
    const win = document.getElementById(WIN_ID);
    const inp = /** @type {HTMLInputElement | null} */ (
      win?.querySelector?.('input[type="search"], input[data-myapps-q]')
    );
    if (inp) {
      inp.value = snap.q.slice(0, 120);
      inp.dispatchEvent(new Event('input', { bubbles: true }));
    }
  },
});
