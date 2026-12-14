/**
 * Settings › Apps (setui-b): one row per app that keeps its own settings, with a status line and the
 * button into those settings. Kib's, the Virtual Machines' and Performance's pages left the sidebar:
 * the settings live in the apps, and this page is the way there. Links to other systems (Home
 * Assistant) follow for administrators.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { KibotoEventBus } from '../../event-bus.js';
import { canOpen, currentUser } from '../../route-access.js';
import { hideAdminOnly } from '../../admin-only.js';

const MOUNT = 'apps-list-mount';
const w = () => /** @type {any} */ (window);
const viewOf = (app, view) => () => KibotoEventBus.emit('app:open', view ? { id: app, view } : { id: app });

/** A count of the list an endpoint gives, or null when it cannot be read. */
async function countOf(path) {
  const res = await api.get(path).catch(() => null);
  const list = Array.isArray(res) ? res : res?.containers || res?.vms || null;
  return Array.isArray(list) ? list : null;
}

/**
 * The apps, in the order the page shows them. `route` is the place whose rights open the row (as
 * Start's search checks it), `open` what the button does, `settings` false for an app whose button
 * opens the app itself (it has no settings view of its own yet), `status` a live line when one is cheap.
 */
export const APP_ROWS = [
  {
    id: 'containers',
    name: () => t('dock.containers', 'App Center'),
    what: () =>
      t('setb.app_containers', 'Updates, the catalog, where apps keep their data, and the check of app images'),
    route: 'apps',
    open: viewOf('containers', 'settings'),
    status: async () => {
      const list = await countOf('/api/docker/containers');
      return list
        ? t('setb.st_apps', '{count, plural, one {# app installed} other {# apps installed}}', { count: list.length })
        : '';
    },
  },
  {
    id: 'videos',
    name: () => t('vapp.title', 'Videos'),
    what: () => t('setb.app_videos', 'Video folders, subtitles, online details and artwork, age ratings'),
    route: 'videos',
    open: viewOf('videos', 'settings'),
  },
  {
    id: 'photos',
    name: () => t('photos.title', 'Photos'),
    what: () => t('setb.app_photos', 'Photo folders, people, memories, phone uploads and album links'),
    route: 'photos',
    open: viewOf('photos', 'settings'),
  },
  {
    id: 'vm',
    name: () => t('dock.vm_manager', 'Virtual Machines'),
    what: () =>
      t('setb.app_vms', 'Remote desktop, console share links, the hardware check and backups of every machine'),
    route: 'vms',
    open: () => import('../vm-manager.js').then((m) => m.openVmManagerSettings()),
    status: async () => {
      const list = await countOf('/api/vms?light=1');
      if (!list) return '';
      const running = list.filter((v) => v?.state === 'running').length;
      return t('setb.st_vms', '{count, plural, one {# machine} other {# machines}}, {running} running', {
        count: list.length,
        running,
      });
    },
  },
  {
    id: 'fm',
    name: () => t('dock.file_manager', 'Files'),
    what: () => t('setc.app_files', 'Your own view, the Recycle Bin rule, new links, text search and uploads'),
    route: 'files',
    open: viewOf('fm', 'settings'), // Files' own Settings (filesui-c)
  },
  {
    id: 'activity',
    name: () => t('actapp.title', 'Activity'),
    what: () => t('setb.app_activity', 'How long activity is kept, a copy on a syslog server, and alerts'),
    route: 'security',
    open: viewOf('activity', 'settings'), // the gear in the Activity window
  },
  {
    id: 'notif',
    name: () => t('notifc.title', 'Notifications'),
    what: () =>
      t(
        'notifc.app_row',
        'What reaches you where, quiet hours, and the household’s alerts: the sliders in the bell’s panel'
      ),
    route: '', // everyone has their own part; the household's is for administrators
    open: viewOf('notif', 'settings'),
  },
  {
    id: 'drive-health',
    name: () => t('dh.title', 'Drive Health'),
    what: () => t('setb.app_drives', 'How strict the checks are, self-tests, and copying to a spare drive'),
    route: 'drives',
    open: viewOf('drive-health', 'settings'),
  },
  {
    id: 'kib',
    name: () => t('kibw.title', 'Kib'),
    what: () => t('setb.app_kib', 'What Kib reads, who may use it, and its models: the gear in Kib’s window'),
    route: 'ask',
    open: () => w().openKibWindow?.('settings'),
    status: async () => {
      const res = await api.get('/api/ai/status').catch(() => null);
      if (!res) return '';
      const { kibState } = await import('./kib-status-line.js');
      return kibState(res).title;
    },
  },
  {
    id: 'calendar',
    name: () => t('mgmt.sidebar_calendar', 'Calendar'),
    what: () =>
      t(
        'setb.calendar_gear',
        'Your calendars, links, reminders, phones and the shared calendars: the gear in Calendar'
      ),
    route: 'calendar',
    open: viewOf('calendar', 'settings'), // Calendar's own Settings (calcv-a)
  },
  {
    id: 'performance',
    name: () => t('mgmt.sidebar_activity', 'Performance'),
    what: () => t('setb.app_perf', 'The live load of the processor, memory, drives and network, and its history'),
    route: 'performance',
    open: () => w().openManagementSection?.('performance'),
    settings: false,
  },
];

/** The rows this person may open. */
export const rowsFor = (user = currentUser()) => APP_ROWS.filter((r) => canOpen(r.route, user));

function rowHtml(row) {
  const label =
    row.settings === false
      ? t('setb.open_app', 'Open {app}', { app: row.name() })
      : t('setb.open_settings', 'Open settings');
  return html`<div class="kb-row apps-row" data-app-row="${row.id}">
    <div class="apps-row-text">
      <strong>${row.name()}</strong>
      <span class="kb-muted">${row.what()}</span>
      <span class="kb-muted apps-row-status" data-app-status role="status" hidden></span>
    </div>
    <button type="button" class="btn-pill-toggle is-small" data-app-open="${row.id}" aria-label="${label}: ${row.name()}">${label}</button>
  </div>`;
}

/** Draws the rows, then each live status line as it comes. */
export async function renderAppsPage(doc = document, user = currentUser()) {
  const mount = doc.getElementById(MOUNT);
  if (!mount) return false;
  const rows = rowsFor(user);
  mount.innerHTML = String(html`${rows.map(rowHtml)}`);
  mount.querySelectorAll('[data-app-open]').forEach((b) =>
    b.addEventListener('click', () => {
      const row = APP_ROWS.find((r) => r.id === /** @type {HTMLElement} */ (b).dataset.appOpen);
      Promise.resolve(row?.open()).catch(() => {});
    })
  );
  if (!hideAdminOnly(doc.getElementById('mgmt-pane-apps'), user))
    import('./home-assistant.js').then((m) => m.loadHomeAssistantCard()).catch(() => {});
  await Promise.all(
    rows
      .filter((r) => r.status)
      .map(async (r) => {
        const text = await r.status().catch(() => '');
        const line = /** @type {HTMLElement | null} */ (
          mount.querySelector(`[data-app-row="${r.id}"] [data-app-status]`)
        );
        if (line && text) {
          line.textContent = text;
          line.hidden = false;
        }
      })
  );
  return true;
}
