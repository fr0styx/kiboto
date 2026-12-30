/**
 * Kiboto's own apps, in one list (Start menu, stage 1a): the dock (KNOWN_APPS), Spotlight's app
 * entries and later the Start menu read their names, icons and gates from here, so a new app is
 * added once instead of in seven lists that drifted apart.
 *
 * Data only: no app opens from this file. An app opens through the dock's launcher of the same id
 * (components/dock/apps.js KNOWN_APPS, which keeps the per-app launch arguments a restore needs) or,
 * for the tools and Settings places, through its route (router.js ROUTES). `app:open` does both.
 *
 * First-load budget: this module is imported only by modules of the dock's first-load chunk
 * (dock/apps.js, spotlight.js), so the build keeps it inside that chunk. A lazy module (the Start
 * panel) must be handed the list by its first-load stub instead of importing it, or the build
 * splits it out as a new first-load file (app_registry.test.js checks who imports it).
 * Titles stay literal t() calls with the en.js text, so build-en-boot.mjs and the i18n lint see them.
 */
import { t } from './i18n.js';

/** The groups, in the order Start shows them: Files & media, Installed apps, Virtual machines,
 *  Tools, Storage & backup, System. */
export const APP_GROUPS = ['files', 'installed', 'vms', 'tools', 'storage', 'system'];

/**
 * @typedef {object} AppEntry
 * @property {string} id stable: the dock pin and restore id, never renamed once stored
 * @property {'app'|'tool'|'page'} kind an app with a window, a tool that opens from cold, a Settings place
 * @property {() => string} title the one name every launcher shows
 * @property {() => string} [shortTitle] a shorter form of that name, only where the full one does not
 *   fit (the phone's tab bar: five tabs side by side on a 360 px screen)
 * @property {() => string} [subtitle] one line on what it is for
 * @property {string} icon an id of the SVG sprite
 * @property {string} group one of APP_GROUPS
 * @property {string[]} [keywords] more words that find it (English; translated words live with the pages)
 * @property {string} [route] router.js ROUTES key: how a tool or place opens, and route-access.js's gate
 * @property {string[]} [scopes] any of these opens it, for an entry without a route
 * @property {'lcd'|'hardware'} [needs] not listed without that hardware; search finds it and says so (start-model.js absentItems)
 * @property {string} [windowId] the dock id of its window, for running marks
 * @property {string[]} [childWindows] dock ids of other windows that belong to it (not apps of their own)
 * @property {false} [desktop] never on the desktop: no icon, and Start does not offer to add one
 * @property {string} [desktopIconId] its static desktop icon (frontend/index.html), never renamed
 * @property {boolean} [listed] false: kept for the dock and restore, not listed in Start or search
 */

