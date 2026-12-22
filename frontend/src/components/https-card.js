/**
 * HTTPS at home (audit A9) on Away from home: a Let's Encrypt certificate for the Dynamic DNS name,
 * proved with a DNS record (no open port needed), renewed by itself. Off by default.
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { escapeHtml } from '../utils.js';
import { showConfirmToast } from '../toast.js';

/** The status line. */
export function httpsStatus(st) {
  if (!st || !st.enabled) return t('https.st_off', 'Off');
  if (st.last_error) return t('https.st_error', 'No certificate: {error}', { error: st.last_error });
  if (st.has_cert) {
    return st.serving
      ? t('https.st_on', 'https://{name}:{port} works; the certificate renews by itself ({days} days left).', {
          name: st.hostname,
          port: st.port,
          days: st.days_left,
        })
      : t('https.st_cert', 'Certificate ready for {name} ({days} days left).', {
          name: st.hostname,
          days: st.days_left,
        });
  }
  return t('https.st_none', 'On: press "Get a certificate".');
}

/** The status line's dot (lookfix-8, the SettingsAway board). */
export function httpsTone(st) {
  if (!st || !st.enabled) return 'off';
  if (st.last_error) return 'warn';
  return st.has_cert ? 'on' : 'warn';
}

function html(st) {
  return `
    <div class="nsv-row-3">
      <div class="nsv-row-4">
        <span class="nsv-fs18" aria-hidden="true">🔒</span>
        <div>
          <div class="nsv-fs13-bold-strong" id="https-title">${escapeHtml(t('https.title', 'HTTPS at home'))}</div>
          <div class="nsv-xs-muted" id="https-status" aria-live="polite" data-tone="${httpsTone(st)}">${escapeHtml(httpsStatus(st))}</div>
        </div>
      </div>
      <input type="checkbox" role="switch" class="sth-switch" id="https-toggle" aria-labelledby="https-title"${st.enabled ? ' checked' : ''}${st.ddns_ready ? '' : ' disabled'}>
    </div>
    <div class="nsv-xs-muted-2">${escapeHtml(
      st.ddns_ready
        ? t(
            'https.help',
            "A Let's Encrypt certificate for {name}, proved through your Dynamic DNS service, so browsers trust https://{name}:{port}. Kiboto must be reachable on port {port} (map it in the container settings), and at home the name must lead to this Kiboto (your router or local DNS).",
            { name: st.ddns_hostname, port: st.port }
          )
        : t('https.need_ddns', 'Set up Dynamic DNS above first: the certificate is for that name.')
    )}</div>
    ${
      st.enabled
        ? `<div class="ddns-actions">
      <button type="button" class="btn-pill-toggle is-small" id="https-get">${escapeHtml(st.has_cert ? t('https.renew', 'Renew now') : t('https.get', 'Get a certificate'))}</button>
    </div>
    <div class="nsv-xs-muted-2">${escapeHtml(t('https.terms', "Getting a certificate accepts the Let's Encrypt Subscriber Agreement:"))} <a href="${escapeHtml(st.terms)}" target="_blank" rel="noopener">letsencrypt.org/repository</a></div>`
        : ''
    }
    <div class="ddns-error" id="https-error" role="alert" hidden></div>`;
}

/** Turning it on accepts the Let's Encrypt Subscriber Agreement: said, with the agreement one
 *  click away, and only a yes turns it on (the server refuses it without accept_terms). */
export function askTerms(st, go) {
  const link = `<a href="${escapeHtml(st.terms || 'https://letsencrypt.org/repository/')}">${escapeHtml(
    t('https.terms_read', 'Read the Subscriber Agreement')
  )}</a>`;
  showConfirmToast(
    t('https.ask_title', 'Turn on HTTPS at home?'),
    `${escapeHtml(
      t(
        'https.ask_msg',
        "Kiboto asks Let's Encrypt, a free certificate authority, for a certificate for {name}, and renews it by itself. Turning this on accepts the Let's Encrypt Subscriber Agreement for your household.",
        { name: st.ddns_hostname || '' }
      )
    )} ${link}`,
    go,
    null,
    { okText: t('https.ask_ok', 'Accept and turn on'), allowHtml: true, destructive: false }
  );
}

export async function renderHttpsCard(mount = document.getElementById('https-card')) {
  if (!mount) return null;
  let st;
  try {
    st = await api.get('/api/network/https');
  } catch {
    mount.hidden = true;
    return null;
  }
  mount.innerHTML = html(st);
  mount.hidden = false;
  const err = /** @type {HTMLElement} */ (mount.querySelector('#https-error'));
  const fail = (e) => {
    err.textContent = e instanceof Error ? e.message : String(e);
    err.hidden = false;
  };
  const turn = async (on) => {
    try {
      await api.put('/api/network/https', {
        enabled: on,
        staging: !!st.staging,
        ...(on ? { accept_terms: true } : {}),
      });
      await renderHttpsCard(mount);
    } catch (e) {
      fail(e);
    }
  };
  const toggle = /** @type {HTMLInputElement | null} */ (mount.querySelector('#https-toggle'));
  toggle?.addEventListener('change', () => {
    toggle.checked = !!st.enabled; // the switch moves once the answer says so, after the agreement's yes
    if (st.enabled) turn(false);
    else askTerms(st, () => turn(true));
  });
  mount.querySelector('#https-get')?.addEventListener('click', async (e) => {
    const btn = /** @type {HTMLButtonElement} */ (e.currentTarget);
    const label = btn.textContent;
    btn.disabled = true;
    btn.textContent = t('https.working', "Asking Let's Encrypt (about a minute)…");
    try {
      await api.post('/api/network/https/certificate', {});
      await renderHttpsCard(mount);
    } catch (e2) {
      fail(e2);
      btn.disabled = false;
      btn.textContent = label; // no longer asking (OS9-UI-23l)
    }
  });
  return st;
}
