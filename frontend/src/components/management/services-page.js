/**
 * Settings › System › Services and logs (Kiboto OS, administrators): the services this machine runs, one
 * that stopped first with why and what helps, and the system's log (services-log.js).
 * Backed by GET /api/system/machine/services and POST /api/system/machine/services/{id}/restart.
 */
import '../../styles/services-lazy.css';
import { api } from '../../api.js';
import { html } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { showConfirmToast, showToast } from '../../toast.js';
import { stateBlock } from '../state-block.js';
import { COLUMNS, PARTS, clock, moment, partName, whyOf } from './services-words.js';

await loadTexts('svclog');

const SETTLED = 4000; // a service that starts and falls over again is seen a moment later

const icon = (d) => html`<svg class="svl-ic" viewBox="0 0 24 24" aria-hidden="true"><path d="${d}" /></svg>`;
const LINES = 'M8 6h13M8 12h13M8 18h13M3.5 6h.01M3.5 12h.01M3.5 18h.01';
const WARN = 'M12 3L2 20h20zM12 10v4M12 17h.01';
const CHECK = 'M5 12.5l4.5 4.5L19 7.5';

/** What the page knows besides the services: devices connected, apps running, the name's address. */
let more = { devices: /** @type {number | null} */ (null), apps: /** @type {number | null} */ (null), address: '' };
/** @type {any} what the server last said about the services */
let seen = null;

const isBad = (s) => s.state === 'failed' || s.state === 'stopping';

/** The line under a service's name. */
export function noteOf(s) {
  const part = PARTS[s.id];
  const note = part?.note() || s.label;
  if (s.state === 'starting') return t('svl.starting', 'Is starting');
  if (s.state === 'stopped') return t('svl.stopped', 'Is not running');
  if (s.state === 'stopping') return t('svl.stopping_since', 'Keeps stopping');
  if (s.state === 'failed') return t('svl.has_failed', 'Has stopped with an error');
  if (s.state !== 'running') return note;
  if (s.id === 'smbd' && more.devices !== null)
    return `${note} · ${t('svl.devices', '{n, plural, one {# device} other {# devices}} connected', { n: more.devices })}`;
  if (s.id === 'docker' && more.apps !== null)
    return t('svl.apps_run', '{n, plural, one {# app runs} other {# apps run}}', { n: more.apps });
  if (s.id === 'kiboto-name' && more.address) return more.address;
  if (s.id === 'ssh') return t('svl.ssh_on', 'On, from Security');
  return part?.since && s.since ? `${note} · ${t('svl.since', 'since {when}', { when: moment(s.since * 1e6) })}` : note;
}

function row(s) {
  const name = partName(s.id, s.unit);
  const idle = { off: t('svl.off', 'Off'), not_needed: t('svl.not_needed', 'Not needed here') }[s.state];
  const start = s.state === 'stopped';
  const act = start ? t('svl.start', 'Start') : t('svl.restart', 'Restart');
  // Kiboto itself has its own question and waiting page (restart-page.js)
  const button = s.restartable || s.id === 'kiboto';
  const tone = isBad(s) || start ? 'warn' : s.state === 'running' || s.state === 'starting' ? 'ok' : 'off';
  return html`<li class="svl-row" data-svl-row="${s.id}">
    <span class="svl-dot" data-tone="${tone}" aria-hidden="true"></span>
    <span class="svl-words"><strong class="svl-name">${name}</strong><span class="svl-note">${noteOf(s)}</span></span>
    ${idle ? html`<span class="svl-idle">${idle}</span>` : ''}
    ${
      button
        ? html`<button type="button" class="btn-pill-toggle is-small svl-act" data-svl-restart="${s.id}" aria-label="${act}: ${name}">${act}</button>`
        : ''
    }
    <button type="button" class="svl-icon" data-svl-log="${s.id}" title="${t('svl.show_log', 'Show the log')}" aria-label="${t('svl.log_of', 'Log: {name}', { name })}">${icon(LINES)}</button>
  </li>`;
}

