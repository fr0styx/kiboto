/**
 * Mission Control: Notification channels.
 * Split out of management.js (ARCH-1); management.js re-exports everything here.
 */
import { SUPPORTED_LANGUAGES } from '../../i18n.js';
import { api } from '../../api.js';
import { showToast } from '../../toast.js';
import { escapeHtml } from '../../utils.js';
import { t } from '../../i18n.js';
import { openCanvasDialog, closeCanvasDialog } from '../kb-dialog.js';

// ============================================================================
// Notifications & Alert Channels Subsystem
// ============================================================================
let _notificationConfig = null;

export async function fetchAndRenderNotificationConfig() {
  try {
    const res = await api.get('/api/notifications/config');
    _notificationConfig = res || {};
    renderNotificationConfigUI();
  } catch (err) {
    console.error('Failed to load notification config:', err);
    showToast(t('notif.load_fail', 'Failed to load notification settings'), 'error');
  }
}

/** Who is told whatever the services do: a phone that is signed up, somebody's own address (`told`, from the server). */
const toldAnyway = (cfg = {}) => [
  ...(cfg.told?.phones ? [t('ntf.dest_phones', 'phones with Kiboto')] : []),
  ...(cfg.told?.people ? [t('ntf.dest_people', 'people with an address of their own')] : []),
];

/** The channels alerts really go to: switched on and set up (the same test as their badges). */
export function alertDestinations(cfg = {}) {
  const out = toldAnyway(cfg);
  if (cfg.email_enabled && cfg.smtp_host) out.push(t('ntf.dest_email', 'e-mail'));
  if (cfg.telegram_enabled && cfg.telegram_bot_token && cfg.telegram_chat_id) out.push('Telegram');
  if (cfg.discord_enabled && cfg.discord_webhook_url) out.push('Discord');
  if (cfg.ntfy_enabled && cfg.ntfy_topic) out.push('ntfy');
  if (cfg.webhook_enabled && cfg.webhook_url) out.push(t('ntf.dest_webhook', 'a webhook'));
  if (Array.isArray(cfg.apprise_urls) && cfg.apprise_urls.length && cfg.apprise_enabled !== false) out.push('Apprise');
  return out;
}

/** [sentence, warn] for the Send alerts card (SET-23): true, and amber when nobody would be told. */
export function alertSentence(cfg = {}) {
  const where = cfg.enabled ? alertDestinations(cfg) : toldAnyway(cfg);
  if (!where.length)
    return cfg.enabled
      ? [t('ntf.sentence_nobody', 'Nobody is told when something breaks yet: choose where alerts go below.'), true]
      : [
          t(
            'ntf.sentence_off',
            'Nobody is told when something breaks, not even about a failing drive. Alerts are only in Needs you and History.'
          ),
          true,
        ];
  let list = where.join(', ');
  try {
    list = new Intl.ListFormat(document.documentElement.lang || 'en', { type: 'conjunction' }).format(where);
  } catch {
    /* an old browser: commas */
  }
  if (!cfg.enabled)
    return [t('ntf.sentence_only', 'Only {where} are told: e-mail and other services are off.', { where: list }), true];
  return [t('ntf.sentence_to', 'Alerts go to {where}.', { where: list }), false];
}

