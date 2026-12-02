/**
 * "Can't reach Kiboto" banner (FE-16). Shown when a request can't reach the server or
 * the browser goes offline; it checks /api/health every 5 s and hides itself once the
 * server answers again.
 */
import { t } from './i18n.js';
import { showToast } from './toast.js';

const BANNER_ID = 'kb-offline-banner';
let _probe = null;
let _offline = false;

function banner() {
  let el = document.getElementById(BANNER_ID);
  if (!el && document.body) {
    el = document.createElement('div');
    el.id = BANNER_ID;
    el.setAttribute('role', 'status');
    el.setAttribute('aria-live', 'polite');
    el.className = 'kb-offline-banner';
    el.hidden = true;
    document.body.appendChild(el);
  }
  return el;
}

export function isOffline() {
  return _offline;
}

async function probeHealthNow() {
  try {
    const res = await window.fetch('/api/health', { cache: 'no-store' });
    if (res.status === 200 || res.status === 503) reportOnline();
  } catch (e) {
    /* still offline */
  }
}

export function reportOffline() {
  if (typeof document === 'undefined') return;
  _offline = true;
  const el = banner();
  if (el) {
    el.replaceChildren();
    const msg = document.createElement('span');
    msg.textContent = t('net.offline_banner', "Can't reach Kiboto. Reconnecting…");
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'btn-pill-toggle is-small kb-offline-retry';
    btn.textContent = t('net.retry_now', 'Retry now');
    btn.addEventListener('click', () => {
      probeHealthNow();
    });
    el.appendChild(msg);
    el.appendChild(document.createTextNode(' '));
    el.appendChild(btn);
    el.hidden = false;
  }
  if (!_probe) {
    _probe = setInterval(probeHealthNow, 5000);
  }
}

export function reportOnline() {
  if (!_offline) return;
  _offline = false;
  if (_probe) {
    clearInterval(_probe);
    _probe = null;
  }
  const el = document.getElementById(BANNER_ID);
  if (el) el.hidden = true;
  try {
    showToast(t('net.reconnected', 'Reconnected to Kiboto.'), 'success');
  } catch {
    /* headless / test context */
  }
  window.dispatchEvent(new CustomEvent('kiboto:online'));
}

if (typeof window !== 'undefined') {
  window.addEventListener('offline', reportOffline);
  window.addEventListener('online', () => {
    window.fetch('/api/health', { cache: 'no-store' }).then(reportOnline, () => {});
  });
}
