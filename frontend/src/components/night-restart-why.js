/**
 * The reasons of a restart at night, in words (night-restart.js, Settings › Updates): why this machine
 * cannot do it, what it waits for, and why it did not come to it. Their words are a part of their own
 * (frontend/scripts/locale-parts.mjs "nightrw").
 */
import { getLanguage, loadTexts, t } from '../i18n.js';

await loadTexts('nightrw');

/** Sentences after one another. Chinese has no space between them. */
export const sentences = (...all) => all.filter(Boolean).join(getLanguage() === 'zh' ? '' : ' ');

/** What the Machines app holds, by name: "machine" alone could be this one. `light` of the `n` are light ones. */
export function machineKind(n, light) {
  if (!light) return t('nrs.k_vm', '{n, plural, one {virtual machine} other {virtual machines}}', { n });
  return light === n
    ? t('nrs.k_light', '{n, plural, one {light machine} other {light machines}}', { n })
    : t('nrs.k_both', 'virtual and light machines');
}

/** Why this machine cannot do it by itself at night. */
export function neverText(why) {
  const name = why?.name || '';
  switch (why?.code) {
    case 'passphrase':
      if (why.tpm)
        return t(
          'nrs.may_passphrase',
          'This machine may ask for a passphrase when it starts, so it can’t restart by itself at night.'
        );
      return t(
        'nrs.no_passphrase',
        'This machine asks for its passphrase when it starts, so it can’t restart by itself at night.'
      );
    case 'pool':
      return t(
        'nrs.no_pool',
        'The pool “{name}” would stay locked after a restart until someone opens it, so it can’t be done at night.',
        { name }
      );
    case 'folder':
      return t(
        'nrs.no_folder',
        'The encrypted folder “{name}” is open now and would be locked after a restart, so it can’t be done at night.',
        { name }
      );
    case 'copy_next':
      return t(
        'nrs.no_copy_next',
        'Another copy of the system is chosen for the next start. Restart it yourself, so you see how it comes up.'
      );
    case 'copy_now':
      return t(
        'nrs.no_copy_now',
        'This machine is running from a copy of the system. Restart it yourself to go back to the current one.'
      );
    case 'zfs':
      return t('nrs.no_zfs', 'ZFS is not built for the new kernel yet, so it can’t be done at night.');
    case 'secure_boot':
      return t(
        'nrs.no_secure_boot',
        'The next start needs one step at this machine’s own screen (Secure Boot), so it can’t be done at night.'
      );
    case 'no_command':
      return t('nrs.no_command', 'Kiboto can’t restart this machine from here.');
    default:
      return t(
        'nrs.no_unsure',
        'Kiboto can’t tell whether the storage opens by itself after a restart, so it can’t be done at night.'
      );
  }
}

/** What it waits for between 03:00 and 05:00. */
export function waitingText(why) {
  const then = t(
    'nrs.then',
    'Kiboto restarts when that is done. If that takes until after 05:00, it does not restart tonight.'
  );
  switch (why?.code) {
    case undefined:
      return t('nrs.soon', 'Nothing is in the way now. Kiboto restarts in a few minutes.');
    case 'job': {
      const name = why.title_id ? t(why.title_id, why.name, why.title_params || {}) : why.name;
      return sentences(t('nrs.w_job', '“{name}” is still running.', { name }), then);
    }
    case 'drive_check':
      return sentences(t('nrs.w_drive', 'A drive check is still running.'), then);
    case 'move':
      return sentences(t('nrs.w_move', 'Kiboto’s data is still being moved off the system disk.'), then);
    case 'kiboto':
      return sentences(t('nrs.w_kiboto', 'Kiboto is changing its own files.'), then);
    case 'debian':
      return sentences(t('nrs.w_debian', 'Updates from Debian are being installed.'), then);
    default:
      return t(
        'nrs.w_unread',
        'Kiboto can’t tell whether other work is running, so it waits. If that lasts until 05:00, it does not restart tonight.'
      );
  }
}

/** Why it did not come to it last night. */
export function lastNightText(why) {
  const name = why?.name || '';
  switch (why?.code) {
    case 'machine':
      return t(
        'nrs.l_machine',
        '{n, plural, one {The {kind} “{name}” did not shut down within a minute, so Kiboto left everything running.} other {The {kind} “{name}” did not shut down within # minutes, so Kiboto left everything running.}}',
        { name, n: why.minutes, kind: machineKind(1, why.light ? 1 : 0) }
      );
    case 'refused':
      return t('nrs.l_refused', 'The restart did not start, so everything keeps running.');
    case 'missed':
      return t('nrs.l_missed', 'Kiboto was not running at 03:00.');
    case 'job': {
      const job = why.title_id ? t(why.title_id, why.name, why.title_params || {}) : why.name;
      return t('nrs.l_job', '“{name}” was still running at 05:00.', { name: job });
    }
    case 'drive_check':
    case 'move':
    case 'kiboto':
    case 'debian':
    case 'unread':
    case 'late':
      return t('nrs.l_work', 'Other work was still running at 05:00.');
    default:
      return t('nrs.l_cannot', 'Someone would have been needed at the machine to start it again.');
  }
}

/** After such a night Kiboto leaves it for a while (the server's HOLD_OFF_DAYS). */
export const heldText = (v) =>
  v.held_off ? t('nrs.held', 'Kiboto does not try again by itself for a week, or until another update needs it.') : '';
