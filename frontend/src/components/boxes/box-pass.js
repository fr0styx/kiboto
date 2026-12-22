/**
 * Open Box B (ADR 0030, M4), this box's side: another box of the household opened this page with a
 * single-use pass for the person's linked account here. The pass is posted once; the session it gives
 * is not remembered, ends within 8 hours, and asks this box's own password before its sensitive pages
 * (confirmHere). When the pass is refused, the sign-in screen says why and the person signs in as usual.
 */
import { api, auth } from '../../api.js';
import { loadTexts, t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { askElevationPassword } from '../elevation-password.js';

await loadTexts('boxs');

const WORDS = {
  box_pass_no_pass: () => t('boxs.e_no_pass', 'That link is used or too old: open this box again from the other one.'),
  box_pass_second_step: () =>
    t('boxs.e_second_step', 'Sign in here as usual: this box asks for your second sign-in step.'),
  box_pass_outside: () =>
    t('boxs.e_outside', 'A box can be opened from another one only on the home network or the tailnet.'),
  rate_limited: () => t('boxs.e_busy', 'Too many tries: wait a minute.'),
};

/** Why a pass was refused, in the reader's language. */
export function passWord(error) {
  return (WORDS[error] || (() => t('boxs.e_refused', 'This box could not be opened from the other one.')))();
}

function say(text) {
  const el = document.getElementById('login-error');
  if (el && document.documentElement.classList.contains('auth-required')) {
    el.textContent = text;
    el.hidden = false;
  } else showToast(text, 'error');
}

/** Posts the pass; signed in: the page starts again as that account. Resolves true when it worked. */
export async function useBoxPass(value, reload = () => window.location.reload()) {
  let res;
  try {
    res = await fetch('/api/auth/box-pass', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ pass: value }),
    });
  } catch {
    say(passWord(''));
    return false;
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    say(passWord(String(data?.error || '')));
    return false;
  }
  auth.setToken(data.token, { pageKey: data.page_key });
  reload();
  return true;
}

function isModal(dialog) {
  try {
    return dialog.matches(':modal');
  } catch {
    return true; // a browser without :modal: an open window dialog is taken as modal
  }
}

/** The dialog goes into the window that asked (a modal window keeps everything outside it out of reach). */
function raise() {
  const overlay = document.getElementById('elevation-password-overlay');
  const modal = [...document.querySelectorAll('dialog[open]')].filter(isModal).pop();
  if (overlay && modal && !modal.contains(overlay)) {
    modal.append(overlay);
    /** @type {HTMLElement | null} */ (overlay.querySelector('input'))?.focus();
  }
}

/** This box's own password, once, for a session opened from another box. True when it is confirmed. */
export async function confirmHere(info) {
  const asked = askElevationPassword(
    { code_needed: false },
    (creds) => api.post('/api/auth/box-session/confirm', { current_password: creds.current_password }), // gitleaks:allow (the typed password field)
    {
      title: t('boxs.ask_title', 'Confirm with your password here'),
      body: t(
        'boxs.ask_body',
        'You opened this box from another one. Before changing people, security or storage, or showing keys and screens, type your password for this box once.'
      ),
      password: t('boxs.ask_field', 'Your password on this box'),
      allow: t('boxs.ask_ok', 'Confirm'),
    }
  );
  raise();
  const done = await asked.catch(() => null);
  return Boolean(done?.ok) && info?.error === 'box_session_confirm';
}
