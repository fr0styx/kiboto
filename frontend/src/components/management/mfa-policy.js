/**
 * "Require two-step sign-in" per role, in Settings › Security › Sign-in rules (administrators; setcv-e:
 * People's Household rules says it and links here). People in a ticked role who haven't turned it on
 * can sign in only to set it up.
 */
import { api } from '../../api.js';
import { showToast, showConfirmToast } from '../../toast.js';
import { escapeHtml } from '../../utils.js';
import { t } from '../../i18n.js';
import { formatRole } from '../role-names.js';
import { cardTrouble } from './card-state.js';

export const POLICY_ROLES = [
  'superadmin',
  'storage_admin',
  'app_operator',
  'backup_operator',
  'auditor',
  'share_user',
  'kid',
  'guest',
];

export function mfaPolicyHtml(view) {
  const required = new Set(view?.required_roles || []);
  const missing = view?.without_two_step || {};
  const rows = POLICY_ROLES.map((role) => {
    const count = missing[role] || 0;
    const note = count
      ? ` <span class="immich-note">${escapeHtml(t('sec.mfa_policy_missing', '{count} without it', { count }))}</span>`
      : '';
    return `<label><input type="checkbox" data-mfa-role="${escapeHtml(role)}"${required.has(role) ? ' checked' : ''}> ${escapeHtml(formatRole(role))}${note}</label>`;
  }).join('');
  return `<h3>${escapeHtml(t('sec.mfa_policy_title', 'Require two-step sign-in'))}</h3>
    <p class="immich-note">${escapeHtml(t('sec.mfa_policy_desc', 'People in the roles you tick must turn on two-step sign-in. Until they do, they can sign in only to set it up.'))}</p>
    <div class="sec-col-xs sec-role-grid">${rows}</div>`;
}

export function selectedRoles(root) {
  return [...root.querySelectorAll('input[data-mfa-role]')]
    .filter((box) => box.checked)
    .map((box) => box.dataset.mfaRole);
}

export async function renderMfaPolicy() {
  const page = document.getElementById('sec-signin'); // Sign-in rules (setcv-e)
  const anchor = document.getElementById('sec-advisor-card');
  if (!page && !anchor) return;
  let box = document.getElementById('sec-mfa-policy');
  if (!box) {
    box = document.createElement('div');
    box.id = 'sec-mfa-policy';
    box.className = 'sec-advisor-card';
    if (page) page.prepend(box);
    else anchor?.after(box);
  }
  let view;
  try {
    view = await api.get('/api/security/mfa-policy');
  } catch (err) {
    cardTrouble(box, err, renderMfaPolicy, t('sec.mfa_policy_title', 'Require two-step sign-in'));
    return;
  }
  box.hidden = false;
  box.innerHTML = mfaPolicyHtml(view);
  const saveNow = async (changed) => {
    try {
      const next = await api.put('/api/security/mfa-policy', { required_roles: selectedRoles(box) });
      box.innerHTML = mfaPolicyHtml(next);
      showToast(t('sec.mfa_policy_saved', 'Saved.'), 'success');
    } catch (err) {
      changed.checked = !changed.checked;
      showToast(err?.message || t('sec.mfa_policy_failed', "That didn't save."), 'error');
    }
  };
  box.onchange = (e) => {
    const changed = /** @type {HTMLInputElement | null} */ (
      /** @type {Element} */ (e.target).closest('input[data-mfa-role]')
    );
    if (!changed) return;
    const count = (view?.without_two_step || {})[changed.dataset.mfaRole || ''] || 0;
    if (!changed.checked || !count) return saveNow(changed);
    // people in this role can then sign in only to set it up: say so first (SET-14, Settings finding 23)
    showConfirmToast(
      t('sec.mfa_policy_q_title', 'Require two-step sign-in?'),
      t(
        'sec.mfa_policy_q',
        '{count, plural, one {# person} other {# people}} in {role} have not set it up. Until they do, they can sign in only to set it up.',
        { count, role: formatRole(changed.dataset.mfaRole || '') }
      ),
      () => saveNow(changed),
      () => {
        changed.checked = false;
      }
    );
  };
}
