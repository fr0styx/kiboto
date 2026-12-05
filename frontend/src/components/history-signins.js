/**
 * The security log's entries as sentences (SET-27), for the Activity timeline (activity-rows.js)
 * and History's Sign-ins chip, which shows that timeline; for people who may read it (audit:read).
 */
import { t } from '../i18n.js';
import { deviceLabel } from '../device-name.js';

/** Whether this account may read the security log. */
export function maySeeSignins(user = /** @type {any} */ (globalThis).kibotoUser) {
  const scopes = (user && (user.scopes || user.user?.scopes)) || [];
  return scopes.includes('*') || scopes.includes('audit:read');
}

const WORDS = {
  'auth.login.success': ['signin.ok', '{user} signed in'],
  'auth.login.new_device': ['signin.new_device', '{user} signed in from a new device: {device}'],
  'auth.login.failure': ['signin.failed', 'A sign-in as {user} failed'],
  'auth.login.blocked': ['signin.blocked', '{ip} was blocked after failed sign-ins'],
  'auth.lockout': ['signin.blocked', '{ip} was blocked after failed sign-ins'],
  'smb.login.failure': [
    'signin.smb_failed',
    'File sharing: {count, plural, one {# failed sign-in} other {# failed sign-ins}} as {user}',
  ],
  'auth.login.outside_hours': ['signin.hours', '{user} tried to sign in outside their hours'],
  'auth.logout': ['signin.out', '{user} signed out'],
  'audit.exported': ['signin.exported', '{user} saved the security log as a file'],
  'activity.exported': ['signin.activity_exported', '{user} saved the activity as a file'],
  'auth.mfa.enabled': ['signin.mfa_on', '{user} turned on two-step sign-in'],
  'auth.mfa.disabled': ['signin.mfa_off', 'Two-step sign-in was turned off for {user}'],
  'auth.mfa.failure': ['signin.mfa_failed', 'A two-step code for {user} was wrong'],
  'auth.passkey.failure': ['signin.passkey_failed', 'A passkey sign-in failed'],
  'user.created': ['signin.user_created', '{user} added a person'],
  'user.deleted': ['signin.user_deleted', '{user} removed a person'],
  'user.role.changed': ['signin.role', "{user} changed someone's role"],
  'user.password.changed': ['signin.password', 'A password was changed by {user}'],
  'user.status.changed': ['signin.status', '{user} turned an account on or off'],
  'user.signin_hours.changed': ['signin.hours_set', "{user} changed someone's sign-in hours"],
};

/** One entry as a sentence; an unknown kind says what the log calls it. */
export function signinSentence(row) {
  const words = WORDS[row.event_type];
  const params = {
    user: row.actor_username || t('signin.someone', 'Someone'),
    ip: row.actor_ip || '?',
    device: deviceLabel(row.details?.device) || '?',
    count: Number(row.details?.count) || 1,
  };
  return words ? t(words[0], words[1], params) : `${row.event_type} (${params.user})`;
}
