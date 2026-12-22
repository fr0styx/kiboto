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
import { formatDateTime, formatNumber } from '../format.js';
import { html } from '../html.js';
import { showToast } from '../toast.js';
import { CATEGORIES, categoryLabel, isAdmin, svgIcon } from './activity-rows.js';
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
    many_deletes: t('alert.activity.many_deletes', 'Many files were deleted at once'),
    weekly_summary: t('alert.activity.weekly_summary', "The week's activity"),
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
    unreachable: t('actlog.syslog_why.unreachable', "its network can't be reached from this Kiboto"),
    dropped: t('actlog.syslog_why.dropped', 'it closed the connection'),
  };
  return words[kind] || t('actlog.syslog_why.failed', 'the connection failed');
}

/** How sending goes, in one line. */
export function syslogStatus(st) {
  const s = st?.syslog?.status || {};
  if (!st?.syslog?.enabled) return { text: t('actlog.syslog_off', 'Off. Nothing leaves this Kiboto.'), bad: false };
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
    transport: v('transport').value === 'udp' ? 'udp' : 'tcp',
    tls: v('transport').value === 'tls',
    verify: v('verify').checked,
    categories: [...form.querySelectorAll('[name="cat"]:checked')].map(
      (c) => /** @type {HTMLInputElement} */ (c).value
    ),
  };
}

const lock = (label, note, word) =>
  html`<li class="actset-line"><span><b>${label}</b>${note ? html`<small>${note}</small>` : ''}</span><span class="actset-lock">${word === t('actv.files_only', 'Files only') ? '' : svgIcon('lock', 'actlog-svg actset-lock-ic')}${word}</span></li>`;

/** A switch as the boards draw it: the line's words on the left, the switch on the right. */
const switchLine = (name, checked, label, note = '', extra = '') =>
  html`<li class="actset-line"><label class="actset-switch"><span><b>${label}</b>${note ? html`<small>${note}</small>` : ''}</span><input type="checkbox" role="switch" name="${name}" ${checked ? 'checked' : ''}${extra}></label></li>`;

/** Copy to a log server: on or off, where, how and the port; what to send and a test under More. */
function syslogForm(st) {
  const cfg = st.syslog;
  const how = cfg.transport === 'udp' ? 'udp' : cfg.tls ? 'tls' : 'tcp';
  return html`
    <form class="actlog-syslog actset-card" novalidate aria-labelledby="actset-syslog-h">
      <label class="actset-switch actset-card-top"><span><b class="actset-h" id="actset-syslog-h">${t('actv.syslog_title', 'Copy to a log server')}</b><small>${t('actv.syslog_sub', 'For people who keep logs on another computer (syslog).')}</small></span><input type="checkbox" role="switch" name="enabled" ${cfg.enabled ? 'checked' : ''}></label>
      <input class="actset-input" name="host" autocomplete="off" spellcheck="false" value="${cfg.host || ''}" placeholder="${t('actv.syslog_host', 'Server address')}" aria-label="${t('actv.syslog_host', 'Server address')}" data-i18n-aria-label="actv.syslog_host">
      <div class="actset-pair">
        <select class="actset-input" name="transport" aria-label="${t('actlog.syslog_transport', 'How')}" data-i18n-aria-label="actlog.syslog_transport">
          <option value="tls" ${how === 'tls' ? 'selected' : ''}>${t('actv.syslog_tls', 'Secure (TCP + TLS)')}</option>
          <option value="tcp" ${how === 'tcp' ? 'selected' : ''}>TCP</option>
          <option value="udp" ${how === 'udp' ? 'selected' : ''}>UDP</option>
        </select>
        <input class="actset-input" name="port" type="number" min="1" max="65535" value="${cfg.port || 514}" aria-label="${t('actlog.syslog_port', 'Port')}" data-i18n-aria-label="actlog.syslog_port">
      </div>
      <p class="actlog-status" role="status"></p>
      <details class="actset-more">
        <summary>${t('actv.more', 'More…')}</summary>
        <label class="actlog-checks"><input type="checkbox" name="verify" ${cfg.verify !== false ? 'checked' : ''}> ${t('actlog.syslog_verify', "Check the server's certificate")}</label>
        <div class="actlog-sub">${t('actlog.syslog_what', 'What to send')}</div>
        <div class="actlog-checks">
          ${CATEGORIES.map(
            (c) =>
              html`<label><input type="checkbox" name="cat" value="${c}" ${(cfg.categories || []).includes(c) ? 'checked' : ''}> ${categoryLabel(c)}</label>`
          )}
        </div>
        <div class="actlog-actions">
          <button type="submit" class="actlog-btn">${t('common.save', 'Save')}</button>
          <button type="button" class="actlog-btn" data-act="test">${t('actlog.syslog_test', 'Send a test entry')}</button>
        </div>
      </details>
    </form>`;
}

