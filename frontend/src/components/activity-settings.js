/**
 * Settings → Security, for administrators: a copy of the activity on a syslog server (off by
 * default; RFC 5424 over UDP, TCP or TLS) and the kinds of activity that send an alert through the
 * notification channels (off by default). /api/activity/settings, /api/activity/syslog and
 * /api/activity/alerts; each save is in the change record itself.
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { formatDateTime } from '../format.js';
import { html } from '../html.js';
import { showToast } from '../toast.js';
import { CATEGORIES, categoryLabel } from './activity-rows.js';

export function alertLabel(kind) {
  const words = {
    signin_failed_outside: t('alert.activity.signin_failed_outside', 'A sign-in from outside the home network failed'),
    settings_by_non_admin: t(
      'alert.activity.settings_by_non_admin',
      'Settings were changed by someone who is not an administrator'
    ),
    block_added: t('alert.activity.block_added', 'An address was blocked'),
    token_change: t('alert.activity.token_change', 'A change was made with an API token'),
  };
  return words[kind] || kind;
}

/** What went wrong sending, in words (OS9-UI-23f): the system's own error text is English and
 *  technical, so the server sends its kind (syslog_forward.error_kind). */
export function syslogWhy(kind) {
  const words = {
    certificate: t('actlog.syslog_why.certificate', "its certificate isn't trusted"),
    tls: t('actlog.syslog_why.tls', 'the encrypted connection failed'),
    no_host: t('actlog.syslog_why.no_host', 'no server by that name was found'),
    refused: t('actlog.syslog_why.refused', 'it refused the connection (check the port)'),
    timeout: t('actlog.syslog_why.timeout', "it didn't answer in time"),
    unreachable: t('actlog.syslog_why.unreachable', "its network can't be reached from this NAS"),
    dropped: t('actlog.syslog_why.dropped', 'it closed the connection'),
  };
  return words[kind] || t('actlog.syslog_why.failed', 'the connection failed');
}

/** How sending goes, in one line. */
export function syslogStatus(st) {
  const s = st?.syslog?.status || {};
  if (!st?.syslog?.enabled) return { text: t('actlog.syslog_off', 'Off. Nothing leaves this NAS.'), bad: false };
  if (s.last_error)
    return {
      text: t('actlog.syslog_error', "Couldn't reach the server: {error}. Kiboto tries again; waiting to go: {n}.", {
        error: syslogWhy(s.last_error_kind),
        n: s.queued || 0,
      }),
      bad: true,
    };
  return {
    text: t('actlog.syslog_ok', 'Sent: {n}; the last at {when}.', {
      n: s.sent || 0,
      when: s.last_ok_at ? formatDateTime(s.last_ok_at) : '—',
    }),
    bad: false,
  };
}

/** What did not get recorded or sent, one plain line each; empty when nothing is missing. */
export function lossLines(st) {
  const lines = [];
  const add = (count, key, en) => count > 0 && lines.push(t(key, en, { count }));
  add(
    st?.record?.lost,
    'actlog.loss_record',
    "{count, plural, one {# change wasn't} other {# changes weren't}} recorded: more came at once than could be written, or the database couldn't be written."
  );
  add(
    st?.record?.dropped_early,
    'actlog.loss_record_full',
    '{count, plural, one {The oldest change was} other {The # oldest changes were}} deleted early: the change record was full.'
  );
  add(
    st?.files?.not_recorded,
    'actlog.loss_files',
    "{count, plural, one {# file change over SMB or WebDAV wasn't} other {# file changes over SMB or WebDAV weren't}} recorded: more came at once than could be written."
  );
  add(
    st?.files?.dropped_early,
    'actlog.loss_files_full',
    '{count, plural, one {The oldest file entry was} other {The # oldest file entries were}} deleted early: File activity was full.'
  );
  add(
    st?.syslog?.status?.dropped,
    'actlog.loss_syslog',
    "{count, plural, one {# entry didn't} other {# entries didn't}} reach the syslog server: it was away for too long."
  );
  return lines;
}

function lossBox(st) {
  const lines = lossLines(st);
  if (!lines.length) return '';
  return html`<div class="actlog-losses kb-box" role="status">
    <div class="kb-title">${t('actlog.loss_title', 'Missing entries')}</div>
    <ul>${lines.map((line) => html`<li>${line}</li>`)}</ul>
  </div>`;
}

/** The form's values as the API takes them. */
export function readSyslogForm(form) {
  const v = (name) => /** @type {HTMLInputElement} */ (form.querySelector(`[name="${name}"]`));
  return {
    enabled: v('enabled').checked,
    host: v('host').value.trim(),
    port: Number(v('port').value) || 514,
    transport: v('transport').value === 'tcp' ? 'tcp' : 'udp',
    tls: v('transport').value === 'tcp' && v('tls').checked,
    verify: v('verify').checked,
    categories: [...form.querySelectorAll('[name="cat"]:checked')].map(
      (c) => /** @type {HTMLInputElement} */ (c).value
    ),
  };
}