export function renderNotificationConfigUI() {
  if (!_notificationConfig) return;
  const cfg = _notificationConfig;
  const digestMode = /** @type {HTMLSelectElement} */ (document.getElementById('notif-digest-mode'));
  if (digestMode) digestMode.value = cfg.digest_mode === 'daily' ? 'daily' : 'off';
  const digestHour = /** @type {HTMLInputElement} */ (document.getElementById('notif-digest-hour'));
  if (digestHour) digestHour.value = String(cfg.digest_hour ?? 8);
  const weekly = /** @type {HTMLInputElement} */ (document.getElementById('notif-weekly-report'));
  if (weekly) weekly.checked = cfg.weekly_report !== false;
  const lang = /** @type {HTMLSelectElement | null} */ (document.getElementById('notif-language'));
  if (lang) {
    // the household's language for pushes and e-mails (NUX-3); each language under its own name
    if (!lang.options.length) {
      for (const l of SUPPORTED_LANGUAGES)
        lang.append(
          Object.assign(document.createElement('option'), { value: l.code, textContent: l.name, lang: l.code })
        );
    }
    lang.value = cfg.language || 'en';
  }
  installSaveAtOnce();
  const frigate = document.getElementById('frigate-events-mount');
  if (frigate) import('../frigate-events.js').then((m) => m.renderFrigateEvents(frigate)); // COMP-11

  // Master switch
  const masterSwitch = /** @type {HTMLInputElement} */ (document.getElementById('notif-master-enabled'));
  const masterBadge = document.getElementById('notif-master-status-badge');
  if (masterSwitch) masterSwitch.checked = !!cfg.enabled;
  const unraid = /** @type {HTMLInputElement | null} */ (document.getElementById('notif-unraid-notify'));
  if (unraid) unraid.checked = cfg.unraid_notify !== false; // on Unraid, its own bell too (setui-b)
  const sentence = document.getElementById('notif-master-sentence');
  if (sentence) {
    const [text, warn] = alertSentence(cfg);
    sentence.textContent = text;
    sentence.classList.toggle('is-warn', warn);
  }
  const warns = document.getElementById('notif-master-off-note');
  if (warns) warns.hidden = !cfg.enabled; // what turning it off does, said before
  if (masterBadge) {
    masterBadge.textContent = cfg.enabled ? t('notif.badge.active', 'Active') : t('notif.badge.disabled', 'Disabled');
    masterBadge.classList.add('kib-pill');
    masterBadge.dataset.state = cfg.enabled ? 'running' : 'off';
  }

  // Channel badges
  const updateBadge = (id, active, activeText = t('notif.badge.active', 'Active')) => {
    const b = document.getElementById(id);
    if (!b) return;
    b.textContent = active ? activeText : t('ntf.off', 'Off');
    b.classList.add('kib-pill');
    b.dataset.state = active ? 'running' : 'off';
  };

  updateBadge('notif-badge-discord', !!(cfg.discord_enabled && cfg.discord_webhook_url));
  updateBadge('notif-badge-telegram', !!(cfg.telegram_enabled && cfg.telegram_bot_token && cfg.telegram_chat_id));
  updateBadge('notif-badge-email', !!(cfg.email_enabled && cfg.smtp_host));
  updateBadge('notif-badge-ntfy', !!(cfg.ntfy_enabled && cfg.ntfy_topic));
  updateBadge('notif-badge-webhook', !!(cfg.webhook_enabled && cfg.webhook_url));

  const rawCount = Array.isArray(cfg.apprise_urls) ? cfg.apprise_urls.length : 0;
  // a service in use is always shown (SET-23): More opens when the webhook or Apprise is set up
  const more = /** @type {HTMLDetailsElement | null} */ (document.getElementById('notif-more-channels'));
  if (more && ((cfg.webhook_enabled && cfg.webhook_url) || rawCount > 0)) more.open = true;
  updateBadge(
    'notif-badge-apprise',
    rawCount > 0 && cfg.apprise_enabled !== false,
    t('ntf.url_count', '{count, plural, one {# URL} other {# URLs}}', { count: rawCount })
  );

  // Thresholds
  const setVal = (id, val) => {
    const el = document.getElementById(id);
    if (el && val !== undefined) el.value = val;
  };
  setVal('notif-input-cpu-temp', cfg.cpu_temp_threshold ?? 80);
  setVal('notif-input-cooldown', Math.round((cfg.cooldown_seconds ?? 1800) / 60));
}

// the fields that save themselves when they change (SET-14): they waited for "Save Settings" at
// the top of the page, and leaving the page lost the change without a word
export const SAVED_AT_ONCE = [
  'notif-master-enabled',
  'notif-input-cpu-temp',
  'notif-input-cooldown',
  'notif-digest-mode',
  'notif-digest-hour',
  'notif-weekly-report',
  'notif-unraid-notify',
  'notif-language',
];
let _saveTimer = null;
let _switched = false; // "Send alerts" itself was used: only then does "off" also stop the phones

/** Each field saves the settings when it changes; numbers once typing has paused. */
export function installSaveAtOnce(root = document, wait = 500) {
  for (const id of SAVED_AT_ONCE) {
    const el = root.getElementById ? root.getElementById(id) : null;
    if (!el || el.dataset.savesAtOnce) continue;
    el.dataset.savesAtOnce = '1';
    el.addEventListener('change', () => {
      if (id === 'notif-master-enabled') _switched = true;
      clearTimeout(_saveTimer);
      _saveTimer = setTimeout(() => saveNotificationsConfig({ quiet: true }), wait);
    });
  }
}

