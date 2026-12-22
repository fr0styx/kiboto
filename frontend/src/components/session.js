/**
 * The signed-in person: who it is, their name and avatar in the top bar, dock, lock screen and
 * menu. Split from users.js (PERF-9) so signing in doesn't load the Users pane's code.
 */
import { apiFetch, setSessionUserProvider } from '../api.js';
import { followAccountDesktop } from '../account-desktop-prefs.js';
import { setLanguage, t, textsComplete } from '../i18n.js';
import { formatRole } from './role-names.js';
import { KibotoEventBus } from '../event-bus.js';
import { setAuthProfileReady } from '../route-access.js';
import { avatarColor, avatarLetter, paintAvatar } from './avatar.js';

let _currentUser = null;

export function setCurrentUser(user) {
  _currentUser = user;
  // Compare the previous desktop owner before stamping this session, including on a first upgrade.
  const changed = followAccountDesktop(user);
  if (user?.id != null) {
    try {
      localStorage.setItem('kiboto_desktop_owner', String(user.id));
    } catch {
      /* storage unavailable */
    }
  }
  // their dock, widgets and the rest, before anything reads them for this person
  if (changed.includes('kiboto_language')) followLanguage();
  updateUserInterfaceElements();
  setAuthProfileReady(user ? Promise.resolve(user) : null);
  if (user) {
    KibotoEventBus.emit('session:user', user); // their own clock follows their account
    import('../time-zone-prefs.js').then((m) => m.detectServerZone(user)).catch(() => {});
  }
}

setSessionUserProvider(() => _currentUser?.username || null);
setAuthProfileReady(null, () => fetchCurrentProfile());

/** The language the person chose, from their account (another browser or address). */
function followLanguage() {
  try {
    const lang = localStorage.getItem('kiboto_language');
    if (lang) setLanguage(lang);
  } catch {
    /* storage blocked: the page's language stays */
  }
}

let _mfaPrompted = false;

/** When the person's role requires two-step sign-in and it isn't on yet: say so and open its setup (once per page load). */
export function promptRequiredMfa(data) {
  if (!data?.mfa_setup_required || _mfaPrompted) return false;
  _mfaPrompted = true;
  // drawn once: wait for the whole language, not only the sign-in part (OS10-UI-9)
  textsComplete()
    .then(() => import('../toast.js'))
    .then((m) =>
      m.showToast(t('mfa.required_now', 'Your role requires two-step sign-in. Set it up to continue.'), 'info')
    )
    .catch(() => {});
  textsComplete()
    .then(() => import('./users.js'))
    .then((m) => m.start2FASetup())
    .catch(() => {});
  return true;
}

/** The lock card's name, picture and role, from a locked session's short profile; a person already
 * known on this page keeps their full profile (the desktop's settings are not touched). */
function showLockedUser(data) {
  if (!_currentUser || _currentUser.id !== data.id) _currentUser = data;
  updateUserInterfaceElements();
}

export function getCurrentUser() {
  return _currentUser;
}

export async function fetchCurrentProfile() {
  /** @type {((v: any) => void) | undefined} */
  let done;
  setAuthProfileReady(new Promise((r) => (done = r)));
  let out = null;
  try {
    const res = await apiFetch('/api/auth/me', { credentials: 'include' });
    if (res.ok) {
      out = await res.json();
      if (out.session_locked) {
        showLockedUser(out);
        KibotoEventBus.emit('auth:session-locked', { url: '/api/auth/me' });
      } else {
        setCurrentUser(out);
        if (!out.choose_own_password) promptRequiredMfa(out);
      }
    }
  } catch (err) {
    console.warn('[USERS] Could not fetch current user profile:', err);
  }
  done?.(out);
  return out;
}

export function updateUserInterfaceElements() {
  if (!_currentUser) return;
  const username = _currentUser.username || 'admin';
  const displayName = _currentUser.display_name || username;
  // the sign-in answer says role_id; an older server's /api/auth/me said only role
  const roleId = _currentUser.role_id || _currentUser.role || 'share_user';
  // the picture, or the initial in the person's colour (avatar.js)
  const topbarAvatar = document.getElementById('topbar-user-avatar-initial');
  paintAvatar(topbarAvatar, _currentUser, { small: true, colorEl: topbarAvatar?.parentElement });
  const topbarName = document.getElementById('topbar-user-display-name');
  if (topbarName) topbarName.textContent = displayName;
  // the next refresh draws them from its first frame (boot-hints.js)
  KibotoEventBus.emit('boot:me', { n: displayName, l: avatarLetter(_currentUser), c: avatarColor(_currentUser) });

  // Update Dock User Pill (backward compatibility)
  paintAvatar(document.getElementById('dock-user-avatar-initial'), _currentUser, { small: true });
  const dockName = document.getElementById('dock-user-display-name');
  if (dockName) dockName.textContent = displayName;

  // Update Lock Overlay: only ever the locked person's own picture (no one else's before sign-in)
  paintAvatar(document.getElementById('lock-avatar'), _currentUser, { small: true });
  const lockName = document.getElementById('lock-display-name');
  if (lockName) lockName.textContent = displayName;
  const lockRole = document.getElementById('lock-role-badge');
  if (lockRole) lockRole.textContent = formatRole(roleId);

  // Update User Flyout
  paintAvatar(document.getElementById('user-flyout-avatar'), _currentUser, { small: true });
  const flyoutName = document.getElementById('user-flyout-name');
  if (flyoutName) flyoutName.textContent = displayName;
  const flyoutUser = document.getElementById('user-flyout-username');
  if (flyoutUser) flyoutUser.textContent = `@${username}`;
  const flyoutRole = document.getElementById('user-flyout-role');
  if (flyoutRole) flyoutRole.textContent = formatRole(roleId);

  // Dynamic privilege gating: hide Users tab for non-admins
  const usersTab = document.getElementById('mgmt-tab-users');
  if (usersTab) {
    const isAdmin =
      ['superadmin', 'storage_admin'].includes(roleId) ||
      (_currentUser.scopes && (_currentUser.scopes.includes('*') || _currentUser.scopes.includes('users:read')));
    usersTab.style.display = isAdmin ? '' : 'none';
  }
}

// Role names live in role-names.js (UX-24); re-exported for older imports
export { formatRole, ROLE_IDS } from './role-names.js';
// One avatar renderer for every place (avatar.js), handed on from here so lazy modules don't split it out
export { avatarHtml, avatarLetter, paintAvatar, AVATAR_COLORS } from './avatar.js';