function syslogForm(st) {
  const cfg = st.syslog;
  return html`
    <form class="actlog-syslog" novalidate>
      <div class="kb-title">${t('actlog.syslog_title', 'Copy to a syslog server')}</div>
      <p class="kb-sub">${t('actlog.syslog_desc', 'A copy on another machine (a router, a Raspberry Pi, a log server) that nobody on this NAS can change afterwards. Off by default.')}</p>
      <label class="actlog-checks"><input type="checkbox" name="enabled" ${cfg.enabled ? 'checked' : ''}> ${t('actlog.syslog_on', 'Send a copy of the activity')}</label>
      <div class="actlog-syslog-grid">
        <label>${t('actlog.syslog_host', 'Server')}<input class="tz-select-input" name="host" autocomplete="off" spellcheck="false" value="${cfg.host || ''}" placeholder="${t('actlog.syslog_host_hint', 'logs.home.arpa or 192.168.1.20')}"></label>
        <label>${t('actlog.syslog_port', 'Port')}<input class="tz-select-input" name="port" type="number" min="1" max="65535" value="${cfg.port || 514}"></label>
        <label>${t('actlog.syslog_transport', 'How')}<select class="tz-select-input" name="transport">
          <option value="udp" ${cfg.transport === 'udp' ? 'selected' : ''}>UDP</option>
          <option value="tcp" ${cfg.transport === 'tcp' ? 'selected' : ''}>TCP</option>
        </select></label>
      </div>
      <div class="actlog-checks">
        <label><input type="checkbox" name="tls" ${cfg.tls ? 'checked' : ''}> ${t('actlog.syslog_tls', 'Encrypt it (TLS, over TCP)')}</label>
        <label><input type="checkbox" name="verify" ${cfg.verify !== false ? 'checked' : ''}> ${t('actlog.syslog_verify', "Check the server's certificate")}</label>
      </div>
      <div class="actlog-sub">${t('actlog.syslog_what', 'What to send')}</div>
      <div class="actlog-checks">
        ${CATEGORIES.map(
          (c) =>
            html`<label><input type="checkbox" name="cat" value="${c}" ${(cfg.categories || []).includes(c) ? 'checked' : ''}> ${categoryLabel(c)}</label>`
        )}
      </div>
      <p class="actlog-status" role="status"></p>
      <div class="actlog-actions">
        <button type="submit" class="btn-pill-toggle">${t('common.save', 'Save')}</button>
        <button type="button" class="btn-pill-toggle" data-act="test">${t('actlog.syslog_test', 'Send a test entry')}</button>
      </div>
    </form>`;
}

function alertsForm(st) {
  return html`
    <form class="actlog-alerts">
      <div class="kb-title">${t('actlog.alerts_title', 'Alerts about activity')}</div>
      <p class="kb-sub">${t('actlog.alerts_desc', 'Chosen kinds of activity send an alert through your notification channels. A sign-in from a new device always does.')}</p>
      <div class="actlog-checks">
        ${(st.alert_kinds || []).map(
          (k) =>
            html`<label><input type="checkbox" name="${k}" ${st.alerts?.[k] ? 'checked' : ''}> ${alertLabel(k)}</label>`
        )}
      </div>
      <div class="actlog-actions"><button type="submit" class="btn-pill-toggle">${t('common.save', 'Save')}</button></div>
    </form>`;
}

/** @param {HTMLElement | null} host */
export async function renderActivitySettings(host = document.getElementById('activity-settings-mount')) {
  if (!host) return null;
  let st;
  try {
    st = await api.get('/api/activity/settings');
  } catch {
    host.hidden = true; // administrators only
    return null;
  }
  host.hidden = false;
  host.classList.add('actlog');
  host.innerHTML = html`${lossBox(st)}${syslogForm(st)}${alertsForm(st)}`;
  const form = /** @type {HTMLFormElement} */ (host.querySelector('.actlog-syslog'));
  const status = /** @type {HTMLElement} */ (form.querySelector('.actlog-status'));
  const show = (s) => {
    const line = syslogStatus(s);
    status.textContent = line.text;
    status.classList.toggle('is-crit', line.bad);
  };
  show(st);
  form.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    try {
      st = await api.put('/api/activity/syslog', readSyslogForm(form));
      show(st);
      showToast(t('actlog.syslog_saved', 'Syslog settings saved'), 'success');
    } catch (err) {
      status.textContent = err?.message || '';
      status.classList.add('is-crit');
    }
  });
  form.querySelector('[data-act="test"]')?.addEventListener('click', async () => {
    status.textContent = t('actlog.syslog_testing', 'Sending…');
    status.classList.remove('is-crit');
    try {
      const res = await api.post('/api/activity/syslog/test', readSyslogForm(form));
      status.textContent = res.ok
        ? t('actlog.syslog_test_ok', 'The test entry went out. Look for it on the server.')
        : t('actlog.syslog_test_failed', "The test entry didn't go out: {error}", { error: syslogWhy(res.error_kind) });
      status.classList.toggle('is-crit', !res.ok);
    } catch (err) {
      status.textContent = err?.message || '';
      status.classList.add('is-crit');
    }
  });
  const alerts = /** @type {HTMLFormElement} */ (host.querySelector('.actlog-alerts'));
  alerts.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const chosen = {};
    for (const k of st.alert_kinds || [])
      chosen[k] = /** @type {HTMLInputElement} */ (alerts.querySelector(`[name="${k}"]`))?.checked || false;
    try {
      st = await api.put('/api/activity/alerts', { alerts: chosen });
      showToast(t('actlog.alerts_saved', 'Activity alerts saved'), 'success');
    } catch (err) {
      showToast(t('actlog.save_failed', "Couldn't save: {error}", { error: err?.message || '' }), 'error');
    }
  });
  return { form, alerts };
}
