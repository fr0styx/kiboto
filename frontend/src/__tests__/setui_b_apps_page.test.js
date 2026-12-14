/**
 * setui-b: Settings › Apps, one row per app with its own settings, a status line where one is cheap,
 * and the button into the app's settings. Each row shows only to who may open that app; Home
 * Assistant follows for administrators; kids and guests have no Apps page.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const vmSettings = vi.hoisted(() => vi.fn());
vi.mock('../components/vm-manager.js', () => ({ openVmManagerSettings: vmSettings }));
const ha = vi.hoisted(() => vi.fn());
vi.mock('../components/management/home-assistant.js', () => ({ renderHaLink: ha }));
const answers = vi.hoisted(() => /** @type {Record<string, any>} */ ({}));
vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(async (url) => {
      if (url in answers) {
        if (answers[url] instanceof Error) throw answers[url];
        return answers[url];
      }
      throw new Error('403');
    }),
  },
}));

const { KibotoEventBus } = await import('../event-bus.js');
const { APP_ROWS, rowsFor, renderAppsPage } = await import('../components/management/apps-page.js');
const { canOpen } = await import('../route-access.js');
const { loadMovedPage } = await import('../components/management/moved-pages.js');
const MW = readFileSync(resolve(__dirname, '../windows/management-window.html'), 'utf8');
const flush = () => new Promise((r) => setTimeout(r, 0));

const ADMIN = { username: 'sam', role_id: 'superadmin', scopes: ['*'] };
const MEMBER = { username: 'jo', role_id: 'share_user', scopes: ['shares:read', 'storage:read', 'system:view'] };
const KID = { username: 'den', role_id: 'kid', scopes: ['shares:read'] };

function page() {
  const d = new DOMParser().parseFromString(MW, 'text/html');
  document.body.innerHTML = '';
  document.body.append(/** @type {Element} */ (d.getElementById('mgmt-pane-apps')));
}

