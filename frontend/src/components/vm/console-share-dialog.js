/**
 * "Share screen" in a machine's console (ADR 0016): a link that lets someone without an account
 * watch, or use, this one screen for a while, in one browser, from the home network or the
 * tailnet. The link is shown once; the live links below it can be stopped at any time.
 */
import { api } from '../../api.js';
import { formatTime } from '../../format.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { copyText } from '../../utils.js';
import { openVmDialog } from './dialog.js';
import { userMay } from './rdp-offer.js';

export const LENGTHS = [15, 60, 240, 1440];

/** How long a link lives, in words. */
export function lengthWords(minutes) {
  if (minutes < 60) return t('vmshare.len_min', '{n, plural, one {# minute} other {# minutes}}', { n: minutes });
  const h = Math.round(minutes / 60);
  return t('vmshare.len_hours', '{n, plural, one {# hour} other {# hours}}', { n: h });
}

/** One live link: what it allows, who made it, until when, opened or not. */
export function linkRow(link) {
  const until = formatTime(Number(link.expires_at) * 1000);
  const kind =
    link.mode === 'control' ? t('vmshare.mode_control', 'Watch and use') : t('vmshare.mode_view', 'Watch only');
  const opened = link.opened_at
    ? t('vmshare.opened_from', 'Opened from {where}', { where: link.opened_agent || link.opened_ip || '?' })
    : t('vmshare.not_opened', 'Not opened yet');
  return html`<div>
    <dt>${kind}</dt>
    <dd>
      ${t('vmshare.until', 'Until {time}, made by {who}', { time: until, who: link.created_by_name || '?' })}
      <span class="vmx-hint">${opened}</span>
      <button type="button" class="btn-pill-toggle is-small is-danger" data-stop="${link.id}">
        ${t('vmshare.stop', 'Stop sharing')}
      </button>
    </dd>
  </div>`;
}

function formHtml() {
  return html`<p class="vmx-note is-warn">
      ${t(
        'vmshare.warning',
        'Whoever opens the link sees everything on this screen, such as a signed-in desktop or an open password manager.'
      )}
    </p>
    <fieldset class="vmx-choices">
      <legend>${t('vmshare.what', 'What the link allows')}</legend>
      <label class="vmx-radio"
        ><input type="radio" name="vmshare-mode" value="view" checked />
        <span>${t('vmshare.mode_view', 'Watch only')}</span></label
      >
      <label class="vmx-radio"
        ><input type="radio" name="vmshare-mode" value="control" />
        <span
          >${t('vmshare.mode_control', 'Watch and use')}
          <span class="vmx-hint">${t('vmshare.control_hint', 'Keyboard and mouse. Asks for your password.')}</span></span
        ></label
      >
    </fieldset>
    <label class="vmx-label" for="vmshare-len">${t('vmshare.how_long', 'How long it works')}</label>
    <select id="vmshare-len" class="vmx-select">
      ${LENGTHS.map((m) => html`<option value="${m}" ${m === 60 ? 'selected' : ''}>${lengthWords(m)}</option>`)}
    </select>
    <label class="vmx-label" for="vmshare-pin">${t('vmshare.pin', 'PIN (optional, 6 digits)')}</label>
    <input id="vmshare-pin" class="vmx-input" type="text" inputmode="numeric" maxlength="6" autocomplete="off" />
    <div id="vmshare-pw-wrap" hidden>
      <label class="vmx-label" for="vmshare-pw">${t('vmshare.password', 'Your password')}</label>
      <input id="vmshare-pw" class="vmx-input" type="password" autocomplete="current-password" />
    </div>
    <div id="vmshare-made" hidden>
      <label class="vmx-label" for="vmshare-link">${t('vmshare.link', 'The link (shown only now)')}</label>
      <input id="vmshare-link" class="vmx-input" type="text" readonly />
      <button type="button" class="btn-pill-toggle is-small" data-x="copy">${t('vmshare.copy', 'Copy the link')}</button>
    </div>
    <h4>${t('vmshare.live', 'Links that work now')}</h4>
    <dl class="vmx-facts-list" id="vmshare-list"></dl>`;
}

function offHtml() {
  if (!userMay('system:config'))
    return html`<p>${t('vmshare.off', 'Console share links are off.')}</p>
      <p class="vmx-hint">${t('vmshare.off_ask', 'Ask an admin to allow them.')}</p>`;
  return html`<p>${t('vmshare.off', 'Console share links are off.')}</p>
    <p class="vmx-hint">
      ${t(
        'vmshare.off_hint',
        "An admin can allow them. A link then shows one machine's screen for up to 24 hours, in one browser, on the home network or the tailnet."
      )}
    </p>`;
}

async function refreshList(modal, vm) {
  const list = modal.querySelector('#vmshare-list');
  if (!list) return;
  const data = await api.get(`/api/vms/${encodeURIComponent(vm.id)}/console-shares`);
  const links = data?.links || [];
  list.innerHTML = links.length
    ? links.map(linkRow).join('')
    : html`<div><dd class="vmx-hint">${t('vmshare.none', 'No links yet.')}</dd></div>`;
}

