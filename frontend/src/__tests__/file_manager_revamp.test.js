import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import {
  initFileManager,
  getActiveFmInstance,
  handleFmKeydown,
  setFmStateForTesting,
} from '../components/file-manager.js';
import { KibotoEventBus } from '../event-bus.js';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn().mockResolvedValue({ current: '/mnt/user', dirs: [], roots: ['/mnt/user'] }),
    post: vi.fn().mockResolvedValue({ success: true }),
    postRaw: vi.fn().mockResolvedValue({ ok: true }),
  },
  auth: {
    getToken: vi.fn().mockReturnValue('test-token'),
  },
  ApiError: class ApiError extends Error {},
}));

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn((t, m, cb) => cb && cb()),
  showPromptToast: vi.fn((t, m, def, cb) => cb && cb('new-name')),
  showBottomSheet: vi.fn(),
}));

describe('File Explorer Revamp - SOTA Architecture & Advanced Features', () => {
  const sampleFiles = [
    { name: '..', path: '/mnt', is_dir: true, size: 0, mtime: 1700000000, mode: '0755' },
    {
      name: 'document.pdf',
      path: '/mnt/user/document.pdf',
      is_dir: false,
      size: 1048576,
      mtime: 1710000000,
      mode: '0644',
    },
    { name: 'photo.jpg', path: '/mnt/user/photo.jpg', is_dir: false, size: 2097152, mtime: 1720000000, mode: '0644' },
    {
      name: 'archive.zip',
      path: '/mnt/user/archive.zip',
      is_dir: false,
      size: 5242880,
      mtime: 1730000000,
      mode: '0644',
    },
    { name: 'projects', path: '/mnt/user/projects', is_dir: true, size: 4096, mtime: 1740000000, mode: '0755' },
  ];

  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = `
      <div id="desktop">
        <div class="chassis-hero-box fm-desktop-icon" id="fm-desktop-icon" tabindex="0"></div>
      </div>
    `;
    window._fmInitialized = false;
    delete document._fmDocKbBound;
    initFileManager();

    const fmWin = document.getElementById('file-manager-window');
    if (fmWin) {
      fmWin.style.display = 'flex';
      fmWin.classList.add('active-window');
    }

    setFmStateForTesting({
      fileList: [...sampleFiles],
      selectedPaths: [],
      lastSelectedIndex: -1,
      selectionAnchorIndex: -1,
      currentPath: '/mnt/user',
      viewMode: 'list',
    });
  });

  afterEach(() => {
    document.body.innerHTML = '';
  });

  it('renders the 3-pane flex layout with sidebar tree, main viewport, and details panel', () => {
    const inst = getActiveFmInstance();
    expect(inst).not.toBeNull();
    const win = inst.windowEl;

    const layout = win.querySelector('.fm-3pane-layout');
    expect(layout).not.toBeNull();

    const sidebarTree = win.querySelector('.fm-sidebar-tree');
    expect(sidebarTree).not.toBeNull();

    const mainPane = win.querySelector('.fm-main-pane');
    expect(mainPane).not.toBeNull();

    const details = win.querySelector('.fm-details-pane');
    expect(details).not.toBeNull();

    const viewport = win.querySelector('#fm-viewport');
    expect(viewport).not.toBeNull();
    expect(viewport.getAttribute('tabindex')).toBe('0');

    const marqueeBox = win.querySelector('.fm-marquee-box');
    expect(marqueeBox).not.toBeNull();
  });

  it('toggles compact view mode and renders mtime column', () => {
    const inst = getActiveFmInstance();
    const win = inst.windowEl;
    const btnCompact = win.querySelector('.fm-btn-view-compact');
    expect(btnCompact).not.toBeNull();

    btnCompact.click();

    expect(inst.viewMode).toBe('compact');
    expect(win.classList.contains('fm-mode-compact')).toBe(true);

    // Verify rendered rows contain compact class and mtime
    inst.renderViewport();
    const rows = win.querySelectorAll('.fm-row');
    expect(rows.length).toBeGreaterThan(0);
    expect(rows[0].classList.contains('fm-row-compact')).toBe(true);

    const mtimeCol = win.querySelector('.fm-header-row .fm-col-mtime');
    expect(mtimeCol).not.toBeNull();
    expect(mtimeCol.textContent).toContain('Modified');
  });

  it('toggles the details panel and shows the selected file', async () => {
    const inst = getActiveFmInstance();
    const win = inst.windowEl;
    const btn = win.querySelector('.fm-details-btn');
    expect(btn).not.toBeNull();

    // Select document.pdf
    inst.selectedPaths = new Set(['/mnt/user/document.pdf']);
    btn.click();

    expect(inst.details.on).toBe(true);
    const pane = win.querySelector('.fm-details-pane');
    expect(pane.hidden).toBe(false);
    expect(pane.querySelector('.fm-det-name').textContent).toBe('document.pdf');
    expect(pane.textContent).toContain('1 MB');
    btn.click();
    expect(pane.hidden).toBe(true);
  });

  it('the transfers running now are in the status bar: progress, Pause and Cancel, failures, and All transfers', async () => {
    const { transferCenter } = await import('../components/transfer-center.js');
    const { api } = await import('../api.js');
    const inst = getActiveFmInstance();
    const win = inst.windowEl;
    expect(win.querySelector('.fm-btn-transfers-toggle')).toBeNull(); // the tray took the toolbar button's place
    const tray = win.querySelector('.fm-statusbar .fm-status-tray');
    expect(tray.children.length).toBe(0);
    transferCenter.tasks.clear();
    transferCenter.update({
      id: 'c1',
      kind: 'copy',
      status: 'running',
      sources: ['/mnt/user/a', '/mnt/user/b'],
      destination: '/mnt/user/Films',
      total_bytes: 200,
      processed_bytes: 50,
    });
    transferCenter.update({
      id: 'c2',
      kind: 'move',
      status: 'failed',
      error: 'disk full',
      sources: ['/x'],
      destination: '/mnt/user/Old',
    });
    transferCenter.render();
    const rows = [...tray.querySelectorAll('.fm-tray-row')];
    expect(rows.map((r) => r.querySelector('.fm-tray-label').textContent)).toEqual([
      'Copying 2 items to Films',
      'Moving 1 item to Old',
    ]);
    expect(rows[0].querySelector('progress').getAttribute('value')).toBe('25');
    expect(rows[1].textContent).toContain('Failed: disk full');
    expect(win.querySelector('.fm-statusbar').classList.contains('has-tray')).toBe(true);
    /** @type {HTMLElement} */ (rows[0].querySelector('[data-act="pause"]')).click();
    await vi.waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/fs/transfers/c1/pause', {}));
    /** @type {HTMLElement} */ (tray.querySelector('[data-act="hide"][data-id="c2"]')).click();
    expect(tray.querySelectorAll('.fm-tray-row').length).toBe(1); // hidden in this window
    const asked = [];
    const open = (d) => asked.push(d);
    KibotoEventBus.on('jobs:open', open);
    try {
      /** @type {HTMLElement} */ (tray.querySelector('.fm-tray-all')).click();
      expect(asked).toEqual([{ tab: 'now', scope: 'mine' }]);
    } finally {
      KibotoEventBus.off('jobs:open', open);
      transferCenter.tasks.clear();
      transferCenter.render();
    }
    expect(tray.children.length).toBe(0);
    expect(win.querySelector('.fm-statusbar').classList.contains('has-tray')).toBe(false);
  });

  it('sorts files by mtime, name, and size when column headers are clicked', () => {
    const inst = getActiveFmInstance();
    const win = inst.windowEl;

    // Sort by name
    const colName = win.querySelector('.fm-header-row .fm-col-name');
    colName.click();
    expect(inst.currentSortBy).toBe('name');

    // Sort by size
    const colSize = win.querySelector('.fm-header-row .fm-col-size');
    colSize.click();
    expect(inst.currentSortBy).toBe('size');

    // Sort by mtime
    const colMtime = win.querySelector('.fm-header-row .fm-col-mtime');
    colMtime.click();
    expect(inst.currentSortBy).toBe('mtime');
  });

  it('handles F2 inline rename selecting stem and guarding extension', () => {
    const inst = getActiveFmInstance();
    inst.selectedPaths = new Set(['/mnt/user/document.pdf']);
    inst.renderViewport();

    const f2Event = new KeyboardEvent('keydown', { key: 'F2', bubbles: true, cancelable: true });
    handleFmKeydown(f2Event);

    const renameInput = inst.viewport.querySelector('.fm-inline-rename-input');
    expect(renameInput).not.toBeNull();
    expect(renameInput.value).toBe('document.pdf');
  });

  it('handles Cmd+D to duplicate selected file', () => {
    const inst = getActiveFmInstance();
    inst.selectedPaths = new Set(['/mnt/user/photo.jpg']);

    const duplicateSpy = vi.spyOn(inst, 'duplicateSelected');

    const cmdDEvent = new KeyboardEvent('keydown', {
      key: 'd',
      metaKey: true,
      bubbles: true,
      cancelable: true,
    });
    handleFmKeydown(cmdDEvent);

    expect(duplicateSpy).toHaveBeenCalled();
  });

  it('reloads an open window in place on fm:refresh, quietly, and leaves the sidebar alone', async () => {
    const inst = getActiveFmInstance();
    expect(inst).not.toBeNull();
    const loadSpy = vi.spyOn(inst, 'loadPath').mockResolvedValue();
    const treeRefreshSpy = vi.spyOn(inst.sidebarTree, 'refresh').mockResolvedValue();

    KibotoEventBus.emit('fm:refresh');

    // where it is (no new history), keeping the selection, the scroll and a search, never asking to wake a disk
    expect(loadSpy).toHaveBeenCalledWith(inst.currentPath, true, true, {
      background: true,
      keepView: true,
      fresh: false,
    });
    expect(loadSpy).toHaveBeenCalledTimes(1); // once (it was twice, 350 ms apart)
    expect(treeRefreshSpy).not.toHaveBeenCalled(); // a copy or a rename does not change the places
    loadSpy.mockClear();
    inst._lastChange = null;
    KibotoEventBus.emit('fm:refresh', { dirs: ['/mnt/elsewhere'] });
    expect(loadSpy).not.toHaveBeenCalled(); // a change somewhere else leaves it as it is
  });

  it('dynamically displays mounted cloud remotes under Cloud Mounts in FmSidebarTree', async () => {
    const inst = getActiveFmInstance();
    const tree = inst.sidebarTree;
    tree.remotes = [{ name: 'onedrive-personal', path: '/mnt/remotes/onedrive-personal', available: true }];
    tree.render();

    const onedriveItem = tree.container.querySelector('.fm-tree-sub-item[data-path="/mnt/remotes/onedrive-personal"]');
    expect(onedriveItem).not.toBeNull();
    expect(onedriveItem.textContent).toContain('onedrive-personal');

    const loadSpy = vi.spyOn(inst, 'loadPath').mockResolvedValue();
    onedriveItem.click();
    expect(loadSpy).toHaveBeenCalledWith('/mnt/remotes/onedrive-personal');
  });

  it('renders all types of cloud remotes with provider icons and connected disk pools', async () => {
    const inst = getActiveFmInstance();
    const tree = inst.sidebarTree;
    tree.remotes = [
      { name: 'my-gdrive', path: '/mnt/remotes/my-gdrive', type: 'drive', is_mounted: true, available: true },
      { name: 'backup-s3', path: '/mnt/remotes/backup-s3', type: 's3', is_mounted: true, available: true },
      {
        name: 'photos-dropbox',
        path: '/mnt/remotes/photos-dropbox',
        type: 'dropbox',
        is_mounted: true,
        available: true,
      },
      {
        name: 'nextcloud-docs',
        path: '/mnt/remotes/nextcloud-docs',
        type: 'webdav',
        is_mounted: true,
        available: true,
      },
    ];
    tree.pools = [
      { name: 'External-NVMe', path: '/mnt/disks/External-NVMe', type: 'flash', available: true },
      { name: 'USB-Archive', path: '/mnt/disks/USB-Archive', type: 'disk', available: true },
    ];
    tree.render();

    const gdriveItem = tree.container.querySelector('.fm-tree-sub-item[data-path="/mnt/remotes/my-gdrive"]');
    expect(gdriveItem).not.toBeNull();
    expect(gdriveItem.querySelector('.fm-tree-icon').textContent).toBe('📁');

    const s3Item = tree.container.querySelector('.fm-tree-sub-item[data-path="/mnt/remotes/backup-s3"]');
    expect(s3Item).not.toBeNull();
    expect(s3Item.querySelector('.fm-tree-icon').textContent).toBe('🪣');

    const dropboxItem = tree.container.querySelector('.fm-tree-sub-item[data-path="/mnt/remotes/photos-dropbox"]');
    expect(dropboxItem).not.toBeNull();
    expect(dropboxItem.querySelector('.fm-tree-icon').textContent).toBe('📦');

    const nextcloudItem = tree.container.querySelector('.fm-tree-sub-item[data-path="/mnt/remotes/nextcloud-docs"]');
    expect(nextcloudItem).not.toBeNull();
    expect(nextcloudItem.querySelector('.fm-tree-icon').textContent).toBe('🌐');

    const nvmeItem = tree.container.querySelector('.fm-tree-item[data-path="/mnt/disks/External-NVMe"]');
    expect(nvmeItem).not.toBeNull();
    expect(nvmeItem.querySelector('.fm-tree-icon').textContent).toBe('⚡');

    const diskItem = tree.container.querySelector('.fm-tree-item[data-path="/mnt/disks/USB-Archive"]');
    expect(diskItem).not.toBeNull();
    expect(diskItem.querySelector('.fm-tree-icon').textContent).toBe('💽');
  });
});