/** Saves the form. Drive alerts, the monthly drive report and the hard drive warning level are
 *  changed in Drive Health's own Settings and kept as saved. It changes a copy: a refused save leaves the last saved settings as they were and shows
 *  them again, so a switch never looks off while it is on, and the next save doesn't send it (OS10-UI-11).
 *  `base`: the settings to start from (a channel dialog's changes), else the last saved ones. */
export async function saveNotificationsConfig({ quiet = false, base = null } = {}) {
  const cfg = { ...(base || _notificationConfig || {}) };

  cfg.enabled = !!(/** @type {HTMLInputElement} */ (document.getElementById('notif-master-enabled'))?.checked);
  if (_switched) cfg.switched_by_hand = true;
  _switched = false;
  // the switches for each kind of alert are on Alerts since notifui-3: not sent from here, where they may be
  // older than what was chosen there since; the server keeps them as saved
  for (const key of Object.keys(cfg)) if (key.startsWith('notify_on_')) delete cfg[key];

  const cpu = parseInt(/** @type {HTMLInputElement} */ (document.getElementById('notif-input-cpu-temp'))?.value, 10);
  if (!isNaN(cpu)) cfg.cpu_temp_threshold = Math.max(40, Math.min(105, cpu));

  const cd = parseInt(/** @type {HTMLInputElement} */ (document.getElementById('notif-input-cooldown'))?.value, 10);
  if (!isNaN(cd)) cfg.cooldown_seconds = Math.max(1, Math.min(1440, cd)) * 60;

  cfg.digest_mode =
    /** @type {HTMLSelectElement} */ (document.getElementById('notif-digest-mode'))?.value === 'daily'
      ? 'daily'
      : 'off';
  const dh = parseInt(/** @type {HTMLInputElement} */ (document.getElementById('notif-digest-hour'))?.value, 10);
  if (!isNaN(dh)) cfg.digest_hour = Math.max(0, Math.min(23, dh));
  const weekly = /** @type {HTMLInputElement} */ (document.getElementById('notif-weekly-report'));
  if (weekly) cfg.weekly_report = weekly.checked;
  const unraid = /** @type {HTMLInputElement | null} */ (document.getElementById('notif-unraid-notify'));
  if (unraid) cfg.unraid_notify = unraid.checked;
  const lang = /** @type {HTMLSelectElement | null} */ (document.getElementById('notif-language'));
  if (lang && lang.value) cfg.language = lang.value;

  try {
    const res = await api.post('/api/notifications/config', cfg);
    _notificationConfig = res.config || cfg;
    renderNotificationConfigUI();
    showToast(
      quiet ? t('notif.saved_short', 'Saved.') : t('notif.saved_ok', 'Notification settings saved successfully!'),
      'success'
    );
  } catch (err) {
    console.error('Failed to save notification settings:', err);
    renderNotificationConfigUI(); // back to what is saved
    showToast(err.message || t('notif.save_fail', 'Failed to save the notification settings'), 'error');
  }
}

export async function testAllNotificationChannels() {
  const btn = /** @type {HTMLButtonElement} */ (document.getElementById('btn-send-test-alert'));
  if (btn) {
    btn.disabled = true;
    btn.textContent = t('ui.testing_2', 'Testing…');
  }
  try {
    const res = await api.post('/api/notifications/test', {});
    const channels = res?.tested_channels || {};
    const successList = Object.keys(channels).filter((k) => channels[k]);
    if (successList.length > 0) {
      showToast(
        t('toast.test_alerts_delivered_to', '✓ Test alerts delivered to: {successList}', {
          successList: successList.join(', '),
        }),
        'success'
      );
    } else {
      showToast(
        t(
          'toast.no_active_channels_succeeded_check_configuration',
          'No active channels succeeded. Check configuration and credentials.'
        ),
        'warning'
      );
    }
  } catch (err) {
    showToast(t('toast.test_failed', 'Test failed: {error}', { error: err.message }), 'error');
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = t('mgmt.notif_btn_test_all', 'Send a test');
    }
  }
}

