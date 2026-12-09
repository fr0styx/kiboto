/**
 * Activity → Settings, the one place for Activity's settings ("no setting in two places"): For me
 * (the view it opens on, how times read, an e-mail on a new sign-in; the person's own, on every
 * device) above Household (what is recorded, file changes per shared folder, who sees the
 * household's activity, keep times, alerts to the administrators and a copy on a syslog server).
 * Everyone reads For me; the household part is drawn for those who may read the household's
 * activity and changed only by administrators (system:config), or by who manages shared folders
 * for the per-folder switches (shares:manage), as the routes check. /api/activity/options,
 * /api/activity/settings, /api/activity/syslog, /api/activity/alerts and
 * /api/storage/shares/{name}/activity; each save is in the change record itself.
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { formatDateTime } from '../format.js';
import { html } from '../html.js';
import { showToast } from '../toast.js';
import { CATEGORIES, categoryLabel, isAdmin } from './activity-rows.js';
import { maySeeActivity } from './activity-log.js';
import { isKid, myPrefs, roleName, saveMyPrefs } from './my-activity.js';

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

/** May this account turn file recording on or off per shared folder (shares:manage)? */
export function mayManageShares(user = /** @type {any} */ (globalThis).kibotoUser) {
  const scopes = (user && (user.scopes || user.user?.scopes)) || [];
  return ['*', 'shares:*', 'shares:manage'].some((s) => scopes.includes(s));
}

const radio = (name, value, chosen, label) =>
  html`<label class="actset-choice"><input type="radio" name="${name}" value="${value}" ${value === chosen ? 'checked' : ''}> <span>${label}</span></label>`;

/** For me: the person's own Activity settings. */
export function forMeHtml(prefs, household) {
  return html`<section class="actset-sec" aria-labelledby="actset-me-h">
    <h3 class="actset-h" id="actset-me-h">${t('actv.for_me', 'For me')}</h3>
    <p class="kb-sub">${t('actv.for_me_sub', 'Only your account. Follows you to every device.')}</p>
    ${
      household
        ? html`<fieldset class="actset-row"><legend>${t('actv.open_on', 'Open Activity on')}</legend>
            ${radio('open', 'mine', prefs.open, t('account.my_activity', 'My activity'))}${radio('open', 'household', prefs.open, t('actv.household', 'Household'))}</fieldset>`
        : ''
    }
    <fieldset class="actset-row"><legend>${t('actv.times_as', 'Show times as')}</legend>
      ${radio('times', 'friendly', prefs.times, t('actv.times_friendly', 'Friendly: "2 h ago" for today'))}${radio('times', 'exact', prefs.times, t('actv.times_exact', 'Exact'))}</fieldset>
    <label class="kb-toggle actset-row"><input type="checkbox" role="switch" name="mail_new_device" ${prefs.mail_new_device ? 'checked' : ''}> <span>${t('actv.mail_me', 'Email me too when my account signs in on a new device. The bell always tells you.')}</span></label>
  </section>`;
}

const lock = (label, note, word) =>
  html`<li class="actset-line"><span><b>${label}</b>${note ? html`<small>${note}</small>` : ''}</span><span class="actset-lock">${word}</span></li>`;

/** What is recorded: the fixed lines, and the System events switch. */
export function recordedHtml(st, canChange) {
  const always = t('actv.always', 'Always');
  const off = canChange
    ? ''
    : html` disabled title="${t('actv.admins_only', 'Only administrators can change this.')}" data-i18n-title="actv.admins_only"`;
  return html`<section class="actset-sec" aria-labelledby="actset-rec-h">
    <h3 class="actset-h" id="actset-rec-h">${t('actv.recorded', 'What is recorded')}</h3>
    <ul class="actset-lines">
      ${lock(t('actv.rec_signins', 'Sign-ins and security'), t('actv.rec_signins_n', 'Wrong passwords, new devices, blocks.'), always)}
      ${lock(t('actv.rec_settings', 'Every change made through Kiboto'), t('actv.rec_settings_n', 'Who changed what, in plain words: settings, apps, sharing.'), always)}
      ${lock(t('actv.rec_homes', 'Private home folders'), t('actv.rec_homes_n', 'Never recorded, by anyone.'), t('actv.never', 'Never'))}
    </ul>
    <label class="kb-toggle actset-row"><input type="checkbox" role="switch" name="show_system" ${st.show_system ? 'checked' : ''}${off}> <span>${t('actv.show_system', 'Show system events (backups, updates, restarts) in the household list. Off keeps the list about people; the System kind always shows them.')}</span></label>
  </section>`;
}

