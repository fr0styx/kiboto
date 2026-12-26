// Deep-view app openers for Start search and moved views (loaded lazily on app:open with view).

import { KibotoEventBus } from '../../event-bus.js';
import { KNOWN_APPS } from '../dock.js';

const openFm = (path = null) => KNOWN_APPS.fm?.launch?.(path);

export const APP_VIEW_OPENERS = {
  notif: {
    settings: () =>
      import('../notif-center/settings.js')
        .then((m) => m.openNotifSettings())
        .catch((err) => console.error('Could not open the notification settings:', err)),
  },
  fm: {
    'shared-links': () => {
      openFm();
      return import('../shared-links.js')
        .then((m) => m.openSharedLinks())
        .catch((err) => console.error('Could not open the shared links:', err));
    },
    'free-space': () => {
      openFm();
      return import('../fm-free-space.js')
        .then((m) => m.openFreeSpace())
        .catch((err) => console.error('Could not open Free up space:', err));
    },
    settings: () => {
      openFm();
      return import('../file-manager.js')
        .then((m) => m.openFilesSettings())
        .catch((err) => console.error('Could not open Files settings:', err));
    },
    bin: () => /** @type {any} */ (window).openRecycleBin?.(),
    versions: () =>
      import('../snapshot-browser.js')
        .then((m) => m.openOwnVersionsInFiles(openFm))
        .catch((err) => console.error('Could not open the earlier versions:', err)),
  },
  jobs: {
    transfers: () => /** @type {any} */ (window).openJobsCentre?.({ tab: 'now', scope: 'mine' }),
  },
  containers: {
    discover: () => /** @type {any} */ (window).openContainersManager?.({ view: 'catalog' }),
    settings: () => /** @type {any} */ (window).openContainersManager?.({ view: 'settings' }),
  },
  photos: {
    settings: () =>
      KNOWN_APPS.photos
        .load()
        .then((m) => m.openPhotos({ settings: 'me' }))
        .catch((err) => console.error('Could not open Photo settings:', err)),
  },
  videos: {
    settings: () =>
      KNOWN_APPS.videos
        .load()
        .then((m) => m.openVideosApp({ settings: true }))
        .catch((err) => console.error('Could not open Video settings:', err)),
  },
  'drive-health': { settings: () => KibotoEventBus.emit('modal:smart:open', { view: 'settings' }) },
  vm: {
    settings: () =>
      import('../vm-manager.js')
        .then((m) => m.openVmManagerSettings())
        .catch((err) => console.error('Could not open the Virtual Machines settings:', err)),
  },
  kib: { settings: () => /** @type {any} */ (window).openKibWindow?.('settings') },
  activity: {
    settings: () =>
      KNOWN_APPS.activity
        .load()
        .then((m) => m.openActivityApp({ view: 'settings' }))
        .catch((err) => console.error('Could not open Activity settings:', err)),
  },
};
