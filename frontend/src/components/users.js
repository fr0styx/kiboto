import '../error-text.js';
import { addLateIcons } from '../icons/late-icons.js';
addLateIcons();
/**
 * Kiboto - Multi-User Identity, RBAC & Two-Factor Authentication Component
 * Handles User inventory, Role assignment, Session revocation, and TOTP 2FA setup.
 */

import { deviceName } from '../device-name.js';
import { onManagementDom } from '../management-dom.js';
import { ApiError, api, apiFetch } from '../api.js';
import { withOwnPassword } from './admin-password.js';
import {
  setCurrentUser,
  getCurrentUser,
  fetchCurrentProfile,
  updateUserInterfaceElements,
  formatRole,
  avatarHtml,
} from './session.js';
import { escapeHtml, trapFocus, copyText } from '../utils.js';
import { KibotoEventBus } from '../event-bus.js';
import { applyTranslations, loadTexts, t } from '../i18n.js';
import { html } from '../html.js';
import '../styles/users-lazy.css'; // the people dialogs' own sheet loads with this code (NUX-15)
import { showToast, showConfirmToast, showDangerConfirm, showPromptToast } from '../toast.js';
import { initTopbarUserPill } from './dock.js';
import { openShareAccessModal } from './share-access.js';
import { openCanvasDialog, closeCanvasDialog } from './kb-dialog.js';

import { formatDateTime } from '../format.js';
import { askRevokeInvite, renderInvites } from './invites-admin.js';
import { emptyStateHtml } from './empty-state.js';
import { peopleRowsHtml, peopleMessageHtml } from './people-rows.js';

await loadTexts('users');
// The signed-in person's state lives in session.js (PERF-9); re-exported for older imports
export { setCurrentUser, getCurrentUser, fetchCurrentProfile, updateUserInterfaceElements, formatRole };

/** Whether a person's limit is held by the disk or only checked on uploads (FEAT-10). */
export function quotaHow(enf) {
  if (!enf) return '';
  return enf.enforced
    ? ` · ${t('users.quota_enforced', 'held by the disk')}`
    : ` · ${t('users.quota_advisory', 'checked on uploads only')}`;
}

export function openModal(modal) {
  if (!modal) return;
  if (modal.tagName === 'DIALOG' || modal.classList.contains('kb-dialog')) {
    openCanvasDialog(/** @type {HTMLDialogElement} */ (modal));
    const firstInput =
      modal.querySelector(
        'input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled])'
      ) || modal.querySelector('button:not([disabled]):not(.kb-dialog-close)');
    if (firstInput) setTimeout(() => /** @type {HTMLElement} */ (firstInput).focus(), 50);
    return;
  }
  modal.classList.add('open');
  modal.style.display = 'flex';
  if (modal._unbindFocusTrap) {
    try {
      modal._unbindFocusTrap();
    } catch (_) {}
    modal._unbindFocusTrap = null;
  }
  const modalWin = modal.querySelector('.modal-window, .mgmt-modal-window, .smart-modal-window') || modal;
  modal._unbindFocusTrap = trapFocus(modalWin, () => closeModal(modal));
  const firstInput = modal.querySelector('input:not([disabled]), select:not([disabled]), button:not([disabled])');
  if (firstInput) setTimeout(() => firstInput.focus(), 50);
}

export function closeModal(modal) {
  if (!modal) return;
  if (modal.tagName === 'DIALOG' || modal.classList.contains('kb-dialog')) {
    closeCanvasDialog(/** @type {HTMLDialogElement} */ (modal));
    return;
  }
  if (modal._unbindFocusTrap) {
    try {
      modal._unbindFocusTrap();
    } catch (_) {}
    modal._unbindFocusTrap = null;
  }
  modal.classList.remove('open');
  modal.style.display = 'none';
}

let _usersCache = {};

// the dialogs this page still opens (the old Add and Edit ones are gone: SET-19)
const PERSON_DIALOGS = ['modal-setup-2fa', 'modal-reset-password'];

let _userDialogsDom = null;
let _userEscBound = false;

