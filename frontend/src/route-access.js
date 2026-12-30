// Which places an account can use (NUX-5): one map from a place to the rights that open it, so
// kids, guests and family accounts aren't shown places that only answer "no permission".
import { KibotoEventBus } from './event-bus.js';
import { onManagementDom } from './management-dom.js';
import { NO_ACCESS, leavePage, mark, tidyHeadings } from './hide-marks.js';

// place -> any of these scopes opens it; a place not listed is open to everyone
let _user = null;

export const ROUTE_SCOPES = {
  apps: ['containers:read', 'containers:manage'],
  'apps/catalog': ['containers:manage'],
  // App Center's other tabs and an app's page (appui-a): those who may see the apps
  'apps/installed': ['containers:read', 'containers:manage'],
  'apps/settings': ['containers:read', 'containers:manage'],
  'apps/updates': ['containers:read', 'containers:manage'],
  'apps/app': ['containers:read', 'containers:manage'],
  'apps/map': ['containers:read', 'containers:manage'],
  // Free up space (File Explorer's view since D3): the duplicate search's rule (backend/api/duplicate_files.py)
  duplicates: ['shares:read', 'storage:read', 'system:view'],
  editor: ['shares:read', 'storage:read', 'system:view'],
  terminal: ['system:config'],
  sync: ['shares:manage', 'shares:user_write', 'system:config'],
  'sync/overview': ['shares:manage', 'shares:user_write', 'system:config'],
  'sync/cloud': ['shares:manage', 'shares:user_write', 'system:config'],
  'sync/devices': ['shares:manage', 'shares:user_write', 'system:config'],
  'sync/conflicts': ['shares:manage', 'shares:user_write', 'system:config'],
  // listing one's links (backend/api/files/share_links.py _OWN_LINKS); making one: ROUTE_ALSO
  links: ['files:read', 'shares:user_write', 'storage:read', 'storage:admin'],
  storage: ['storage:read'],
  drives: ['storage:read', 'hardware:read'],
  'drives/out': ['storage:read', 'hardware:read'],
  // the list answers each person with what they may open (backend/api/damaged_files.py)
  'drives/damaged': ['shares:read', 'shares:user_write', 'storage:read', 'storage:write', 'storage:admin'],
  shares: ['shares:manage', 'storage:admin'],
  backup: ['backup:read', 'backup:manage'],
  'backup/computers': ['system:config'], // Backup › Computers, administrators only (mkt-f)
  users: ['users:read'],
  network: ['system:config'],
  power: ['hardware:read', 'system:power'],
  ai: ['ai:manage'],
  vms: ['vms:manage', 'vms:read'],
  'vms/netboot': ['system:config'], // Install on a PC, administrators only (backend/api/netboot.py)
  boxes: ['system:view'], // the household's other boxes (backend/api/boxes.py GET /boxes)
  // #/activity is the Activity app: My activity is every person's, so it needs no scope
  performance: ['logs:read'],
  hardware: ['hardware:read'],
  // the sidebar's new entries (X2): the household's set-up is for those who may change settings
  people: ['users:read'],
  folders: ['shares:manage', 'storage:admin'],
  kib: ['ai:manage'],
  away: ['system:config'],
  sharing: ['system:config'],
  notifications: ['system:config'],
  security: ['system:config'],
  'security-hub': ['system:config'],
  connections: ['system:config'],
  // pages moved into their group (setui-b): Drive care for those who manage the storage; System's own
  // pages (This machine's parts, your own scripts) for administrators; Restart for who may switch it off
  'drive-care': ['storage:admin', 'system:config'],
  machine: ['system:config'],
  'machine/disk': ['system:config'],
  tasks: ['*'], // Scheduled tasks as Spotlight finds it: the main administrator's own scripts
  restart: ['system:power', 'system:config'],
  // the copies and uploads in the ⇅ panel: the server's rule for the transfers list (backend/api/files/tasks.py)
  transfers: ['shares:read', 'storage:read', 'system:view'],
  // the Recycle Bin (Files' place since filesui-b): the server's rule for the bin list (backend/api/files/trash.py)
  bin: ['shares:read', 'storage:read', 'system:view'],
  // Earlier versions (File Explorer's view since D4): File Explorer's own gate (backend/api/files/browse.py fs_roots)
  versions: ['shares:read', 'storage:read', 'system:view'],
  // the Photos and Videos apps (their desktop icons): the servers' READ (backend/api/photos_app.py, videos.py)
  photos: ['shares:read', 'storage:read', 'system:view'],
  videos: ['shares:read', 'storage:read', 'system:view'],
  music: ['shares:read', 'storage:read', 'system:view'],
};