/** @type {AppEntry[]} */
export const APPS = [
  // Files & media
  {
    id: 'fm',
    kind: 'app',
    title: () => t('dock.file_manager', 'Files'),
    shortTitle: () => t('mgmt.sidebar_files', 'Files'),
    subtitle: () => t('sp.files_sub', 'Browse shares, pools and datasets'),
    icon: '#i-storage',
    group: 'files',
    // it was called File Explorer until the redesign (9 Dec 2026): that name still finds it
    keywords: ['files', 'file explorer', 'explorer', 'file manager', 'storage', 'browse', 'shares', 'disk'],
    route: 'files',
    windowId: 'fm',
    desktopIconId: 'fm-desktop-icon',
  },
  {
    id: 'recycle',
    kind: 'tool',
    title: () => t('dock.recycle_bin', 'Trash'),
    subtitle: () => t('sp.bin_sub', 'Restore files or delete them for good'),
    icon: '#i-trash',
    group: 'files',
    keywords: ['trash', 'recycle', 'recycle bin', 'bin', 'restore', 'delete'],
    route: 'bin',
    desktopIconId: 'rb-desktop-icon',
    // a place in Files now (filesui-b): kept for its desktop icon, links and pins, and found by
    // search as Files' view (APP_VIEWS 'bin'), not listed in Start as an app of its own
    listed: false,
  },
  {
    id: 'photos',
    kind: 'app',
    title: () => t('photos.title', 'Photos'),
    icon: '#i-camera',
    group: 'files',
    keywords: ['pictures', 'albums', 'camera', 'images'],
    route: 'photos',
    windowId: 'photos',
    desktopIconId: 'photos-desktop-icon',
  },
  {
    id: 'videos',
    kind: 'app',
    title: () => t('vapp.title', 'Cinema'),
    icon: '#i-video',
    group: 'files',
    keywords: ['videos', 'movies', 'films', 'shows', 'player'],
    route: 'videos',
    windowId: 'videos',
    desktopIconId: 'videos-desktop-icon',
  },
  {
    id: 'music',
    kind: 'app',
    title: () => t('musapp.title', 'Music'),
    subtitle: () => t('musapp.sub', 'Browse albums, playlists, and lossless audio'),
    icon: '#i-music',
    group: 'files',
    keywords: ['music', 'songs', 'albums', 'artists', 'audio', 'playlists', 'subsonic', 'player', 'lyrics'],
    route: 'music',
    windowId: 'music',
  },
  {
    id: 'editor',
    kind: 'app',
    title: () => t('ed.title', 'Editor'),
    subtitle: () => t('ed.sub', 'Edit text, Markdown and config files'),
    icon: '#i-editor',
    group: 'files',
    keywords: ['editor', 'text editor', 'code', 'markdown', 'yaml', 'json', 'config', 'edit', 'notepad'],
    route: 'editor',
    windowId: 'editor',
  },
  {
    id: 'terminal',
    kind: 'app',
    title: () => t('term.title', 'Terminal'),
    subtitle: () => t('term.sub', 'Admin host and container shell'),
    icon: '#i-terminal',
    group: 'tools',
    keywords: ['terminal', 'shell', 'bash', 'ssh', 'console', 'cli', 'command line', 'container shell'],
    route: 'terminal',
    windowId: 'terminal',
  },
  {
    id: 'monitor',
    kind: 'app',
    title: () => t('mon.title', 'Monitor'),
    subtitle: () => t('mon.sub', 'Live CPU, memory, disk I/O, processes, and connections'),
    icon: '#i-monitor',
    group: 'tools',
    keywords: [
      'monitor',
      'resource monitor',
      'system monitor',
      'cpu',
      'memory',
      'ram',
      'processes',
      'disk io',
      'zfs arc',
      'smb sessions',
      'nfs',
      'telemetry',
      'performance',
    ],
    route: 'monitor',
    windowId: 'monitor',
  },
  {
    id: 'security-hub',
    kind: 'app',
    title: () => t('sechub.title', 'Security'),
    subtitle: () => t('sechub.sub', 'Posture, ransomware guard, malware, firewall and hardware'),
    icon: '#i-security-hub',
    group: 'tools',
    keywords: [
      'security',
      'firewall',
      'ransomware',
      'malware',
      'clamav',
      'quarantine',
      'tpm',
      'secure boot',
      'advisor',
      'ports',
    ],
    route: 'security-hub',
    windowId: 'security-hub',
  },
  {
    id: 'contacts',
    kind: 'app',
    title: () => t('ct.title', 'Contacts'),
    subtitle: () => t('ct.sub', 'Personal and household address books'),
    icon: '#i-contacts',
    group: 'files',
    keywords: ['contacts', 'address book', 'people', 'phonebook', 'carddav', 'vcard', 'birthdays'],
    route: 'contacts',
    windowId: 'contacts',
  },
  {
    id: 'notes',
    kind: 'app',
    title: () => t('nt.title', 'Notes'),
    subtitle: () => t('nt.sub', 'Personal and household Markdown notes'),
    icon: '#i-notes',
    group: 'files',
    keywords: ['notes', 'notebooks', 'markdown', 'checklists', 'todo', 'memo', 'scratchpad'],
    route: 'notes',
    windowId: 'notes',
    desktopIconId: 'notes-desktop-icon',
  },
  {
    id: 'papers',
    kind: 'app',
    title: () => t('ppr.title', 'Papers'),
    subtitle: () => t('ppr.sub', 'Household paperwork inbox and filing'),
    icon: '#i-papers',
    group: 'files',
    keywords: ['papers', 'documents', 'inbox', 'bills', 'receipts', 'invoices', 'ocr', 'pdf', 'expiry', 'tax'],
    route: 'papers',
    windowId: 'papers',
  },
  {
    id: 'sync',
    kind: 'app',
    title: () => t('sy.title', 'Sync'),
    subtitle: () => t('sy.sub', 'Cloud folders, devices, and conflicts'),
    icon: '#i-sync',
    group: 'files',
    keywords: [
      'sync',
      'cloud',
      'rclone',
      'google drive',
      'onedrive',
      'dropbox',
      's3',
      'syncthing',
      'webdav',
      'conflicts',
      'devices',
    ],
    route: 'sync',
    windowId: 'sync',
  },
  {
    id: 'docs',
    kind: 'app',
    title: () => t('docapp.title', 'Docs'),
    subtitle: () => t('docapp.sub', 'Documents, spreadsheets and presentations'),
    icon: '#i-docs',
    group: 'files',
    keywords: ['docs', 'office', 'document', 'spreadsheet', 'presentation', 'slides', 'csv', 'markdown', 'collabora'],
    route: 'docs',
    windowId: 'docs',
  },
  // Installed apps
  {
    id: 'containers',
    kind: 'app',
    // the installed apps and the catalog, in one window
    title: () => t('dock.containers', 'Apps'),
    subtitle: () => t('apv.sp_sub', 'Your apps, and the catalog of apps to install'),
    icon: '#i-chip',
    group: 'installed',
    keywords: [
      'apps',
      'app center',
      'docker',
      'containers',
      'stacks',
      'compose',
      'catalog',
      'store',
      'install',
      'templates',
      'jellyfin',
      'plex',
      'immich',
    ],
    route: 'apps',
    windowId: 'containers',
    childWindows: ['container-inspector', 'app-deploy'],
    desktopIconId: 'containers-desktop-icon',
  },
  {
    id: 'cameras',
    kind: 'app',
    title: () => t('cams.title', 'Cameras'),
    icon: '/zi-sprite.svg#zi-video',
    group: 'installed',
    // listed only for those who may see them, once Frigate is installed (start-model.js mayList)
    keywords: ['frigate', 'cctv', 'doorbell'],
    route: 'cameras',
    windowId: 'cameras',
  },
  {
    id: 'myapps',
    kind: 'app',
    title: () => t('myapps.title', 'My Apps'),
    icon: '#i-chip',
    group: 'installed',
    windowId: 'myapps',
    listed: false, // the apps shared with a person are listed one by one instead
  },
  {
    id: 'netmap',
    kind: 'tool',
    title: () => t('cw.netmap_title', 'App Network'),
    icon: '#i-net',
    group: 'installed',
    keywords: ['container network map', 'network map', 'docker', 'networks', 'ip', 'containers'],
    route: 'apps/map',
  },
  // Virtual machines
  {
    id: 'vm',
    kind: 'app',
    title: () => t('dock.vm_manager', 'Machines'),
    icon: '#i-vm',
    group: 'vms',
    keywords: ['vm', 'vms', 'virtual machines', 'virtual machine', 'windows', 'linux'],
    route: 'vms',
    windowId: 'vm',
    desktopIconId: 'vm-desktop-icon',
    childWindows: ['vm-console', 'vm-rdp', 'vm-iso-manager'],
  },
  {
    // start a PC at home from the network and install Kiboto OS on it (ADR 0032), administrators only
    id: 'netboot',
    kind: 'tool',
    title: () => t('nbt.title', 'Install on a PC'),
    icon: '#i-net',
    group: 'vms',
    keywords: ['pxe', 'network boot', 'netboot', 'install', 'ipxe', 'pc', 'kiboto os'],
    route: 'vms/netboot',
  },
  // Tools
  {
    id: 'kib',
    kind: 'app',
    // the window holds Ask Kib and AI search, so it is Kib; "Ask Kib" names the chat inside it
    title: () => t('kibw.title', 'Kib'),
    subtitle: () => t('sp.ai_sub', 'Ask about your recipes and documents, or find photos by scene or colour'),
    icon: '#i-kib',
    group: 'tools',
    keywords: ['ai', 'rag', 'search', 'recipe', 'photos', 'pool', 'beach', 'car', 'npu', 'gpu'],
    route: 'ask',
    windowId: 'kib',
  },
  {
    // its own app since D2 (it was a Settings page): the route and the id stay, so links, pins and
    // shortcuts saved before open the app
    id: 'calendar',
    kind: 'app',
    title: () => t('mgmt.sidebar_calendar', 'Calendar'),
    subtitle: () => t('calw.sp_sub', 'Your notes, tasks and events, with reminders on your phone'),
    icon: '#i-calendar',
    group: 'tools',
    keywords: ['dates', 'agenda', 'appointments', 'reminders', 'events', 'tasks', 'notes', 'ical', 'google calendar'],
    route: 'calendar',
    windowId: 'calendar',
  },
  // Storage & backup
  {
    id: 'drive-health',
    kind: 'app',
    title: () => t('dh.title', 'Drive Health'),
    subtitle: () => t('sp.health_sub', 'Every drive: is it healthy, why, and what to do; self-tests'),
    icon: '#i-disk',
    group: 'storage',
    keywords: ['drive', 'disk', 'smart', 's.m.a.r.t', 'health', 'temperature', 'self-test', 'sectors', 'replace'],
    route: 'drives',
    windowId: 'drive-health',
    desktopIconId: 'dh-desktop-icon',
  },
  {
    id: 'storage',
    kind: 'page',
    title: () => t('mgmt.sidebar_storage', 'Storage'),
    icon: '#i-disk',
    group: 'storage',
    keywords: ['disks', 'drives', 'pools', 'space', 'full', 'raid', 'parity'],
    route: 'storage',
    childWindows: ['cloud-remote'],
  },
  {
    id: 'backup',
    kind: 'page',
    title: () => t('mgmt.sidebar_backup', 'Backup'),
    icon: '#i-save',
    group: 'storage',
    keywords: ['copy', 'restore', 'snapshot', 'cloud', 'safe', 'recovery'],
    route: 'backup',
  },
  // System
  {
    id: 'management',
    kind: 'app',
    title: () => t('dock.management', 'Settings'),
    shortTitle: () => t('phone.tab_settings', 'Settings'), // "Einstellungen" does not fit a phone tab
    subtitle: () => t('sp.mc_sub', 'Dashboard, hardware and services'),
    icon: '#i-management',
    group: 'system',
    keywords: ['dashboard', 'services', 'overview', 'hardware', 'unraid'],
    windowId: 'management',
    desktopIconId: 'management-desktop-icon',
  },
  {
    id: 'users',
    kind: 'page',
    title: () => t('mgmt.sidebar_people', 'People'),
    icon: '#i-users',
    group: 'system',
    keywords: ['users', 'family', 'kids', 'accounts', 'invite', 'guest'],
    route: 'users',
  },
  {
    id: 'activity',
    kind: 'app',
    title: () => t('actapp.title', 'History'),
    subtitle: () =>
      t(
        'actapp.sp_sub',
        'Your sign-ins and changes; administrators and Viewers see everyone’s, Storage admins the file changes in shared folders'
      ),
    icon: '#i-activity',
    group: 'system',
    keywords: ['activity', 'audit', 'log', 'sign-ins', 'signins', 'changes', 'who', 'history', 'security'],
    route: 'security/activity',
    windowId: 'activity',
  },
  {
    id: 'jobs',
    kind: 'app',
    title: () => t('jobs.title', 'Tasks'),
    icon: '#i-chip',
    group: 'system',
    keywords: ['jobs', 'running', 'progress', 'tasks', 'cancel'],
    route: 'jobs',
    windowId: 'jobs',
  },
  {
    // the household's other Kiboto boxes at a glance (ADR 0030), read-only for now
    id: 'boxes',
    kind: 'tool',
    title: () => t('boxes.title', 'Boxes'),
    subtitle: () => t('boxes.sub', 'Your other Kiboto boxes at a glance'),
    icon: '#i-storage',
    group: 'system',
    keywords: [
      'boxes',
      'friends',
      'friends kiboto',
      'other nas',
      'several boxes',
      'second nas',
      'fleet',
      'manage boxes',
      'offsite backup',
    ],
    route: 'boxes',
  },
  {
    id: 'console',
    kind: 'app',
    title: () => t('front.title', 'Front Panel'),
    subtitle: () => t('sp.lcd_sub', 'The front screen, front light and copy button'),
    icon: '#i-screen',
    group: 'system',
    // "Front panel" since frontcv-c (it was "Front screen"): the old name, the light and the copy button find it too
    keywords: [
      'lcd',
      'display',
      'screen',
      'front screen',
      'twin',
      'front panel',
      'front',
      'panel',
      'light bar',
      'copy button',
      'sd card',
    ],
    needs: 'lcd',
    windowId: 'console',
    desktop: false, // no desktop icon (setui-c): Start, where a front display can be driven, and search
  },
  {
    id: 'notif',
    kind: 'app',
    title: () => t('dock.notifications', 'Notifications'),
    icon: '#i-bell',
    group: 'system',
    keywords: ['notifications', 'notification center', 'alerts', 'bell'],
    windowId: 'notif',
    listed: false, // always in the dock
  },
];

