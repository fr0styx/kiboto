/**
 * "Can't reach Kiboto" banner (FE-16). Shown when a request can't reach the server or
 * the browser goes offline; probes /api/health with bounded backoff while visible and
 * hides itself once the server answers again.
 */
import { t } from './i18n.js';
import { showToast } from './toast.js';

const BANNER_ID = 'kb-offline-banner';
export const PROBE_BACKOFF_MS = [3000, 5000, 10000, 15000];
export const PROBE_TIMEOUT_MS = 4000;

let _probeTimer = null;
let _probeStep = 0;
let _probeCtrl = null;
let _probeSeq = 0;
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

function clearProbeTimer() {
  if (_probeTimer) {
    clearTimeout(_probeTimer);
    _probeTimer = null;
  }
}

function abortInFlightProbe() {
  _probeSeq += 1;
  if (_probeCtrl) {
    const ctrl = _probeCtrl;
    _probeCtrl = null;
    ctrl.abort();
  }
}

function scheduleProbe() {
  clearProbeTimer();
  if (!_offline) return;
  if (typeof document !== 'undefined' && document.hidden) return;
  const delay = PROBE_BACKOFF_MS[Math.min(_probeStep, PROBE_BACKOFF_MS.length - 1)];
  _probeTimer = setTimeout(() => {
    _probeTimer = null;
    probeHealthNow();
  }, delay);
}

async function probeHealthNow({ restart = false } = {}) {
  if (!_offline) return;
  if (typeof document !== 'undefined' && document.hidden) return;
  if (_probeCtrl && !restart) return;
  if (restart) abortInFlightProbe();
  const seq = ++_probeSeq;
  const ctrl = typeof AbortController === 'function' ? new AbortController() : null;
  _probeCtrl = ctrl;
  const timeout = ctrl ? setTimeout(() => ctrl.abort(), PROBE_TIMEOUT_MS) : null;
  let reached = false;
  try {
    const res = await window.fetch('/api/health', {
      cache: 'no-store',
      ...(ctrl ? { signal: ctrl.signal } : {}),
    });
    if (seq === _probeSeq && res && (res.status === 200 || res.status === 503)) {
      reached = true;
      reportOnline();
    }
  } catch (e) {
    /* still offline, aborted, or timed out */
  } finally {
    if (timeout) clearTimeout(timeout);
    if (seq === _probeSeq && _probeCtrl === ctrl) _probeCtrl = null;
  }
  if (seq === _probeSeq && !reached && _offline) {
    _probeStep = Math.min(_probeStep + 1, PROBE_BACKOFF_MS.length - 1);
    scheduleProbe();
  }
}

function restartProbeNow() {
  _probeStep = 0;
  clearProbeTimer();
  probeHealthNow({ restart: true });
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
    btn.addEventListener('click', restartProbeNow);
    el.appendChild(msg);
    el.appendChild(document.createTextNode(' '));
    el.appendChild(btn);
    el.hidden = false;
  }
  if (!_probeTimer && !_probeCtrl) {
    scheduleProbe();
  }
}

export function reportOnline() {
  if (!_offline) return;
  _offline = false;
  _probeStep = 0;
  clearProbeTimer();
  abortInFlightProbe();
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
    if (_offline) {
      restartProbeNow();
    } else {
      window.fetch('/api/health', { cache: 'no-store' }).then(reportOnline, () => {});
    }
  });
}

if (typeof document !== 'undefined') {
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) {
      clearProbeTimer();
      abortInFlightProbe();
    } else if (_offline) {
      restartProbeNow();
    }
  });
}
