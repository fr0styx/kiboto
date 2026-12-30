/**
 * Deep links (UX-4): #/apps, #/apps/catalog (App Center's places: also #/apps/installed, #/apps/updates, #/apps/settings and an
 * app's page #/apps/app/<id>), #/files, #/photos, #/videos, #/storage, #/shares, #/backup,
 * #/users, #/network, #/power, #/ai, #/vms, #/settings open the one place that does that job; the sidebar's
 * names since SET-18 too: #/people, #/folders, #/kib, #/away, #/notifications, #/security, #/general;
 * the tools that open from cold (app-registry.js): #/bin, #/apps/map, #/jobs;
 * #/links opens File Explorer's Shared by me, #/transfers the copies and uploads in the top bar's ⇅ panel,
 * #/versions File Explorer at the person's own folder with its earlier versions open, #/duplicates
 * File Explorer's Free up space.
 */
import { KibotoEventBus } from './event-bus.js';
export { clearWindowRouteHash, getMirroredHashes, mirrorRouteHash } from './route-hash.js';

export const ROUTES = {
  apps: () => window.openContainersManager?.(),
  'apps/catalog': () => window.openContainersManager?.({ view: 'catalog' }),
  'apps/installed': () => window.openContainersManager?.({ view: 'installed' }),
  'apps/updates': () => window.openContainersManager?.({ view: 'updates' }),
  'apps/settings': () => window.openContainersManager?.({ view: 'settings' }),
  'apps/app': (id) => window.openContainersManager?.({ view: 'app', id }),
  files: () => window.openFileManager?.(),
  // the Photos and Videos apps (dock/apps.js), as their desktop icons open them
  photos: () => KibotoEventBus.emit('app:open', { id: 'photos' }),
  videos: () => KibotoEventBus.emit('app:open', { id: 'videos' }),
  music: () => KibotoEventBus.emit('app:open', { id: 'music' }),
  editor: () => KibotoEventBus.emit('app:open', { id: 'editor' }),
  terminal: () => KibotoEventBus.emit('app:open', { id: 'terminal' }),
  contacts: () => KibotoEventBus.emit('app:open', { id: 'contacts' }),
  'security-hub': () => KibotoEventBus.emit('app:open', { id: 'security-hub' }),
  notes: () => KibotoEventBus.emit('app:open', { id: 'notes' }),
  papers: () => KibotoEventBus.emit('app:open', { id: 'papers' }),
  sync: () => KibotoEventBus.emit('app:open', { id: 'sync' }),
  'sync/overview': () => KibotoEventBus.emit('app:open', { id: 'sync', arg: { tab: 'overview' } }),
  'sync/cloud': () => KibotoEventBus.emit('app:open', { id: 'sync', arg: { tab: 'cloud' } }),
  'sync/devices': () => KibotoEventBus.emit('app:open', { id: 'sync', arg: { tab: 'devices' } }),
  'sync/conflicts': () => KibotoEventBus.emit('app:open', { id: 'sync', arg: { tab: 'conflicts' } }),
  docs: () => KibotoEventBus.emit('app:open', { id: 'docs' }),
  cameras: () => KibotoEventBus.emit('app:open', { id: 'cameras' }),
  storage: () => window.openManagementSection?.('mgmt-sec-storage'),
  drives: () => KibotoEventBus.emit('modal:smart:open', null),
  // a drive taken out of use: Drive Health on it with its replacement guide over it (the Overview's Open)
  'drives/out': () => window.openDriveReplace?.(null),
  // the files a pool's check found damaged, each with "Put back an earlier version" (the alert's Open, mkt-b)
  'drives/damaged': () => lazy('drives/damaged'),
  shares: () => window.openManagementSection?.('mgmt-pane-storage-shares'),
  backup: () => window.openManagementSection?.('mgmt-pane-backups'),
  users: () => window.openManagementSection?.('mgmt-pane-users'),
  network: () => window.openManagementSection?.('mgmt-sec-network'),
  power: () => window.openManagementSection?.('mgmt-sec-ups'),
  ai: () => window.openManagementSection?.('mgmt-sec-ai'),
  ask: () => /** @type {any} */ (window).openKibWindow?.('mgmt-pane-ai-chat'), // Kib's own window (AI decision 1)
  // the virtual machines window: the one place the desktop icon, the dock and the phone tile open
  vms: () => KibotoEventBus.emit('app:open', { id: 'vm' }),
  // a machine's page with "Why it stopped" over it, where the alert that it stopped leads (#/vms/why/<id>)
  'vms/why': (id = '') => lazy('vms/why', id),
  // Install on a PC: start a PC at home from the network and install Kiboto OS on it (ADR 0032)
  'vms/netboot': () => lazy('vms/netboot'),
  // Security, where older alerts about sign-ins, tokens and the guard lead; a page of Settings has its own
  // address, #/settings/<group>/<page> (settings-nav.js), and the Overview is #/settings/overview
  settings: () => window.openManagementSection?.('mgmt-sec-system-group'),
  machine: () => window.openManagementSection?.('mgmt-pane-machine'),
  tasks: () => window.openManagementSection?.('settings/system/tasks'), // the main administrator's own scripts
  // Kiboto OS's own disk and its clean-up: where the note about it leads
  'machine/disk': () => window.openManagementSection?.('settings/system/disk'),
  time: () => lazy('time'),
  alerts: () => window.openManagementSection?.('mgmt-pane-notifications'),
  // the copy button and the card slots: where an entry about a card copy leads (SET-13)
  cards: () => /** @type {any} */ (window).openDrawer?.('tab-buttons'),
  // #/activity is the Activity app, as its name says; it opened Performance, the sidebar page that
  // carried the name before the app (Activity audit). Performance has its own word.
  activity: () => KibotoEventBus.emit('app:open', { id: 'activity' }),
  performance: () => section('mgmt-sec-activity'),
  events: () => section('mgmt-pane-events'),
  hardware: () => section('mgmt-sec-hardware'),
  appearance: () => section('mgmt-sec-wallpaper'),
  overview: () => section('management-hub-view'),
  // the Activity app: Settings → Security and My account only lead there
  'security/activity': () => KibotoEventBus.emit('app:open', { id: 'activity' }),
  'account/activity': () => KibotoEventBus.emit('app:open', { id: 'activity' }), // opens on My activity unless set otherwise
  // the tools that open from cold (app-registry.js): each loads its own module on first use
  bin: () => window.openRecycleBin?.(),
  // Earlier versions lives in File Explorer now (app-registry.js VIEW_ALIASES), as Links I shared does
  versions: () => KibotoEventBus.emit('app:open', { id: 'versions' }),
  // Links I shared lives in File Explorer now (app-registry.js VIEW_ALIASES): opened there, or a word on why not
  links: () => KibotoEventBus.emit('app:open', { id: 'links' }),
  // Transfers lives in the top bar's ⇅ panel now (app-registry.js VIEW_ALIASES): opened there, or a word on why not
  transfers: () => KibotoEventBus.emit('app:open', { id: 'transfers' }),
  // Duplicate files is File Explorer's Free up space now (app-registry.js VIEW_ALIASES)
  duplicates: () => KibotoEventBus.emit('app:open', { id: 'duplicates' }),
  'apps/map': () => lazy('apps/map'),
  jobs: () => /** @type {any} */ (window).openJobsCentre?.({ app: true }), // the Jobs app (jobs-app.js)
  // the household's other Kiboto boxes at a glance (ADR 0030), where their alerts in the bell lead
  boxes: () => lazy('boxes'),
};

