/**
 * Settings › Apps (setui-b; setcv-b, the SettingsApps board): a card per app that keeps its own
 * settings, in two columns, with the app's icon, who it is for, a live status line where one is cheap
 * and "Open settings ↗" into those settings. Kib's, the Virtual Machines' and Performance's pages left
 * the sidebar: the settings live in the apps, and this page is the way there; nothing is set in two
 * places. "Who can open each app" opens App Center's own list. Links to other systems (Home
 * Assistant) follow for administrators, as one card whose form opens in a dialog.
 */
import { api } from '../../api.js';
import { html, raw } from '../../html.js';
import { iconHtml } from '../../icons.js';
import { t } from '../../i18n.js';
import { KibotoEventBus } from '../../event-bus.js';
import { canOpen, currentUser } from '../../route-access.js';
import { hideAdminOnly } from '../../admin-only.js';
import { driveCounts } from './status-box.js';
import { addLateIcons } from '../../icons/late-icons.js';

addLateIcons(); // its App Center icon is not in the first load (budgetmv)

const MOUNT = 'apps-list-mount';
const w = () => /** @type {any} */ (window);
const viewOf = (app, view) => () => KibotoEventBus.emit('app:open', view ? { id: app, view } : { id: app });

/** A count of the list an endpoint gives, or null when it cannot be read. */
async function countOf(path) {
  const res = await api.get(path).catch(() => null);
  const list = Array.isArray(res) ? res : res?.containers || res?.vms || null;
  return Array.isArray(list) ? list : null;
}

/** Who an app is for, as the board says it under its name. */
const WHO = {
  all: () => t('setcv.for_all', 'everyone'),
  admins: () => t('setcv.for_admins', 'admins'),
  adults: () => t('setcv.for_adults', 'adults'),
};

/**
 * The apps, in the order the page shows them. `route` is the place whose rights open the card (as
 * Start's search checks it), `who` whom the app is for, `icon` its sprite, `open` what the button does,
 * `settings` false for an app with nothing to set (its button opens the app), `status` a live line
 * ([words, tone]) when one is cheap: each is read once when the page opens, and none wakes a drive.
 */
export const APP_ROWS = [
  {
    id: 'containers',
    name: () => t('dock.containers', 'Apps'),
    who: 'admins',
    icon: '#i-docker',
    route: 'apps',
    open: viewOf('containers', 'settings'),
    status: async () => {
      const list = await countOf('/api/docker/containers');
      return list
        ? [t('setb.st_apps', '{count, plural, one {# app installed} other {# apps installed}}', { count: list.length })]
        : null;
    },
  },
  {
    id: 'videos',
    name: () => t('vapp.title', 'Cinema'),
    who: 'all',
    icon: '#i-video',
    route: 'videos',
    open: viewOf('videos', 'settings'),
    status: async () => {
      const lib = await api.get('/api/videos/library').catch(() => null);
      return typeof lib?.total === 'number'
        ? [t('vapp.count', '{n, plural, one {# video} other {# videos}}', { n: lib.total })]
        : null;
    },
  },
  {
    // Music's own settings: Kiboto's own music server, Navidrome and Connect a phone, in a dialog until a
    // small Music app comes (music-settings.js)
    id: 'music',
    name: () => t('catalog.sf_music', 'Music'),
    who: 'adults',
    icon: 'music',
    route: 'videos', // the music server's own read rule (backend/api/music_own.py READ)
    open: () => import('../music-settings.js').then((m) => m.openMusicSettings()),
    status: async () => {
      const o = await api.get('/api/music/own').catch(() => null);
      if (!o) return null;
      if (!o.on) return [t('setb.st_music_off', 'Music server off'), 'idle'];
      return o.admin
        ? [t('setb.st_music', '{n, plural, one {# song} other {# songs}}', { n: o.songs || 0 })]
        : [t('setb.st_music_on', 'Music server on')];
    },
  },
  {
    id: 'photos',
    name: () => t('photos.title', 'Photos'),
    who: 'all',
    icon: '#i-camera',
    route: 'photos',
    open: viewOf('photos', 'settings'),
    status: async () => {
      const ov = await api.get('/api/photos/overview').catch(() => null);
      return typeof ov?.photos === 'number'
        ? [t('photos.count', '{n, plural, one {# photo} other {# photos}}', { n: ov.photos })]
        : null;
    },
  },
  {
    id: 'vm',
    name: () => t('dock.vm_manager', 'Machines'),
    who: 'admins',
    icon: '#i-vm',
    route: 'vms',
    open: () => import('../vm-manager.js').then((m) => m.openVmManagerSettings()),
    status: async () => {
      const list = await countOf('/api/vms?light=1');
      if (!list) return null;
      const running = list.filter((v) => v?.state === 'running').length;
      return [
        t('setb.st_vms', '{count, plural, one {# machine} other {# machines}}, {running} running', {
          count: list.length,
          running,
        }),
      ];
    },
  },
  {
    id: 'fm',
    name: () => t('dock.file_manager', 'Files'),
    who: 'all',
    icon: '#i-storage',
    route: 'files',
    open: viewOf('fm', 'settings'), // Files' own Settings (filesui-c): Files with its Settings over it
  },
  {
    id: 'activity',
    name: () => t('actapp.title', 'History'),
    who: 'admins',
    icon: '#i-activity',
    route: 'security',
    open: viewOf('activity', 'settings'), // the gear in the Activity window
  },
  {
    id: 'notif',
    name: () => t('notifc.title', 'Notifications'),
    who: 'all',
    icon: '#i-bell',
    route: '', // everyone has their own part; the household's is for administrators
    open: viewOf('notif', 'settings'),
  },
  {
    id: 'drive-health',
    name: () => t('dh.title', 'Drive Health'),
    who: 'admins',
    icon: '#i-disk',
    route: 'drives',
    open: viewOf('drive-health', 'settings'),
    status: async () => {
      const counts = driveCounts(await api.get('/api/system/status-summary').catch(() => null));
      if (!counts) return null;
      const n = counts.look + counts.unread;
      return n
        ? [t('setcv.n_to_check', '{n} to check', { n }), 'warn']
        : [t('storage.sum_ok', 'All drives are fine.').replace(/[.。]$/, '')];
    },
  },
  {
    id: 'kib',
    name: () => t('kibw.title', 'Kib'),
    who: 'adults',
    icon: '#i-kib',
    route: 'ask',
    open: () => w().openKibWindow?.('settings'),
    status: async () => {
      const res = await api.get('/api/ai/status').catch(() => null);
      if (!res) return null;
      const { kibState } = await import('./kib-status-line.js');
      const state = kibState(res);
      return [state.title, state.key === 'look' ? 'warn' : state.key === 'off' ? 'idle' : 'ok'];
    },
  },
  {
    id: 'calendar',
    name: () => t('mgmt.sidebar_calendar', 'Calendar'),
    who: 'all',
    icon: '#i-calendar',
    route: 'calendar',
    open: viewOf('calendar', 'settings'), // Calendar's own Settings (calcv-a)
  },
  {
    id: 'performance',
    name: () => t('mgmt.sidebar_activity', 'Performance'),
    who: 'all',
    icon: '#i-cpu',
    route: 'performance',
    open: () => w().openManagementSection?.('performance'),
    settings: false,
    status: async () => [t('setcv.nothing_set', 'Nothing to set here'), 'idle'],
  },
];

