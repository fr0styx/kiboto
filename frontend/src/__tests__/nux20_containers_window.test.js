/** NUX-20: the Containers window's toolbar, menus and update dialogs read as plain, translatable words. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import {
  initContainersManager,
  renderContainersWindowTable,
  stopCwAutoRefresh,
  _resetCwAutoRefreshForTesting,
  _setCwUpdatesCacheForTesting,
} from '../components/containers-manager.js';
import { DockManager } from '../components/dock.js';
import { api } from '../api.js';
import { showConfirmToast, showBottomSheet } from '../toast.js';

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
}));

const byId = (id) => document.getElementById(id);

function rowButton(action, name = 'web', id = 'c1') {
  const btn = document.createElement('button');
  btn.className = 'btn-container-act';
  btn.dataset.id = id;
  btn.dataset.name = name;
  btn.dataset.action = action;
  const wrap = document.createElement('td');
  wrap.appendChild(btn);
  const row = document.createElement('tr');
  row.appendChild(wrap);
  byId('cw-docker-containers-tbody').appendChild(row);
  return btn;
}

describe('Containers window (NUX-20)', () => {
  beforeEach(() => {
    localStorage.setItem('kiboto_apps_details', '1'); // these tests are about the Docker details view (SET-25)
    document.body.innerHTML = '<div id="os-dock-container"><div id="os-dock"></div></div>';
    window._containersManagerInitialized = false;
    window.DockManager = DockManager;
    DockManager.windows = {};
    _resetCwAutoRefreshForTesting();
    vi.clearAllMocks();
  });
  afterEach(() => {
    stopCwAutoRefresh();
    _resetCwAutoRefreshForTesting();
    _setCwUpdatesCacheForTesting(null);
    vi.restoreAllMocks();
  });

  it('labels the toolbar, the bulk bar and the tabs; no placeholder categories before the catalog (appui-a)', () => {
    initContainersManager();
    const text = byId('containers-manager-window').textContent;
    // the counts are said once, in the status line; stacks and Clean up are in Settings (appui-b)
    for (const w of ['Total:', 'Running:', 'Stopped:', 'Updates:']) expect(text).not.toContain(w);
    expect(byId('aps-installed').textContent).not.toContain('Clean up');
    for (const w of [
      'Check for updates',
      'Update all',
      'selected',
      'Pause',
      'Resume',
      'Discover',
      'Installed',
      'Settings',
      'Loading the app catalog…',
    ]) {
      expect(text).toContain(w);
    }
    // the categories come from the catalog with their counts: none stand there before it is read
    // (the fixed "Smart home" / "Downloaders" chips pointed at categories the catalog does not use)
    expect(document.querySelectorAll('#aps-cats .aps-cat')).toHaveLength(0);
    expect(text).not.toContain('Downloaders');
    expect(document.querySelector('[data-bulk="start"]').textContent).toBe('▶ Start');
  });

  it('says it is checking, and asks before updating everything', async () => {
    initContainersManager();
    let done;
    vi.spyOn(api, 'post').mockImplementation(
      () =>
        new Promise((r) => {
          done = r;
        })
    );
    const check = byId('btn-cw-check-updates');
    check.click();
    expect(check.textContent).toContain('Checking…');
    done({ updates_available_count: 0 });

    byId('btn-cw-update-all').click();
    const [title, msg, , , opts] = showConfirmToast.mock.calls.at(-1);
    expect(title).toBe('Update all containers?');
    expect(msg).toBe(
      'Each app with a new version is backed up first, then updated one after the other. An app that does not come up again goes back to the version before by itself. It shows in Jobs.'
    );
    expect(opts).toMatchObject({ okText: '↑ Update all', cancelText: 'Cancel' });
  });

  it('builds the More menu for a container', () => {
    initContainersManager();
    renderContainersWindowTable([
      { id: 'c1', name: 'web', image: 'nginx', state: 'running', stack: 'site' },
      { id: 'c2', name: 'bare', state: '' },
    ]);
    _setCwUpdatesCacheForTesting({ containers: { web: { has_update: true } } });
    rowButton('more-sheet').click();
    let sheet = showBottomSheet.mock.calls.at(-1)[0];
    const labels = sheet.items.map((i) => i.label);
    expect(labels).toEqual(
      expect.arrayContaining([
        'Settings and details', // its stack's configuration is there, with "Edit configuration"
        'Update to the latest image',
        'Back up app data and settings',
        'Delete “web”',
      ])
    );
    expect(sheet.subtitle).toBe('Running • nginx');

    rowButton('more-sheet', 'bare', 'c2').click();
    sheet = showBottomSheet.mock.calls.at(-1)[0];
    expect(sheet.subtitle).toBe('Unknown • Docker container');
    expect(sheet.items.map((i) => i.label)).not.toContain('Update to the latest image');
  });

  it('asks before updating one container, with its name in bold', () => {
    initContainersManager();
    renderContainersWindowTable([{ id: 'c1', name: 'web', image: 'nginx', state: 'running' }]);
    rowButton('update-single').click();
    const [title, msg, , , opts] = showConfirmToast.mock.calls.at(-1);
    expect(title).toBe('Update “web”?');
    expect(msg).toContain('This pulls the latest image and updates <strong>web</strong> to its newest release.');
    expect(msg).toContain('Volumes, folders and environment settings stay as they are.');
    expect(opts).toMatchObject({ okText: '⬆️ Update now', cancelText: 'Cancel', allowHtml: true });
  });
});
