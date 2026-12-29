/**
 * Settings › System › Services and logs (Kiboto OS, administrators): the services this machine runs, one
 * that stopped first with why and what helps, and the log (services-log.js).
 * Backed by GET /api/system/machine/services and POST /api/system/machine/services/{id}/restart.
 */
import '../../styles/services-lazy.css';
import { api } from '../../api.js';
import { html } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { showConfirmToast, showToast } from '../../toast.js';
import { stateBlock } from '../state-block.js';
import { redraw } from './services-place.js';
import { COLUMNS, PARTS, clock, from, partName, whyOf } from './services-words.js';

await loadTexts('svclog');

const SETTLED = 4000; // a service that starts and falls over again is seen a moment later

const icon = (d) => html`<svg class="svl-ic" viewBox="0 0 24 24" aria-hidden="true"><path d="${d}" /></svg>`;
const LINES = 'M8 6h13M8 12h13M8 18h13M3.5 6h.01M3.5 12h.01M3.5 18h.01';
const WARN = 'M12 3L2 20h20zM12 10v4M12 17h.01';
const CHECK = 'M5 12.5l4.5 4.5L19 7.5';

/** What the page knows besides the services: devices connected, apps running, the name's address. */
const more = { devices: /** @type {number | null} */ (null), apps: /** @type {number | null} */ (null), address: '' };
/** @type {any} what the server last said about the services */
let seen = null;
/** @type {any} services-log.js once the Logs were opened */
let log = null;

/** Whether it runs but was switched off in Settings (the firewall, the security fixes). */
const isOff = (s) => s.state === 'running' && s.on === false;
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
  if (isOff(s)) return part?.off?.() || note;
  if (s.id === 'smbd' && more.devices !== null)
    return `${note} · ${t('svl.devices', '{n, plural, one {# device} other {# devices}} connected', { n: more.devices })}`;
  if (s.id === 'docker' && more.apps !== null)
    return t('svl.apps_run', '{n, plural, one {# app runs} other {# apps run}}', { n: more.apps });
  if (s.id === 'kiboto-name' && more.address) return more.address;
  if (s.id === 'ssh') return t('svl.ssh_on', 'On, from Security');
  return part?.since && s.since ? `${note} · ${t('svl.since', 'since {when}', { when: from(s.since * 1e6) })}` : note;
}

