/**
 * Zero-VPN Family Remote Access Wizard (Batch 4.2).
 * Guides families through Tailscale Funnel or Cloudflare Tunnel via
 * GET /api/network/zero-vpn/plan with zero Kiboto cloud relay.
 */
import { api } from '../api.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { showToast } from '../toast.js';
import { openCanvasDialog, closeCanvasDialog } from './kb-dialog.js';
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
      ? html`<div class="kb-zvpn-url-row">
          <p class="kb-zvpn-url">
            <a href="${p.public_url}" target="_blank" rel="noopener noreferrer">${p.public_url}</a>
          </p>
          <button type="button" class="btn-pill-toggle is-small" data-zvpn-copy="${p.public_url}">
            ${t('zvpn.copy_url', 'Copy link')}
          </button>
          <div class="kb-zvpn-qr" data-zvpn-qr="${p.public_url}" data-i18n-aria-label="zvpn.qr_label" aria-label="${t('zvpn.qr_label', 'Phone QR code')}"></div>
        </div>`
      : '';
    let ctaHtml = '';
    if (p.id === 'tailscale_funnel' && !p.ready && p.connected) {
      ctaHtml = html`<div class="kb-zvpn-cta">
        <button type="button" class="btn-pill-toggle is-small is-primary" data-zvpn-enable-funnel>
          ${t('zvpn.enable_funnel', 'Enable Tailscale Funnel')}
        </button>
      </div>`;
    } else if (p.id === 'cloudflare_tunnel' && !p.ready) {
      ctaHtml = html`<div class="kb-zvpn-cta">
        <button type="button" class="btn-pill-toggle is-small is-primary" data-zvpn-install-cf>
          ${t('zvpn.install_cf', 'Install Cloudflare Tunnel')}
        </button>
      </div>`;
    }
    return html`<article class="kb-bundle-card" data-zvpn-provider="${p.id || ''}">
      <div class="kb-bundle-card-head">
        <h3 class="kb-bundle-title">${p.name || p.id || ''}</h3>
        <div class="kb-bundle-pills">${pills}</div>
      </div>
      ${urlHtml}
      <ol class="kb-zvpn-steps">
        ${steps}
      </ol>
      ${ctaHtml}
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
  dlg.className = 'kb-dialog kb-dialog--lg';
  dlg.setAttribute('closedby', 'any');
  dlg.setAttribute('aria-labelledby', 'zvpn-dlg-title');

  const close = () => {
    closeCanvasDialog(dlg);
    dlg.remove();
  };

  dlg.innerHTML = html`<header class="kb-dialog-head">
      <span class="kb-dialog-icon" aria-hidden="true"><svg class="ic" aria-hidden="true"><use href="#i-globe"/></svg></span>
      <div class="kb-dialog-titles">
        <h2 id="zvpn-dlg-title" class="kb-dialog-title">${t('zvpn.title', 'Family access without a VPN')}</h2>
      </div>
      <button type="button" class="kb-dialog-close" data-dialog-close aria-label="${t('common.close', 'Close')}">×</button>
    </header>
    <div class="kb-dialog-body" id="zvpn-body">
      <p class="dr-intro">${t('zvpn.loading', 'Checking remote access options…')}</p>
    </div>
    <footer class="kb-dialog-foot">
      <button type="button" class="btn-pill-toggle" id="zvpn-refresh">${t('zvpn.refresh', 'Refresh')}</button>
      <button type="button" class="btn-pill-toggle is-primary" id="zvpn-close" data-dialog-close>${t('dg.close', 'Close')}</button>
    </footer>`;

  document.body.append(dlg);

  const hydrateQrCodes = async (root) => {
    const boxes = [...root.querySelectorAll('[data-zvpn-qr]')];
    if (!boxes.length) return;
    try {
      const { default: QRCode } = await import('qrcode');
      for (const box of boxes) {
        const text = box.getAttribute('data-zvpn-qr') || '';
        if (!text) continue;
        const svg = await QRCode.toString(text, { type: 'svg', margin: 1, width: 120 });
        box.innerHTML = svg;
      }
    } catch {
      /* qrcode optional in minimal environments */
    }
  };

  const load = async () => {
    const body = dlg.querySelector('#zvpn-body');
    if (!body) return;
    try {
      const plan = await api.get('/api/network/zero-vpn/plan');
      body.innerHTML = renderZeroVpnPlanHtml(plan);
      await hydrateQrCodes(body);
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      body.innerHTML = html`<p class="fw-error" role="alert">
        ${t('zvpn.load_failed', 'Could not load remote access options: {error}', { error: msg })}
      </p>`;
    }
  };

  dlg.addEventListener('click', async (e) => {
    const target = e.target instanceof Element ? e.target : null;
    const copyBtn = target?.closest('[data-zvpn-copy]');
    if (copyBtn) {
      const url = copyBtn.getAttribute('data-zvpn-copy') || '';
      try {
        await navigator.clipboard?.writeText(url);
        showToast(t('zvpn.copied', 'Link copied to clipboard.'), 'success');
      } catch {
        showToast(url, 'info');
      }
      return;
    }
    const enableBtn = target?.closest('[data-zvpn-enable-funnel]');
    if (enableBtn) {
      enableBtn.setAttribute('disabled', 'true');
      try {
        await api.put('/api/network/public-links', { enabled: true });
        showToast(t('zvpn.funnel_enabled', 'Family access via Tailscale Funnel enabled.'), 'success');
        await load();
      } catch (err) {
        enableBtn.removeAttribute('disabled');
        if (err?.error === 'cancelled' || err?.status === 428) return;
        const msg = err instanceof Error ? err.message : String(err);
        showToast(t('zvpn.enable_failed', 'Could not enable Funnel: {error}', { error: msg }), 'error');
      }
      return;
    }
    if (target?.closest('[data-zvpn-install-cf]')) {
      close();
      try {
        const mgmt = await import('./management.js');
        if (typeof mgmt.openAppDeployModal === 'function') mgmt.openAppDeployModal('cloudflared');
      } catch {
        /* ignore */
      }
    }
  });

  dlg.querySelector('#zvpn-refresh')?.addEventListener('click', () => {
    load();
  });

  openCanvasDialog(dlg, { onClose: () => dlg.remove() });
  await load();
  return dlg;
}
