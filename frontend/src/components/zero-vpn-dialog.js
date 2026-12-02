/**
 * Zero-VPN Family Remote Access Wizard (Batch 4.2).
 * Guides families through Tailscale Funnel or Cloudflare Tunnel via
 * GET /api/network/zero-vpn/plan with zero Kiboto cloud relay.
 */
import { api } from '../api.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import '../styles/bundles-lazy.css';

const DLG_ID = 'zero-vpn-wizard-dialog';

/** Build the body HTML for a zero-VPN plan returned by GET /api/network/zero-vpn/plan. */
export function renderZeroVpnPlanHtml(plan) {
  const providers = Array.isArray(plan?.providers) ? plan.providers : [];
  const apps = Array.isArray(plan?.apps) ? plan.apps : [];
  const recommended = String(plan?.recommended || '');

  const providerCards = providers.map((p) => {
    const isRec = Boolean(p.id && p.id === recommended);
    const pills = [
      isRec && html`<span class="kb-bundle-pill kb-bundle-pill--ok">${t('zvpn.recommended', 'Recommended')}</span>`,
      html`<span class="kb-bundle-pill${p.ready ? ' kb-bundle-pill--ok' : ''}"
        >${p.ready ? t('zvpn.status_ready', 'Ready') : t('zvpn.status_setup', 'Needs setup')}</span
      >`,
      html`<span class="kb-bundle-pill"
        >${
          p.requires_domain ? t('zvpn.own_domain', 'Uses your own domain') : t('zvpn.no_domain', 'No domain needed')
        }</span
      >`,
    ];
    const keyed = Array.isArray(p.step_keys) ? p.step_keys : null;
    const steps = keyed
      ? keyed.map((k) => html`<li>${t(k.key, k.text, k.params || {})}</li>`)
      : (Array.isArray(p.steps) ? p.steps : []).map((step) => html`<li>${step}</li>`);
    const urlHtml = p.public_url
      ? html`<p class="kb-zvpn-url">
          <a href="${p.public_url}" target="_blank" rel="noopener noreferrer">${p.public_url}</a>
        </p>`
      : '';
    return html`<article class="kb-bundle-card" data-zvpn-provider="${p.id || ''}">
      <div class="kb-bundle-card-head">
        <h3 class="kb-bundle-title">${p.name || p.id || ''}</h3>
        <div class="kb-bundle-pills">${pills}</div>
      </div>
      ${urlHtml}
      <ol class="kb-zvpn-steps">
        ${steps}
      </ol>
    </article>`;
  });

  const appChips = apps.map(
    (a) => html`<span class="kb-bundle-pill">${a.name || a.id || ''}${a.port ? ` :${a.port}` : ''}</span>`
  );

  return html`<p class="dr-intro">
      ${t(
        'zvpn.privacy_note',
        'Let family open Family Portal, photos, and media from any phone or laptop without installing a VPN app. Traffic goes straight to your NAS with zero Kiboto cloud relay.'
      )}
    </p>
    <div class="kb-bundles-grid">${providerCards}</div>
    ${
      apps.length
        ? html`<div class="kb-zvpn-apps">
            <div class="kb-zvpn-apps-label">${t('zvpn.family_targets', 'Ready to share with family')}</div>
            <div class="kb-bundle-pills">${appChips}</div>
          </div>`
        : ''
    }`;
}

/** Open the Zero-VPN Family Remote Access wizard dialog. */
export async function openZeroVpnDialog() {
  document.getElementById(DLG_ID)?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = DLG_ID;
  dlg.className = 'drive-guide drive-guide--wide';
  dlg.setAttribute('closedby', 'any');
  dlg.setAttribute('aria-labelledby', 'zvpn-dlg-title');

  const close = () => {
    try {
      dlg.close();
    } catch {
      /* already closed */
    }
    dlg.remove();
  };

  dlg.innerHTML = html`<h2 id="zvpn-dlg-title" class="drive-guide-title">
      ${t('zvpn.title', 'Family access without a VPN')}
    </h2>
    <div id="zvpn-body">
      <p class="dr-intro">${t('zvpn.loading', 'Checking remote access options…')}</p>
    </div>
    <div class="drive-guide-actions">
      <button type="button" class="btn-pill-toggle" id="zvpn-refresh">${t('zvpn.refresh', 'Refresh')}</button>
      <button type="button" class="btn-pill-toggle is-primary" id="zvpn-close">${t('dg.close', 'Close')}</button>
    </div>`;

  document.body.append(dlg);
  dlg.addEventListener('click', (e) => {
    if (e.target === dlg) close();
  });
  dlg.querySelector('#zvpn-close')?.addEventListener('click', close);

  const load = async () => {
    const body = dlg.querySelector('#zvpn-body');
    if (!body) return;
    try {
      const plan = await api.get('/api/network/zero-vpn/plan');
      body.innerHTML = renderZeroVpnPlanHtml(plan);
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      body.innerHTML = html`<p class="fw-error" role="alert">
        ${t('zvpn.load_failed', 'Could not load remote access options: {error}', { error: msg })}
      </p>`;
    }
  };

  dlg.querySelector('#zvpn-refresh')?.addEventListener('click', () => {
    load();
  });

  if (typeof dlg.showModal === 'function') dlg.showModal();
  await load();
  return dlg;
}