export async function testSingleChannel(channel) {
  const btn = document.querySelector(`.notif-test-btn[data-channel="${channel}"]`);
  const origText = btn ? btn.textContent : '';
  if (btn) {
    btn.disabled = true;
    btn.textContent = '⏳';
  }
  try {
    const res = await api.post('/api/notifications/test-channel', {
      channel: channel,
      config: _notificationConfig || {},
    });
    if (res?.success) {
      showToast(
        t('toast.delivered_in_ms', '✓ {channel}: Delivered in {latency_ms}ms', {
          channel: channel.toUpperCase(),
          latency_ms: res.latency_ms,
        }),
        'success'
      );
    } else {
      showToast(
        t('toast.message', '{channel}: {message}', {
          channel: channel.toUpperCase(),
          message: res.message || t('ntf.delivery_failed', 'Delivery failed'),
        }),
        'error'
      );
    }
  } catch (err) {
    showToast(
      t('toast.test_failed_for', 'Test failed for {channel}: {error}', { channel: channel, error: err.message }),
      'error'
    );
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = origText;
    }
  }
}

export function openChannelConfigModal(channel) {
  const modal = document.getElementById('modal-notification-channel');
  if (!modal) return;
  const cfg = _notificationConfig || {};

  const titleEl = document.getElementById('notif-modal-title');
  const bodyEl = document.getElementById('notif-modal-body');
  const enableChk = /** @type {HTMLInputElement} */ (document.getElementById('notif-modal-channel-enable'));

  if (titleEl)
    titleEl.textContent = t('ntf.configure', 'Configure {channel} Alerts', {
      channel: channel.replace(/_raw$/, '').replace(/^./, (c) => c.toUpperCase()),
    });

  let formHtml = '';
  if (channel === 'discord') {
    if (enableChk) enableChk.checked = !!cfg.discord_enabled;
    formHtml = `
      <div class="ntf-x">
        <label class="ntf-xs-bold-muted" for="cfg-discord-url">${t('ntf.discord_url', 'Discord webhook URL')}</label>
        <input type="url" id="cfg-discord-url" class="tz-select-input ntf-strong-box" placeholder="https://discord.com/api/webhooks/..." value="${escapeHtml(cfg.discord_webhook_url || '')}">
        <div class="ntf-xs-muted">${t('ntf.discord_hint', 'Paste the Webhook URL created in your Discord channel settings -> Integrations.')}</div>
      </div>
    `;
  } else if (channel === 'telegram') {
    if (enableChk) enableChk.checked = !!cfg.telegram_enabled;
    formHtml = `
      <div class="ntf-x">
        <label class="ntf-xs-bold-muted" for="cfg-telegram-token">${t('ntf.tg_bot', 'Telegram bot token')}</label>
        <input type="password" id="cfg-telegram-token" class="tz-select-input ntf-strong-box" placeholder="123456789:ABCDefgh…" data-sample value="${escapeHtml(cfg.telegram_bot_token || '')}">
      </div>
      <div class="ntf-x">
        <label class="ntf-xs-bold-muted" for="cfg-telegram-chat">${t('ntf.tg_chat', 'Telegram chat ID')}</label>
        <input type="text" id="cfg-telegram-chat" class="tz-select-input ntf-strong-box" placeholder="-100123456789" value="${escapeHtml(cfg.telegram_chat_id || '')}">
        <div class="ntf-xs-muted">${t('ntf.tg_hint', 'Obtained from @userinfobot or your Telegram channel/group chat ID.')}</div>
      </div>
    `;
  } else if (channel === 'email') {
    if (enableChk) enableChk.checked = !!cfg.email_enabled;
    formHtml = `
      <div class="ntf-grid">
        <div>
          <label class="ntf-xs-bold-muted" for="cfg-smtp-host">${t('ntf.smtp_host', 'SMTP server')}</label>
          <input type="text" id="cfg-smtp-host" class="tz-select-input ntf-strong-box" placeholder="smtp.gmail.com" value="${escapeHtml(cfg.smtp_host || '')}">
        </div>
        <div>
          <label class="ntf-xs-bold-muted" for="cfg-smtp-port">${t('ntf.port', 'Port')}</label>
          <input type="number" id="cfg-smtp-port" class="tz-select-input ntf-strong-box" value="${cfg.smtp_port || 587}">
        </div>
      </div>
      <div class="ntf-grid-2">
        <div>
          <label class="ntf-xs-bold-muted" for="cfg-smtp-user">${t('ntf.smtp_user', 'SMTP user')}</label>
          <input type="text" id="cfg-smtp-user" class="tz-select-input ntf-strong-box" placeholder="user@domain.com" value="${escapeHtml(cfg.smtp_user || '')}">
        </div>
        <div>
          <label class="ntf-xs-bold-muted" for="cfg-smtp-pass">${t('ntf.smtp_pw', 'SMTP password')}</label>
          <input type="password" id="cfg-smtp-pass" class="tz-select-input ntf-strong-box" placeholder="••••••••" value="${escapeHtml(cfg.smtp_pass || '')}">
        </div>
      </div>
      <div class="ntf-grid-2">
        <div>
          <label class="ntf-xs-bold-muted" for="cfg-email-from">${t('ntf.from', 'From address')}</label>
          <input type="email" id="cfg-email-from" class="tz-select-input ntf-strong-box" placeholder="nas@domain.com" value="${escapeHtml(cfg.email_from || '')}">
        </div>
        <div>
          <label class="ntf-xs-bold-muted" for="cfg-email-to">${t('ntf.to', 'Send to')}</label>
          <input type="email" id="cfg-email-to" class="tz-select-input ntf-strong-box" placeholder="admin@domain.com" value="${escapeHtml(cfg.email_to || '')}">
        </div>
      </div>
      <label class="ntf-row-xs-strong ntf-tls-row">
        <input type="checkbox" class="sth-switch" role="switch" id="cfg-smtp-tls" ${cfg.smtp_tls !== false ? 'checked' : ''}> <span>${t('ntf.tls', 'Use TLS / STARTTLS encryption')}</span>
      </label>
    `;
  } else if (channel === 'ntfy') {
    if (enableChk) enableChk.checked = !!cfg.ntfy_enabled;
    formHtml = `
      <div class="ntf-x">
        <label class="ntf-xs-bold-muted" for="cfg-ntfy-url">${t('ntf.ntfy_url', 'ntfy server URL')}</label>
        <input type="url" id="cfg-ntfy-url" class="tz-select-input ntf-strong-box" placeholder="https://ntfy.sh" value="${escapeHtml(cfg.ntfy_url || 'https://ntfy.sh')}">
      </div>
      <div class="ntf-x">
        <label class="ntf-xs-bold-muted" for="cfg-ntfy-topic">${t('ntf.topic', 'Topic')}</label>
        <input type="text" id="cfg-ntfy-topic" class="tz-select-input ntf-strong-box" placeholder="my_nas_alerts" value="${escapeHtml(cfg.ntfy_topic || '')}">
      </div>
      <div class="ntf-x">
        <label class="ntf-xs-bold-muted" for="cfg-ntfy-token">${t('ntf.ntfy_login', 'Access token (optional)')}</label>
        <input type="password" id="cfg-ntfy-token" class="tz-select-input ntf-strong-box" placeholder="tk_••••••••" data-sample value="${escapeHtml(cfg.ntfy_token || '')}">
      </div>
    `;
  } else if (channel === 'webhook') {
    if (enableChk) enableChk.checked = !!cfg.webhook_enabled;
    formHtml = `
      <div class="ntf-x">
        <label class="ntf-xs-bold-muted" for="cfg-webhook-url">${t('ntf.webhook_url', 'Webhook URL')}</label>
        <input type="url" id="cfg-webhook-url" class="tz-select-input ntf-strong-box" placeholder="https://..." value="${escapeHtml(cfg.webhook_url || '')}">
        <div class="ntf-xs-muted">${t('ntf.webhook_hint', 'Receives POST requests with JSON payload: { event, title, message, level, timestamp }')}</div>
      </div>
    `;
  } else if (channel === 'apprise_raw') {
    if (enableChk) /** @type {HTMLInputElement} */ (enableChk).checked = cfg.apprise_enabled !== false;
    const rawVal = Array.isArray(cfg.apprise_urls) ? cfg.apprise_urls.join('\n') : '';
    formHtml = `
      <div class="ntf-x">
        <label class="ntf-xs-bold-muted" for="cfg-apprise-raw">${t('ntf.apprise_urls', 'Apprise target URLs (one per line)')}</label>
        <textarea id="cfg-apprise-raw" class="tz-select-input ntf-xs-strong-mono-box" placeholder="pover://userkey@token&#10;slack://TokenA/TokenB/TokenC&#10;gotify://gotify.server/token">${escapeHtml(rawVal)}</textarea>
        <div class="ntf-xs-muted">${t('ntf.apprise_hint', 'Apprise supports 100+ notification targets. See Apprise documentation for syntax.')}</div>
      </div>
    `;
  }

  if (bodyEl) bodyEl.innerHTML = formHtml;
  modal.dataset.currentChannel = channel;
  if (typeof HTMLDialogElement !== 'undefined' && modal instanceof HTMLDialogElement) {
    openCanvasDialog(modal);
  } else {
    modal.style.display = 'flex';
  }
}

