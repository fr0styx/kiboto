/**
 * "Ask my password for a light machine’s terminal, desktop and Screen" in Machines › Settings, in the Light machines card
 * (administrators only; on by default). Turning it off asks the administrator's password once; either
 * change is recorded in Activity (PUT /api/terminal/light/settings).
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { askElevationPassword, needsPassword } from '../elevation-password.js';

await loadTexts('lxcdesk');

const URL = '/api/terminal/light/settings';

/** Whether a light machine's terminal asks the password (null: not known, the row is left out). */
export async function readAsk() {
  const ans = await api.get(URL).catch(() => null);
  return ans && typeof ans.ask_password === 'boolean' ? ans.ask_password : null;
}

function rowHtml(on) {
  return html`<label class="vmset-row">
    <span class="vmset-text">
      <span class="vmset-label" id="vmset-light-ask-label">${t('lxct.ask', 'Ask my password for a light machine’s terminal, desktop and Screen')}</span>
      <span class="vmx-hint">${t('lxct.ask_note', 'On: a light machine’s terminal, adding or removing its desktop, and its Screen ask your password, then remember it in this browser for the time you choose. Off: administrators do these without it. Changing this asks your password and is recorded in Activity.')}</span>
    </span>
    <input type="checkbox" role="switch" class="vmset-switch" data-set="light-ask" aria-labelledby="vmset-light-ask-label" ${on ? 'checked' : ''} />
  </label>`;
}

/**
 * The Light machines card with the row under its own switch, while light machines are on and the asking is known.
 * @param {Function} lightCard lxc-settings.js lightCard
 * @param {boolean | null} ask
 */
export function withAsk(lightCard, ask) {
  return (house, admin, helpers) =>
    lightCard(house, admin, {
      ...helpers,
      card: (id, title, body) =>
        helpers.card(
          id,
          title,
          id === 'light' && admin && ask !== null && house?.containers_here && house?.settings?.containers
            ? html`${body}${rowHtml(ask)}`
            : body
        ),
    });
}

/** The switch changed: saved, with the password when it turns off. True when it was saved. */
export async function flipAsk(input) {
  const on = input.checked;
  input.disabled = true;
  try {
    try {
      await api.put(URL, { ask_password: on });
    } catch (err) {
      if (!needsPassword(err)) throw err;
      const body = /** @type {any} */ (err)?.body || err;
      const ans = await askElevationPassword(body, (creds) => api.put(URL, { ask_password: on, ...creds }), {
        title: t('lxct.off_title', 'Stop asking the password?'),
        body: t(
          'lxct.off_body',
          'Administrators will open light machine terminals and Screen, and add or remove desktops, without their password. This is recorded in Activity.'
        ),
        allow: t('lxct.off_allow', 'Stop asking'),
      });
      if (!ans) throw new Error('', { cause: err }); // cancelled: left as it was, nothing to say
    }
    showToast(
      on
        ? t('lxct.on_done', 'Light machine terminals, desktops and Screen ask the password again.')
        : t('lxct.off_done', 'Light machine terminals, desktops and Screen no longer ask the password.'),
      'success'
    );
    return true;
  } catch (err) {
    input.checked = !on;
    const msg = /** @type {any} */ (err)?.message || '';
    if (msg) showToast(t('lxct.not_changed', 'Not changed: {error}', { error: msg }), 'error');
    return false;
  } finally {
    input.disabled = false;
  }
}
