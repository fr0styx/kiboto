/**
 * What each File activity action is called (FEAT-12). The list itself is part of the Activity
 * timeline now (activity-log.js, activity-rows.js): who deleted, moved, renamed, restored or
 * uploaded what, beside the sign-ins and changes.
 */
import { t } from '../i18n.js';

/** What each action is called in the list. */
export function actionLabel(action) {
  const names = {
    delete: t('activity.delete', 'Moved to the Recycle Bin'),
    delete_permanent: t('activity.delete_permanent', 'Deleted for good'),
    rename: t('activity.rename', 'Renamed'),
    move: t('activity.move', 'Moved'),
    copy: t('activity.copy', 'Copied'),
    restore: t('activity.restore', 'Restored'),
    empty_bin: t('activity.empty_bin', 'Emptied the Recycle Bin'),
    upload: t('activity.upload', 'Uploaded'),
    mkdir: t('activity.mkdir', 'New folder'),
    new_file: t('activity.new_file', 'New file'),
    // from the file-sharing protocols (OS9-UI-23f)
    create: t('activity.create', 'Created'),
    write: t('activity.write', 'Saved'),
    permissions: t('activity.permissions', 'Changed who can open it'),
    read: t('activity.read', 'Opened'),
    archive: t('activity.archive', 'Archived'),
    extract: t('activity.extract', 'Extracted'),
  };
  return names[action] || action;
}