export function ensureUserDialogsDom() {
  if (document.getElementById('modal-reset-password') && document.getElementById('modal-setup-2fa')) {
    bindUserModals();
    return Promise.resolve();
  }
  _userDialogsDom ||= import('../windows/user-dialogs.html?raw').then(
    ({ default: markup }) => markup,
    (err) => {
      _userDialogsDom = null;
      throw err;
    }
  );
  return _userDialogsDom.then((markup) => {
    if (!document.getElementById('modal-reset-password')) {
      const slot = document.getElementById('user-dialogs-slot');
      if (slot) slot.insertAdjacentHTML('beforebegin', markup);
      else document.body.insertAdjacentHTML('beforeend', markup);
      slot?.remove();
      for (const id of PERSON_DIALOGS) {
        const el = document.getElementById(id);
        if (el) applyTranslations(el);
      }
    }
    bindUserModals();
  });
}

export function initUsersManagement() {
  initTopbarUserPill();
  fetchCurrentProfile();
  onManagementDom(bindUsersPane);
  bindUserModals();
  // the lists update themselves while People is open (SET-19)
  import('./people-live.js')
    .then((m) =>
      m.installPeopleLive({
        bus: KibotoEventBus,
        reload: () => {
          loadUsersList();
          loadSessionsList();
        },
        shown: () => m.peopleShown(),
      })
    )
    .catch(() => {});
}

// The Users pane lives in Mission Control, which is inserted when first needed (FE-04)
function bindUsersPane() {
  // Modal triggers
  const btnAddUser = document.getElementById('btn-add-user');
  if (btnAddUser)
    btnAddUser.onclick = () => import('./add-person.js').then((m) => m.openAddPerson({ onDone: loadUsersList })); // three steps (SET-19)

  const btnShareAccess = document.getElementById('btn-share-access');
  if (btnShareAccess) btnShareAccess.onclick = openShareAccessModal;

  const btnRefreshSessions = document.getElementById('btn-refresh-sessions');
  if (btnRefreshSessions) btnRefreshSessions.onclick = loadSessionsList;

  const btnRevokeAllSessions = document.getElementById('btn-revoke-all-sessions');
  if (btnRevokeAllSessions) btnRevokeAllSessions.onclick = revokeAllOtherSessions;

  const btnEnable2fa = document.getElementById('btn-enable-2fa');
  if (btnEnable2fa) btnEnable2fa.onclick = start2FASetup;

  const btnDisable2fa = document.getElementById('btn-disable-2fa');
  if (btnDisable2fa) btnDisable2fa.onclick = disable2FA;

  const btnSmbPassword = document.getElementById('btn-smb-password');
  if (btnSmbPassword) btnSmbPassword.onclick = () => import('./smb-password.js').then((m) => m.askForSmbPassword());

  const btnJumpToSecurity = document.getElementById('btn-jump-to-security');
  if (btnJumpToSecurity && !btnJumpToSecurity.dataset.bound) {
    btnJumpToSecurity.dataset.bound = 'true';
    btnJumpToSecurity.onclick = () => {
      if (typeof window.openManagementWindow === 'function') {
        window.openManagementWindow('mgmt-pane-account');
      }
    };
  }

  const btnJumpTo2fa = document.getElementById('btn-jump-to-2fa');
  if (btnJumpTo2fa && !btnJumpTo2fa.dataset.bound) {
    btnJumpTo2fa.dataset.bound = 'true';
    btnJumpTo2fa.onclick = () => {
      if (typeof window.openManagementWindow === 'function') {
        window.openManagementWindow('mgmt-pane-account');
      }
    };
  }
}

function bindUserModals() {
  // Close modals via buttons
  document
    .querySelectorAll('#modal-reset-password .modal-close-btn, #modal-setup-2fa .modal-close-btn')
    .forEach((btn) => {
      btn.onclick = (e) => {
        const modal =
          /** @type {HTMLElement} */ (e.target).closest('dialog.kb-dialog, .smart-modal-backdrop') ||
          /** @type {HTMLElement} */ (e.target).closest('.os-modal');
        if (modal) closeModal(modal);
      };
    });

  // Non-dialog fallback overlays still get backdrop + Escape; native <dialog class="kb-dialog"> is owned by kb-dialog.js
  PERSON_DIALOGS.forEach((id) => {
    const el = document.getElementById(id);
    if (el && el.tagName !== 'DIALOG' && !el.classList.contains('kb-dialog')) {
      el.onclick = (e) => {
        if (e.target === el) closeModal(el);
      };
    }
  });

  if (!_userEscBound) {
    _userEscBound = true;
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') {
        PERSON_DIALOGS.forEach((id) => {
          const el = document.getElementById(id);
          if (el && el.tagName !== 'DIALOG' && !el.classList.contains('kb-dialog') && el.classList.contains('open')) {
            closeModal(el);
          }
        });
      }
    });
  }
}