export function closeChannelConfigModal() {
  const modal = document.getElementById('modal-notification-channel');
  if (!modal) return;
  if (typeof HTMLDialogElement !== 'undefined' && modal instanceof HTMLDialogElement) {
    closeCanvasDialog(modal);
  } else {
    modal.style.display = 'none';
  }
}

export function saveCurrentChannelModal() {
  const modal = document.getElementById('modal-notification-channel');
  if (!modal) return;
  const channel = modal.dataset.currentChannel;
  const cfg = { ...(_notificationConfig || {}) }; // saved only if the server takes it

  const enabled = !!(/** @type {HTMLInputElement} */ (document.getElementById('notif-modal-channel-enable'))?.checked);

  if (channel === 'discord') {
    cfg.discord_enabled = enabled;
    cfg.discord_webhook_url =
      /** @type {HTMLInputElement} */ (document.getElementById('cfg-discord-url'))?.value.trim() || '';
  } else if (channel === 'telegram') {
    cfg.telegram_enabled = enabled;
    const tok = /** @type {HTMLInputElement} */ (document.getElementById('cfg-telegram-token'))?.value.trim() || '';
    if (tok && tok !== '********') cfg.telegram_bot_token = tok;
    cfg.telegram_chat_id =
      /** @type {HTMLInputElement} */ (document.getElementById('cfg-telegram-chat'))?.value.trim() || '';
  } else if (channel === 'email') {
    cfg.email_enabled = enabled;
    cfg.smtp_host = /** @type {HTMLInputElement} */ (document.getElementById('cfg-smtp-host'))?.value.trim() || '';
    cfg.smtp_port =
      parseInt(/** @type {HTMLInputElement} */ (document.getElementById('cfg-smtp-port'))?.value, 10) || 587;
    cfg.smtp_user = /** @type {HTMLInputElement} */ (document.getElementById('cfg-smtp-user'))?.value.trim() || '';
    const pass = /** @type {HTMLInputElement} */ (document.getElementById('cfg-smtp-pass'))?.value || '';
    if (pass && pass !== '********') cfg.smtp_pass = pass;
    cfg.smtp_tls = !!(/** @type {HTMLInputElement} */ (document.getElementById('cfg-smtp-tls'))?.checked);
    cfg.email_from = /** @type {HTMLInputElement} */ (document.getElementById('cfg-email-from'))?.value.trim() || '';
    cfg.email_to = /** @type {HTMLInputElement} */ (document.getElementById('cfg-email-to'))?.value.trim() || '';
  } else if (channel === 'ntfy') {
    cfg.ntfy_enabled = enabled;
    cfg.ntfy_url =
      /** @type {HTMLInputElement} */ (document.getElementById('cfg-ntfy-url'))?.value.trim() || 'https://ntfy.sh';
    cfg.ntfy_topic = /** @type {HTMLInputElement} */ (document.getElementById('cfg-ntfy-topic'))?.value.trim() || '';
    const tk = /** @type {HTMLInputElement} */ (document.getElementById('cfg-ntfy-token'))?.value.trim() || '';
    if (tk && tk !== '********') cfg.ntfy_token = tk;
  } else if (channel === 'webhook') {
    cfg.webhook_enabled = enabled;
    cfg.webhook_url = /** @type {HTMLInputElement} */ (document.getElementById('cfg-webhook-url'))?.value.trim() || '';
  } else if (channel === 'apprise_raw') {
    cfg.apprise_enabled = enabled;
    const rawLines =
      /** @type {HTMLTextAreaElement} */ (document.getElementById('cfg-apprise-raw'))?.value.split('\n') || [];
    cfg.apprise_urls = rawLines.map((l) => l.trim()).filter(Boolean);
  }

  saveNotificationsConfig({ base: cfg });
  closeChannelConfigModal();
}
