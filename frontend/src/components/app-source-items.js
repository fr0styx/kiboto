/**
 * Two items of a whole app's "···" menu: follow a Git repository (ADR 0011) and the start order of
 * apps and machines (ADR 0012). Their dialogs load the first time one is opened.
 */
import { t } from '../i18n.js';

/** The app (Compose project) a row stands for, or '' for a container on its own. */
export function projectOf(row) {
  if (!row) return '';
  return String((row.__app ? row.stack || row.name : row.stack) || '');
}

/**
 * @param {any} row an app row or a container row of the Apps window
 * @returns {Array<{ icon: string, label: string, onClick: () => unknown }>}
 */
export function sourceItems(row) {
  const name = projectOf(row);
  if (!name) return [];
  return [
    {
      icon: '⎇',
      label: t('appgit.menu', 'Follow a Git repository'),
      onClick: () => import('./app-git.js').then((m) => m.openAppGit(name)),
    },
    {
      icon: '⇅',
      label: t('sorder.menu', 'Start order'),
      onClick: () => import('./start-order.js').then((m) => m.openStartOrder()),
    },
  ];
}