/** People, sign-ins and two-step sign-in are one page (UX-25); a link to a part scrolls to it. */
export function switchUsersSubtab(targetId) {
  const part = document.getElementById(targetId);
  if (part && targetId !== 'users-pane-list') part.scrollIntoView?.({ block: 'start' });
}

export async function loadUsersPane(focusPart = 'users-pane-list') {
  initUsersManagement();
  await fetchCurrentProfile();
  loadUsersList();
  const links = document.getElementById('people-family-links');
  if (links) import('./apps-family.js').then((m) => m.renderFamilyLinks(links)).catch(() => {}); // the set-ups live in Apps (SET-19)
  switchUsersSubtab(focusPart);
}

/** My account's parts: the two-step card (with passkeys), the shared-folders password and the
 *  signed-in devices, for every role (SET-19). */
export async function loadAccountParts() {
  initUsersManagement();
  await fetchCurrentProfile();
  loadSessionsList();
  load2FAStatus();
}

/** The invites still waiting, for their rows; none when they can't be read. */
export async function waitingInvites() {
  try {
    return (await api.get('/api/invites'))?.invites || [];
  } catch {
    return [];
  }
}

/**
 * People › Invites (setcv-f): beside "Send an invite link", the other way in, "Add a person yourself":
 * the same three steps as "Add a person" on the list, so who may do it stays as it was. Drawn for
 * someone the list of people loaded for.
 */
export function renderAddPersonCard(doc = document) {
  const card = doc.getElementById('add-person-card');
  if (!card || card.dataset.drawn) return;
  card.dataset.drawn = '1';
  card.setAttribute('aria-labelledby', 'ppl-add-title');
  card.innerHTML = html`<h3 id="ppl-add-title" class="invite-title">${t('setcv.add_yourself', 'Add a person yourself')}</h3>
    <p class="invite-meta">${t('ap.create_d', 'You choose a sign-in name and a first password.')}</p>
    <button type="button" class="btn-pill-toggle is-primary" data-add-person>${t('users.add', 'Add a person')}</button>`;
  /** @type {HTMLElement} */ (card.querySelector('[data-add-person]')).onclick = () =>
    import('./add-person.js').then((m) => m.openAddPerson({ onDone: loadUsersList }));
  card.hidden = false;
}

