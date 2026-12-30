// Music's own settings (Settings › Apps › Music), until a small Music app takes them. A dialog over
// Settings, as Home Assistant's, with what used to sit in Cinema settings › Music on your phone:
// - Kiboto's own music server (music-own.js): the household switch, the Music folders' counts, "Look for
//   new music", how the library keeps up and the kept conversions (administrators);
// - Connect a phone (here): the address a player is given, the person's user name, and the address as a
//   QR code (the qrcode library already used by Calendar and Away from home). Only over https://: the
//   server never answers players over plain http://, so a page opened that way says how to get HTTPS;
// - Navidrome for phone players (music-phone.js), for adults.
// The words are their own part (musset), loaded only when the dialog opens.
import { api } from '../api.js';
import { html } from '../html.js';
import { loadTexts, t } from '../i18n.js';
import { copyText } from '../utils.js';
import { bindMusic, musicCardHtml } from './music-phone.js';
import { openCanvasDialog, closeCanvasDialog } from './kb-dialog.js';
import '../styles/music-settings-lazy.css';

await loadTexts('musset');

const ID = 'music-settings-dialog';
const w = () => /** @type {any} */ (window);

/** The address a phone player is given: this page's own https:// address, else '' (none works). */
export function playerAddress(loc = window.location) {
  return loc.protocol === 'https:' && loc.host ? `https://${loc.host}` : '';
}

/** Connect a phone: o = GET /api/music/own. Nothing while the server is off or the person may not use it. */
export function connectHtml(o, loc = window.location) {
  if (!o || !o.on || !o.may_use) return '';
  const address = playerAddress(loc);
  const head = html`<h3 class="mus-sec-h" id="mus-connect-h">${t('musset.connect', 'Connect a phone')}</h3>`;
  if (!address)
    return html`<section class="mus-sec" aria-labelledby="mus-connect-h" data-mus-connect>${head}
      <div class="mus-group"><div class="mus-row"><span class="mus-row-text">
        <span class="mus-row-l">${t('musset.https_title', 'Needs an https:// address')}</span>
        <span class="mus-row-n">${t('musset.https_need', 'Phone players need Kiboto’s https:// address. This page is open at a plain http:// address, and the music server never answers players that way: their passwords would travel unencrypted. Set up HTTPS, or open Kiboto at its Tailscale https:// address, then connect phones from there.')}</span></span>
        <button type="button" class="btn-pill-toggle" data-mus="away">${t('musset.https_link', 'Set up HTTPS: Settings › Away from home')}</button></div></div>
    </section>`;
  const step = (n, words) => html`<li><span class="mus-stepn" aria-hidden="true">${n}</span><span>${words}</span></li>`;
  const isPhone = typeof document !== 'undefined' && document.body?.classList?.contains('phone-shell');
  const qrBox = html`<div class="mus-qrbox"><span class="mus-qr" role="img" aria-label="${t('musset.qr', 'QR code with the music server’s address')}" data-i18n-aria-label="musset.qr" data-mus-qr="${address}"></span></div>`;
  const phoneCopy = isPhone
    ? html`<div class="mus-phone-connect">
        <button type="button" class="btn-pill-toggle is-primary mus-copy-btn" data-mus-copy="${address}"><svg class="zi" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-clipboard-list" /></svg><span>${t('mph.copy_url', 'Copy server URL')}</span></button>
        <p class="vset-said" role="status" aria-live="polite" data-mus-copy-status></p>
        <details class="mus-qr-details">
          <summary class="btn-pill-toggle mus-qr-toggle">${t('fmshare.show_qr', 'Show the QR code')}</summary>
          ${qrBox}
        </details>
      </div>`
    : '';
  return html`<section class="mus-sec" aria-labelledby="mus-connect-h" data-mus-connect>${head}
    <div class="mus-group">
      ${phoneCopy}
      <div class="mus-pad mus-connect-row">
        <ol class="mus-steps">
          ${step(1, t('musset.step_player', 'Install a player that speaks Subsonic or OpenSubsonic, such as Symfonium on Android or Amperfy on an iPhone.'))}
          ${step(2, html`${t('musset.step_server', 'Add this server, or scan the code with the phone:')} <code class="jtv-code" translate="no">${address}</code>`)}
          ${step(3, t('musset.step_signin', 'Sign in with your user name {user} and a music phone password. Each phone gets its own.', { user: o.user || '' }))}
        </ol>
        ${isPhone ? '' : qrBox}
      </div>
      <div class="mus-row"><span class="mus-row-text"><span class="mus-row-l">${t('musset.make', 'Make a music phone password')}</span>
        <span class="mus-row-n">${t('musset.where', 'Music phone passwords and music keys are made and removed in My account › Music.')}</span></span>
        <button type="button" class="btn-pill-toggle is-primary" data-mus="passwords">${t('musset.open_account', 'Open My account')}</button></div>
    </div>
  </section>`;
}

