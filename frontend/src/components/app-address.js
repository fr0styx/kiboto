/**
 * An app's own name (per-app HTTPS names, mkt-q), on its "Who can open" sheet: a switch (off until
 * turned on), the name, and the addresses it answers at. Administrators only (the server answers
 * GET/PUT /api/docker/apps/{name}/address for system:config); the server refuses names that clash.
 * The name always opens with Kiboto's sign-in first, from where the app may be reached (above).
 */
import { escapeHtml } from '../utils.js';
import { t } from '../i18n.js';

export const addressUrl = (name) => `/api/docker/apps/${encodeURIComponent(name)}/address`;

/** Whether this account may change an app's name (copied from app-more.js: no first-load import). */
export function mayName(user = /** @type {any} */ (globalThis).kibotoUser) {
  const scopes = (user && (user.scopes || user.user?.scopes)) || [];
  return ['*', 'system:*', 'system:config'].some((s) => scopes.includes(s));
}

/** The server's refusal in plain words. */
export function addressError(code) {
  return (
    {
      app_name_bad: t('appaddr.bad', 'Use 1 to 32 small letters, digits or dashes.'),
      app_name_reserved: t('appaddr.reserved', 'This name is kept for Kiboto or this NAS.'),
      app_name_taken: t('appaddr.taken', 'Another app has this name.'),
      app_name_no_web: t('appaddr.no_web', 'This app has no web page to name.'),
      app_name_kiboto: t('appaddr.kiboto', 'Kiboto’s own parts keep Kiboto’s address.'),
      app_name_missing: t('appaddr.missing', 'This app is not installed.'),
    }[code] || ''
  );
}

/** The block: switch, name and addresses ('' without an answer from the server). */
export function addressHtml(addr) {
  if (!addr) return '';
  const list = (addr.addresses || []).map((u) => `<li><code>${escapeHtml(u)}</code></li>`).join('');
  return `<div class="aa-only aa-addr"><h3 class="aa-h" id="aa-addr-h">${escapeHtml(t('appaddr.h', 'Address'))}</h3>
    <label class="aa-only-row"><span class="aa-only-words"><span class="aa-choice-name">${escapeHtml(
      t('appaddr.on', 'Its own name')
    )}</span><span class="aa-help">${escapeHtml(
      t('appaddr.on_d', 'Kiboto’s sign-in first, from where it may be reached above.')
    )}</span></span><input type="checkbox" role="switch" class="aa-switch" id="aa-addr-on"${addr.on ? ' checked' : ''}></label>
    <div class="aa-url-row"><label class="sr-only" for="aa-addr-name">${escapeHtml(
      t('appaddr.name', 'Name')
    )}</label><input id="aa-addr-name" maxlength="32" autocomplete="off" spellcheck="false" value="${escapeHtml(
      addr.label || ''
    )}"></div>
    <ul class="aa-help aa-addr-list" role="list" aria-labelledby="aa-addr-h">${list}</ul></div>`;
}

/** What to send, or null when nothing changed. */
export function readAddress(form, addr) {
  if (!addr) return null;
  const on = Boolean(/** @type {HTMLInputElement|null} */ (form.querySelector('#aa-addr-on'))?.checked);
  const label = String(/** @type {HTMLInputElement|null} */ (form.querySelector('#aa-addr-name'))?.value || '')
    .trim()
    .toLowerCase();
  return on === Boolean(addr.on) && label === addr.label ? null : { on, label };
}
