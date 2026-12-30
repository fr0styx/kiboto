/**
 * Home Assistant (RES-5): the card that sends Kiboto's health to Home Assistant as sensors, through
 * the MQTT broker Home Assistant uses (MQTT discovery). On Settings › Apps (setcv-b) it is one line
 * with Change or Set up, and the form opens in a dialog.
 */
import { api } from '../../api.js';
import { t } from '../../i18n.js';
import { escapeHtml } from '../../utils.js';
import { formatDateTime } from '../../format.js';
import { showToast } from '../../toast.js';
import { cardTrouble } from './card-state.js';
import { html, raw } from '../../html.js';
import { iconHtml } from '../../icons.js';
import { openCanvasDialog, closeCanvasDialog } from '../kb-dialog.js';

export function haStatus(cfg) {
  const st = cfg?.status || {};
  if (!cfg?.enabled) return t('ha.off', 'Off. Set the broker Home Assistant uses, then turn it on.');
  if (st.last_ok === false)
    return t('ha.failed', "The last send didn't reach the broker: {error}", { error: st.last_error || '' });
  if (st.last_ok)
    return t('ha.ok', '{count, plural, one {# sensor sent} other {# sensors sent}}, last at {when}.', {
      count: st.sensors || 0,
      when: formatDateTime((st.last_at || 0) * 1000),
    });
  return t('ha.waiting', 'On: the first send comes within a minute.');
}

export function haCardHtml(cfg) {
  const c = cfg || {};
  const pw = c.has_password ? t('ha.password_saved', 'Saved: leave empty to keep it') : '';
  return `<div class="nsv-row-3"><div class="nsv-row-4"><span class="nsv-fs18" aria-hidden="true">🏠</span><div>
      <strong>${escapeHtml(t('ha.title', 'Home Assistant'))}</strong>
      <div class="immich-note" data-ha-status>${escapeHtml(haStatus(c))}</div></div></div>
      <button type="button" class="btn-pill-toggle${c.enabled ? ' active' : ''}" data-ha-toggle aria-pressed="${c.enabled ? 'true' : 'false'}">${escapeHtml(c.enabled ? t('nas_name.btn_on', 'On') : t('nas_name.btn_off', 'Off'))}</button></div>
    <p class="immich-note">${escapeHtml(t('ha.desc', "Sends CPU, memory, how full the storage is, each drive's temperature and health, the UPS with the electricity used, and the ransomware guard to Home Assistant as sensors, through its MQTT broker (Mosquitto). They show up on their own under MQTT devices."))}</p>
    <form class="immich-form" data-ha-form>
      <label>${escapeHtml(t('ha.host', 'Broker address'))}<input name="host" value="${escapeHtml(c.host || '')}" placeholder="homeassistant.local" autocomplete="off"></label>
      <label>${escapeHtml(t('ha.port', 'Port'))}<input name="port" type="number" min="1" max="65535" value="${escapeHtml(String(c.port || 1883))}"></label>
      <label>${escapeHtml(t('ha.username', 'User name'))}<input name="username" value="${escapeHtml(c.username || '')}" autocomplete="off"></label>
      <label>${escapeHtml(t('ha.password', 'Password'))}<input name="password" type="password" placeholder="${escapeHtml(pw)}" autocomplete="new-password"></label>
      <label><input name="tls" type="checkbox"${c.tls ? ' checked' : ''}> ${escapeHtml(t('ha.tls', 'Encrypted (TLS)'))}</label>
      <div class="nsv-row-2"><button type="submit" class="btn-pill-toggle is-primary">${escapeHtml(t('common.save', 'Save'))}</button>
      <button type="button" class="btn-pill-toggle" data-ha-test>${escapeHtml(t('ha.test', 'Send now'))}</button></div>
    </form>`;
}

export function haFormValues(form) {
  const data = new FormData(form);
  const out = {
    host: String(data.get('host') || '').trim(),
    port: Number(data.get('port') || 1883),
    username: String(data.get('username') || ''),
    tls: data.get('tls') === 'on',
  };
  const pw = String(data.get('password') || '');
  if (pw) out.password = pw; // empty: keep the saved one
  return out;
}