const SIGNIN_WORDS = {
  90: ['actv.keep_90', '90 days'],
  365: ['actv.keep_365', '1 year'],
  730: ['actv.keep_730', '2 years'],
  0: ['actv.keep_0', 'Until deleted'],
};

/** Keep history for: two lists (owner's answer: chosen from a list, 1 year / 90 days by default). */
export function keepHtml(st, canChange) {
  const off = canChange
    ? ''
    : html` disabled title="${t('actv.admins_only', 'Only administrators can change this.')}" data-i18n-title="actv.admins_only"`;
  const opt = (v, chosen, words) => html`<option value="${v}" ${v === chosen ? 'selected' : ''}>${words}</option>`;
  return html`<section class="actset-sec" aria-labelledby="actset-keep-h">
    <h3 class="actset-h" id="actset-keep-h">${t('actv.keep_for', 'Keep history for')}</h3>
    <label class="actset-field">${t('actv.keep_signins', 'Sign-ins and changes')}
      <select class="tz-select-input" name="signins"${off}>${(st.choices?.signins || []).map((v) => opt(v, st.retention?.signins, t(SIGNIN_WORDS[v]?.[0] || '', SIGNIN_WORDS[v]?.[1] || String(v))))}</select></label>
    <label class="actset-field">${t('actv.keep_files', 'File changes and system events')}
      <select class="tz-select-input" name="files"${off}>${(st.choices?.files || []).map((v) => opt(v, st.retention?.files, t('actlog.days', '{n, plural, one {# day} other {# days}}', { n: v })))}</select></label>
    <p class="kb-sub">${t('actv.keep_where', 'Kept on the system disk, so hard drives can sleep. Older entries are removed by themselves.')}</p>
  </section>`;
}

/** Who sees the household's activity, from the roles that read it today. */
export function whoSeesHtml(readers) {
  return html`<section class="actset-sec" aria-labelledby="actset-who-h">
    <h3 class="actset-h" id="actset-who-h">${t('actv.who_sees_household', "Who sees the household's activity")}</h3>
    <ul class="actset-lines">${(readers || []).map((r) =>
      r.files_only
        ? lock(
            roleName(r),
            t('actv.files_only_note', 'File changes in shared folders only, not sign-ins or addresses.'),
            t('actv.files_only', 'Files only')
          )
        : lock(roleName(r), '', t('actv.always', 'Always'))
    )}</ul>
    <p class="kb-sub">${t('actv.everyone_own', 'Everyone always sees their own activity. Nobody can edit or delete the household record.')}</p>
  </section>`;
}

/** File changes per shared folder: one switch each (off until turned on). */
export function foldersHtml(rows, canChange) {
  const off = canChange
    ? ''
    : html` disabled title="${t('actv.shares_only', 'Only someone who manages shared folders can change this.')}" data-i18n-title="actv.shares_only"`;
  return html`<section class="actset-sec" aria-labelledby="actset-fold-h">
    <h3 class="actset-h" id="actset-fold-h">${t('actv.per_folder', 'File changes, per shared folder')}</h3>
    <p class="kb-sub">${t('actv.per_folder_sub', 'Off until you turn it on. Covers the network share, WebDAV and SFTP as well as Files.')}</p>
    <ul class="actset-lines">
      ${rows.map((r) =>
        r.private
          ? lock(r.name, t('actv.private_folder', 'Private to each person'), t('actv.never', 'Never'))
          : html`<li class="actset-line"><label class="kb-toggle"><input type="checkbox" role="switch" data-share="${r.name}" ${r.on ? 'checked' : ''}${off}> <span><b>${r.name}</b><small>${r.on ? (r.reads ? t('actv.rec_reads', 'Changes and openings') : t('actv.rec_changes', 'Changes')) : t('actv.rec_off', 'Off')}</small></span></label>${canChange ? html`<button type="button" class="btn-pill-toggle" data-share-more="${r.name}">${t('actv.more', 'More…')}</button>` : ''}</li>`
      )}
    </ul>
    <p class="kb-sub">${t('actv.reads_note', 'Opening and reading files is not recorded unless you tick it on a folder (More…). It makes the history much bigger.')}</p>
  </section>`;
}