/** What helps, where the error's words make it certain; '' otherwise: no guess. */
function helpOf(s) {
  const help = s.why?.help;
  if (help === 'port')
    return s.state === 'stopping'
      ? t(
          'svl.help_port_itself',
          'Another program uses its port, often an app added shortly before. Stop that app: this then comes back by itself.'
        )
      : t(
          'svl.help_port',
          'Another program uses its port, often an app added shortly before. Stop that app, then restart this.'
        );
  if (help === 'full') return t('svl.help_full', 'The system disk is full. Make room on it, then restart this.');
  if (help === 'pool' || s.id === 'kiboto-pools')
    return t('svl.help_pool', 'Check that all its drives are connected. Restarting Kiboto looks for the pool again.');
  return '';
}

/** One service that stopped or keeps stopping: what is missing, what helps, its last lines. */
export function failedHtml(s) {
  const name = s.description || partName(s.id, s.unit);
  const often = s.state === 'stopping';
  const title = often
    ? t('svl.keeps_stopping', '{name} keeps stopping', { name })
    : t('svl.has_stopped', '{name} has stopped', { name });
  const at = s.why?.since || s.changed;
  const when = at ? moment(at * 1e6) : '';
  let since = '';
  if (when && often && s.restarts)
    since = t('svl.since_again', 'Since {when}, started again {n, plural, one {# time} other {# times}}.', {
      when,
      n: s.restarts,
    });
  else if (when) since = t('svl.since_only', 'Since {when}.', { when });
  const lines = (s.why?.lines || []).map((l) => `${clock(l.at)}  ${l.text}`);
  const pools = s.id === 'kiboto-pools';
  const again = s.restartable || pools;
  return html`<section class="svl-fail" aria-label="${title}" data-svl-failed="${s.id}">
    ${icon(WARN)}
    <div class="svl-fail-words">
      <h3 class="svl-fail-title">${title}</h3>
      <p>${[since, PARTS[s.id]?.lost?.(more), helpOf(s)].filter(Boolean).join(' ')}</p>
      ${
        lines.length
          ? html`<pre class="svl-code" aria-label="${t('svl.last_lines', 'Its last error lines')}" tabindex="0">${lines.join('\n')}</pre>`
          : ''
      }
    </div>
    <div class="svl-fail-acts">
      <button type="button" class="btn-pill-toggle is-primary" data-svl-log="${s.id}">${t('svl.show_log', 'Show the log')}</button>
      ${
        again
          ? html`<button type="button" class="btn-pill-toggle" data-svl-restart="${pools ? 'kiboto' : s.id}">${pools ? t('svl.restart_kiboto', 'Restart Kiboto') : t('svl.restart', 'Restart')}</button>`
          : ''
      }
    </div>
  </section>`;
}

/** The Services view from what the server said. */
export function servicesHtml(data) {
  const all = data.services || [];
  const bad = [...all, ...(data.others || [])].filter(isBad);
  const rest = html`${t('svl.others', '{n, plural, one {# other part is} other {# other parts are}} Debian’s own.', { n: data.others_running || 0 })}
  ${t('svl.others_fail', 'One that fails shows up here too.')}`;
  const well = html`<p class="svl-well">
    ${icon(CHECK)}<span><strong>${t('svl.all_well', 'Everything is running.')}</strong> ${rest}</span>
  </p>`;
  const group = ([id, name]) => {
    const mine = all.filter((s) => s.category === id);
    return mine.length
      ? html`<section class="sth-box svl-group" aria-label="${name()}">
          <h3 class="svl-h">${name()}</h3>
          <ul class="svl-rows">${mine.map(row)}</ul>
        </section>`
      : '';
  };
  return html`${bad.length ? bad.map(failedHtml) : well}
    <div class="svl-cols">${COLUMNS.map((c) => html`<div class="svl-col">${c.map(group)}</div>`)}</div>
    ${bad.length ? html`<p class="svl-note">${rest}</p>` : ''}`;
}

