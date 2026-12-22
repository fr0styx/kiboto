/**
 * Sign in with Kiboto for App Center apps, sso-3.
 *  - The install sheet: a "Sign in with Kiboto" box, ticked, for an app that can while Kiboto's
 *    sign-in for apps is on (administrators only; the server checks again).
 *  - Who can open an installed app: turn it on or off (the app restarts; off puts its settings back as
 *    they were), and "Set up again" when part of it did not finish.
 * Its words are its own part (ssoc), loaded with it.
 */
import { api } from '../api.js';
import { html } from '../html.js';
import { loadTexts, t } from '../i18n.js';
import { showConfirmToast, showDangerConfirm, showToast } from '../toast.js';

await loadTexts('ssoc');

const why = (err) => {
  const e = /** @type {any} */ (err);
  return (e && e.body && (e.body.detail || e.body.message)) || (e instanceof Error ? e.message : String(e));
};

// --- the install sheet ---------------------------------------------------------------------------

/** The box, ticked. */
export function installChoiceHtml(appName) {
  // a row as a shared folder's (the AppsInstall board): the box, the name in bold, what it does under it
  return html`<div class="adm-offer-row ssoc-install">
    <input type="checkbox" id="ssoc-install-box" name="ssoc-install" checked aria-describedby="ssoc-install-hint" />
    <label for="ssoc-install-box">
      <span class="adm-offer-name">${t('ssoc.install', 'Sign in with Kiboto')}</span>
      <span class="adm-hint" id="ssoc-install-hint">${t(
        'ssoc.install_hint',
        'People sign in to {app} with their Kiboto account, as its sharing allows. Its own administrator sign-in stays.',
        { app: appName }
      )}</span>
    </label>
  </div>`;
}

/**
 * Shows the box in `mount` when the app can sign in with Kiboto now; returns what to send with the
 * install (`sso`: true, false, or undefined when the box is not shown).
 * @param {HTMLElement | null} mount
 * @param {string} appId
 * @param {string} appName
 * @returns {Promise<() => boolean | undefined>}
 */
export async function installChoice(mount, appId, appName = appId) {
  const none = () => undefined;
  if (!mount) return none;
  mount.hidden = true;
  mount.innerHTML = '';
  // not an administrator, or the provider is off: no box
  const offered = await api
    .get(`/api/sso-provider/catalog/${encodeURIComponent(appId)}`)
    .then((r) => Boolean(r?.offered))
    .catch(() => false);
  if (!offered) return none;
  mount.innerHTML = installChoiceHtml(appName);
  mount.hidden = false;
  return () =>
    Boolean(/** @type {HTMLInputElement | null} */ (mount.querySelector('input[name="ssoc-install"]'))?.checked);
}

// --- an installed app: Who can open it -----------------------------------------------------------

/** The section for an app's state from the server. */
export function switchHtml(st) {
  const app = st.app_name || st.name;
  if (!st.supported) return '';
  if (!st.provider_on && !st.on)
    return html`<section class="ssoc-switch" data-ssoc="off">
      <h3 class="aa-h">${t('ssoc.title', 'Sign in with Kiboto')}</h3>
      <p class="aa-help">${t('ssoc.provider_off', 'Turn on Sign in to apps with Kiboto in Settings first.')}</p>
    </section>`;
  const line = st.on
    ? t('ssoc.on_line', 'People sign in to {app} with their Kiboto account.', { app })
    : t(
        'ssoc.off_line',
        '{app} can let people sign in with their Kiboto account. Its own administrator sign-in stays.',
        {
          app,
        }
      );
  const left = (st.unfinished || []).length
    ? html`<p class="aa-help ssoc-unfinished" role="status">
        ${t(
          'ssoc.unfinished',
          "Not finished: {steps}. Finish the app's own setup if it asks for it, then press Set up again.",
          {
            steps: st.unfinished.join(', '),
          }
        )}
      </p>`
    : '';
  return html`<section class="ssoc-switch" data-ssoc="${st.on ? 'on' : 'ready'}">
    <h3 class="aa-h">${t('ssoc.title', 'Sign in with Kiboto')}</h3>
    <p class="aa-help">${line}</p>
    ${left}
    <div class="kb-sheet-acts">
      ${left ? html`<button type="button" class="btn-pill-toggle" data-ssoc-act="again">${t('ssoc.again', 'Set up again')}</button>` : ''}
      <button type="button" class="btn-pill-toggle" data-ssoc-act="${st.on ? 'off' : 'on'}">
        ${st.on ? t('ssoc.turn_off', 'Turn off') : t('ssoc.turn_on', 'Turn on')}
      </button>
    </div>
    <p class="aa-msg" data-ssoc-msg role="status" aria-live="polite"></p>
  </section>`;
}

/**
 * Draws the section for one installed app into `mount` and wires its buttons.
 * @param {HTMLElement | null} mount
 * @param {string} name the app's container name
 */
export async function mountAppSwitch(mount, name) {
  if (!mount) return;
  const url = `/api/sso-provider/installed/${encodeURIComponent(name)}`;
  /** @type {any} */
  let st;
  try {
    st = await api.get(url);
  } catch {
    mount.hidden = true; // not an administrator: nothing to show
    return;
  }
  const draw = () => {
    mount.innerHTML = switchHtml(st);
    mount.hidden = !mount.innerHTML;
    mount
      .querySelectorAll('[data-ssoc-act]')
      .forEach((b) => b.addEventListener('click', () => act(/** @type {HTMLElement} */ (b).dataset.ssocAct || '')));
  };
  const app = () => st.app_name || st.name;
  const run = async (path, body, done) => {
    const msg = /** @type {HTMLElement | null} */ (mount.querySelector('[data-ssoc-msg]'));
    mount.querySelectorAll('button').forEach((b) => (/** @type {HTMLButtonElement} */ (b).disabled = true));
    if (msg) msg.textContent = t('ssoc.working', 'Working… {app} restarts.', { app: app() });
    try {
      st = await api.post(`${url}/${path}`, body);
      draw();
      showToast(done, 'success');
    } catch (err) {
      draw();
      const m2 = /** @type {HTMLElement | null} */ (mount.querySelector('[data-ssoc-msg]'));
      if (m2) m2.textContent = t('ssoc.failed', 'That did not work: {error}', { error: why(err) });
    }
  };
  const host = typeof window !== 'undefined' ? window.location.hostname : '';
  const act = (what) => {
    if (what === 'off')
      return showDangerConfirm(
        t('ssoc.confirm_off_title', 'Stop signing in to {app} with Kiboto?', { app: app() }),
        t(
          'ssoc.confirm_off',
          "{app} restarts with its settings as they were. People signed in through Kiboto keep the app's own session until it ends.",
          { app: app() }
        ),
        () => run('off', {}, t('ssoc.done_off', '{app} no longer signs people in with Kiboto.', { app: app() }))
      );
    if (what === 'again')
      return run('on', { host }, t('ssoc.done_on', '{app} signs people in with Kiboto.', { app: app() }));
    return showConfirmToast(
      t('ssoc.confirm_on_title', 'Sign in to {app} with Kiboto?', { app: app() }),
      t('ssoc.confirm_on', '{app} restarts with the new settings.', { app: app() }),
      () => run('on', { host }, t('ssoc.done_on', '{app} signs people in with Kiboto.', { app: app() }))
    );
  };
  draw();
}