// place -> and also any of these: a tool that needs a second right to be of use
export const ROUTE_ALSO = {
  monitor: ['system:view'],
  links: ['files:write', 'shares:user_write', 'storage:admin'], // making a link (share_links.py)
  // Free up space's one action, moving copies to the Recycle Bin (backend/api/duplicate_files.py bin_copies)
  duplicates: ['shares:manage', 'shares:user_write', 'storage:write', 'storage:admin'],
};

// place -> roles it is never for: kids and guests make no links (share_links.py NO_LINK_ROLES), so
// their list could only stay empty
export const ROUTE_ROLES_OUT = {
  contacts: ['guest'],
  music: ['guest'],
  monitor: ['kid', 'guest'],
  'security-hub': ['kid', 'guest', 'share_user'],
  notes: ['guest'],
  papers: ['guest'],
  sync: ['kid', 'guest'],
  'sync/overview': ['kid', 'guest'],
  'sync/cloud': ['kid', 'guest'],
  'sync/devices': ['kid', 'guest'],
  'sync/conflicts': ['kid', 'guest'],
  docs: ['guest'],
  links: ['kid', 'guest'],
  'drives/damaged': ['kid', 'guest'], // a kid never sees the damaged files; a guest changes nothing (mkt-b)
  general: ['kid', 'guest'], // Settings shows kids and guests only You (setui-a); About is the household's
  'app-list': ['kid', 'guest'], // Settings › Apps (setui-b): each row is then checked by its app's own place
};

// places a helper (mkt-g) can't use: the server refuses helpers anyone's files, photos, videos, notes,
// calendars and contacts, Kib and the household's other boxes (backend/helper_access.py), so their
// desktop, dock, Start and phone tabs leave them out
export const HELPER_OUT = [
  'files',
  'bin',
  'photos',
  'videos',
  'music',
  'editor',
  'versions',
  'duplicates',
  'transfers',
  'links',
  'drives/damaged',
  'contacts',
  'notes',
  'papers',
  'docs',
  'calendar',
  'cameras',
  'ask',
  'boxes',
];

/** The server's rule (backend/auth.py has_scope): "*", "*:read" for reads, "area:*", exact. */
export function hasScope(scopes, need) {
  const list = scopes || [];
  if (list.includes('*') || list.includes(need)) return true;
  const [area, verb] = need.split(':');
  if (list.includes(`${area}:*`)) return true;
  return (verb === 'read' || verb === 'view') && list.includes('*:read');
}

// Spotlight commands -> any of these scopes runs them (NUX-5); others are open to everyone
export const SPOTLIGHT_SCOPES = {
  'app-smart': ['storage:read', 'hardware:read'],
  'act-quiet-fans': ['hardware:fans'],
  'act-perf-fans': ['hardware:fans'],
  'act-fan-pct': ['hardware:fans'],
  'act-spindown': ['storage:admin'],
  'act-snap-pool': ['storage:admin'],
  'act-locate-drive': ['storage:admin'],
  'act-trash-empty': ['shares:manage', 'storage:admin'],
  'dyn-trash-empty': ['shares:manage', 'storage:admin'],
  'act-isolate-container': ['containers:manage'],
};

/** Whether this account may run a Spotlight command; true while the account isn't known. */
export function canRun(id, user) {
  const need = SPOTLIGHT_SCOPES[id];
  return !need || !user || need.some((s) => hasScope(user.scopes, s));
}

// the Overview is the server's status (backend/api/system.py status-summary): Settings' home for those
// who may read it; a kid's opened on a box that only said "Permission denied" (kidview). #/overview stays
// open to all: it opens Settings, at the person's first entry (management.js showHub)
export const STATUS_READ = ['system:view'];