/** The rows this person may open. */
export const rowsFor = (user = currentUser()) => APP_ROWS.filter((r) => canOpen(r.route, user));

const arrow = html`<svg class="apps-card-arrow" viewBox="0 0 24 24" aria-hidden="true"><path d="M7 17L17 7M9 7h8v8"/></svg>`;

function cardHtml(row) {
  const label = t('setb.open_settings', 'Open settings');
  return html`<li class="apps-card" data-app-row="${row.id}">
    <span class="apps-card-ic" aria-hidden="true">${row.icon.startsWith('#') ? html`<svg class="ic"><use href="${row.icon}"/></svg>` : raw(iconHtml(row.icon, 'ic'))}</span>
    <span class="apps-card-text">
      <span class="apps-card-head"><strong class="apps-card-name">${row.name()}</strong><span class="apps-card-who">${WHO[row.who]()}</span></span>
      <span class="apps-card-line" data-app-status role="status" hidden></span>
    </span>
    <button type="button" class="btn-pill-toggle apps-card-btn" data-app-open="${row.id}" aria-label="${label}: ${row.name()}">${label}${arrow}</button>
  </li>`;
}

/** Waits for an element to be in the page (a window that draws its parts after it opens). */
function whenThere(find, ms = 4000) {
  const now = find();
  if (now || typeof MutationObserver !== 'function') return Promise.resolve(now);
  return new Promise((resolve) => {
    const obs = new MutationObserver(() => {
      const el = find();
      if (el) done(el);
    });
    const timer = setTimeout(() => done(find()), ms);
    function done(el) {
      obs.disconnect();
      clearTimeout(timer);
      resolve(el);
    }
    obs.observe(document.body, { childList: true, subtree: true });
  });
}

/** "Who can open each app": App Center's Settings, with its list of who opens which app shown. */
export async function openAppAccess() {
  KibotoEventBus.emit('app:open', { id: 'containers', view: 'settings' });
  const btn = /** @type {HTMLElement | null} */ (
    await whenThere(() => document.querySelector('#containers-manager-window [data-aps-access]'))
  );
  if (btn && btn.getAttribute('aria-expanded') !== 'true') btn.click();
  return Boolean(btn);
}

/** Draws the cards, then each live status line as it comes. */
export async function renderAppsPage(doc = document, user = currentUser()) {
  const mount = doc.getElementById(MOUNT);
  if (!mount) return false;
  const rows = rowsFor(user);
  mount.innerHTML = String(html`${rows.map(cardHtml)}`);
  mount.querySelectorAll('[data-app-open]').forEach((b) =>
    b.addEventListener('click', () => {
      const row = APP_ROWS.find((r) => r.id === /** @type {HTMLElement} */ (b).dataset.appOpen);
      Promise.resolve(row?.open()).catch(() => {});
    })
  );
  const access = /** @type {HTMLElement | null} */ (doc.getElementById('apps-access-link'));
  if (access && !access.dataset.wired) {
    access.dataset.wired = '1';
    access.addEventListener('click', () => openAppAccess().catch(() => {}));
    doc.getElementById('apps-crumb')?.addEventListener('click', () => w().openManagementSection?.('settings/overview'));
  }
  if (access) access.hidden = !canOpen('apps', user);
  if (!hideAdminOnly(doc.getElementById('mgmt-pane-apps'), user))
    import('./home-assistant.js').then((m) => m.renderHaLink()).catch(() => {});
  await Promise.all(
    rows
      .filter((r) => r.status)
      .map(async (r) => {
        const said = await r.status().catch(() => null);
        const line = /** @type {HTMLElement | null} */ (
          mount.querySelector(`[data-app-row="${r.id}"] [data-app-status]`)
        );
        if (line && said?.[0]) {
          line.textContent = said[0];
          line.dataset.tone = said[1] || 'ok';
          line.hidden = false;
        }
      })
  );
  return true;
}
