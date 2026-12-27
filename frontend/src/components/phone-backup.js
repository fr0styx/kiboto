// "Back up my phone" (B8): the Immich app backs up a phone's photos to this server. The card
// shows Immich's address as a 1-tap copy button on phones (with a collapsible QR for another phone)
// and a QR code + four steps on desktop; with sign-in passed through (Immich connected to Kiboto's
// sign-in, M3) the app's "Sign in with Kiboto" button does the rest. Without Immich it points to the
// app catalog.
import { api } from '../api.js';
import { t } from '../i18n.js';
import { html, raw } from '../html.js';
import { uiCard } from '../ui/primitives.js';
import { copyText } from '../utils.js';
import '../styles/phone-backup-lazy.css';

const CARD_ID = 'phone-backup-card';

export function phoneBackupHtml(s, qrSvg = '', personal = false) {
  const url = (s && (s.url || s.detected)) || '';
  if (!url) {
    if (personal)
      return html`<p class="kb-muted">${t('immich.need_address', 'An administrator sets the Immich address first')}</p>`;
    return html`<p class="kb-muted">${t('phone.no_immich', 'Immich backs up the photos and videos on your phone to this server, automatically. Install it from the app catalog first.')}</p>
      <button type="button" class="btn-pill-toggle is-primary" data-phone-open="catalog">${t('phone.open_catalog', 'Open the app catalog')}</button>`;
  }
  const signIn = s.sso
    ? t('phone.step3_sso', 'Tap "Sign in with Kiboto" and use your Kiboto account.')
    : t('phone.step3', 'Sign in with your Immich account.');
  return html`<div class="phone-backup-connect">
      <div class="phone-backup-actions">
        <button type="button" class="btn-pill-toggle is-primary phone-copy-btn" data-phone-copy="${url}">
          ${t('mph.copy_url', 'Copy server URL')}
        </button>
        ${
          qrSvg
            ? html`<button type="button" class="btn-pill-toggle phone-qr-toggle" data-phone-qr-toggle aria-expanded="false">
                ${t('fmshare.show_qr', 'Show the QR code')}
              </button>`
            : raw('')
        }
      </div>
      <code class="phone-backup-url" translate="no">${url}</code>
      <span class="phone-copy-status" data-phone-copy-status role="status" aria-live="polite" hidden></span>
    </div>
    <div class="kb-row phone-backup">
      <div class="phone-qr" aria-hidden="true">${raw(qrSvg)}</div>
      <ol class="kb-list phone-steps">
        <li>${t('phone.step1', 'Install the Immich app on your phone (App Store or Google Play).')}</li>
        <li>${t('phone.step2', 'Open it and scan this code, or type the address:')} <code>${url}</code></li>
        <li>${signIn}</li>
        <li>${t('phone.step4', 'Tap the cloud icon and turn on backup. Photos you take from now on are copied here.')}</li>
      </ol>
    </div>
    <p class="kb-muted">${t('phone.away', 'Away from home, the phone backs up when it can reach this server, for example through Tailscale (Network).')}</p>
    ${
      s.phone_done
        ? html`<p class="kb-muted">✓ ${t('phone.done_note', 'You said your phone backs up here.')}</p>`
        : html`<button type="button" class="btn-pill-toggle" data-phone-done>${t('phone.done', 'Done, my phone backs up')}</button>`
    }`;
}

async function qrFor(url) {
  try {
    const { default: QRCode } = await import('qrcode');
    return await QRCode.toString(url, {
      type: 'svg',
      margin: 1,
      width: 132,
      color: { dark: '#000000', light: '#ffffff' },
    });
  } catch {
    return '';
  }
}

export async function renderPhoneBackup(card, personal = false) {
  let s;
  try {
    s = await api.get('/api/immich');
  } catch {
    if (personal) card.textContent = t('gs.check_failed', 'Could not refresh. Check your connection and try again.');
    else card.hidden = true;
    return;
  }
  card.hidden = false;
  const url = s.url || s.detected || '';
  const qr = url ? await qrFor(url) : '';
  card.innerHTML = uiCard({
    title: t('phone.title', 'Back up my phone'),
    body: String(phoneBackupHtml(s, qr, personal)),
    variant: 'boxed',
  });
  card.querySelector('[data-phone-copy]')?.addEventListener('click', async (e) => {
    const btn = /** @type {HTMLButtonElement} */ (e.currentTarget);
    const val = btn.dataset.phoneCopy || '';
    if (!val) return;
    try {
      await copyText(val);
      const statusEl = /** @type {HTMLElement | null} */ (card.querySelector('[data-phone-copy-status]'));
      const copied = t('mph.copied_url', 'Server URL copied');
      if (statusEl) {
        statusEl.textContent = copied;
        statusEl.hidden = false;
      }
      btn.textContent = copied;
      window.setTimeout(() => {
        if (btn.isConnected) btn.textContent = t('mph.copy_url', 'Copy server URL');
      }, 2200);
    } catch {
      /* clipboard blocked */
    }
  });
  card.querySelector('[data-phone-qr-toggle]')?.addEventListener('click', (e) => {
    const btn = /** @type {HTMLButtonElement} */ (e.currentTarget);
    const wrap = card.querySelector('.phone-backup');
    if (!wrap) return;
    const open = !wrap.classList.contains('is-qr-open');
    wrap.classList.toggle('is-qr-open', open);
    btn.setAttribute('aria-expanded', open ? 'true' : 'false');
    btn.textContent = open ? t('common.close', 'Close') : t('fmshare.show_qr', 'Show the QR code');
  });
  card.querySelector('[data-phone-done]')?.addEventListener('click', async () => {
    try {
      await api.put('/api/immich/phone', { done: true });
    } catch {
      card.textContent = t('gs.check_failed', 'Could not refresh. Check your connection and try again.');
      return;
    }
    renderPhoneBackup(card, personal);
  });
  card.querySelector('[data-phone-open]')?.addEventListener('click', (e) => {
    window.openManagementSection?.(e.currentTarget.dataset.phoneOpen);
  });
}

/** Adds the card after the Immich settings in AI settings → Index. */
export async function installPhoneBackup(mount) {
  if (!mount) return;
  let card = document.getElementById(CARD_ID);
  if (!card) {
    card = Object.assign(document.createElement('div'), { id: CARD_ID });
    mount.insertAdjacentElement('afterend', card);
  }
  await renderPhoneBackup(card);
}