/** Each alert as the end of "Tell the admins when …" (the alert itself keeps alertLabel's words). */
function whenWords(kind) {
  const words = {
    // one is enough to tell (activity_watch.alert_kind), so not "several" as the board had it
    signin_failed_outside: ['actv.when_alert.signin_failed_outside', 'A wrong password from outside'],
    settings_by_non_admin: ['actv.when_alert.settings_by_non_admin', "Someone who isn't an admin changes a setting"],
    block_added: ['actv.when_alert.block_added', 'An address is blocked'],
    token_change: ['actv.when_alert.token_change', 'A change comes through an app token'],
    many_deletes: ['actv.when_alert.many_deletes', 'Many files deleted at once'],
    weekly_summary: ['actv.when_alert.weekly_summary', 'Weekly summary on Monday'],
  };
  return words[kind] ? t(words[kind][0], words[kind][1]) : alertLabel(kind);
}

/** Tell the admins when: a new device always does; each other kind is a switch. */
function alertsForm(st) {
  return html`
    <form class="actlog-alerts actset-card" aria-labelledby="actset-alerts-h">
      <h3 class="actset-h" id="actset-alerts-h">${t('actv.tell_admins', 'Tell the admins when')}</h3>
      <ul class="actset-lines">
        ${lock(t('actv.alert_new_device', 'Someone signs in on a new device'), '', t('actv.always', 'Always'))}
        ${(st.alert_kinds || []).map((k) => switchLine(k, st.alerts?.[k], whenWords(k)))}
      </ul>
      <p class="actlog-note">${t('actv.alerts_how', 'How they arrive (bell, email, phone):')} <button type="button" class="actlog-link is-small" data-notifications>${t('actv.notifications', 'Notifications')} ›</button></p>
    </form>`;
}

/** Advanced: blocked addresses, the most rows in one download, and whether anything is missing. */
function advancedHtml(st, blocked) {
  const missing = lossLines(st).length;
  const row = (label, value, act) =>
    html`<li><button type="button" class="actset-adv-row" data-adv="${act}"><span>${label}</span><span class="actset-adv-v">${value} ›</span></button></li>`;
  return html`<section class="actset-card" aria-labelledby="actset-adv-h">
    <h3 class="actset-h" id="actset-adv-h">${t('actv.advanced', 'Advanced')}</h3>
    <ul class="actset-adv">
      ${row(t('actv.blocked', 'Blocked addresses'), blocked === null ? t('mgmt.sidebar_security', 'Security') : t('actv.blocked_n', '{n} · Security', { n: blocked }), 'blocked')}
      ${st.export_max ? row(t('actv.export_max', 'Most rows in one download'), formatNumber(st.export_max), 'export') : ''}
      ${row(t('actv.missing_q', 'Is anything missing from the record?'), missing ? t('actv.yes', 'Yes') : t('actv.no', 'No'), 'missing')}
    </ul>
  </section>`;
}

/**
 * @param {HTMLElement | null} host
 * @param {{ advanced?: HTMLElement | null }} [opts] where the Advanced card goes (Activity's Settings)
 */