function row(s) {
  const name = partName(s.id, s.unit);
  const state = isOff(s) ? 'off' : s.state;
  const idle = { off: t('svl.off', 'Off'), not_needed: t('svl.not_needed', 'Not needed here') }[state];
  const start = s.state === 'stopped';
  const act = start ? t('svl.start', 'Start') : t('svl.restart', 'Restart');
  // Kiboto itself has its own question and waiting page (restart-page.js)
  const button = s.restartable || s.id === 'kiboto';
  const tone = isBad(s) || start ? 'warn' : state === 'running' || state === 'starting' ? 'ok' : 'off';
  return html`<li class="svl-row" data-svl-row="${s.id}">
    <span class="svl-dot" data-tone="${tone}" aria-hidden="true"></span>
    <span class="svl-words"><strong class="svl-name">${name}</strong><span class="svl-note" data-svl-told="${s.id}">${noteOf(s)}</span></span>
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
    return t(
      'svl.help_port',
      'Another program uses its port, often an app added shortly before. Stop that app, then restart this.'
    );
  if (help === 'full') return t('svl.help_full', 'The system disk is full. Make room on it, then restart this.');
  if (help === 'pool' || s.id === 'kiboto-pools')
    return t('svl.help_pool', 'Check that all its drives are connected. Restarting Kiboto looks for the pool again.');
  return '';
}

/** A unit whose log and description the server keeps to itself, because they may hold what somebody typed: its title,
 *  and what a person can do. null for all others. */
function closedWords(s) {
  if (!s.closed) return null;
  const stopped = (name) => t('svl.has_stopped', '{name} has stopped', { name });
  const [, id, helper] = /^kiboto-vm-(.+?)(-tpm|-fs\d+)?\.service$/.exec(s.id) || [];
  if (id) {
    const name = s.machine || id;
    return {
      title: stopped(
        helper
          ? t('svl.vm_part', 'A helper of the virtual machine {name}', { name })
          : t('svl.vm', 'Virtual machine {name}', { name })
      ),
      // a restart from inside the machine leaves its helpers as they are: they start with its process
      text: helper
        ? t('svl.vm_part_help', 'Turn it off in the Machines app, then start it again.')
        : t('svl.vm_help', 'Start it again in the Machines app.'),
    };
  }
  const hidden = t('svl.closed', 'Kiboto does not show its log, because it can hold what somebody typed. ({unit})', {
    unit: partName(s.id, s.unit),
  });
  if (/^(cron|crond|cronie|fcron|incrond?|atd|anacron)\.service$/.test(s.id))
    return {
      title: stopped(t('svl.jobs', 'The scheduler for commands')),
      text: `${t('svl.jobs_help', 'Restarting the machine usually helps.')} ${hidden}`,
    };
  return {
    title: t('svl.typed', 'A command or sign-in has failed'),
    text: `${t('svl.typed_help', 'Kiboto itself does not need it.')} ${hidden}`,
  };
}

/** One service that stopped or keeps stopping: what is missing, what helps, its last lines. */
export function failedHtml(s) {
  const name = s.description || partName(s.id, s.unit);
  const often = s.state === 'stopping';
  const closed = closedWords(s);
  const title = closed
    ? closed.title
    : often
      ? t('svl.keeps_stopping', '{name} keeps stopping', { name })
      : t('svl.has_stopped', '{name} has stopped', { name });
  const at = s.why?.since || s.changed;
  const when = at ? from(at * 1e6) : '';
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
      <p data-svl-told="failed ${s.id}">${[since, PARTS[s.id]?.lost?.(more), helpOf(s), closed?.text].filter(Boolean).join(' ')}</p>
      ${
        lines.length
          ? html`<pre class="svl-code" aria-label="${t('svl.last_lines', 'Its last error lines')}" tabindex="0">${lines.join('\n')}</pre>`
          : ''
      }
    </div>
    ${
      closed
        ? ''
        : html`<div class="svl-fail-acts">
      <button type="button" class="btn-pill-toggle is-primary" data-svl-log="${s.id}">${t('svl.show_log', 'Show the log')}</button>
      ${
        again
          ? html`<button type="button" class="btn-pill-toggle" data-svl-restart="${pools ? 'kiboto' : s.id}">${pools ? t('svl.restart_kiboto', 'Restart Kiboto') : t('svl.restart', 'Restart')}</button>`
          : ''
      }
    </div>`
    }
  </section>`;
}

/** What is true in one line: all well, or which part does not run or is just starting. */
function quietHtml(all, rest) {
  const [off, soon] = ['stopped', 'starting'].map((state) => all.filter((s) => s.state === state));
  if (!off.length && !soon.length)
    return html`<p class="svl-well">
      ${icon(CHECK)}<span><strong>${t('svl.all_well', 'Everything is running.')}</strong> ${rest}</span>
    </p>`;
  const nameOf = (s) => partName(s.id, s.unit);
  const lines = [];
  if (off.length === 1) lines.push(t('svl.not_running', '{name} is not running.', { name: nameOf(off[0]) }));
  if (off.length > 1)
    lines.push(
      t('svl.not_running_n', '{n, plural, one {# part is} other {# parts are}} not running.', { n: off.length })
    );
  if (soon.length === 1) lines.push(t('svl.is_starting', '{name} is starting.', { name: nameOf(soon[0]) }));
  if (soon.length > 1)
    lines.push(t('svl.starting_n', '{n, plural, one {# part is} other {# parts are}} starting.', { n: soon.length }));
  const lost = off.length === 1 ? PARTS[off[0].id]?.lost?.(more) || '' : '';
  return html`<p class="svl-well">
    <span class="svl-dot" data-tone="${off.length ? 'warn' : 'ok'}" aria-hidden="true"></span>
    <span><strong>${lines.join(' ')}</strong> <span data-svl-told="quiet">${lost}</span> ${rest}</span>
  </p>`;
}

