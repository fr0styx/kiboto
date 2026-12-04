/**
 * What a finished app backup says. The toast said "backed up" also when the backup had left
 * folders out (a large media folder, a folder Kiboto may not read, one that is gone); the server
 * lists those as `skipped_mounts` (backend/services/app_backup.py) and they are now named.
 */
import { t } from '../i18n.js';

const WHY = {
  bulk_media_excluded: ['apv.skip_media', 'a large media folder; a backup task covers it'],
  not_readable_here: ['apv.skip_unreadable', 'Kiboto may not read it'],
  host_path_not_found: ['apv.skip_missing', 'the folder is not there'],
  shared_folder: ['apv.skip_shared', 'a shared folder; it is backed up with the shares'],
  kept_as_is: ['apv.skip_kept', 'a shared folder, left as it is'],
};

/** The folders a backup left out, in one sentence, or '' when it has them all. */
export function skippedSaid(res) {
  const b = (res && res.backup) || {};
  const list = [res?.skipped, b.skipped, b.skipped_mounts].find((x) => Array.isArray(x) && x.length);
  const left = list || [];
  if (!left.length) return '';
  const folders = left
    .map((m) => {
      const [key, english] = WHY[m && (m.reason || m.why)] || ['apv.skip_other', 'left out'];
      return `${(m && (m.source || m.path || m.destination)) || '?'} (${t(key, english)})`;
    })
    .join(', ');
  return t('apv.backup_skipped', 'Not in this backup: {folders}.', { folders });
}

/**
 * The toast for a single app's backup: [text, tone]. Warns when folders were left out.
 * @param {any} res the server's answer ({backup: {filename, size_human, skipped_mounts}})
 * @param {string} name
 * @returns {[string, string]}
 */
export function backupSaid(res, name) {
  const archiveName = res?.backup?.filename || res?.backup?.archive_file || 'archive.tar.gz';
  const sizeStr = res?.backup?.size_human || res?.backup?.archive_size_formatted || '';
  const said = t('toast.app_backed_up', 'App "{name}" backed up ({archive}).', {
    name,
    archive: sizeStr ? `${archiveName}, ${sizeStr}` : archiveName,
  });
  const left = skippedSaid(res);
  return left ? [`${said} ${left}`, 'warn'] : [said, 'success'];
}