export async function loadHomeAssistantCard(
  grid = document.getElementById('notif-ha-grid') || document.getElementById('network-services-grid') // on Notifications since SET-24
) {
  if (!grid) return;
  let card = /** @type {HTMLElement | null} */ (grid.querySelector('#ha-card'));
  if (!card) {
    card = document.createElement('div');
    card.id = 'ha-card';
    card.className = 'nsv-col-box';
    grid.appendChild(card);
  }
  let cfg;
  try {
    cfg = await api.get('/api/integrations/home-assistant');
  } catch (err) {
    cardTrouble(card, err, loadHomeAssistantCard, t('ha.title', 'Home Assistant'));
    return;
  }
  const render = (next) => {
    cfg = next;
    card.hidden = false;
    card.innerHTML = haCardHtml(cfg);
  };
  render(cfg);
  if (card.dataset.bound) return;
  card.dataset.bound = '1';
  const put = async (changes, okText) => {
    try {
      render(await api.put('/api/integrations/home-assistant', changes));
      if (okText) showToast(okText, 'success');
      return true;
    } catch (err) {
      showToast(/** @type {Error} */ (err).message, 'error');
      return false;
    }
  };
  card.addEventListener('submit', (e) => {
    e.preventDefault();
    const form = /** @type {HTMLFormElement} */ (e.target);
    put(haFormValues(form), t('ha.saved', 'Saved.'));
  });
  card.addEventListener('click', async (e) => {
    const target = /** @type {Element} */ (e.target);
    if (target.closest('[data-ha-toggle]')) {
      await put({ enabled: !cfg.enabled });
    } else if (target.closest('[data-ha-test]')) {
      const form = /** @type {HTMLFormElement | null} */ (card.querySelector('[data-ha-form]'));
      if (form && !(await put(haFormValues(form)))) return;
      try {
        const res = await api.post('/api/integrations/home-assistant/test', {});
        showToast(
          t('ha.test_ok', '{count, plural, one {# sensor sent} other {# sensors sent}} to Home Assistant.', {
            count: res?.sensors || 0,
          }),
          'success'
        );
      } catch (err) {
        showToast(/** @type {Error} */ (err).message, 'error');
      }
      render(await api.get('/api/integrations/home-assistant'));
    }
  });
}

/** [words, tone] of the Apps page's Home Assistant line: connected and what was sent, or not. */
export function haLinkLine(cfg) {
  if (!cfg?.enabled) return [t('chassis.not_connected', 'Not connected'), 'idle'];
  const said = haStatus(cfg);
  if (cfg.status?.last_ok === false) return [said, 'warn'];
  return [`${t('net.connected', 'Connected')} · ${said}`, 'ok'];
}

/** The Home Assistant card of Settings › Apps (SettingsApps board): its icon, name, line and Change
 *  (or Set up), which opens the form in a dialog. The answer is read once; the dialog reads it again. */
export async function renderHaLink(grid = document.getElementById('notif-ha-grid')) {
  if (!grid) return false;
  let cfg;
  try {
    cfg = await api.get('/api/integrations/home-assistant');
  } catch {
    grid.closest('.apps-links')?.setAttribute('hidden', ''); // no right to it, or no answer
    return false;
  }
  const [line, tone] = haLinkLine(cfg);
  const name = t('ha.title', 'Home Assistant');
  const act = cfg?.enabled ? t('myac.change', 'Change') : t('sec.action_configure', 'Set up');
  grid.innerHTML = String(html`<div class="apps-card" data-ha-link>
    <span class="apps-card-ic" aria-hidden="true">${raw(iconHtml('house', 'ic'))}</span>
    <span class="apps-card-text"><strong class="apps-card-name">${name}</strong><span class="apps-card-line" data-tone="${tone}">${line}</span></span>
    <button type="button" class="btn-pill-toggle apps-card-btn" id="ha-link-change" aria-label="${act}: ${name}">${act}</button>
  </div>`);
  grid.querySelector('#ha-link-change')?.addEventListener('click', () => openHaDialog(() => renderHaLink(grid)));
  return true;
}

/** The form of Home Assistant in a dialog; `after` runs when it closes (the line says what changed). */
export function openHaDialog(after = () => {}) {
  document.getElementById('ha-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'ha-dialog';
  dlg.className = 'kb-dialog ha-dialog';
  dlg.setAttribute('closedby', 'any');
  dlg.setAttribute('aria-labelledby', 'ha-dialog-title');
  dlg.innerHTML = String(html`<header class="kb-dialog-head">
      <span class="kb-dialog-icon" aria-hidden="true">${raw(iconHtml('house', 'ic'))}</span>
      <div class="kb-dialog-titles">
        <h2 id="ha-dialog-title" class="kb-dialog-title">${t('ha.title', 'Home Assistant')}</h2>
      </div>
      <button type="button" class="kb-dialog-close" data-dialog-close aria-label="${t('common.close', 'Close')}">×</button>
    </header>
    <div class="kb-dialog-body">
      <div class="nsv-grid" id="ha-dialog-grid"></div>
    </div>
    <footer class="kb-dialog-foot">
      <button type="button" class="btn-pill-toggle" data-ha-close data-dialog-close>${t('dg.close', 'Close')}</button>
    </footer>`);
  document.body.appendChild(dlg);
  let closed = false;
  const finish = () => {
    if (closed) return;
    closed = true;
    dlg.remove();
    after();
  };
  openCanvasDialog(dlg, { onClose: finish });
  dlg.querySelector('[data-ha-close]')?.addEventListener('click', () => {
    closeCanvasDialog(dlg);
    finish();
  });
  // Escape closes the dialog only, not the Settings window behind it (whose own keys may take it first)
  dlg.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape') return;
    e.preventDefault();
    e.stopPropagation();
    closeCanvasDialog(dlg);
    finish();
  });
  return loadHomeAssistantCard(/** @type {HTMLElement} */ (dlg.querySelector('#ha-dialog-grid'))).then(() => dlg);
}