function wireForm(modal, vm) {
  const pwWrap = /** @type {HTMLElement} */ (modal.querySelector('#vmshare-pw-wrap'));
  modal.querySelectorAll('input[name="vmshare-mode"]').forEach((r) =>
    r.addEventListener('change', () => {
      pwWrap.hidden = mode(modal) !== 'control';
    })
  );
  modal.querySelector('#vmshare-list')?.addEventListener('click', async (e) => {
    const btn = /** @type {HTMLElement} */ (e.target)?.closest?.('[data-stop]');
    if (!btn) return;
    try {
      await api.delete(`/api/vms/${encodeURIComponent(vm.id)}/console-shares/${btn.getAttribute('data-stop')}`);
      showToast(t('vmshare.stopped', 'Sharing stopped.'), 'success');
    } catch (err) {
      showToast(err.message, 'error');
    }
    await refreshList(modal, vm);
  });
  modal.querySelector('[data-x="copy"]')?.addEventListener('click', async () => {
    const input = /** @type {HTMLInputElement} */ (modal.querySelector('#vmshare-link'));
    await copyText(input.value);
    showToast(t('vmshare.copied', 'Link copied.'), 'success');
  });
}

function mode(modal) {
  return /** @type {HTMLInputElement | null} */ (modal.querySelector('input[name="vmshare-mode"]:checked'))?.value ===
    'control'
    ? 'control'
    : 'view';
}

async function makeLink(modal, vm) {
  const pin = /** @type {HTMLInputElement} */ (modal.querySelector('#vmshare-pin')).value.trim();
  if (pin && !/^\d{6}$/.test(pin)) {
    showToast(t('vmshare.pin_rule', 'A PIN is 6 digits.'), 'warning');
    return;
  }
  const body = {
    mode: mode(modal),
    minutes: Number(/** @type {HTMLSelectElement} */ (modal.querySelector('#vmshare-len')).value) || 60,
    pin,
    current_password: /** @type {HTMLInputElement} */ (modal.querySelector('#vmshare-pw')).value,
  };
  const res = await api.post(`/api/vms/${encodeURIComponent(vm.id)}/console-shares`, body);
  /** @type {HTMLInputElement} */ (modal.querySelector('#vmshare-pw')).value = '';
  const made = /** @type {HTMLElement} */ (modal.querySelector('#vmshare-made'));
  made.hidden = false;
  const input = /** @type {HTMLInputElement} */ (modal.querySelector('#vmshare-link'));
  input.value = `${window.location.origin}${res.path}`;
  input.select();
  await refreshList(modal, vm);
}

async function allowLinks(close, vm) {
  try {
    await api.put('/api/console-share/settings', { allowed: true });
    close();
    openShareDialog(vm);
  } catch (err) {
    if (err.error !== 'cancelled') showToast(err.message, 'error');
  }
}

/** The "Share screen" dialog for one machine ({id, name}). */
export async function openShareDialog(vm) {
  let state;
  try {
    state = await api.get(`/api/vms/${encodeURIComponent(vm.id)}/console-shares`);
  } catch (err) {
    showToast(err.message, 'error');
    return null;
  }
  // allowing the links is a setting (system:config): someone without that right is told to ask
  const mayAllow = state.allowed || userMay('system:config');
  /** @type {HTMLElement | null} */
  let made = null;
  const { modal, close } = openVmDialog({
    id: 'modal-vm-share',
    title: t('vmshare.title', 'Share the screen of {name}', { name: vm.name }),
    body: state.allowed ? formHtml() : offHtml(),
    footer: html`<button type="button" class="btn-pill-toggle is-small" data-x="cancel">
        ${t('diagnostics.close_btn', 'Close')}
      </button>
      ${
        mayAllow
          ? html`<button type="button" class="btn-pill-toggle is-small is-primary" data-x="go">
              ${state.allowed ? t('vmshare.make', 'Make the link') : t('vmshare.allow', 'Allow console share links')}
            </button>`
          : ''
      }`,
    // a link is shown only once: after one is made, a click beside the dialog or Escape keeps it open
    keepOpen: () => Boolean(made && !made.hidden),
  });
  made = modal.querySelector('#vmshare-made');
  modal.querySelector('[data-x="cancel"]')?.addEventListener('click', close);
  const go = /** @type {HTMLButtonElement | null} */ (modal.querySelector('[data-x="go"]'));
  if (!go) return modal;
  if (!state.allowed) {
    go.addEventListener('click', () => allowLinks(close, vm));
    return modal;
  }
  wireForm(modal, vm);
  await refreshList(modal, vm);
  go.addEventListener('click', async () => {
    go.disabled = true;
    try {
      await makeLink(modal, vm);
    } catch (err) {
      showToast(err.message, 'error');
    } finally {
      go.disabled = false;
    }
  });
  return modal;
}
