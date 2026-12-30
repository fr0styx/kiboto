/**
 * My account's password form and Sign out button, and Security's "turn off the default admin" button.
 *
 * They were wired by settings.js, which loads only for someone signed in at the desktop (NPERF-5): on
 * a phone the Sign out button and the password form were drawn but did nothing. Settings' own pages
 * (My account, Security) call this when they open, on every screen; settings.js calls it too. Each
 * button is wired once, however often it is called.
 */
import { changeOwnPassword } from './own-password.js';
import { isAdministrator } from '../admin-only.js';
import { api } from '../api.js';
import { t } from '../i18n.js';
import { showToast, showConfirmToast } from '../toast.js';
import { html } from '../html.js';

/**
 * Adds the listener once per element; true when it was added now.
 * @param {HTMLElement | null} el
 * @param {string} type
 * @param {(e: Event) => void} fn
 */
function bindOnce(el, type, fn) {
  if (!el || el.dataset.bound) return false;
  el.dataset.bound = 'true';
  el.addEventListener(type, fn);
  return true;
}

/** @param {Document} doc */
async function fetchSecurity(doc) {
  try {
    const data = await api.get('/api/security');
    if (data.is_default_password) {
      const warnEl = doc.getElementById('sec-default-pwd-warning');
      if (warnEl) warnEl.style.display = 'block';
    }
  } catch (e) {
    console.warn('Failed to load security info', e);
  }
}

// The security check's list and score are drawn by management/security.js alone: this script
// drew the same box from a second address with other checks and colours, and the later answer
// won (SET-14). Here only the "turn off admin" button is set up.
/** @param {Document} doc */
async function fetchDefaultAdminState(doc) {
  if (!isAdministrator()) return; // the security check is an administrator's (SET-03)
  try {
    const adv = await api.get('/api/security/advisor');
    const disableAdminCont = doc.getElementById('sec-disable-admin-container');
    const disableAdminBtn = /** @type {HTMLButtonElement} */ (doc.getElementById('btn-disable-default-admin'));
    if (!disableAdminCont || !disableAdminBtn) return;
    if (adv.admin_is_disabled) {
      disableAdminCont.style.display = 'none';
      return;
    }
    disableAdminCont.style.display = 'block';
    const canDisable = adv.active_superadmins_count >= 2;
    disableAdminBtn.disabled = !canDisable;
    disableAdminBtn.style.opacity = canDisable ? '1' : '0.5';
    disableAdminBtn.style.cursor = canDisable ? 'pointer' : 'not-allowed';
    disableAdminBtn.title = canDisable
      ? t('sec.disable_admin_btn', 'Turn off the default admin')
      : t('sec.disable_admin_need_superadmin', "Create another administrator account first, then turn off 'admin'.");
  } catch (e) {
    console.warn('Failed to load the default admin state', e);
  }
}

/** @param {Document} doc */
function bindDisableAdmin(doc) {
  return bindOnce(doc.getElementById('btn-disable-default-admin'), 'click', () => {
    const confirmMsg = t(
      'sec.disable_admin_confirm',
      "Turn off the default 'admin' account? Another administrator account then manages this server. If you are signed in as 'admin', you are signed out."
    );
    showConfirmToast(t('common.confirm', 'Confirm action'), confirmMsg, async () => {
      try {
        const res = await api.post('/api/users/admin/disable', {});
        showToast(t('sec.disable_admin_success', 'Default admin account has been disabled.'), 'success');
        if (res.is_self) {
          setTimeout(() => {
            window.location.href = '/login';
          }, 1200);
        } else {
          fetchSecurity(doc);
          fetchDefaultAdminState(doc);
        }
      } catch (err) {
        showToast(err.message, 'error');
      }
    });
  });
}

const PLAIN_BORDER = 'var(--role-border, rgba(255,255,255,0.12))';