export async function loadUsersList() {
  const container = document.getElementById('users-table-body');
  if (!container) return;
  container.innerHTML = peopleMessageHtml(t('users.loading', 'Loading people…'));

  try {
    const res = await apiFetch('/api/users', { credentials: 'include' });
    if (!res.ok) {
      if (res.status === 403) {
        container.innerHTML = peopleMessageHtml(
          t('users.admin_only', 'Only administrators can see the list of people.'),
          true
        );
        return;
      }
      throw new Error(`Server returned ${res.status}`);
    }
    const data = await res.json();
    const users = data.users || [];
    const kids = document.getElementById('kids-rules-mount'); // NUX-18: kids' rules in one place
    if (kids) {
      import('./kids-rules.js').then((m) =>
        m.renderKidsRules(kids, users, {
          onEdit: (id) => _usersCache[id] && openPerson(_usersCache[id]),
          avatar: avatarHtml, // a picture where the person has one (kidsrules-1)
        })
      );
    }
    import('./household-rules.js')
      .then((m) => m.renderHousehold(document.getElementById('household-mount')))
      .catch(() => {}); // SET-19
    import('./people-groups.js').then((m) => m.renderGroups(m.groupsMount())).catch(() => {}); // E6
    import('./household-desktop.js') // the wallpaper and Start pins everyone starts with (setui-b)
      .then((m) => m.renderHouseholdDesktop(getCurrentUser()))
      .catch(() => {});

    renderInvites(document.getElementById('invites-mount'));
    renderAddPersonCard();
    const invites = await waitingInvites(); // invited people are rows too (SET-19)
    if (users.length === 0 && !invites.some((i) => i.active)) {
      container.innerHTML = `<li class="people-msg">${emptyStateHtml(
        /** @type {any} */ ({
          compact: true,
          title: t('users.none_title', 'Only you so far'),
          body: t(
            'users.none_desc',
            'Give each person in the house their own sign-in, so their files and access are their own.'
          ),
          action: { target: 'btn-add-user', label: t('users.add', 'Add a person') },
        })
      )}</li>`;
      return;
    }

    _usersCache = {};
    users.forEach((u) => {
      _usersCache[u.id] = u;
    });

    container.innerHTML = peopleRowsHtml(users, invites, {
      me: getCurrentUser(),
      roleName: formatRole,
      quotaText: (u) =>
        `${Math.round(u.storage_quota_bytes / (1024 * 1024 * 1024))} GB${quotaHow(u.quota_enforcement)}`,
    });
    import('./people-helpers.js') // Add a helper, and a helper's More time / End now (mkt-g)
      .then((m) => m.wireHelpers(container, _usersCache, loadUsersList))
      .catch(() => {});
    container.querySelectorAll('[data-invite-cancel]').forEach((el) => {
      const btn = /** @type {HTMLElement} */ (el);
      btn.onclick = () =>
        askRevokeInvite(async () => {
          await api.delete(`/api/invites/${encodeURIComponent(btn.dataset.inviteCancel || '')}`);
          loadUsersList();
        });
    });

    // Attach row events
    container.querySelectorAll('.btn-edit-user').forEach((btn) => {
      btn.onclick = () => {
        const u = _usersCache[btn.dataset.id];
        if (u) openPerson(u); // their page (SET-19)
      };
    });

    container.querySelectorAll('.btn-pwd-user').forEach((btn) => {
      btn.onclick = () => {
        showResetPasswordModal(btn.dataset.id, btn.dataset.user);
      };
    });

    container.querySelectorAll('.btn-toggle-user').forEach((btn) => {
      btn.onclick = async () => {
        const uid = btn.dataset.id;
        const curStatus = btn.dataset.status;
        const newStatus = curStatus === 'active' ? 'disabled' : 'active';
        await toggleUserStatus(uid, newStatus);
      };
    });

    container.querySelectorAll('.btn-delete-user').forEach((btn) => {
      btn.onclick = () => {
        confirmDeleteUser(btn.dataset.id, btn.dataset.user);
      };
    });
  } catch (err) {
    container.innerHTML = peopleMessageHtml(
      t('users.load_failed', "The list of people couldn't be loaded: {error}", { error: err.message }),
      true
    );
  }
}

/** Opens a person's page in place of the list (SET-19). */
/** The role choices of a person's page, in the order the old edit dialog had them (SET-19). */
export const ROLE_CHOICES = () => [
  ['share_user', t('role.share_user_option', 'Family member: their own folder and the shared folders you choose')],
  [
    'app_operator',
    t('role.app_operator_option', 'App manager: installs and runs apps, and can give an app most data folders'),
  ],
  [
    'storage_admin',
    t(
      'role.storage_admin_option',
      'Storage admin: drives, pools and shares, can open every private folder, and sees file changes in shared folders'
    ),
  ],
  [
    'backup_operator',
    t('role.backup_operator_option', "Backup manager: backups and cloud copies; can bring back anyone's files"),
  ],
  ['kid', t('role.kid_option', "Kid: their own folder, the shared folders you choose, and the kids' rules")],
  ['guest', t('role.guest_option', 'Guest: can look at the shared folders you choose')],
  ['auditor', t('role.auditor_option', "Viewer: can look, can't change")],
  ['superadmin', t('role.superadmin_option', 'Administrator: everything, including every private folder')],
];

export function roleOptionsHtml() {
  return ROLE_CHOICES()
    .map(([id, label]) => `<option value="${id}">${escapeHtml(label)}</option>`)
    .join('');
}

export function openPerson(user) {
  return import('./person-page.js').then((m) =>
    m.openPersonPage(user, {
      me: getCurrentUser(),
      roleName: formatRole,
      roleOptionsHtml: roleOptionsHtml(),
      reload: loadUsersList,
      resetPassword: showResetPasswordModal,
      setStatus: toggleUserStatus,
      remove: confirmDeleteUser,
      avatarHtml,
    })
  );
}