/** Opens a lazy route once its module has loaded; load errors are logged, not thrown. */
function lazy(kind, arg = '') {
  return import('./router-lazy.js')
    .then((m) => m.openLazyRoute(kind, arg))
    .catch((e) => console.warn('[Kiboto] could not open', e));
}

// the sidebar's names (SET-18, X2), as one small table: the older names above keep working
for (const [name, id] of Object.entries({
  people: 'pane-users',
  folders: 'pane-storage-shares',
  kib: 'sec-ai',
  away: 'pane-network-wireguard',
  account: 'pane-account', // My account, for every role (SET-19)
  sharing: 'pane-network-wireguard', // share links, apps and family access from anywhere: Away from home (SET-24)
  notifications: 'pane-notifications',
  security: 'pane-security',
  general: 'pane-about',
  connections: 'pane-connections', // its own page of Security (SET-23, decision 8)
}))
  ROUTES[name] = () => section(`mgmt-${id}`);
// Calendar, its own app (D2), at a day when a link names one (a reminder's notification)
ROUTES.monitor = (tab = '') => lazy('monitor', tab);
ROUTES.calendar = (day = '') => lazy('calendar', day);
// Boxes, or another box's person asking to act here: #/boxes/link.<request> (ADR 0030, multi-3)
ROUTES.boxes = (arg = '') => lazy('boxes', arg);
ROUTES['boxes/friends'] = () => lazy('boxes', 'friends');

/** Opens a section of the Settings window by its id. */
function section(id) {
  return /** @type {any} */ (window).openManagementSection?.(id);
}

// a place, optional arg (#/calendar/2026-12-24, #/apps/app/jellyfin), or optional query (#/files?path=...)
const ROUTE_RE = /^#\/([a-z-]+(?:\/[a-z-]+)?)(?:\/([\w.-]{1,128}))?\/?(?:\?([^#]+))?$/;
// a file on a Calendar event, where a phone's link to it leads: #/calendar/f<id> (calcv-c)
const ARG_RE = {
  calendar: /^(\d{4}-\d{2}-\d{2}|f[0-9a-f]{16})$/,
  monitor: /^(overview|history|processes|storage|connections)$/,
  'apps/app': /./,
  sync: /^(overview|cloud|devices|conflicts)$/,
  'vms/why': /./,
  boxes: /^link\.[\w-]{20,64}$/, // another box's person asks to act here (ADR 0030, multi-3)
};