/** Draws the QR code of the address into its box (an SVG the qrcode library drew, parsed, not pasted).
 *  No code (the library could not load): the box goes and the address stays written. */
export async function fillConnectQr(root) {
  const box = /** @type {HTMLElement | null} */ (root?.querySelector('[data-mus-qr]') || null);
  if (!box) return false;
  try {
    const { qrSvg } = await import('./remote-access.js');
    const svg = await qrSvg(box.dataset.musQr || '');
    if (svg) {
      const doc = new DOMParser().parseFromString(svg, 'image/svg+xml');
      box.replaceChildren(document.importNode(doc.documentElement, true));
    }
  } catch {
    // no code drawn: the address is written beside it
  }
  if (!box.firstChild) box.closest('.mus-qrbox')?.remove();
  return Boolean(box.firstChild);
}

/** The dialog's body: the music server's card (with Navidrome for adults), then Connect a phone. */
export function bodyHtml(own, phone) {
  const m = phone ? { ...phone, own } : { navidrome: false, own };
  return html`<div class="mus-card" data-vset-body="music">${musicCardHtml(m)}</div>
    <div data-mus-connect-mount>${connectHtml(own)}</div>`;
}

/**
 * Opens Music's settings. http: the API (tests pass their own). Resolves to the dialog once its parts
 * are drawn; `after` runs when it closes.
 */
export async function openMusicSettings(http = api, after = () => {}) {
  document.getElementById(ID)?.remove();
  const [own, phone] = await Promise.all([
    http.get('/api/music/own').catch(() => null),
    http.get('/api/music/phone').catch(() => null), // Navidrome: adults
  ]);
  const dlg = document.createElement('dialog');
  dlg.id = ID;
  dlg.className = 'kb-sheet kb-sheet--side mus-dialog';
  dlg.dataset.sheet = 'side';
  dlg.setAttribute('closedby', 'any');
  dlg.setAttribute('aria-labelledby', `${ID}-title`);
  // the title takes the focus when it opens (not the first switch, nor the scrolling body)
  dlg.innerHTML = String(html`<header class="kb-dialog-head kb-sheet-head mus-head sth-head-text">
      <div class="kb-dialog-titles">
        <button type="button" class="mus-back" data-mus-close><span aria-hidden="true">‹</span>${t('setx.apps', 'Apps')}</button>
        <span class="sth-crumb">${t('mgmt.title', 'Settings')} › ${t('setx.apps', 'Apps')}</span>
        <h2 id="${ID}-title" class="sth-title" tabindex="-1" autofocus>${t('catalog.sf_music', 'Music')}</h2>
        <p class="sth-line">${t('musset.intro', 'Phone and computer players play the household’s music from Kiboto. These settings were in Cinema settings before.')}</p>
      </div>
      <button type="button" class="kb-dialog-close" data-mus-close aria-label="${t('common.close', 'Close')}" data-i18n-aria-label="common.close">×</button>
    </header>
    <div class="kb-dialog-body kb-sheet-body mus-body">${bodyHtml(own, phone)}</div>
    <footer class="kb-dialog-foot kb-sheet-foot mus-foot"><button type="button" class="btn-pill-toggle" data-mus-close>${t('dg.close', 'Close')}</button></footer>`);
  document.body.appendChild(dlg);
  const body = /** @type {HTMLElement} */ (dlg.querySelector('.mus-body'));
  const connect = () => /** @type {HTMLElement | null} */ (body.querySelector('[data-mus-connect-mount]'));
  const bound = bindMusic({
    body,
    http,
    own,
    navidrome: Boolean(phone),
    onOwn: (next) => {
      const mount = connect();
      if (!mount) return;
      mount.innerHTML = String(connectHtml(next));
      fillConnectQr(mount);
    },
  });
  let closed = false;
  const finish = () => {
    if (closed) return;
    closed = true;
    bound.destroy();
    dlg.remove();
    after();
  };
  const close = () => {
    closeCanvasDialog(dlg);
    finish();
  };
  dlg.addEventListener('click', (e) => {
    const el = /** @type {HTMLElement} */ (e.target).closest?.('[data-mus],[data-mus-close],[data-mus-copy]');
    if (!el) return;
    if (el.dataset.musCopy) {
      const status = /** @type {HTMLElement | null} */ (dlg.querySelector('[data-mus-copy-status]'));
      Promise.resolve(copyText(el.dataset.musCopy))
        .then(() => {
          if (status) status.textContent = t('mph.copied_url', 'Server URL copied');
        })
        .catch(() => {});
      return;
    }
    if ('musClose' in el.dataset) return close();
    const page = el.dataset.mus === 'away' ? 'settings/away' : 'settings/you/account';
    close();
    w().openManagementSection?.(page);
  });
  // Escape closes the dialog only, not the Settings window behind it
  dlg.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape') return;
    e.preventDefault();
    e.stopPropagation();
    close();
  });
  openCanvasDialog(dlg, { onClose: finish });
  await fillConnectQr(body);
  return dlg;
}