export function showResetPasswordModal(userId, username) {
  const modal = document.getElementById('modal-reset-password');
  if (!modal) {
    return ensureUserDialogsDom()
      .then(() => showResetPasswordModal(userId, username))
      .catch(() => {});
  }
  openModal(modal);
  document.getElementById('reset-pwd-username').textContent = `@${username}`;

  const form = /** @type {HTMLFormElement} */ (document.getElementById('form-reset-password'));
  // Changing your own password needs the current one (SEC-13).
  const isSelf = !!getCurrentUser() && getCurrentUser().id === userId;
  const currentWrap = document.getElementById('reset-pwd-current-wrap');
  const currentInput = /** @type {HTMLInputElement} */ (document.getElementById('reset-pwd-current'));
  if (currentWrap) currentWrap.style.display = isSelf ? '' : 'none';
  if (currentInput) currentInput.required = isSelf;
  const tokensWrap = document.getElementById('reset-pwd-tokens-wrap');
  const revokeTokens = /** @type {HTMLInputElement} */ (document.getElementById('reset-pwd-revoke-tokens'));
  if (tokensWrap) tokensWrap.hidden = !isSelf; // someone else's tokens are always revoked (SEC-36)
  if (revokeTokens) revokeTokens.checked = false;
  if (form) {
    form.reset();
    form.onsubmit = async (e) => {
      e.preventDefault();
      const newPassword = /** @type {HTMLInputElement} */ (document.getElementById('reset-pwd-input')).value;
      const confirmPassword = /** @type {HTMLInputElement} */ (document.getElementById('reset-pwd-confirm')).value;

      if (newPassword !== confirmPassword) {
        showToast(t('toast.passwords_do_not_match', 'Passwords do not match.'), 'error');
        return;
      }

      const submitBtn = form.querySelector('button[type="submit"]');
      submitBtn.disabled = true;
      submitBtn.textContent = t('users.updating', 'Changing…');

      try {
        // Kiboto OS: another administrator's new password is confirmed with your own
        const res = await withOwnPassword((extra) =>
          apiFetch(`/api/users/${userId}/password`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            credentials: 'include',
            body: JSON.stringify(
              isSelf
                ? {
                    new_password: newPassword,
                    current_password: currentInput?.value || '',
                    revoke_tokens: Boolean(revokeTokens?.checked),
                  }
                : { new_password: newPassword, ...extra }
            ),
          })
        );
        if (!res) return; // cancelled
        if (res.ok) {
          showToast(
            isSelf
              ? t('users.pwd_changed_self', 'Password changed. Your other sessions were signed out.')
              : t('users.pwd_changed_other', 'Password changed. They were signed out everywhere.'),
            'success'
          );
          closeModal(modal);
        } else {
          const err = await ApiError.from(res); // in the reader's language (OS9-UI-18)
          showToast(t('toast.error', 'Error: {detail}', { detail: err.message }), 'error');
        }
      } catch (err) {
        showToast(t('toast.request_failed', 'Request failed: {error}', { error: err.message }), 'error');
      } finally {
        submitBtn.disabled = false;
        submitBtn.textContent = t('users.update_password', 'Change password');
      }
    };
  }
}

/** Turning an account off signs the person out everywhere and stops their sign-ins: asked first;
 *  turning it on again is not (Settings audit). Resolves false when declined. */
export function toggleUserStatus(userId, newStatus) {
  if (newStatus === 'active') return setUserStatus(userId, newStatus);
  const u = _usersCache[userId] || {};
  return new Promise((resolve) =>
    showDangerConfirm(
      t('users.turn_off_title', 'Turn off this account?'),
      t(
        'users.turn_off_msg',
        '{name} is signed out everywhere and cannot sign in until you turn the account on again. Their files, apps and settings stay as they are.',
        { name: u.display_name || u.username || '' }
      ),
      () => setUserStatus(userId, newStatus).then(resolve),
      () => resolve(false),
      { okText: t('users.turn_off_ok', 'Turn off the account') }
    )
  );
}

