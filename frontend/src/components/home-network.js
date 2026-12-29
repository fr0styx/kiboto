/**
 * Which network is home (OSIMAGE-9). Kiboto never takes a public network as home by itself: a box
 * plugged straight into the internet provider's line would trust everyone on the provider's subnet
 * while the firewall is on. When the first start saw such a network, an administrator is asked at
 * sign-in which network is home; a machine that recorded one before shows a warning on the Security
 * page until the owner chooses. Loaded only for those two.
 */
import { api } from '../api.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { serverSaid } from '../server-text.js';
import { showToast } from '../toast.js';
import '../styles/home-network-lazy.css';

/** The public networks the question or the warning is about. */
function publicNets(q) {
  return [...new Set([...(q?.seen || []), ...(q?.public_home || [])])];
}

/** The warning on the Security page while a public network is home without the owner choosing it. */
export function homeWarningHtml(q) {
  const nets = q?.public_home || [];
  const opened = q?.let_in || [];
  if (!nets.length && !q?.ask) return '';
  const text = opened.length
    ? t(
        'fwhome.let_in',
        "Only this page is open from {nets}, until the next restart: somebody let it in at the machine's own screen.",
        { nets: opened.join(', ') }
      )
    : nets.length
      ? t(
          'fwhome.warn',
          'Your home network includes {nets}, a public network: everyone on it reaches everything on this NAS while the firewall is on.',
          { nets: nets.join(', ') }
        )
      : t('fwhome.unanswered', 'Kiboto has not been told which network is home yet.');
  return html`<div class="fw-home-warn" id="fw-home-warn" role="status">
    <p>${text}</p>
    <button type="button" class="btn-pill-toggle is-small" id="fw-home-choose">
      ${t('fwhome.choose', 'Choose the home network')}
    </button>
  </div>`;
}

/** The networks the form says are home ([] for the private networks only); null when "another" is empty. */
export function chosenNetworks(form) {
  const picked = /** @type {HTMLInputElement | null} */ (form.querySelector('input[name="fwhome"]:checked'));
  if (!picked || picked.value === '') return [];
  if (picked.value !== 'other') return [picked.value];
  const typed = /** @type {HTMLInputElement | null} */ (form.querySelector('#fwhome-other-net'))?.value.trim() || '';
  return typed ? typed.split(/[\s,]+/).filter(Boolean) : null;
}

/**
 * The question as a dialog. Resolves with what the server says after a save (as GET does), or null when closed.
 * @param {any} q what /api/security/firewall/home said
 */
export function openHomeNetworkDialog(q) {
  const nets = publicNets(q);
  const dlg = document.createElement('dialog');
  dlg.className = 'kb-dialog fw-home-dialog';
  dlg.setAttribute('aria-labelledby', 'fwhome-title');
  const choices = nets.map(
    (n) => html`<label class="fw-row"
      ><input type="radio" name="fwhome" value="${n}" />
      <span>${t('fwhome.this_net', 'This network: {net}', { net: n })}</span></label
    >`
  );
  dlg.innerHTML = html`<form method="dialog" class="fw-home-form">
    <h2 id="fwhome-title">${t('fwhome.title', 'Which network is home?')}</h2>
    <p>
      ${t(
        'fwhome.ask',
        'This NAS has a public internet address, on {nets}. Kiboto never takes a public network as home by itself: everyone on it would reach everything on this NAS while the firewall is on.',
        { nets: nets.join(', ') || '-' }
      )}
    </p>
    <fieldset class="fw-set">
      <legend>${t('fwhome.legend', 'Home is')}</legend>
      <label class="fw-row"
        ><input type="radio" name="fwhome" value="" checked />
        <span>${t('fwhome.private_only', 'Only the private networks (recommended)')}</span></label
      >
      ${choices}
      <label class="fw-row"
        ><input type="radio" name="fwhome" value="other" />
        <span>${t('fwhome.other', 'Another network:')}</span>
        <input
          type="text"
          id="fwhome-other-net"
          inputmode="decimal"
          placeholder="198.51.100.0/24"
          aria-label="${t('fwhome.other', 'Another network:')}"
          data-i18n-aria-label="fwhome.other"
          translate="no"
      /></label>
    </fieldset>
    <p class="fw-error" id="fwhome-error" role="alert" hidden></p>
    <div class="fw-home-buttons">
      <button type="button" class="btn-pill-toggle" value="later" id="fwhome-later">
        ${t('fwhome.later', 'Ask me later')}
      </button>
      <button type="submit" class="btn-pill-toggle active" id="fwhome-save">${t('common.save', 'Save')}</button>
    </div>
  </form>`;
  document.body.appendChild(dlg);
  const form = /** @type {HTMLFormElement} */ (dlg.querySelector('form'));
  const error = /** @type {HTMLElement} */ (dlg.querySelector('#fwhome-error'));
  return new Promise((resolve) => {
    const close = (value) => {
      if (typeof dlg.close === 'function' && dlg.open) dlg.close();
      dlg.remove();
      resolve(value);
    };
    dlg.querySelector('#fwhome-later')?.addEventListener('click', () => close(null));
    dlg.addEventListener('cancel', () => close(null));
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const networks = chosenNetworks(form);
      if (networks === null) {
        error.textContent = t('fwhome.type_one', 'Type the home network, like 198.51.100.0/24.');
        error.hidden = false;
        return;
      }
      try {
        const st = await api.put('/api/security/firewall/home', { networks });
        showToast(t('fwhome.saved', 'Saved. Kiboto knows which network is home.'), 'success');
        close(st);
      } catch (err) {
        error.textContent = t('fwhome.failed', "Couldn't save the home network: {why}", {
          why: serverSaid(err?.body, err instanceof Error ? err.message : String(err)),
        });
        error.hidden = false;
      }
    });
    if (typeof dlg.showModal === 'function') dlg.showModal();
  });
}

/** After an administrator signs in: the question, when the first start saw a public network. */
export async function askHomeNetworkAtSignIn() {
  let q;
  try {
    q = await api.get('/api/security/firewall/home', { dedupe: false });
  } catch {
    return null; // not an administrator, or an older server
  }
  return q?.ask ? openHomeNetworkDialog(q) : null;
}