/** What to ask before a service starts again; null where nobody notices it. */
export function questionFor(id) {
  if (id === 'smbd')
    return {
      title: t('svl.ask_smbd', 'Restart shared folders for Windows and Mac?'),
      msg: [
        more.devices
          ? t(
              'svl.ask_smbd_who',
              '{n, plural, one {# device is connected now. Its folders close} other {# devices are connected now. Their folders close}} for a moment, and the computers connect again by themselves.',
              { n: more.devices }
            )
          : t('svl.ask_smbd_none', 'Open folders close for a moment, and the computers connect again by themselves.'),
        t('svl.ask_smbd_copy', 'A file that is being copied breaks off with an error and has to be copied again.'),
      ],
    };
  if (id === 'nfs-server')
    return {
      title: t('svl.ask_nfs', 'Restart shared folders for Linux?'),
      msg: [t('svl.ask_nfs_msg', 'Computers that use them wait, for up to a minute and a half, and then go on.')],
    };
  if (id === 'docker')
    return {
      title: t('svl.ask_docker', 'Restart Docker?'),
      msg: [
        t('svl.ask_docker_msg', 'Your apps keep running. For a few seconds Kiboto can’t start, stop or show them.'),
      ],
    };
  if (id === 'kiboto-screen')
    return {
      title: t('svl.ask_screen', 'Restart the machine’s own screen?'),
      msg: [t('svl.ask_screen_msg', 'A connected monitor goes dark for a moment. Everything else keeps running.')],
    };
  return null;
}

async function restart(id, button) {
  if (id === 'kiboto') {
    const { askPower } = await import('../restart-page.js');
    await askPower('kiboto');
    return;
  }
  const question = questionFor(id);
  if (!question) {
    await startAgain(id, button);
    return;
  }
  showConfirmToast(
    question.title,
    String(html`<div class="svl-ask">${question.msg.map((m) => html`<p>${m}</p>`)}</div>`),
    () => startAgain(id, button),
    undefined,
    { allowHtml: true, destructive: false, okText: t('svl.restart', 'Restart') }
  );
}

async function startAgain(id, button) {
  const name = partName(id);
  if (button) {
    button.disabled = true;
    button.setAttribute('aria-busy', 'true');
  }
  try {
    await api.post(`/api/system/machine/services/${encodeURIComponent(id)}/restart`);
    showToast(t('svl.restarted', '{name} was started again.', { name }), 'success');
  } catch (err) {
    showToast(t('svl.not_restarted', '{name} did not start again: {why}', { name, why: whyOf(err) }), 'error');
  }
  await readServices(id);
  setTimeout(() => {
    if (document.querySelector('[data-svl-view="services"][aria-pressed="true"]')?.checkVisibility?.()) readServices();
  }, SETTLED);
}

const body = () => /** @type {HTMLElement | null} */ (document.getElementById('svl-body'));

/** Reads how the services are and draws them; `focus`: the service whose button had the focus. */
async function readServices(focus = '') {
  const host = body();
  if (!host || host.dataset.view !== 'services') return;
  const count = (url, key) =>
    api.get(url).then(
      (d) => (d && Number.isFinite(d[key]) && d.available !== false ? d[key] : null),
      () => null // no number is better than a wrong one
    );
  try {
    const [data, devices, apps, machine] = await Promise.all([
      api.get('/api/system/machine/services'),
      count('/api/samba/sessions', 'session_count'),
      count('/api/docker/summary', 'running'),
      api.get('/api/system/machine').catch(() => null),
    ]);
    seen = data;
    more = { devices, apps, address: machine?.network_name || '' };
  } catch (err) {
    if (host.dataset.view !== 'services') return;
    const text = t('svl.read_failed', 'Couldn’t look at the services: {why}', { why: whyOf(err) });
    host.replaceChildren(stateBlock('failed', { text, retry: () => readServices() }));
    return;
  }
  if (host.dataset.view !== 'services') return; // the Logs were opened meanwhile
  host.innerHTML = String(servicesHtml(seen));
  if (focus) /** @type {HTMLElement | null} */ (host.querySelector(`[data-svl-restart="${focus}"]`))?.focus();
}

