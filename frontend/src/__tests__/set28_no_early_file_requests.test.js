import { describe, it, expect, vi, afterEach } from 'vitest';

describe('Files asks nothing before it opens (SET-28, Files 5)', () => {
  afterEach(() => vi.restoreAllMocks());

  it('the sidebar draws at start-up without asking; opening reads the roots and the favourites', async () => {
    vi.resetModules(); // the favourites are kept in the module once read
    const { api } = await import('../api.js');
    const { FmSidebarTree } = await import('../components/file-manager-helpers.js');
    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValue(
        /** @type {any} */ ({ ok: true, json: async () => ({ roots: [{ path: '/mnt/user', name: 'user' }] }) })
      );
    const get = vi.spyOn(api, 'get').mockResolvedValue({ favorites: [] });
    document.body.innerHTML = '<div id="tree"></div>';
    const fm = { currentPath: '/mnt/user', windowEl: document.body };
    const tree = new FmSidebarTree(fm, document.getElementById('tree'));
    await Promise.resolve();
    expect(fetchSpy).not.toHaveBeenCalled();
    expect(get).not.toHaveBeenCalled();
    await tree.refresh();
    expect(get.mock.calls.map((c) => c[0])).toContain('/api/fs/roots');
    expect(get.mock.calls.map((c) => c[0])).toContain('/api/fs/favorites');
    tree.destroy?.();
  });

  it('a mount that came or went reads the roots again, past the short cache', async () => {
    vi.resetModules();
    const { api } = await import('../api.js');
    const { KibotoEventBus } = await import('../event-bus.js');
    const { FmSidebarTree } = await import('../components/file-manager-helpers.js');
    let roots = [{ path: '/mnt/user', name: 'user' }];
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation(
      async () =>
        /** @type {any} */ (
          new Response(JSON.stringify({ roots, favorites: [], labels: {} }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          })
        )
    );
    document.body.innerHTML = '<div id="tree"></div>';
    const tree = new FmSidebarTree(
      { currentPath: '/mnt/user', windowEl: document.body },
      document.getElementById('tree')
    );
    await tree.refresh();
    expect(tree.roots).toHaveLength(1);
    roots = [...roots, { path: '/mnt/remotes/nas2', name: 'nas2' }];
    await tree.refresh(); // within 15 s: the cached roots
    expect(tree.roots).toHaveLength(1);
    await KibotoEventBus.emit('storage:mount_changed', { name: 'nas2', action: 'mount' });
    await vi.waitFor(() => expect(tree.roots).toHaveLength(2));
    expect(fetchSpy.mock.calls.filter(([u]) => String(u).includes('/api/fs/roots'))).toHaveLength(2);
    tree.destroy?.();
  });

  it('an announcement that Files opened does not open it a second time', async () => {
    vi.resetModules();
    const { api } = await import('../api.js');
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      /** @type {any} */ ({ ok: true, json: async () => ({ roots: [] }) })
    );
    vi.spyOn(api, 'get').mockResolvedValue({ entries: [], favorites: [] });
    const { KibotoEventBus } = await import('../event-bus.js');
    const fmMod = await import('../components/file-manager.js');
    document.body.innerHTML =
      '<div id="fm-desktop-icon"></div><div id="file-manager-window" style="display:none"><div class="fm-sidebar-tree"></div></div>';
    const heard = vi.fn();
    KibotoEventBus.on('window:open', heard);
    fmMod.openFileManager('/mnt/user'); // builds the window and opens it
    const inst = /** @type {any} */ (window).getActiveFmInstance();
    const open = vi.spyOn(inst, 'open');
    /** @type {HTMLElement} */ (document.getElementById('fm-desktop-icon')).click(); // the desktop icon opens it once and says so
    expect(open).toHaveBeenCalledTimes(1);
    expect(heard.mock.calls.some(([d]) => d && d.id === 'file-manager-window' && d.opened === true)).toBe(true); // handlers get (detail, event)
    open.mockClear();
    KibotoEventBus.emit('window:open', { id: 'file-manager-window', opened: true }); // as openFileManager announces it
    expect(open).not.toHaveBeenCalled();
    KibotoEventBus.emit('window:open', { id: 'file-manager-window' }); // someone else asking for it
    expect(open).toHaveBeenCalledTimes(1);
  });
});