/**
 * @typedef {object} AppView
 * @property {string} id the search result's id; an entry that took the place of an app carries that
 *   app's old id, so the person's pins of it find it
 * @property {string} app the app it opens (an id of APPS with a dock launcher)
 * @property {string} view the view that app opens at (components/dock/apps.js APP_VIEW_OPENERS)
 * @property {string} route route-access.js's gate: the same check the app's own way to the view makes
 * @property {() => string} title its name in search
 * @property {string} [icon] an id of the SVG sprite (else the app's)
 * @property {string[]} [keywords] more words that find it (English)
 */

/**
 * Views inside an app that Start's search finds as entries of their own (desktop Start, Ctrl/Cmd+K
 * and the phone's All apps): never listed, opened as the app at that view, and found only by those
 * who may open both.
 * @type {AppView[]}
 */
export const APP_VIEWS = [
  // Links I shared, once an entry of its own in Start: now File Explorer's "Shared by me"
  {
    id: 'links',
    app: 'fm',
    view: 'shared-links',
    route: 'links',
    title: () => t('links.title', 'Links I shared'),
    icon: '#i-globe',
    keywords: ['share link', 'shared', 'shared by me', 'public link', 'send a file'],
  },
  // the Recycle Bin, once an entry of its own in Start: now a place in Files, which opens at it
  {
    id: 'bin',
    app: 'fm',
    view: 'bin',
    route: 'bin',
    title: () => t('dock.recycle_bin', 'Trash'),
    icon: '#i-trash',
    keywords: ['trash', 'recycle', 'recycle bin', 'bin', 'restore', 'deleted files', 'get a file back'],
  },
  // Transfers, once an entry of its own in Start: now the copies and uploads in the top bar's ⇅ panel (Jobs)
  {
    id: 'transfers',
    app: 'jobs',
    view: 'transfers',
    route: 'transfers',
    title: () => t('transfers.title', 'Transfers'),
    icon: '#i-upload',
    keywords: ['copy', 'move', 'upload', 'download', 'progress', 'copies', 'uploads'],
  },
  // Earlier versions, once an entry of its own in Start: now File Explorer's right-click menu, and the
  // person's own folder with its earlier versions open over it
  {
    id: 'versions',
    app: 'fm',
    view: 'versions',
    route: 'versions',
    title: () => t('fm.own_go', 'Earlier versions'),
    icon: '#i-clock',
    keywords: ['snapshot', 'restore', 'previous versions', 'earlier versions', 'undo', 'get a file back'],
  },
  // Duplicate files, once an entry of its own in Start: now File Explorer's Free up space (D3), which
  // finds identical files of every kind; Photos has Photos that look the same
  {
    id: 'duplicates',
    app: 'fm',
    view: 'free-space',
    route: 'duplicates',
    title: () => t('fsp.title', 'Free up space'),
    icon: '#i-search',
    keywords: ['duplicate files', 'duplicates', 'free up space', 'copies', 'same photo', 'free space', 'clean up'],
  },
];

