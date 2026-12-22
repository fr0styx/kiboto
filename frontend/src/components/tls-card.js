/**
 * Built-in HTTPS (2 Dec 2026): the web port answers https:// with this NAS's own certificate, made
 * by its own certificate authority. The card says what the certificate covers, switches the
 * http-to-https redirect, and offers the authority's certificate with the steps to trust it on
 * each kind of device (after that, no browser warning).
 */
import { api } from '../api.js';
import { formatDateTime } from '../format.js';
import { t } from '../i18n.js';
import { escapeHtml } from '../utils.js';
import { bindMore, morePart, moreButton } from './management/away-row.js';

/** The status line. */
export function tlsStatus(b) {
  if (!b || !b.enabled)
    return t('tls.st_off', 'Off: KIBOTO_BUILTIN_HTTPS is switched off (a proxy in front does HTTPS).');
  if (!b.ready || !b.serving) return t('tls.st_starting', 'Starting: the certificate is being made.');
  const until = b.valid_until ? formatDateTime(new Date(b.valid_until * 1000)) : '';
  return t(
    'tls.st_on',
    'On: https://{name}:{port}, with this Kiboto’s own certificate (renewed by itself; valid until {until}).',
    {
      name: (b.names || []).find((n) => n.endsWith('.local')) || 'kiboto.local',
      port: b.port,
      until,
    }
  );
}

const STEPS = () => [
  [
    'Windows',
    t(
      'tls.step_windows',
      'Download the Windows file (.cer) and open it. Choose Install Certificate, then Local Machine, then "Place all certificates in the following store", and pick Trusted Root Certification Authorities. Restart the browser.'
    ),
  ],
  [
    'macOS',
    t(
      'tls.step_macos',
      'Download the certificate (.crt) and open it: Keychain Access adds it. Double-click it there, open Trust and set "When using this certificate" to Always Trust.'
    ),
  ],
  [
    'iPhone / iPad',
    t(
      'tls.step_ios',
      'Open the certificate on the device (Safari, Files or AirDrop), then Settings, Profile Downloaded, Install. Then turn it on in Settings, General, About, Certificate Trust Settings.'
    ),
  ],
  [
    'Android',
    t(
      'tls.step_android',
      'Download the certificate, then Settings, Security, More security settings, Encryption and credentials, Install a certificate, CA certificate, and choose the file.'
    ),
  ],
  [
    'Linux',
    t(
      'tls.step_linux',
      'Copy the certificate to /usr/local/share/ca-certificates/kiboto-local-ca.crt and run: sudo update-ca-certificates'
    ),
  ],
  [
    'Firefox',
    t(
      'tls.step_firefox',
      'Firefox keeps its own list: Settings, Privacy and Security, Certificates, View Certificates, Authorities, Import, and tick "Trust this CA to identify websites".'
    ),
  ],
];

/** The status line's dot (lookfix-8, the SettingsAway board). */
export function tlsTone(b) {
  if (!b || !b.enabled) return 'off';
  return b.ready && b.serving ? 'on' : 'warn';
}

/** A row like the board's: the status, and Change… opening the redirect switch and the trust steps under it. */
function html(b) {
  const on = !!(b && b.enabled && b.ready);
  const names = on ? (b.names || []).join(', ') : '';
  const steps = STEPS()
    .map(([os, text]) => `<li><strong>${escapeHtml(os)}:</strong> ${escapeHtml(text)}</li>`)
    .join('');
  return `
    <div class="nsv-row-3">
      <div class="nsv-row-4">
        <span class="nsv-fs18" aria-hidden="true">🔐</span>
        <div>
          <div class="nsv-fs13-bold-strong" id="tls-title">${escapeHtml(t('tls.title', 'HTTPS on this Kiboto'))}</div>
          <div class="nsv-xs-muted" id="tls-status" aria-live="polite" data-tone="${tlsTone(b)}">${escapeHtml(tlsStatus(b))}</div>
        </div>
      </div>
      ${on ? moreButton('tls-more', t('setcv.change', 'Change…')) : ''}
    </div>
    ${
      on
        ? `${morePart('tls-more')}
    <label class="away-sw-row">
      <span class="away-sw-text"><span class="nsv-fs13-bold-strong">${escapeHtml(t('tls.redirect_on', 'http:// goes to https://'))}</span>
        <span class="nsv-xs-muted-2" id="tls-redirect-help">${escapeHtml(t('tls.redirect_help', 'A browser opening http:// from another device is sent on to https:// on the same port. Scripts, apps and the machine’s own front panel stay on http://.'))}</span></span>
      <input type="checkbox" role="switch" class="sth-switch" id="tls-redirect" aria-describedby="tls-redirect-help"${b.redirect ? ' checked' : ''}>
    </label>
    <div class="nsv-xs-muted-2" id="tls-names">${escapeHtml(t('tls.names', 'The certificate covers: {names}', { names }))}</div>
    <div class="nsv-fs13-bold-strong">${escapeHtml(t('tls.trust_title', 'Trust this Kiboto on your devices'))}</div>
    <div class="nsv-xs-muted-2">${escapeHtml(t('tls.trust_help', 'Until a device trusts this Kiboto’s certificate authority, its browser warns once that the connection is not private. The authority can vouch only for this Kiboto’s home-network names and addresses, never for a website on the internet.'))}</div>
    <div class="ddns-actions">
      <button type="button" class="btn-pill-toggle is-small" id="tls-ca-pem">${escapeHtml(t('tls.download', 'Download the certificate (.crt)'))}</button>
      <button type="button" class="btn-pill-toggle is-small" id="tls-ca-der">${escapeHtml(t('tls.download_windows', 'For Windows (.cer)'))}</button>
    </div>
    <div class="nsv-xs-muted-2" id="tls-fingerprint">${escapeHtml(t('tls.fingerprint', '{name}, SHA-256 fingerprint: {fp}', { name: b.ca_name || '', fp: b.ca_fingerprint || '' }))}</div>
    <details class="nsv-xs-muted-2" id="tls-steps"><summary>${escapeHtml(t('tls.steps', 'How to trust it on each device'))}</summary><ul>${steps}</ul></details>
    </div>`
        : ''
    }
    <div class="ddns-error" id="tls-error" role="alert" hidden></div>`;
}

export async function renderTlsCard(mount = document.getElementById('tls-card')) {
  if (!mount) return null;
  let st;
  try {
    st = await api.get('/api/network/https');
  } catch {
    mount.hidden = true;
    return null;
  }
  const b = st && st.builtin;
  mount.innerHTML = html(b);
  mount.hidden = false;
  const err = /** @type {HTMLElement} */ (mount.querySelector('#tls-error'));
  const fail = (e) => {
    err.textContent = e instanceof Error ? e.message : String(e);
    err.hidden = false;
  };
  bindMore(mount);
  mount.querySelector('#tls-redirect')?.addEventListener('change', async () => {
    try {
      await api.put('/api/network/https/builtin', { redirect: !b.redirect });
      await renderTlsCard(mount);
    } catch (e) {
      /** @type {HTMLInputElement} */ (mount.querySelector('#tls-redirect')).checked = !!b.redirect; // as it was
      fail(e);
    }
  });
  mount.querySelector('#tls-ca-pem')?.addEventListener('click', () => {
    api.downloadBlob('/api/network/https/ca?format=pem', 'kiboto-local-ca.crt').catch(fail);
  });
  mount.querySelector('#tls-ca-der')?.addEventListener('click', () => {
    api.downloadBlob('/api/network/https/ca?format=der', 'kiboto-local-ca.cer').catch(fail);
  });
  return st;
}