export async function renderActivitySettings(host = document.getElementById('activity-settings-mount'), opts = {}) {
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
  host.innerHTML = html`${lossBox(st)}${alertsForm(st)}${syslogForm(st)}`;
  if (opts.advanced) {
    const adv = opts.advanced;
    adv.innerHTML = advancedHtml(st, null);
    api
      .get('/api/security/ip-blocks')
      .then((list) => (adv.innerHTML = advancedHtml(st, Array.isArray(list) ? list.length : null)))
      .catch(() => {});
    adv.onclick = (ev) => {
      const what = /** @type {HTMLElement | null} */ (/** @type {HTMLElement} */ (ev.target).closest('[data-adv]'))
        ?.dataset.adv;
      if (what === 'blocked')
        Promise.resolve(/** @type {any} */ (window).openManagementSection?.('mgmt-pane-security')).catch(() => {});
      if (what === 'missing') {
        const box = /** @type {HTMLElement | null} */ (host.querySelector('.actlog-losses'));
        box?.scrollIntoView?.({ block: 'center' });
      }
    };
  }
  const form = /** @type {HTMLFormElement} */ (host.querySelector('.actlog-syslog'));
  const status = /** @type {HTMLElement} */ (form.querySelector('.actlog-status'));
  const show = (s) => {
    const line = syslogStatus(s);
    // off says nothing: the switch already does (the board's card); on, how sending goes
    status.textContent = s?.syslog?.enabled ? line.text : '';
    status.classList.toggle('is-crit', line.bad);
  };
  show(st);
  const save = async () => {
    try {
      st = await api.put('/api/activity/syslog', readSyslogForm(form));
      show(st);
      showToast(t('actlog.syslog_saved', 'Syslog settings saved'), 'success');
    } catch (err) {
      status.textContent = err?.message || '';
      status.classList.add('is-crit');
    }
  };
  form.addEventListener('submit', (ev) => {
    ev.preventDefault();
    save();
  });
  // each field saves as it is left, as the board's switches do (the address once typed)
  form.addEventListener('change', (ev) => {
    if (/** @type {HTMLElement} */ (ev.target).closest('.actset-more')) return; // More… has its own Save
    save();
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
  alerts
    .querySelector('[data-notifications]')
    ?.addEventListener('click', () =>
      Promise.resolve(/** @type {any} */ (window).openManagementSection?.('mgmt-pane-notifications')).catch(() => {})
    );
  alerts.addEventListener('change', () => alerts.requestSubmit?.());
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

const segment = (name, value, chosen, label) =>
  html`<label class="actset-seg-o"><input type="radio" name="${name}" value="${value}" ${value === chosen ? 'checked' : ''}><span>${label}</span></label>`;

/** For me: the person's own Activity settings, one strip across the top. */
export function forMeHtml(prefs, household) {
  return html`<section class="actset-me-strip" aria-labelledby="actset-me-h">
    <div class="actset-cell"><h3 class="actset-me-h" id="actset-me-h">${t('actv.for_me', 'For me')}</h3><small>${t('actv.for_me_sub', 'Only your account. Follows you to every device.')}</small></div>
    ${
      household
        ? html`<fieldset class="actset-cell actset-row"><legend><b>${t('actv.open_on', 'Open History on')}</b><small>${t('actv.open_on_sub', 'If you may see Household.')}</small></legend>
            <span class="actset-seg">${segment('open', 'mine', prefs.open, t('account.my_activity', 'My activity'))}${segment('open', 'household', prefs.open, t('actv.household', 'Household'))}</span></fieldset>`
        : ''
    }
    <fieldset class="actset-cell actset-row"><legend><b>${t('actv.times_as', 'Show times as')}</b><small>${t('actv.times_sub', '"2 hours ago" for today, dates after.')}</small></legend>
      <span class="actset-seg">${segment('times', 'friendly', prefs.times, t('actv.friendly', 'Friendly'))}${segment('times', 'exact', prefs.times, t('actv.times_exact', 'Exact'))}</span></fieldset>
    <div class="actset-cell actset-switch"><span><b>${t('actv.mail_too', 'Email me too')}</b><small>${t('actv.mail_sub', 'When my account signs in on a new device. The bell always tells you.')}</small></span><button type="button" class="actlog-btn actset-to-notif" data-open-notif>${t('actv.mail_where', 'Change in Notifications')}</button></div>
  </section>`;
}

const onlyAdmins = (canChange) =>
  canChange
    ? ''
    : html` disabled title="${t('actv.admins_only', 'Only administrators can change this.')}" data-i18n-title="actv.admins_only"`;

/** What is recorded: what always is (the record has no switch for these), the System events
 *  switch, and the home folders that never are. */
export function recordedHtml(st, canChange) {
  const always = t('actv.always', 'Always');
  return html`<section class="actset-card" aria-labelledby="actset-rec-h">
    <h3 class="actset-h" id="actset-rec-h">${t('actv.recorded', 'What is recorded')}</h3>
    <ul class="actset-lines">
      ${lock(t('actv.rec_signins', 'Sign-ins and security'), t('actv.rec_signins_n', 'Wrong passwords, new devices, blocks.'), always)}
      ${lock(t('actv.rec_settings_changes', 'Settings changes'), t('actv.rec_settings_changes_n', 'Who changed what, in plain words.'), always)}
      ${lock(t('actv.rec_apps', 'Apps installed and removed'), '', always)}
      ${lock(t('actv.rec_sharing', 'Sharing and links'), t('actv.rec_sharing_n', 'Who shared what, and when the link ends.'), always)}
      ${lock(t('actv.rec_kib', 'What Kib does'), t('actv.rec_kib_n', 'Shown as "Kib used a tool for Sam".'), always)}
      ${switchLine('show_system', st.show_system, t('actv.rec_system', 'System events in the list'), t('actv.rec_system_n', 'Backups, updates, restarts. Off keeps the list about people.'), onlyAdmins(canChange))}
      ${lock(t('actv.rec_homes', 'Private home folders'), t('actv.rec_homes_n', 'Never recorded, by anyone.'), t('actv.never', 'Never'))}
    </ul>
  </section>`;
}

const SIGNIN_WORDS = {
  90: ['actv.keep_90', '90 days'],
  365: ['actv.keep_365', '1 year'],
  730: ['actv.keep_730', '2 years'],
  0: ['actv.keep_0', 'Until deleted'],
};

/** Keep history for: two lists (owner's answer: chosen from a list, 1 year / 90 days by default),
 *  and how full the change record is. */
export function keepHtml(st, canChange, record = null) {
  const off = onlyAdmins(canChange);
  const opt = (v, chosen, words) => html`<option value="${v}" ${v === chosen ? 'selected' : ''}>${words}</option>`;
  const share = record?.cap ? Math.min(100, Math.round((100 * (record.rows || 0)) / record.cap)) : null;
  return html`<section class="actset-card" aria-labelledby="actset-keep-h">
    <h3 class="actset-h" id="actset-keep-h">${t('actv.keep_for', 'Keep history for')}</h3>
    <label class="actset-keep"><b>${t('actv.keep_signins', 'Sign-ins and changes')}</b>
      <select class="actset-input" name="signins"${off}>${(st.choices?.signins || []).map((v) => opt(v, st.retention?.signins, t(SIGNIN_WORDS[v]?.[0] || '', SIGNIN_WORDS[v]?.[1] || String(v))))}</select></label>
    <label class="actset-keep"><b>${t('actv.keep_files_events', 'File changes, system events')}</b>
      <select class="actset-input" name="files"${off}>${(st.choices?.files || []).map((v) => opt(v, st.retention?.files, t('actlog.days', '{n, plural, one {# day} other {# days}}', { n: v })))}</select></label>
    ${
      share === null
        ? html`<p class="actlog-note">${t('actv.keep_where', 'Kept on the system disk, so hard drives can sleep. Older entries are removed by themselves.')}</p>`
        : html`<progress class="actset-bar" max="100" value="${share}" aria-label="${share} %"></progress>
          <p class="actlog-note">${t('actv.keep_full', '{rows} of {cap} changes, on the system disk so hard drives can sleep. Admins hear about it at 90 %.', { rows: formatNumber(record.rows || 0), cap: formatNumber(record.cap) })}</p>`
    }
  </section>`;
}

/** Who sees the household's activity, from the roles that read it today, with their people:
 *  administrators first, then Viewers, then those who see files only; and Ask for my password
 *  first (`st.ask_password`, off by default), which only administrators change. */
export function whoSeesHtml(readers, st = {}, canChange = false) {
  const titles = {
    superadmin: ['actv.title.superadmin', 'Administrators'],
    auditor: ['actv.title.auditor', 'Viewers'],
    storage_admin: ['actv.title.storage_admin', 'Storage admins'],
  };
  const title = (r) => (titles[r.id] ? t(titles[r.id][0], titles[r.id][1]) : roleName(r));
  const people = (r) =>
    Array.isArray(r.people)
      ? r.people.length
        ? r.people.join(', ')
        : t('actv.nobody_role', 'Nobody has this role now.')
      : '';
  const note = (...parts) => parts.filter(Boolean).join('. ').replace(/\.\./g, '.');
  const rank = (r) => (r.files_only ? 2 : r.id === 'superadmin' ? 0 : 1);
  const rows = [...(readers || [])].sort((a, b) => rank(a) - rank(b));
  return html`<section class="actset-card" aria-labelledby="actset-who-h">
    <h3 class="actset-h" id="actset-who-h">${t('actv.who_sees_household', "Who sees the household's activity")}</h3>
    <ul class="actset-lines">${rows.map((r) =>
      r.files_only
        ? lock(
            title(r),
            note(
              people(r),
              t('actv.files_only_note', 'File changes in shared folders only, not sign-ins or addresses.')
            ),
            t('actv.files_only', 'Files only')
          )
        : lock(
            title(r),
            note(r.id === 'auditor' ? t('actv.viewer_job', 'Looking is their job.') : '', people(r)),
            t('actv.always', 'Always')
          )
    )}${switchLine('ask_password', st.ask_password, t('actv.ask_pw', 'Ask for my password first'), t('actv.ask_pw_n', "Before showing everyone's activity. Good on a shared screen."), onlyAdmins(canChange))}</ul>
    <p class="actlog-note">${t('actv.everyone_own', 'Everyone always sees their own activity. Nobody can edit or delete the household record.')}</p>
  </section>`;
}

/** File changes per shared folder: one switch each (off until turned on). */
export function foldersHtml(rows, canChange) {
  const off = canChange
    ? ''
    : html` disabled title="${t('actv.shares_only', 'Only someone who manages shared folders can change this.')}" data-i18n-title="actv.shares_only"`;
  return html`<section class="actset-card" aria-labelledby="actset-fold-h">
    <h3 class="actset-h" id="actset-fold-h">${t('actv.per_folder', 'File changes, per shared folder')}</h3>
    <p class="actlog-note">${t('actv.per_folder_sub', 'Off until you turn it on. Covers the network share, WebDAV and SFTP as well as Files.')}</p>
    <ul class="actset-lines">
      ${rows.map((r) =>
        r.private
          ? html`<li class="actset-line is-folder">${svgIcon('folder', 'actlog-svg actset-fold-ic')}<span><b>${r.name}</b><small>${t('actv.private_folder', 'Private to each person')}</small></span><span class="actset-lock">${t('actv.never', 'Never')}</span></li>`
          : html`<li class="actset-line is-folder">${svgIcon('folder', 'actlog-svg actset-fold-ic')}<label class="actset-switch"><span><b>${r.name}</b><small>${r.on ? (r.reads ? t('actv.rec_reads', 'Changes and openings') : t('actv.rec_changes', 'Changes')) : t('actv.rec_off', 'Off')}</small></span><input type="checkbox" role="switch" data-share="${r.name}" ${r.on ? 'checked' : ''}${off}></label>${canChange ? html`<button type="button" class="actlog-link is-small" data-share-more="${r.name}" aria-label="${t('actv.more_of', 'More about {name}', { name: r.name })}">${t('actv.more', 'More…')}</button>` : ''}</li>`
      )}
    </ul>
    <p class="actset-info">${t('actv.reads_note', 'Opening and reading files is not recorded unless you tick it on a folder (More…). It makes the history much bigger.')}</p>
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

/** The Settings bar: For me or Household (the household's cards), and Find a setting. */
function settingsToolsHtml(household) {
  return html`${
    household
      ? html`<span class="actset-seg actset-seg--bar" role="group" aria-label="${t('actv.settings_of', 'History settings')}" data-i18n-aria-label="actv.settings_of">
          <button type="button" class="actset-seg-b" data-set-part="me" aria-pressed="false">${t('actv.for_me', 'For me')}</button>
          <button type="button" class="actset-seg-b" data-set-part="home" aria-pressed="true">${t('actv.household', 'Household')}</button>
        </span>`
      : ''
  }
    <label class="actlog-search actset-find">${svgIcon('search')}<input type="search" placeholder="${t('actv.find_setting', 'Find a setting')}" aria-label="${t('actv.find_setting', 'Find a setting')}" data-i18n-aria-label="actv.find_setting"></label>`;
}

/** The Notification Center's Settings › For me, where the Sign-ins row's E-mail tick is. */
export function openNotifForMe() {
  return import('./notif-center/settings.js').then((m) => m.openNotifSettings('me'));
}

/** Shows only the cards and lines whose words hold what was typed (Find a setting). */
function findSetting(host, words) {
  const q = words.trim().toLocaleLowerCase();
  host.querySelectorAll('.actset-card, .actset-cell').forEach((card) => {
    const el = /** @type {HTMLElement} */ (card);
    el.hidden = Boolean(q) && !el.textContent?.toLocaleLowerCase().includes(q);
  });
}

/**
 * Activity → Settings: For me above Household.
 * @param {HTMLElement | null} host
 * @param {{ tools?: HTMLElement | null }} [opts] where For me / Household and Find a setting go
 */
export async function renderActivitySettingsPage(host, opts = {}) {
  if (!host) return null;
  const household = maySeeActivity() && !isKid();
  const admin = isAdmin();
  host.classList.add('actlog', 'actset');
  const tools = opts.tools || null;
  if (tools) tools.innerHTML = settingsToolsHtml(household);
  host.innerHTML = html`${tools ? '' : html`<div class="actlog-tools">${settingsToolsHtml(household)}</div>`}
    <div class="actset-me">${forMeHtml(myPrefs(), household)}</div>
    ${
      household
        ? html`<div class="actset-home">
            <h3 class="actset-title">${t('actv.household', 'Household')} <small>${t('actv.household_sub', 'Applies to everyone. Only administrators can change these.')}</small></h3>
            <div class="actset-opts" aria-busy="true">
              <div class="actset-col"><div class="actset-rec"></div><div class="actset-adv-mount"></div></div>
              <div class="actset-col actset-folders"></div>
              <div class="actset-col actset-who"></div>
              <div class="actset-col actset-admin" id="actset-admin"></div>
            </div>
          </div>`
        : ''
    }`;
  host.querySelector('.actset-me')?.addEventListener('change', (ev) => {
    const el = /** @type {HTMLInputElement} */ (ev.target);
    saveMyPrefs({ [el.name]: el.value })
      .then(() => showToast(t('actv.saved', 'Saved'), 'success'))
      .catch((err) =>
        showToast(t('actlog.save_failed', "Couldn't save: {error}", { error: err?.message || '' }), 'error')
      );
  });
  // the e-mail about a new device is one switch: the Sign-ins row's E-mail tick in the Notification Center
  host.querySelector('[data-open-notif]')?.addEventListener('click', () => openNotifForMe());
  const bar = tools || host;
  bar
    .querySelector('.actset-find input')
    ?.addEventListener('input', (ev) => findSetting(host, /** @type {HTMLInputElement} */ (ev.target).value));
  bar.querySelectorAll('[data-set-part]').forEach((b) =>
    b.addEventListener('click', () => {
      const part = /** @type {HTMLElement} */ (b).dataset.setPart;
      bar
        .querySelectorAll('[data-set-part]')
        .forEach((x) =>
          x.setAttribute('aria-pressed', /** @type {HTMLElement} */ (x).dataset.setPart === part ? 'true' : 'false')
        );
      const home = /** @type {HTMLElement | null} */ (host.querySelector('.actset-home'));
      if (home) home.hidden = part === 'me';
    })
  );
  if (!household) return { household };
  const opts2 = /** @type {HTMLElement} */ (host.querySelector('.actset-opts'));
  try {
    const st = await api.get('/api/activity/options');
    /** @type {HTMLElement} */ (host.querySelector('.actset-rec')).innerHTML = recordedHtml(st, admin);
    /** @type {HTMLElement} */ (host.querySelector('.actset-who')).innerHTML =
      whoSeesHtml(st.readers, st, admin) + html`<div class="actset-keep-mount">${keepHtml(st, admin)}</div>`;
    if (admin)
      api
        .get('/api/activity/settings')
        .then((full) => {
          const keep = host.querySelector('.actset-keep-mount');
          if (keep && full?.record) keep.innerHTML = keepHtml(st, admin, full.record);
        })
        .catch(() => {});
  } catch (err) {
    opts2.insertAdjacentHTML(
      'afterbegin',
      html`<p class="actlog-note" role="alert">${t('actlog.load_failed', "Couldn't load the activity: {error}", { error: err?.message || '' })}</p>`
    );
  }
  opts2.removeAttribute('aria-busy');
  opts2.addEventListener('change', async (ev) => {
    const el = /** @type {HTMLInputElement} */ (ev.target);
    if (!['signins', 'files', 'show_system', 'ask_password'].includes(el.name)) return; // the folders and the admin forms save themselves
    const value = el.type === 'checkbox' ? el.checked : Number(el.value);
    try {
      await api.put('/api/activity/options', { [el.name]: value });
      showToast(t('actv.saved', 'Saved'), 'success');
    } catch (err) {
      showToast(t('actlog.save_failed', "Couldn't save: {error}", { error: err?.message || '' }), 'error');
    }
  });
  if (mayManageShares()) drawFolders(/** @type {HTMLElement} */ (host.querySelector('.actset-folders')));
  if (admin)
    await renderActivitySettings(/** @type {HTMLElement} */ (host.querySelector('#actset-admin')), {
      advanced: /** @type {HTMLElement} */ (host.querySelector('.actset-adv-mount')),
    });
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