/** Shows the Services view, with one service marked when a line of the log led here. */
async function showServices(id = '') {
  const host = body();
  if (!host) return;
  mark('services');
  if (seen) host.innerHTML = String(servicesHtml(seen));
  else host.replaceChildren(stateBlock('loading'));
  await readServices();
  const at = id && /** @type {HTMLElement | null} */ (host.querySelector(`[data-svl-row="${CSS.escape(id)}"]`));
  if (!at) return;
  at.classList.add('is-here');
  at.scrollIntoView?.({ block: 'center' });
  /** @type {HTMLElement | null} */ (at.querySelector('button'))?.focus();
}

/** Shows the Logs view, of one service or of everything. */
async function showLogs(service) {
  const host = body();
  if (!host) return;
  mark('logs');
  host.replaceChildren(stateBlock('loading'));
  const log = await import('./services-log.js');
  if (host.dataset.view !== 'logs') return;
  await log.renderLog(host, { service, services: seen, toService: showServices });
}

function mark(view) {
  const host = body();
  if (host) host.dataset.view = view;
  document.querySelectorAll('[data-svl-view]').forEach((b) => {
    b.setAttribute('aria-pressed', String(/** @type {HTMLElement} */ (b).dataset.svlView === view));
  });
  const line = document.getElementById('svl-line');
  if (line)
    line.textContent =
      view === 'logs'
        ? t('svl.line_logs', 'What this machine wrote down, newest first.')
        : t('svl.line_services', 'The parts Kiboto is made of. Normally you never need this page.');
}

const head = () => html`<header class="sth-head">
    <div class="sth-head-text">
      <button type="button" class="sth-crumb" data-svl-home>${t('mgmt.title', 'Settings')}</button>
      <h2 class="sth-title">${t('setb.page_svclog', 'Services and logs')}</h2>
      <p class="sth-line" id="svl-line"></p>
    </div>
    <div class="svl-seg" role="group" aria-label="${t('svl.what', 'What to show')}">
      <button type="button" class="svl-seg-b" data-svl-view="services" aria-pressed="true">${t('svl.services', 'Services')}</button>
      <button type="button" class="svl-seg-b" data-svl-view="logs" aria-pressed="false">${t('svl.logs', 'Logs')}</button>
    </div>
  </header>
  <div id="svl-body" class="svl-body" data-view="services"></div>`;

/**
 * Draws the page into its mount: the Services view, read anew each time it opens.
 * @param {HTMLElement | null} [mount]
 */
export async function renderServicesPage(mount = document.getElementById('services-logs-mount')) {
  if (!mount) return null;
  mount.innerHTML = String(head());
  mount.hidden = false;
  if (!mount.dataset.svlWired) {
    mount.dataset.svlWired = '1';
    mount.addEventListener('click', (e) => {
      const btn = /** @type {HTMLButtonElement | null} */ (/** @type {Element} */ (e.target).closest('button'));
      if (!btn) return;
      const { svlView, svlLog, svlRestart } = btn.dataset;
      if (btn.hasAttribute('data-svl-home')) /** @type {any} */ (window).openManagementSection?.('settings/overview');
      else if (svlView === 'services') showServices();
      else if (svlView === 'logs') showLogs('');
      else if (svlLog) showLogs(svlLog);
      else if (svlRestart) restart(svlRestart, btn);
    });
  }
  await showServices();
  return mount;
}
