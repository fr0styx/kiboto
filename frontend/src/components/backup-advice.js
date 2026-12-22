/**
 * Why a backup failed, in advice and one button that fits it (jobscv-b), for Jobs' Needs you cards
 * and the Notification Center's: the server gives the reason code (backend/services/backup_reasons.py).
 * act: 'open' opens Backup (where its destination and cloud sign-ins are), 'retry' runs it again,
 * 'wake' runs it again after asking first, as it wakes the drive it goes to.
 */
import { t } from '../i18n.js';

/**
 * @param {string} reason
 * @returns {{ todo: string, act: string, label: string } | null} null for "other" (the general advice)
 */
export function backupAdvice(reason) {
  switch (reason) {
    case 'target_full':
      return {
        todo: t('bkadv.full', 'Where the backup goes is full. Free up space there, then run it again.'),
        act: 'open',
        label: t('bkadv.full_btn', 'Free up space'),
      };
    case 'target_missing':
      return {
        todo: t(
          'bkadv.missing',
          'Where the backup goes could not be reached. Plug the drive in or wake it, then run it again.'
        ),
        act: 'wake',
        label: t('bkadv.missing_btn', 'Wake and retry'),
      };
    case 'auth':
      return {
        todo: t('bkadv.auth', 'The password or key for where the backup goes has changed. Sign in to it again.'),
        act: 'open',
        label: t('bkadv.auth_btn', 'Sign in again'),
      };
    case 'network':
      return {
        todo: t('bkadv.network', 'The network was down. Run it again once this Kiboto is online.'),
        act: 'retry',
        label: t('bkadv.retry_btn', 'Retry now'),
      };
    case 'source_changed':
      return {
        todo: t('bkadv.changed', 'Files changed while they were copied. Run it again.'),
        act: 'retry',
        label: t('bkadv.retry_btn', 'Retry now'),
      };
    default:
      return null;
  }
}
