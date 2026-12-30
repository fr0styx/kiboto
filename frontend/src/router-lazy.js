/** Lazy deep-link loaders kept off the first-load router chunk so its preload map stays small. */

/** @returns {Promise<any>} */
export function openLazyRoute(kind, arg = '') {
  switch (kind) {
    case 'drives/damaged':
      return import('./components/damaged-files.js').then((m) => m.openDamagedFiles());
    case 'vms/netboot':
      return import('./components/netboot/netboot-app.js').then((m) => m.openNetboot());
    case 'vms/why':
      return import('./components/vm-manager.js').then((m) => m.openVmWhyStopped(arg));
    case 'time':
      return import('./components/widgets.js').then((m) => m.openTimezoneModal());
    case 'apps/map':
      return import('./components/container-network-map.js').then((m) => m.openNetworkMap());
    case 'monitor':
      return import('./components/monitor-app/monitor-app.js').then((m) => m.openMonitorApp(arg ? { tab: arg } : {}));
    case 'boxes':
      if (arg === 'friends')
        return import('./components/boxes/boxes-app.js').then((m) => m.openBoxes({ hub: 'friends' }));
      return import('./components/boxes/boxes-app.js').then((m) =>
        m.openBoxes({ link: arg.startsWith('link.') ? arg.slice(5) : '' })
      );
    case 'calendar':
      return import('./components/calendar-app/calendar-app.js').then((m) => m.openCalendarApp({ day: arg }));
    default:
      return Promise.resolve();
  }
}
