/**
 * My account's profile card: the person's picture, display name, sign-in name, role and since
 * when they have an account, with Edit profile (the acc-profile-card section of management-window.html).
 * Adults and kids edit their own profile; a guest account keeps what it was given.
 */
import { getCurrentUser, fetchCurrentProfile, formatRole, paintAvatar } from './session.js';
import { formatDate } from '../format.js';
import { t } from '../i18n.js';
import '../styles/my-account-lazy.css';

/** Roles that change nothing of their own profile (backend/api/my_profile.py NO_CHANGES). */
export const NO_CHANGES = ['guest'];

/** The card's line under the names: "Family member · member since 3 Mar 2026". */
export function metaText(user) {
  const role = formatRole(user?.role_id || user?.role || '', user?.role_name || '');
  const since = Number(user?.created_at) || 0;
  if (!since) return role;
  return `${role} · ${t('myac.member_since', 'member since {date}', { date: formatDate(since) })}`;
}

/**
 * Fills the card from the signed-in person (as /api/auth/me gave them) and wires Edit profile once.
 * @param {Document} [doc]
 */
export function renderProfileCard(doc = document) {
  const card = doc.getElementById('acc-profile-card');
  const user = getCurrentUser();
  if (!card || !user) return;
  paintAvatar(doc.getElementById('acc-card-avatar'), user);
  const name = doc.getElementById('acc-card-name');
  if (name) name.textContent = user.display_name || user.username || '';
  const login = doc.getElementById('acc-card-user');
  if (login) login.textContent = user.username ? `@${user.username}` : '';
  const meta = doc.getElementById('acc-card-meta');
  if (meta) meta.textContent = metaText(user);
  const guest = NO_CHANGES.includes(user.role_id);
  const edit = /** @type {HTMLButtonElement | null} */ (doc.getElementById('acc-edit-profile'));
  const note = doc.getElementById('acc-card-guest');
  if (note) note.hidden = !guest;
  if (!edit) return;
  edit.hidden = guest;
  if (edit.dataset.bound) return;
  edit.dataset.bound = '1';
  edit.addEventListener('click', async () => {
    const { openProfileDialog } = await import('./my-profile-dialog.js');
    const saved = await openProfileDialog(getCurrentUser());
    if (!saved) return;
    await fetchCurrentProfile(); // the top bar, Start and the lock card follow
    renderProfileCard(doc);
    edit.focus();
  });
}