async function shareRows() {
  const res = await api.get('/api/storage/shares');
  const names = ((res && res.shares) || []).map((s) => s.name).filter(Boolean);
  const rows = await Promise.all(
    names.map((n) =>
      api
        .get(`/api/storage/shares/${encodeURIComponent(n)}/activity`)
        .then((st) => ({ ...st, name: n }))
        .catch(() => null)
    )
  );
  return rows.filter(Boolean);
}

/**
 * Activity → Settings: For me above Household.
 * @param {HTMLElement | null} host
 */
export async function renderActivitySettingsPage(host) {
  if (!host) return null;
  const household = maySeeActivity() && !isKid();
  const admin = isAdmin();
  host.classList.add('actlog', 'actset');
  host.innerHTML = html`<div class="actset-me">${forMeHtml(myPrefs(), household)}</div>
    ${
      household
        ? html`<div class="actset-home">
            <h3 class="actset-title">${t('actv.household', 'Household')}</h3>
            <p class="kb-sub">${t('actv.household_sub', 'Applies to everyone. Only administrators can change these.')}</p>
            <div class="actset-opts" aria-busy="true"></div>
            <div class="actset-folders"></div>
            <div class="actset-admin" id="actset-admin"></div>
          </div>`
        : ''
    }`;
  host.querySelector('.actset-me')?.addEventListener('change', (ev) => {
    const el = /** @type {HTMLInputElement} */ (ev.target);
    const change = el.name === 'mail_new_device' ? { mail_new_device: el.checked } : { [el.name]: el.value };
    saveMyPrefs(change)
      .then(() => showToast(t('actv.saved', 'Saved'), 'success'))
      .catch((err) =>
        showToast(t('actlog.save_failed', "Couldn't save: {error}", { error: err?.message || '' }), 'error')
      );
  });
  if (!household) return { household };
  const opts = /** @type {HTMLElement} */ (host.querySelector('.actset-opts'));
  try {
    const st = await api.get('/api/activity/options');
    opts.innerHTML = html`${recordedHtml(st, admin)}${keepHtml(st, admin)}${whoSeesHtml(st.readers)}`;
  } catch (err) {
    opts.innerHTML = html`<p class="kb-sub" role="alert">${t('actlog.load_failed', "Couldn't load the activity: {error}", { error: err?.message || '' })}</p>`;
  }
  opts.removeAttribute('aria-busy');
  opts.addEventListener('change', async (ev) => {
    const el = /** @type {HTMLInputElement} */ (ev.target);
    const value = el.name === 'show_system' ? el.checked : Number(el.value);
    try {
      await api.put('/api/activity/options', { [el.name]: value });
      showToast(t('actv.saved', 'Saved'), 'success');
    } catch (err) {
      showToast(t('actlog.save_failed', "Couldn't save: {error}", { error: err?.message || '' }), 'error');
    }
  });
  if (mayManageShares()) drawFolders(/** @type {HTMLElement} */ (host.querySelector('.actset-folders')));
  if (admin) await renderActivitySettings(/** @type {HTMLElement} */ (host.querySelector('#actset-admin')));
  return { household };
}

async function drawFolders(box) {
  const rows = await shareRows().catch(() => null);
  if (!rows) return;
  box.innerHTML = foldersHtml(rows, true);
  const byName = new Map(rows.map((r) => [r.name, r]));
  box.addEventListener('change', async (ev) => {
    const el = /** @type {HTMLInputElement} */ (ev.target);
    const r = byName.get(el.dataset.share || '');
    if (!r) return;
    try {
      const saved = await api.put(`/api/storage/shares/${encodeURIComponent(r.name)}/activity`, {
        on: el.checked,
        reads: r.reads,
        ignore: r.ignore || [],
      });
      byName.set(r.name, { ...saved, name: r.name });
      showToast(t('actv.saved', 'Saved'), 'success');
    } catch (err) {
      el.checked = !el.checked;
      showToast(t('actlog.save_failed', "Couldn't save: {error}", { error: err?.message || '' }), 'error');
    }
  });
  box.addEventListener('click', (ev) => {
    const name = /** @type {HTMLElement | null} */ (/** @type {HTMLElement} */ (ev.target).closest('[data-share-more]'))
      ?.dataset.shareMore;
    if (name) import('./share-activity.js').then((m) => m.openShareActivity(name)).catch(() => {});
  });
}