async function setUserStatus(userId, newStatus) {
  try {
    const res = await apiFetch(`/api/users/${userId}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'include',
      body: JSON.stringify({ status: newStatus }),
    });
    if (res.ok) {
      loadUsersList();
      showToast(t('toast.user_status_updated', 'User status updated.'), 'success');
    } else {
      const err = await ApiError.from(res);
      showToast(
        t('toast.could_not_change_status', 'Could not change status: {detail}', { detail: err.message }),
        'error'
      );
    }
  } catch (err) {
    showToast(t('toast.request_failed', 'Request failed: {error}', { error: err.message }), 'error');
  }
}

export function confirmDeleteUser(userId, username) {
  // what happens to their files first (Users decision 7, SET-19)
  return import('./management/delete-person.js').then((m) =>
    m.askDeletePerson({ id: userId, username }, (choice) => deletePerson(userId, username, choice, m))
  );
}

/** Deletes the account with the files choice; the toast says what happened to the files. */
export async function deletePerson(userId, username, choice, m) {
  try {
    // Kiboto OS: deleting an administrator is confirmed with your own password
    const res = await withOwnPassword((extra) =>
      apiFetch(`/api/users/${userId}${m.deleteQuery(choice)}`, {
        method: 'DELETE',
        confirmed: true,
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(extra),
      })
    );
    if (!res) return; // cancelled
    if (res.ok) {
      const body = await res.json().catch(() => ({}));
      loadUsersList();
      const files = m.filesDoneText(body.files);
      const left = m.unfinishedText(body.unfinished);
      const said = [t('toast.user_deleted_2', 'User @{username} deleted.', { username }), files, left]
        .filter(Boolean)
        .join(' ');
      showToast(said, ['error', 'set_aside'].includes(body.files?.files) || left ? 'warning' : 'success');
    } else {
      const err = await ApiError.from(res);
      showToast(t('toast.could_not_delete_user', 'Could not delete user: {detail}', { detail: err.message }), 'error');
    }
  } catch (err) {
    showToast(t('toast.request_failed', 'Request failed: {error}', { error: err.message }), 'error');
  }
}

/** One signed-in browser as a row (the SettingsAccountSignin board): what it is and when, and Sign
 *  out at the end (the browser in use says "This device" and has no button). */
export function sessionRowHtml(s) {
  const here = !!s.is_current;
  const line = [
    deviceName(s.user_agent) || t('users.unknown_browser', 'Unknown browser'),
    s.ip_address || t('users.ip_unknown', 'Unknown'),
    t('users.sess_signed', 'signed in {when}', { when: formatDateTime(s.created_at) }),
    here
      ? t('users.sess_in_use', 'in use')
      : t('users.sess_active', 'last active {when}', { when: formatDateTime(s.last_active_at) }),
  ].join(' · ');
  return html`<li class="acc-row acc-session">
    <div class="acc-row-text">
      <div class="acc-row-title">
        ${here ? t('users.this_browser', 'This browser') : t('users.other_device', 'Another device')}
        ${here ? html`<span class="acc-session-here">${t('users.this_device', 'This device')}</span>` : ''}
      </div>
      <div class="acc-row-sub">${line}</div>
    </div>
    ${here ? '' : html`<button type="button" class="btn-pill-toggle btn-revoke-session" data-id="${s.id}">${t('users.sign_out', 'Sign out')}</button>`}
  </li>`;
}

/** A line in the list's place: loading, none, or why it failed. */
function sessionsSaid(text, crit = false) {
  return html`<li class="acc-row acc-session-said${crit ? ' is-crit' : ''}">${text}</li>`;
}

export async function loadSessionsList() {
  const container = document.getElementById('sessions-table-body');
  if (!container) return;
  container.innerHTML = sessionsSaid(t('users.sessions_loading', 'Loading sign-ins…'));

  try {
    const res = await apiFetch('/api/auth/sessions', { credentials: 'include' });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    const sessions = data.sessions || [];

    if (sessions.length === 0) {
      container.innerHTML = sessionsSaid(t('users.sessions_none', 'No other sign-ins.'));
      return;
    }

    container.innerHTML = sessions.map(sessionRowHtml).join('');

    container.querySelectorAll('.btn-revoke-session').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const sid = btn.dataset.id;
        const res = await apiFetch(`/api/auth/sessions/${sid}`, { method: 'DELETE', credentials: 'include' }).catch(
          () => null
        );
        if (!res || !res.ok)
          showToast(t('users.sign_out_failed', 'That device could not be signed out. Try again.'), 'error');
        loadSessionsList();
      });
    });
  } catch (err) {
    container.innerHTML = sessionsSaid(
      t('users.sessions_failed', "The sign-ins couldn't be loaded: {error}", { error: err.message }),
      true
    );
  }
}

export function revokeAllOtherSessions() {
  showConfirmToast(
    t('users.sign_out_others', 'Sign out everywhere else'),
    t('users.sign_out_others_msg', 'Sign out every other browser and device? You stay signed in here.'),
    async () => {
      try {
        const res = await apiFetch('/api/auth/sessions', { method: 'DELETE', credentials: 'include' });
        if (res.ok) {
          showToast(t('toast.all_other_sessions_revoked', 'All other sessions revoked.'), 'success');
          loadSessionsList();
        } else {
          showToast(t('toast.failed_to_revoke_other_sessions', 'Failed to revoke other sessions.'), 'error');
        }
      } catch (err) {
        showToast(t('toast.failed', 'Failed: {error}', { error: err.message }), 'error');
      }
    },
    null,
    { okText: t('users.sign_out_others', 'Sign out everywhere else'), cancelText: t('common.cancel', 'Cancel') }
  );
}

export async function load2FAStatus() {
  import('./passkeys-card.js').then((m) => m.loadPasskeysCard()).catch(() => {}); // RES-3
  const statusContainer = document.getElementById('mfa-status-card');
  if (!statusContainer) return;

  try {
    const res = await apiFetch('/api/auth/mfa/status', { credentials: 'include' });
    if (!res.ok) return;
    const data = await res.json();
    const isEnabled = !!data.mfa_enabled;

    const btnEnable = document.getElementById('btn-enable-2fa');
    const btnDisable = document.getElementById('btn-disable-2fa');
    const badge = document.getElementById('mfa-status-badge');
    const desc = document.getElementById('mfa-status-desc');

    if (badge) {
      badge.textContent = isEnabled ? t('users.2fa_badge_on', 'On') : t('users.2fa_badge_off', 'Off');
      badge.style.background = isEnabled ? 'rgba(51,205,184,0.18)' : 'rgba(239,68,68,0.18)';
      badge.style.color = isEnabled ? 'var(--ok2)' : 'var(--lt-t-fca5a5ff, #fca5a5)'; // readable on its red tint in both themes
      badge.style.border = `1px solid ${isEnabled ? 'rgba(51,205,184,0.35)' : 'rgba(239,68,68,0.35)'}`;
    }

    if (desc) {
      desc.textContent = isEnabled
        ? t('users.2fa_desc_on', 'Two-step sign-in is on: signing in asks for a code from your authenticator app.')
        : t(
            'users.2fa_desc_off',
            "Two-step sign-in is off. Turn it on, and a stolen password alone can't open your account."
          );
    }

    if (btnEnable) btnEnable.style.display = isEnabled ? 'none' : 'inline-flex';
    if (btnDisable) btnDisable.style.display = isEnabled ? 'inline-flex' : 'none';
    // SEC-28, OS10-SEC-5: with a code or a passkey the shared folders need their own password
    const ownSmb = data.smb_own_password ?? isEnabled;
    for (const id of ['btn-smb-password', 'smb-password-why']) {
      const node = document.getElementById(id);
      if (node) node.hidden = !ownSmb;
    }
  } catch (err) {
    console.warn('[USERS] Failed to fetch 2FA status:', err);
  }
}

export function formatMfaSecret(secret) {
  return String(secret || '')
    .replace(/\s+/g, '')
    .replace(/(.{4})(?=.)/g, '$1 ');
}

export async function start2FASetup() {
  if (!document.getElementById('modal-setup-2fa')) {
    await ensureUserDialogsDom().catch(() => {});
  }
  const modal = document.getElementById('modal-setup-2fa');
  if (!modal) return;
  openModal(modal);

  const qrContainer = document.getElementById('mfa-qr-container');
  const secretKeyEl = document.getElementById('mfa-secret-key');
  const stepVerify = document.getElementById('mfa-step-verify');
  const stepSuccess = document.getElementById('mfa-step-success');

  stepVerify.style.display = '';
  stepSuccess.style.display = 'none';
  qrContainer.innerHTML =
    '<div class="udg-qr-loading">' + escapeHtml(t('users.2fa_preparing', 'Preparing the key…')) + '</div>';

  try {
    const res = await apiFetch('/api/auth/mfa/setup', {
      method: 'POST',
      credentials: 'include',
    });
    if (!res.ok) throw new Error('Could not initialize TOTP setup');
    const data = await res.json();

    qrContainer.innerHTML = data.qr_svg || '';
    if (secretKeyEl) {
      const rawSecret = data.secret || data.totp_secret || '';
      secretKeyEl.dataset.secret = rawSecret;
      secretKeyEl.textContent = formatMfaSecret(rawSecret);
    }

    const form = /** @type {HTMLFormElement} */ (document.getElementById('form-verify-2fa'));
    if (form) {
      form.reset();
      form.onsubmit = async (e) => {
        e.preventDefault();
        const code = /** @type {HTMLInputElement} */ (document.getElementById('mfa-verify-code')).value.trim();
        const currentPassword =
          /** @type {HTMLInputElement} */ (document.getElementById('mfa-current-password'))?.value || '';
        const verifyBtn = form.querySelector('button[type="submit"]');
        verifyBtn.disabled = true;
        verifyBtn.textContent = t('signin.verifying', 'Checking…');

        try {
          const verifyRes = await apiFetch('/api/auth/mfa/enable', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            credentials: 'include',
            body: JSON.stringify({
              secret: data.secret || data.totp_secret,
              code,
              current_password: currentPassword,
              recovery_codes: data.recovery_codes || [],
            }),
          });
          const verifyData = await verifyRes.json();
          if (verifyRes.ok) {
            stepVerify.style.display = 'none';
            stepSuccess.style.display = '';

            const codesContainer = document.getElementById('mfa-recovery-codes-list');
            if (codesContainer && Array.isArray(verifyData.recovery_codes)) {
              codesContainer.innerHTML = verifyData.recovery_codes
                .map((rc) => `<div class="udg-recovery-code">${escapeHtml(rc)}</div>`)
                .join('');

              const copyBtn = document.getElementById('btn-copy-recovery-codes');
              if (copyBtn) {
                copyBtn.onclick = () => {
                  copyText(verifyData.recovery_codes.join('\n'));
                  copyBtn.textContent = t('users.2fa_copied', 'Copied');
                  setTimeout(() => {
                    copyBtn.textContent = t('users.2fa_copy_codes', 'Copy all codes');
                  }, 2000);
                };
              }
            }
            load2FAStatus();
            fetchCurrentProfile();
          } else {
            showToast(
              t('toast.verification_failed', 'Verification failed: {detail}', {
                detail: ApiError.fromBody(verifyRes.status, verifyData).message,
              }),
              'error'
            );
          }
        } catch (err) {
          showToast(t('toast.error_2', 'Error: {error}', { error: err.message }), 'error');
        } finally {
          verifyBtn.disabled = false;
          verifyBtn.textContent = t('users.2fa_activate', 'Check the code and turn on');
        }
      };
    }
  } catch (err) {
    qrContainer.innerHTML =
      '<div class="udg-qr-error">' +
      escapeHtml(t('users.2fa_error', "Two-step sign-in couldn't be set up: {error}", { error: err.message })) +
      '</div>';
  }
}

export function disable2FA() {
  showPromptToast(
    t('mfa.disable_title', 'Turn off two-factor sign-in'),
    t('mfa.disable_pwd_prompt', 'Enter your password to turn off two-factor sign-in:'),
    '',
    (pwd) => {
      if (!pwd) return;
      // SEC-27: the password and a current code (or a recovery code) are both needed
      showPromptToast(
        t('mfa.disable_title', 'Turn off two-factor sign-in'),
        t(
          'mfa.disable_code_prompt',
          'Enter the 6-digit code from your authenticator app, or one of your recovery codes:'
        ),
        '',
        (code) => (code ? _sendDisable2FA(pwd, code.trim()) : undefined),
        null,
        { okText: t('mfa.disable_ok', 'Turn off'), cancelText: t('common.cancel', 'Cancel') }
      );
    },
    null,
    { inputType: 'password', okText: t('common.next', 'Next'), cancelText: t('common.cancel', 'Cancel') }
  );
}

async function _sendDisable2FA(pwd, code) {
  try {
    const res = await apiFetch('/api/auth/mfa/disable', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'include',
      body: JSON.stringify({ password: pwd, code }),
    });
    if (res.ok) {
      showToast(
        t('toast.two_factor_authentication_has_been_disabled', 'Two-Factor Authentication has been disabled.'),
        'success'
      );
      load2FAStatus();
      fetchCurrentProfile();
    } else {
      const err = await ApiError.from(res);
      showToast(
        t('toast.could_not_disable_2fa', 'Could not disable 2FA: {detail}', {
          detail: err.message,
        }),
        'error'
      );
    }
  } catch (err) {
    showToast(t('toast.request_failed', 'Request failed: {error}', { error: err.message }), 'error');
  }
}