// the rights that read the front screen, fans, light bar and copy button (backend/api/fans.py, led.py, ...)
export const HARDWARE_READ = ['hardware:read', 'system:view'];

/** Whether the signed-in account holds any of these rights; no while it isn't known. */
export function mayUse(scopes, user = _user) {
  return Boolean(user) && scopes.some((s) => hasScope(user.scopes, s));
}

/** Runs fn once an account that holds any of these rights is signed in: now if it is, else at the
 *  sign-in that brings one. A read that can only answer "no permission" is not sent (kidview).
 *  `always` runs it at once (the front panel's own page, which has no account). */
export function whenAllowed(scopes, fn, always = false) {
  if (always || mayUse(scopes)) {
    fn();
    return;
  }
  const off = KibotoEventBus.on?.('session:user', (user) => {
    if (!mayUse(scopes, user)) return;
    off?.();
    fn();
  });
}

let _authReady = null;
let _authRefetch = null;
export function setAuthProfileReady(p, refetch) {
  _authReady = p;
  if (refetch !== undefined) _authRefetch = refetch;
}
export function getAuthProfileReady() {
  return _authReady;
}
export function refetchAuthProfile() {
  return _authRefetch?.();
}

export function currentUser() {
  return _user;
}

export function canOpen(route, user) {
  if (!user) return true; // not known yet: shown until the account is
  const any = (/** @type {string[] | undefined} */ need) => !need || need.some((s) => hasScope(user.scopes, s));
  const role = String(user.role_id || '');
  if (ROUTE_ROLES_OUT[route]?.includes(role) || (role === 'helper' && HELPER_OUT.includes(route))) return false;
  return any(ROUTE_SCOPES[route]) && any(ROUTE_ALSO[route]);
}

/** Hides launcher tiles, tabs, Mission Control's sidebar entries and anything else marked
 *  with a place (data-route) this account can't use. */
export function hideUnusable(root, user) {
  if (!root) return;
  // the Overview's cards too: they carried no place, so a family member saw cards that lead to
  // pages the sidebar hides from them (SET-12)
  for (const el of root.querySelectorAll(
    '[data-phone-open], [data-phone-tab], [data-route], .mgmt-app-card[data-mgmt-target]'
  )) {
    const route = routeOf(el);
    if (route) mark(el, NO_ACCESS, !canOpen(route, user)); // one reason among others: see hide-marks.js
  }
  const overview = root.querySelector('.mgmt-sidebar-item[data-mgmt-target="management-hub-view"]');
  mark(overview, NO_ACCESS, Boolean(user) && !mayUse(STATUS_READ, user));
  tidyHeadings(root);
}

// the Overview's cards by the place they open
export const CARD_ROUTES = {
  'mgmt-sec-storage': 'storage',
  'mgmt-sec-docker': 'apps',
  'mgmt-sec-ai': 'ai',
  'mgmt-sec-vms': 'vms',
  'mgmt-sec-network': 'network',
  'mgmt-sec-ups': 'power',
  'mgmt-sec-hardware': 'hardware',
  'mgmt-sec-activity': 'performance',
};

/** The place an element opens, or ''. */
export function routeOf(el) {
  return (
    el.getAttribute('data-phone-open') ||
    el.getAttribute('data-route') ||
    el.getAttribute('data-phone-tab') ||
    CARD_ROUTES[el.getAttribute('data-mgmt-target')] ||
    ''
  );
}

KibotoEventBus.on?.('session:user', (user) => {
  _user = user;
  /** @type {any} */ (globalThis).kibotoUser = user; // for windows that load later (remote-access)
  hideUnusable(document, user);
  leavePage(NO_ACCESS); // the page that was open may be one this account cannot use
});
for (const ev of ['auth:logout', 'auth:required']) {
  KibotoEventBus.on?.(ev, () => {
    _user = null;
    /** @type {any} */ (globalThis).kibotoUser = null;
  });
}
onManagementDom(() => hideUnusable(document, _user)); // Mission Control arrives later
KibotoEventBus.on('dom:management-section-ready', () => hideUnusable(document, _user));