/** Ids that were stored under another name and are read as their app's id: pins, open windows and
 *  desktop shortcuts saved before keep working, and the stored values stay as they are, so an older
 *  Kiboto (a boot environment from before) still reads them. Drive Health's dock id was 'smart',
 *  while its window registered as 'drive-health'. */
export const APP_ALIASES = { smart: 'drive-health' };

/**
 * Old app ids that are now a view inside another app (D4: an entry leaves the Start list and lives
 * where the thing it acts on lives). A pin in Start, a desktop shortcut or a link that still holds the
 * old id opens the new app at that view, or says in a short message that this person cannot open it
 * there. Stored ids are never rewritten (an older Kiboto, a boot environment from before, still reads
 * them). The view's APP_VIEWS entry carries the old id as its own, so search finds it by its old name.
 * @type {Record<string, {app: string, view: string}>}
 */
export const VIEW_ALIASES = {
  links: { app: 'fm', view: 'shared-links' },
  transfers: { app: 'jobs', view: 'transfers' },
  versions: { app: 'fm', view: 'versions' },
  duplicates: { app: 'fm', view: 'free-space' },
};

/** The app and view an old id now opens (or a view's own id: a desktop shortcut Start added for a
 *  search result), or null. */
export function movedTo(id) {
  if (Object.hasOwn(VIEW_ALIASES, id)) return VIEW_ALIASES[id];
  const view = APP_VIEWS.find((v) => v.id === id);
  return view ? { app: view.app, view: view.view } : null;
}

/** The app id a stored id stands for. */
export function canonicalAppId(id) {
  return APP_ALIASES[id] || id;
}

/** The entry with this id (or a stored alias of it), or null. */
export function appById(id) {
  const key = canonicalAppId(id);
  return APPS.find((a) => a.id === key) || null;
}
