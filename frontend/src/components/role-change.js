// The role in the "Edit person" dialog (SET-10).
// The dialog listed six roles, without Kid and Guest. For a kid the Role field was blank, and
// "Save changes" sent an empty role: the server failed and saved nothing, so a kid could not be
// edited at all (name, e-mail, limit, hours). Picking a role to fill the blank silently made
// the kid that role.
import { t } from '../i18n.js';
import { showConfirmToast } from '../toast.js';

/**
 * What to send as the role when the dialog is saved: nothing, unless the person chose another one.
 * @param {string | undefined} chosen the value of the Role field
 * @param {string | undefined} current the person's role
 * @returns {{ role_id?: string }}
 */
export function roleChange(chosen, current) {
  if (!chosen || chosen === current) return {};
  return { role_id: chosen };
}

/**
 * Shows the person's role in the field. A role the list does not offer is added as it is, so
 * the field is never blank.
 * @param {HTMLSelectElement | null} select
 * @param {string} roleId
 * @param {string} [label]
 */
export function showRole(select, roleId, label) {
  if (!select || !roleId) return;
  if (![...select.options].some((o) => o.value === roleId)) {
    const option = document.createElement('option');
    option.value = roleId;
    option.textContent = label || roleId;
    select.append(option);
  }
  select.value = roleId;
}

// What a role that reaches other people's files or the whole machine can do, said before it is given
const REACH = {
  superadmin: () =>
    t(
      'pp.role_ask_admin',
      'An administrator can change every setting, add and remove people, and open every private folder in the household.'
    ),
  storage_admin: () =>
    t(
      'pp.role_ask_storage',
      'A storage admin can erase drives and pools, change who may open each shared folder, and open every private folder in the household.'
    ),
  backup_operator: () => t('pp.role_ask_backup', "A backup manager can bring back anyone's files from a backup."),
};

/**
 * A new role is asked first, saying what it can do (Settings audit); a role that reaches other
 * people's files or the whole machine asks with the red button.
 * @param {string} name the person's name
 * @param {string} roleId the role chosen
 * @param {string} roleText what the role list says of it
 * @returns {Promise<boolean>}
 */
export function askRoleChange(name, roleId, roleText) {
  const reach = REACH[roleId];
  const msg = [t('pp.role_ask_msg', '{name} becomes: {role}.', { name, role: roleText }), reach ? reach() : '']
    .filter(Boolean)
    .join(' ');
  return new Promise((resolve) =>
    showConfirmToast(
      t('pp.role_ask_title', 'Change their role?'),
      msg,
      () => resolve(true),
      () => resolve(false),
      { okText: t('pp.role_ask_ok', 'Change the role'), destructive: Boolean(reach), allowHtml: false }
    )
  );
}