// a page of Settings (setui-a): #/settings/storage/drives, or a group alone, #/settings/storage
const SETTINGS_RE = /^#\/settings\/([a-z]+(?:\/[a-z]+)?)\/?$/;

function filesPath(q) {
  try {
    const p = q ? new URLSearchParams(q).get('path') : '';
    return p && !p.includes('\0') ? p : '';
  } catch {
    return '';
  }
}

export function routeFromHash(hash) {
  if (SETTINGS_RE.test(hash || '')) return 'settings';
  const m = ROUTE_RE.exec(hash || '');
  if (!m || !ROUTES[m[1]] || (m[3] && (m[1] !== 'files' || !filesPath(m[3])))) return null;
  return m[2] ? (ARG_RE[m[1]]?.test(m[2]) ? m[1] : null) : m[1] !== 'apps/app' ? m[1] : null;
}

/** What a link names after its place (#/calendar/2026-12-24, #/apps/app/<id>, #/files?path=...), or ''. */
export function argFromHash(hash) {
  const r = routeFromHash(hash);
  const m = r ? ROUTE_RE.exec(hash || '') : null;
  return r === 'files' && m?.[3] ? filesPath(m[3]) : m?.[2] || '';
}

/** The day a link names (#/calendar/2026-12-24), or ''. */
export function dayFromHash(hash) {
  return routeFromHash(hash) === 'calendar' ? argFromHash(hash) : '';
}

export function openRoute(hash) {
  const route = routeFromHash(hash);
  if (!route) return false;
  try {
    const page = SETTINGS_RE.exec(hash)?.[1];
    const arg = argFromHash(hash);
    if (page) section(`settings/${page}`);
    else if (route === 'files' && arg) window.openFileManager?.(arg);
    else if (arg) ROUTES[route](arg);
    else ROUTES[route]();
  } catch (e) {
    console.warn('[Kiboto] could not open', route, e);
    return false;
  }
  return true;
}

function readTabMirrors() {
  try {
    const s = globalThis.sessionStorage;
    const sess = JSON.parse(s?.getItem('kiboto_tab_session_v3') || 'null');
    const m = sess?.mirroredHashes || JSON.parse(s?.getItem('kiboto_mirrored_hashes_v1') || 'null');
    return m && typeof m === 'object' ? m : {};
  } catch {
    return {};
  }
}

/** Initial-boot arbitration: suppresses mirrored hashes of already-open windows, opens explicit deep links additively. */
export function arbitrateInitialRoute(hash, openWinIds = null) {
  if (!hash || typeof hash !== 'string') return false;
  const dm = /** @type {any} */ (window).DockManager;
  const m = readTabMirrors();
  const open =
    openWinIds != null
      ? [...openWinIds]
      : [
          ...Object.entries(dm?.windows || {})
            .filter(([, w]) => w && !w.minimized && !w.closed)
            .map(([id]) => id),
          // a window the refresh is still bringing back (its code on its way after the restore's wait, its
          // shell in its place) opens on its own page: the address it left must not open that page a second
          // time, half drawn, under it (Settings at Look on a slow machine: drawn twice, everything moved)
          ...Object.keys(m).filter((id) => Boolean(dm?.windowSession?.isRestoring?.(id))),
        ];
  if (open.length) {
    const norm = hash.replace(/\/$/, '');
    if (open.some((id) => typeof m[id] === 'string' && m[id].replace(/\/$/, '') === norm)) return false;
  }
  return openRoute(hash);
}

/** A notification clicked while Kiboto is open (sw.js): the place it leads to opens in this page. */
export function onWorkerMessage(ev) {
  const d = ev?.data;
  if (!d || d.type !== 'kiboto:open' || typeof d.url !== 'string') return false;
  return openRoute(new URL(d.url, window.location.origin).hash);
}

const onHashChange = () => openRoute(window.location.hash);
const onPopState = (ev) => {
  if (!document.body?.classList.contains('phone-shell') && !ev?.state?.zettPhonePage && window.location.hash)
    openRoute(window.location.hash);
};

export function initRouter(ready = null, windowSessionReady = null) {
  const bootHash = window.location.hash;
  window.addEventListener('hashchange', onHashChange);
  window.addEventListener('popstate', onPopState);
  navigator.serviceWorker?.addEventListener?.('message', onWorkerMessage);
  const openInitial = () => {
    const hash = bootHash || window.location.hash;
    if (!hash || document.documentElement?.classList.contains('auth-required')) return;
    const go = () => arbitrateInitialRoute(hash);
    if (typeof window.requestAnimationFrame === 'function') window.requestAnimationFrame(go);
    else queueMicrotask(go);
  };
  const waits = [ready, windowSessionReady].filter((p) => p && typeof p.then === 'function');
  if (waits.length) (waits.length > 1 ? Promise.all(waits) : Promise.resolve(waits[0])).finally(openInitial);
  else queueMicrotask(openInitial);
}