/** @param {Document} doc */
function bindPasswordForm(doc) {
  const $ = (id) => doc.getElementById(id);
  const newPwdEl = /** @type {HTMLInputElement} */ ($('sec-new-pwd'));
  const confirmPwdEl = /** @type {HTMLInputElement} */ ($('sec-confirm-pwd'));
  const mismatchMsg = $('sec-pwd-mismatch-msg');
  const showMismatch = (on) => {
    if (mismatchMsg) mismatchMsg.style.display = on ? 'flex' : 'none';
  };

  function checkPwdMatch() {
    if (!newPwdEl || !confirmPwdEl) return;
    const newPwd = newPwdEl.value;
    const confirmPwd = confirmPwdEl.value;
    if (!newPwd && !confirmPwd) {
      showMismatch(false);
      newPwdEl.style.borderColor = PLAIN_BORDER;
      confirmPwdEl.style.borderColor = PLAIN_BORDER;
      return;
    }
    if (!confirmPwd.length) {
      showMismatch(false);
      confirmPwdEl.style.borderColor = PLAIN_BORDER;
      return;
    }
    showMismatch(newPwd !== confirmPwd);
    confirmPwdEl.style.borderColor = newPwd !== confirmPwd ? 'var(--crit, #ff6b6b)' : 'var(--ok2, #10b981)';
  }
  bindOnce(newPwdEl, 'input', checkPwdMatch);
  bindOnce(confirmPwdEl, 'input', checkPwdMatch);

  /** The reason the form can't be saved yet, with the field to put the cursor in; null when it can. */
  function refusal(curPwd, newPwd, confirmPwd) {
    if (!curPwd)
      return [t('mgmt.sec_err_cur_pwd_required', 'Current password is required to save changes.'), $('sec-cur-pwd')];
    // the signed-in person's own password, for every role. "Admin username" renamed nothing and
    // "Email for notifications" sent nothing: both fields are gone (SET-10)
    if (!newPwd) return [t('mgmt.sec_err_new_required', 'Enter a new password.'), newPwdEl];
    if (!confirmPwd) return [t('mgmt.sec_err_confirm_required', 'Please confirm your new password.'), confirmPwdEl];
    if (newPwd !== confirmPwd) {
      showMismatch(true);
      if (confirmPwdEl) confirmPwdEl.style.borderColor = 'var(--crit, #ff6b6b)';
      return [t('mgmt.sec_err_pwd_mismatch', 'New passwords do not match. Please verify and try again.'), confirmPwdEl];
    }
    if (newPwd.length < 8) return [t('mgmt.sec_err_min_8', 'New password must be at least 8 characters.'), newPwdEl];
    if (newPwd.toLowerCase() === 'admin')
      return [t('mgmt.sec_err_not_admin', 'Please choose a password other than the default.'), newPwdEl];
    return null;
  }

  const secSaveBtn = $('sec-save-btn');
  return bindOnce(secSaveBtn, 'click', async () => {
    const curPwd = $('sec-cur-pwd') ? /** @type {HTMLInputElement} */ ($('sec-cur-pwd')).value : '';
    const newPwd = newPwdEl ? newPwdEl.value : '';
    const confirmPwd = confirmPwdEl ? confirmPwdEl.value : '';
    const no = refusal(curPwd, newPwd, confirmPwd);
    if (no) {
      showToast(no[0], 'error');
      no[1]?.focus();
      return;
    }
    secSaveBtn.textContent = t('setup.saving', 'Saving…');
    try {
      await changeOwnPassword(curPwd, newPwd);
      showToast(t('mgmt.sec_saved', 'Security settings updated successfully.'), 'success');
      for (const el of [$('sec-cur-pwd'), newPwdEl, confirmPwdEl]) {
        if (!el) continue;
        /** @type {HTMLInputElement} */ (el).value = '';
        if (el !== $('sec-cur-pwd')) el.style.borderColor = PLAIN_BORDER;
      }
      showMismatch(false);
      fetchSecurity(doc);
      import('./my-profile.js').then((m) => m.passwordChanged(doc)).catch(() => {}); // the row says when
      // this browser stays signed in: the change ends the person's other sessions, not this one
    } catch (err) {
      showToast(err.message || 'Failed to update settings', 'error');
    }
    secSaveBtn.innerHTML = String(
      html`<svg class="ic ic-14" aria-hidden="true"><use href="#i-save" /></svg> <span>${t('mgmt.sec_save', 'Save')}</span>`
    );
  });
}

/**
 * @param {Document} doc
 * @param {() => void} reload
 */
function bindSignOut(doc, reload) {
  return bindOnce(doc.getElementById('sec-logout-btn'), 'click', async () => {
    try {
      await api.post('/api/auth/logout', {});
    } catch (e) {
      /* session may already be gone */
    }
    localStorage.removeItem('kiboto_token');
    localStorage.removeItem('kiboto_signed_in');
    document.cookie = 'kiboto_token=; expires=Thu, 01 Jan 1970 00:00:00 UTC; path=/;';
    reload();
  });
}

let _read = false;

/**
 * Wires the password form, Sign out and "turn off the default admin" wherever they are in the page.
 * @param {Document} [doc]
 * @param {() => void} [reload] what Sign out does once the session has ended
 */
export function installAccountSecurity(doc = document, reload = () => window.location.reload()) {
  const admin = bindDisableAdmin(doc);
  const form = bindPasswordForm(doc);
  const out = bindSignOut(doc, reload);
  // what the warning and the button show is read on the first call and when something is first wired
  if (admin || form || out || !_read) {
    _read = true;
    fetchSecurity(doc);
    fetchDefaultAdminState(doc);
  }
}