/** The Services view from what the server said. */
export function servicesHtml(data) {
  const all = data.services || [];
  const bad = [...all, ...(data.others || [])].filter(isBad);
  const rest = html`${t('svl.others', '{n, plural, one {# other part is} other {# other parts are}} Debian’s own.', { n: data.others_running || 0 })}
  ${t('svl.others_fail', 'One that fails shows up here too.')}`;
  const quiet = all.some((s) => s.state === 'stopped' || s.state === 'starting');
  const group = ([id, name]) => {
    const mine = all.filter((s) => s.category === id);
    return mine.length
      ? html`<section class="sth-box svl-group" aria-label="${name()}">
          <h3 class="svl-h">${name()}</h3>
          <ul class="svl-rows">${mine.map(row)}</ul>
        </section>`
      : '';
  };
  return html`${bad.map(failedHtml)}${quiet || !bad.length ? quietHtml(all, bad.length ? '' : rest) : ''}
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
  // only where something runs that somebody may use: starting what stands still disturbs nobody
  const state = seen?.services?.find((s) => s.id === id)?.state;
  const question = state === 'running' ? questionFor(id) : null;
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
  const stood = seen?.services?.find((s) => s.id === id)?.state === 'stopped'; // its button says "Start"
  if (button) {
    button.disabled = true;
    button.setAttribute('aria-busy', 'true');
  }
  try {
    await api.post(`/api/system/machine/services/${encodeURIComponent(id)}/restart`);
    showToast(
      stood
        ? t('svl.started', '{name} was started.', { name })
        : t('svl.restarted', '{name} was started again.', { name }),
      'success'
    );
  } catch (err) {
    const why = whyOf(err);
    showToast(
      stood
        ? t('svl.not_started', '{name} did not start: {why}', { name, why })
        : t('svl.not_restarted', '{name} did not start again: {why}', { name, why }),
      'error'
    );
  }
  await readServices(id);
  setTimeout(() => {
    if (document.querySelector('[data-svl-view="services"][aria-pressed="true"]')?.checkVisibility?.()) readServices();
  }, SETTLED);
}

const body = () => /** @type {HTMLElement | null} */ (document.getElementById('svl-body'));

/** Puts what came later into its lines: nothing is drawn anew, so nothing jumps and the keyboard stays. */
function fill() {
  const host = body();
  if (!host || !seen || host.dataset.view !== 'services') return;
  const now = document.createElement('div');
  now.innerHTML = String(servicesHtml(seen));
  for (const el of host.querySelectorAll('[data-svl-told]')) {
    const is = now.querySelector(`[data-svl-told="${CSS.escape(el.getAttribute('data-svl-told') || '')}"]`);
    if (is && is.textContent !== el.textContent) el.textContent = is.textContent;
  }
}

/** The numbers beside the services. Each comes when it comes: an answer of Docker's can take long just when
 *  Docker is what this page is opened for. */
function readMore() {
  const put = (key, value) => {
    more[key] = value;
    fill();
  };
  const count = (key, url, field) =>
    api.get(url).then(
      (d) => put(key, d && Number.isFinite(d[field]) && d.available !== false ? d[field] : null),
      () => put(key, null) // no number is better than a wrong one
    );
  count('devices', '/api/samba/sessions', 'session_count');
  count('apps', '/api/docker/summary', 'running');
  api.get('/api/system/machine').then(
    (d) => put('address', d?.network_name || ''),
    () => {}
  );
}

/** Reads how the services are and draws them; `focus`: the service whose button had the focus. */
async function readServices(focus = '') {
  const host = body();
  if (!host || host.dataset.view !== 'services') return;
  readMore();
  try {
    seen = await api.get('/api/system/machine/services');
  } catch (err) {
    if (host.dataset.view !== 'services') return;
    const text = t('svl.read_failed', 'Couldn’t look at the services: {why}', { why: whyOf(err) });
    host.replaceChildren(stateBlock('failed', { text, retry: () => readServices() }));
    return;
  }
  if (host.dataset.view !== 'services') return; // the Logs were opened meanwhile
  redraw(host, () => {
    host.innerHTML = String(servicesHtml(seen));
  });
  // the button was off while the service started, and lost the keyboard with that
  const gone = !document.activeElement || document.activeElement === document.body || document.activeElement === host;
  if (focus && gone) /** @type {HTMLElement | null} */ (host.querySelector(`[data-svl-restart="${focus}"]`))?.focus();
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
  log = await import('./services-log.js');
  if (host.dataset.view !== 'logs') return;
  await log.renderLog(host, { service, services: seen, toService: showServices });
}

function mark(view) {
  const host = body();
  log?.closeLine(false); // a line that is open belongs to the list that goes
  if (host) host.dataset.view = view;
  document.querySelectorAll('[data-svl-view]').forEach((b) => {
    b.setAttribute('aria-pressed', String(/** @type {HTMLElement} */ (b).dataset.svlView === view));
  });
  const line = document.getElementById('svl-line');
  if (line)
    line.textContent =
      view === 'logs'
        ? t('svl.line_logs', 'What Kiboto’s parts, the core and whatever has failed wrote down, newest first.')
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
