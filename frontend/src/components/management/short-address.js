/**
 * Kiboto OS: "Open it without a number", the row under the name in Home network. The name alone
 * (kiboto.local) opens Kiboto while this is on, by sending the browser on to the address with the
 * number; an app that uses the short address keeps it, and the row then says which. PUT /api/network/short-address; its state comes with GET /api/network/nas-name.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { showToast } from '../../toast.js';

/** Why the name does not open Kiboto though the switch is on, or ''. */
export function shortAddressTrouble(s) {
  if (!s.on || s.works) return '';
  const name = s.address;
  const by = (s.used_by || []).find((u) => u.name) || (s.used_by || [])[0];
  if (!by)
    return t(
      'sadr.not_there',
      'The short address did not start. Turn it off and on again; if this stays, restart the machine.'
    );
  if (!by.name)
    return t(
      'sadr.other',
      'Another app or program on this machine uses the short address, so {name} may not open Kiboto. Kiboto leaves it alone. When nothing uses it any more, {name} opens Kiboto again.',
      { name }
    );
  if (!s.used_by.some((u) => u.port === 80))
    return t(
      'sadr.app_https',
      'The app “{app}” uses the secure part of the short address (port 443), so {name} may open that app. Kiboto leaves it alone. When the app stops using it, {name} opens Kiboto again.',
      { app: by.name, name }
    );
  return t(
    'sadr.app',
    'The app “{app}” uses the short address, so {name} opens that app. Kiboto leaves it alone. When the app stops using it, {name} opens Kiboto again.',
    { app: by.name, name }
  );
}

/** The status line's words around the address (a link in the page): [before, after]. */
function around(s) {
  const at = { address: '\n' };
  const line = !s.on
    ? t('sadr.off', 'Off: this Kiboto opens at {address}', at)
    : s.works
      ? t('sadr.on', 'On: {address} opens this Kiboto', at)
      : t('sadr.for_now', 'For now this Kiboto opens at {address}', at);
  const [before, after = ''] = line.split('\n');
  return [before, after];
}

function rowHtml(s) {
  const [before, after] = around(s);
  const trouble = shortAddressTrouble(s);
  const shown = s.works ? s.address : `${s.address}:${s.port}`;
  const at = { name: s.address, port: s.port };
  const help = !s.on
    ? t(
        'sadr.off_help',
        'Turn it on to type only {name}. The address bar then shows {name}:{port}, which always works.',
        at
      )
    : s.works
      ? t('sadr.on_help', 'The address bar then shows {name}:{port}. That address always works.', at)
      : t('sadr.always', 'The address with :{port} always works.', at);
  return html`<div class="nsv-row-3">
      <div class="nsv-row-4">
        <svg class="ic nsv-ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/></svg>
        <div>
          <div class="nsv-fs13-bold-strong" id="sadr-title">${t('sadr.title', 'Open it without a number')}</div>
          <div class="nsv-xs-muted sadr-status" id="sadr-status" aria-live="polite"><span class="net-port-dot sadr-dot ${s.works ? 'is-on' : s.on ? 'is-wait' : ''}" aria-hidden="true"></span><span>${before}<a class="net-link" href="${s.scheme}://${shown}" target="_blank" rel="noopener" translate="no">${shown}</a>${after}</span></div>
        </div>
      </div>
      <input type="checkbox" role="switch" class="sth-switch" id="sadr-toggle" aria-labelledby="sadr-title" aria-describedby="sadr-help"${s.on ? ' checked' : ''}>
    </div>
    ${trouble ? html`<div class="kb-note--warn kb-box dlna-warn" role="note">${trouble}</div>` : ''}
    <div class="nsv-xs-muted-2" id="sadr-help">${help}</div>`;
}

async function change(s, on) {
  const sw = /** @type {HTMLInputElement} */ (document.getElementById('sadr-toggle'));
  sw.disabled = true;
  try {
    renderShortAddress((await api.put('/api/network/short-address', { on })).short);
  } catch {
    showToast(
      t('sadr.failed', 'The short address could not be changed. The address with :{port} works as before.', {
        port: s.port,
      }),
      'error'
    );
    renderShortAddress(s); // the switch as it was
  }
  document.getElementById('sadr-toggle')?.focus();
}

/** Draws the row; without a state (Kiboto Companion, an older server) there is none. */
export function renderShortAddress(s) {
  const row = document.getElementById('short-address-mount');
  if (!row) return;
  row.hidden = !s;
  row.innerHTML = s ? rowHtml(s) : '';
  document.getElementById('sadr-toggle')?.addEventListener('change', (e) => {
    change(s, /** @type {HTMLInputElement} */ (e.target).checked);
  });
}
