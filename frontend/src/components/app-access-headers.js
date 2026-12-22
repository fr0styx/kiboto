/**
 * Header sign-in, sso-7: "Tell {app} who signed in" on an app's Who can open sheet, under "Only
 * through Kiboto's sign-in". For an app with no sign-in of its own: people pick their Kiboto account
 * on Kiboto's "Continue as" page, and the app is told who they are (Remote-User and the like).
 * Off until an administrator turns it on, and only with the app's own ports closed (the switch above
 * it). It says what Kiboto can't close: other apps on this Kiboto still reach the app directly.
 * Its words are its own part (aahdr), loaded with it.
 */
import { html } from '../html.js';
import { loadTexts, t } from '../i18n.js';

await loadTexts('aahdr');

/** The lines under the switch, from the view and whether "Only through Kiboto's sign-in" is on. */
export function headersLines(view, gateOn) {
  const lines = [];
  const problem = (view.problems || []).some((p) => p.code === 'headers_not_enforced');
  if (!gateOn) {
    lines.push(['why', t('aahdr.need_gate', "Turn on Only through Kiboto's sign-in first.")]);
    return lines;
  }
  if (problem)
    lines.push([
      'crit',
      t(
        'aahdr.not_enforced',
        "Kiboto's firewall is off, so anyone at home can reach {app} directly and claim to be someone. Turn the firewall on under Security.",
        { app: view.name }
      ),
    ]);
  lines.push([
    'warn',
    t(
      'aahdr.warn',
      "Kiboto closes {app}'s ports to your network, not to other apps on this Kiboto: they can still reach it and claim to be someone.",
      { app: view.name }
    ),
  ]);
  if (view.continue_as === false)
    lines.push([
      'help',
      t(
        'aahdr.no_continue',
        'Sign in to apps with Kiboto is off, so people sign in to {app} with their Kiboto password instead of picking their account. Turn it on under Security › Keys for apps and scripts.',
        { app: view.name }
      ),
    ]);
  return lines;
}

/** The switch row and its lines. */
export function headersHtml(view, gateOn = Boolean(view.sign_in_only)) {
  const on = Boolean(view.headers) && gateOn;
  const lines = headersLines(view, gateOn).map(([kind, text]) => html`<p class="aa-hdr-line is-${kind}">${text}</p>`);
  return html`<label class="aa-only-row aa-hdr-row${gateOn ? '' : ' is-off'}"
      ><span class="aa-only-words"
        ><span class="aa-choice-name">${t('aahdr.name', 'Tell {app} who signed in', { app: view.name })}</span
        ><span class="aa-help"
          >${t(
            'aahdr.help',
            'For apps without a sign-in of their own. People pick their Kiboto account, and the app gets their user name, name, confirmed e-mail and group.'
          )}</span
        ></span
      ><input type="checkbox" role="switch" class="aa-switch" id="aa-hdr" ${on ? 'checked' : ''} ${
        gateOn ? '' : 'disabled'
      }
    /></label>
    <div class="aa-hdr-lines" aria-live="polite">${lines}</div>`;
}

/**
 * Draws the switch in `box` and follows the "Only through Kiboto's sign-in" switch; returns what to
 * send with Save (`headers`: true or false).
 * @param {HTMLElement} box
 * @param {any} view
 * @returns {() => boolean}
 */
export function mountHeaders(box, view) {
  const form = box.closest('form');
  const gate = /** @type {HTMLInputElement | null} */ (form?.querySelector('#aa-only') || null);
  const draw = () => {
    const was = /** @type {HTMLInputElement | null} */ (box.querySelector('#aa-hdr'));
    const gateOn = Boolean(gate?.checked);
    box.innerHTML = headersHtml({ ...view, headers: was ? was.checked : view.headers }, gateOn);
  };
  draw();
  box.hidden = false;
  gate?.addEventListener('change', draw);
  return () => {
    const sw = /** @type {HTMLInputElement | null} */ (box.querySelector('#aa-hdr'));
    return Boolean(sw && !sw.disabled && sw.checked);
  };
}