describe('Settings › Apps', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    for (const k of Object.keys(answers)) delete answers[k];
    page();
  });

  it('lists the eleven apps with their own settings, in order', () => {
    expect(APP_ROWS.map((r) => r.id)).toEqual([
      'containers',
      'videos',
      'photos',
      'vm',
      'fm',
      'activity',
      'notif',
      'drive-health',
      'kib',
      'calendar',
      'performance',
    ]);
  });

  it('an administrator sees every row, each with a status line where one is cheap, and Home Assistant', async () => {
    answers['/api/docker/containers'] = [{ id: 'a' }, { id: 'b' }, { id: 'c' }];
    answers['/api/vms?light=1'] = [{ state: 'running' }, { state: 'stopped' }];
    answers['/api/ai/status'] = { enabled: false };
    expect(await renderAppsPage(document, ADMIN)).toBe(true);
    const rows = [...document.querySelectorAll('[data-app-row]')];
    expect(rows).toHaveLength(11);
    const status = (id) => document.querySelector(`[data-app-row="${id}"] [data-app-status]`);
    expect(status('containers')?.textContent).toBe('3 apps installed');
    expect(status('vm')?.textContent).toBe('2 machines, 1 running');
    expect(status('kib')?.textContent).toBe('Kib is off');
    expect(/** @type {HTMLElement} */ (status('photos')).hidden).toBe(true); // no answer: no line
    expect(status('performance')?.textContent).toBe('Nothing to set here'); // the board's words (setcv-b)
    expect(status('performance')?.getAttribute('data-tone')).toBe('idle');
    expect(document.querySelector('[data-app-open="photos"]')?.textContent?.trim()).toBe('Open settings');
    expect(document.querySelector('[data-app-open="photos"]')?.getAttribute('aria-label')).toBe(
      'Open settings: Photos'
    );
    expect(document.querySelector('[data-app-row="videos"] .apps-card-who')?.textContent).toBe('everyone');
    expect(document.querySelector('[data-app-row="vm"] .apps-card-who')?.textContent).toBe('admins');
    expect(document.querySelector('[data-app-row="kib"] .apps-card-who')?.textContent).toBe('adults');
    expect(/** @type {HTMLElement} */ (document.getElementById('apps-access-link')).hidden).toBe(false);
    await flush();
    expect(ha).toHaveBeenCalled();
  });

  it('a household member sees only the apps they open, and no household links', async () => {
    await renderAppsPage(document, MEMBER);
    const ids = [...document.querySelectorAll('[data-app-row]')].map((r) => r.getAttribute('data-app-row'));
    expect(ids).toEqual(['videos', 'photos', 'fm', 'notif', 'drive-health', 'kib', 'calendar']); // Drive Health reads for storage:read; everyone has their own notifications
    expect(ha).not.toHaveBeenCalled();
    expect(/** @type {HTMLElement} */ (document.querySelector('.apps-links')).hidden).toBe(true);
    expect(/** @type {HTMLElement} */ (document.getElementById('apps-access-link')).hidden).toBe(true);
    // a status line that cannot be read stays away
    expect(/** @type {HTMLElement} */ (document.querySelector('[data-app-row="kib"] [data-app-status]')).hidden).toBe(
      true
    );
  });

  it('each button opens the app’s own settings', async () => {
    await renderAppsPage(document, ADMIN);
    const emit = vi.spyOn(KibotoEventBus, 'emit');
    const w = /** @type {any} */ (window);
    w.openKibWindow = vi.fn();
    w.openManagementWindow = vi.fn();
    w.openManagementSection = vi.fn();
    const click = (id) => /** @type {HTMLElement} */ (document.querySelector(`[data-app-open="${id}"]`)).click();
    click('photos');
    expect(emit).toHaveBeenCalledWith('app:open', { id: 'photos', view: 'settings' });
    click('containers');
    expect(emit).toHaveBeenCalledWith('app:open', { id: 'containers', view: 'settings' });
    click('drive-health');
    expect(emit).toHaveBeenCalledWith('app:open', { id: 'drive-health', view: 'settings' });
    click('fm');
    expect(emit).toHaveBeenCalledWith('app:open', { id: 'fm', view: 'settings' }); // Files' own Settings (setui-c)
    click('kib');
    expect(w.openKibWindow).toHaveBeenCalledWith('settings');
    click('activity');
    expect(emit).toHaveBeenCalledWith('app:open', { id: 'activity', view: 'settings' });
    click('notif');
    expect(emit).toHaveBeenCalledWith('app:open', { id: 'notif', view: 'settings' }); // the Notification Center's own (notifcv-a)
    click('performance');
    expect(w.openManagementSection).toHaveBeenCalledWith('performance');
    click('vm');
    await flush();
    expect(vmSettings).toHaveBeenCalled();
    for (const k of ['openKibWindow', 'openManagementWindow', 'openManagementSection']) delete w[k];
    emit.mockRestore();
  });

  it('the live lines (setcv-b): videos and photos held, drives to check, and Kib', async () => {
    answers['/api/videos/library'] = { total: 12 };
    answers['/api/photos/overview'] = { photos: 1 };
    answers['/api/system/status-summary'] = { items: [{ kind: 'drive_hot' }, { kind: 'drive_unreadable' }] };
    answers['/api/ai/status'] = { enabled: true };
    await renderAppsPage(document, ADMIN);
    const status = (id) => document.querySelector(`[data-app-row="${id}"] [data-app-status]`);
    expect(status('videos')?.textContent).toBe('12 videos');
    expect(status('photos')?.textContent).toBe('1 photo');
    expect(status('drive-health')?.textContent).toBe('2 to check');
    expect(status('drive-health')?.getAttribute('data-tone')).toBe('warn');
    expect(status('kib')?.hasAttribute('hidden')).toBe(false);
    answers['/api/system/status-summary'] = { items: [] };
    await renderAppsPage(document, ADMIN);
    expect(status('drive-health')?.textContent).toBe('All drives are fine');
  });

  it('Who can open each app opens App Center’s list, and the crumb goes back to the Overview', async () => {
    const { openAppAccess } = await import('../components/management/apps-page.js');
    const emit = vi.spyOn(KibotoEventBus, 'emit');
    const w = /** @type {any} */ (window);
    w.openManagementSection = vi.fn();
    await renderAppsPage(document, ADMIN);
    const win = document.createElement('div');
    win.id = 'containers-manager-window';
    win.innerHTML = '<button data-aps-access aria-expanded="false"></button>';
    const toggled = vi.fn();
    /** @type {HTMLElement} */ (win.firstElementChild).addEventListener('click', toggled);
    document.body.append(win);
    expect(await openAppAccess()).toBe(true);
    expect(emit).toHaveBeenCalledWith('app:open', { id: 'containers', view: 'settings' });
    expect(toggled).toHaveBeenCalledTimes(1);
    /** @type {HTMLElement} */ (win.firstElementChild).setAttribute('aria-expanded', 'true');
    /** @type {HTMLElement} */ (document.getElementById('apps-access-link')).click();
    await flush();
    expect(toggled).toHaveBeenCalledTimes(1); // already open: left open
    /** @type {HTMLElement} */ (document.getElementById('apps-crumb')).click();
    expect(w.openManagementSection).toHaveBeenCalledWith('settings/overview');
    delete w.openManagementSection;
    emit.mockRestore();
  });

  it('kids and guests have no Apps page; the page draws when it opens', async () => {
    expect(canOpen('app-list', KID)).toBe(false);
    expect(canOpen('app-list', { ...KID, role_id: 'guest' })).toBe(false);
    expect(canOpen('app-list', MEMBER)).toBe(true);
    expect(rowsFor(KID).map((r) => r.id)).not.toContain('containers');
    const item = new DOMParser()
      .parseFromString(MW, 'text/html')
      .querySelector('.mgmt-sidebar-item[data-settings-page="apps/apps"]');
    expect(item?.getAttribute('data-route')).toBe('app-list');
    expect(item?.getAttribute('data-mgmt-pane')).toBe('mgmt-pane-apps');
    KibotoEventBus.emit('session:user', ADMIN);
    expect(loadMovedPage('mgmt-pane-apps')).toBe(true);
    await flush();
    await flush();
    expect(document.querySelectorAll('[data-app-row]').length).toBe(11);
    document.body.innerHTML = '';
    expect(await renderAppsPage()).toBe(false);
  });
});
