import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn(async () => ({})), invalidateCache: vi.fn() },
}));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn() }));
const { api } = await import('../api.js');
const toast = await import('../toast.js');
const { KibotoEventBus } = await import('../event-bus.js');
const cloud = await import('../components/fm-cloud.js');
const { transferCenter } = await import('../components/transfer-center.js');

const shared = { name: 'photos', owner: '', path: '/mnt/remotes/photos', type: 'drive', state: 'connected' };

describe('ADR 0021: cloud folders in the File Explorer', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
  });

  it('knows who manages files', () => {
    expect(cloud.isFilesAdmin({ scopes: ['storage:admin'] })).toBe(true);
    expect(cloud.isFilesAdmin({ scopes: ['shares:manage'] })).toBe(true);
    expect(cloud.isFilesAdmin({ scopes: ['shares:read'] })).toBe(false);
    expect(cloud.isFilesAdmin(null)).toBe(false);
  });

  it('lists cloud folders with their state, and the share button only for admins on shared ones', () => {
    const mine = { ...shared, name: 'my-drive', owner: 'sam', path: '/mnt/remotes/people/sam/my-drive', crypt: true };
    const far = { ...shared, name: 'far', path: '/mnt/remotes/far', state: 'unreachable', error: 'timeout', type: 'x' };
    const html = cloud.cloudItemsHtml([shared, mine, far], '/mnt/remotes/photos/2024', true);
    const box = document.createElement('div');
    box.innerHTML = html;
    const rows = box.querySelectorAll('[data-cloud-name]');
    expect(rows).toHaveLength(3);
    expect(rows[0].classList.contains('active')).toBe(true);
    expect(rows[0].querySelector('[data-cloud-share]')).not.toBeNull();
    expect(rows[1].querySelector('[data-cloud-share]')).toBeNull();
    expect(rows[1].title).toContain('Your own account');
    expect(rows[1].title).toContain('encrypted');
    expect(rows[2].classList.contains('is-missing')).toBe(true);
    expect(rows[2].title).toContain("Can't reach it");
    expect(rows[2].title).toContain('timeout');
    expect(box.querySelector('[data-cloud-connect]').textContent).toContain('Add a cloud account or computer');
    expect(cloud.cloudItemsHtml([shared], '/x', false)).not.toContain('data-cloud-share');
    expect(cloud.cloudItemsHtml(null, '/x')).toContain('data-cloud-connect');
    expect(cloud._test.stateWord('on_open')).toBe('Connects when opened');
    expect(cloud._test.stateWord('connected')).toBe('Connected');
  });

  it('opens a connected folder at once and connects the others first', async () => {
    const fm = { loadPath: vi.fn(() => 'ok') };
    const el = document.createElement('div');
    Object.assign(el.dataset, { cloudName: 'photos', path: '/mnt/remotes/photos', cloudState: 'connected' });
    await cloud.openCloudItem(fm, el);
    expect(api.post).not.toHaveBeenCalled();
    expect(fm.loadPath).toHaveBeenCalledWith('/mnt/remotes/photos');

    el.dataset.cloudState = 'on_open';
    el.dataset.cloudOwner = 'sam';
    api.post.mockResolvedValue({ path: '/mnt/remotes/people/sam/photos' });
    await cloud.openCloudItem(fm, el);
    expect(api.post).toHaveBeenCalledWith('/api/cloud/folders/open', { name: 'photos', owner: 'sam' });
    expect(el.dataset.cloudState).toBe('connected');
    expect(fm.loadPath).toHaveBeenLastCalledWith('/mnt/remotes/people/sam/photos');

    el.dataset.cloudState = 'unreachable';
    api.post.mockRejectedValue(new Error(''));
    expect(await cloud.openCloudItem(fm, el)).toBeNull();
    expect(toast.showToast).toHaveBeenLastCalledWith(expect.stringContaining("Can't reach photos"), 'error');
  });

  it("says where deletes go: the provider's bin, or gone for good", () => {
    expect(cloud.cloudDeleteText({ bin: 'provider', provider: 'Google Drive' }, 2)).toBe(
      "2 items go to Google Drive's own bin, not Kiboto's Recycle Bin."
    );
    expect(cloud.cloudDeleteText({ bin: 'none', name: 'backup' }, 1)).toBe(
      '1 item is deleted for good: backup has no bin.'
    );
    expect(cloud.cloudDeleteText(null, 3)).toContain('deleted for good');
  });

  it('lets an admin choose who may open a shared folder', async () => {
    api.get.mockResolvedValue({
      name: 'photos',
      access: { users: { ana: 'write' }, groups: { family: 'read' }, default: 'none' },
      auto_mount: false,
      read_only: true,
      people: [
        { username: 'ana', role_id: 'user' },
        { username: 'ben', role_id: 'kid' },
        { username: 'root', role_id: 'superadmin' },
      ],
      groups: ['family'],
    });
    const d = await cloud.openCloudAccess('photos');
    expect(d.el.querySelector('[data-cloud-user="root"]')).toBeNull();
    expect(d.el.querySelector('[data-cloud-user="ana"]').value).toBe('write');
    expect(d.el.querySelector('[data-cloud-auto]').checked).toBe(false);
    d.el.querySelector('[data-cloud-user="ben"]').value = 'read';
    d.el.querySelector('[data-cloud-auto]').checked = true;
    expect(cloud.collectAccess(d.el)).toEqual({
      users: { ana: 'write', ben: 'read' },
      groups: { family: 'read' },
      default: 'none',
    });
    api.put.mockResolvedValueOnce({}).mockRejectedValueOnce(new Error('nope'));
    d.el.querySelector('[data-cloud-save]').click();
    await vi.waitFor(() => expect(document.getElementById('cloud-access-modal')).toBeNull());
    expect(api.put).toHaveBeenCalledWith('/api/cloud/folders/photos/access', {
      access: { users: { ana: 'write', ben: 'read' }, groups: { family: 'read' }, default: 'none' },
      auto_mount: true,
      read_only: true,
    });
    expect(document.getElementById('cloud-access-modal')).toBeNull();
    // a failed save keeps the dialog open
    const again = await cloud.openCloudAccess('photos');
    again.el.querySelector('[data-cloud-save]').click();
    await vi.waitFor(() => expect(toast.showToast).toHaveBeenLastCalledWith('nope', 'error'));
    expect(toast.showToast).toHaveBeenLastCalledWith('nope', 'error');
    expect(document.getElementById('cloud-access-modal')).not.toBeNull();
    again.el.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    expect(document.getElementById('cloud-access-modal')).toBeNull();

    api.get.mockRejectedValue(new Error('no access'));
    expect(await cloud.openCloudAccess('photos')).toBeNull();
  });

  it('connects a WebDAV or SFTP account of your own from the fields', async () => {
    const el = document.createElement('div');
    el.innerHTML =
      '<input data-cloud-host value=" https://dav.example " /><input data-cloud-user-input value="me" /><input data-cloud-pass value="pw" />';
    expect(await cloud.mineParameters(el, 'webdav')).toEqual({
      url: 'https://dav.example',
      vendor: 'other',
      user: 'me',
      pass: 'pw',
    });
    expect(await cloud.mineParameters(el, 'sftp')).toEqual({ host: 'https://dav.example', user: 'me', pass: 'pw' });
  });

  it('signs in with the provider and waits for the token, or takes a pasted address', async () => {
    const el = document.createElement('div');
    el.innerHTML = '<div data-cloud-paste hidden></div><input data-cloud-redirect value="" />';
    document.body.append(el); // the dialog is open while it waits
    const open = vi.spyOn(window, 'open').mockImplementation(() => null);
    api.post.mockResolvedValueOnce({ session_id: 's 1', auth_url: 'https://auth.example/x' });
    api.get.mockResolvedValueOnce({}).mockResolvedValueOnce({ token: 'tok', drive_id: 'd1', drive_type: 'personal' });
    const wait = vi.fn(async () => {});
    const params = await cloud.mineParameters(el, 'onedrive', { wait });
    expect(params).toEqual({ token: 'tok', drive_id: 'd1', drive_type: 'personal' });
    expect(open).toHaveBeenCalledWith('https://auth.example/x', '_blank');
    expect(api.get).toHaveBeenCalledWith('/api/cloud/mine/oauth/status/s%201');
    expect(el.querySelector('[data-cloud-paste]').hidden).toBe(false);
    expect(wait).toHaveBeenCalledTimes(1);

    el.querySelector('[data-cloud-redirect]').value = 'http://127.0.0.1:53682/?code=c';
    api.post.mockResolvedValueOnce({ session_id: 's2' }).mockResolvedValueOnce({ token: 'tok2' });
    expect(await cloud.mineParameters(el, 'drive', { wait })).toEqual({ token: 'tok2' });
    expect(api.post).toHaveBeenLastCalledWith('/api/cloud/mine/oauth/exchange', {
      session_id: 's2',
      redirect_url: 'http://127.0.0.1:53682/?code=c',
    });

    api.post.mockResolvedValueOnce({ session_id: 's3' }).mockResolvedValueOnce({ error: 'denied' });
    await expect(cloud._test.oauthToken(el, 'box', { wait })).rejects.toThrow('denied');
    el.querySelector('[data-cloud-redirect]').value = '';
    api.post.mockResolvedValueOnce({ session_id: 's4' });
    api.get.mockResolvedValue({});
    await expect(cloud._test.oauthToken(el, 'box', { wait, tries: 2 })).rejects.toThrow('took too long');
    expect(api.delete).toHaveBeenLastCalledWith('/api/cloud/mine/oauth/s4'); // the NAS stops waiting too
    open.mockRestore();
  });

  it('shows the sign-in page as a link, and stops waiting and connects nothing once the dialog closes', async () => {
    api.get.mockImplementation(async (url) =>
      url === '/api/cloud/folders' ? { can_connect_own: true, is_admin: false } : {}
    );
    const open = vi.spyOn(window, 'open').mockImplementation(() => null); // a browser that blocks the tab
    let reply;
    api.post.mockImplementation((url) =>
      url === '/api/cloud/mine/oauth/start'
        ? Promise.resolve({ session_id: 's9', auth_url: 'https://auth.example/s9' })
        : new Promise((r) => {
            reply = r;
          })
    );
    const d = await cloud.openCloudConnect();
    const go = d.el.querySelector('[data-cloud-mine]');
    go.click();
    await vi.waitFor(() =>
      expect(d.el.querySelector('[data-cloud-auth]').getAttribute('href')).toBe('https://auth.example/s9')
    );
    expect(go.disabled).toBe(true); // a second press starts no second sign-in
    go.click();
    expect(api.post.mock.calls.filter(([u]) => u === '/api/cloud/mine/oauth/start')).toHaveLength(1);
    d.close();
    await vi.waitFor(() => expect(api.delete).toHaveBeenCalledWith('/api/cloud/mine/oauth/s9'));
    expect(api.post).not.toHaveBeenCalledWith('/api/cloud/mine', expect.anything());
    expect(toast.showToast).not.toHaveBeenCalledWith(expect.anything(), 'error');
    expect(reply).toBeUndefined();
    open.mockRestore();
  });

  it('keeps Tab inside a cloud dialog and gives focus back when it closes', async () => {
    document.body.innerHTML = '<button id="opener">open</button>';
    const opener = document.getElementById('opener');
    opener.focus();
    const d = cloud._test.dialog('cloud-x', 'Title', '<button id="only">ok</button>');
    const buttons = [...d.el.querySelectorAll('button')];
    buttons.at(-1).focus();
    const tab = new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true });
    buttons.at(-1).dispatchEvent(tab);
    expect(tab.defaultPrevented).toBe(true);
    expect(document.activeElement).toBe(buttons[0]);
    d.el.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(document.getElementById('cloud-x')).toBeNull();
    expect(document.activeElement).toBe(opener);
  });

  it('puts the share button beside the folder name, not inside a button', () => {
    const box = document.createElement('div');
    box.innerHTML = cloud.cloudItemsHtml([shared], '/mnt/remotes/photos', true);
    const share = box.querySelector('[data-cloud-share]');
    expect(share.closest('[role="button"]')).toBeNull();
    const name = box.querySelector('[data-cloud-name] [role="button"]');
    expect(name.textContent).toBe('photos');
    expect(name.getAttribute('aria-current')).toBe('true');
  });

  it('shows the computers that answered', () => {
    expect(cloud._test.foundHtml([])).toContain('No computers answered');
    const html = cloud._test.foundHtml([
      { name: 'nas2', host: 'nas2', address: '192.168.1.9', services: ['nfs', 'smb'] },
    ]);
    expect(html).toContain('data-cloud-pick="nas2"');
    expect(html).toContain('NFS, SMB');
  });

  it('a person who may not connect an account is told so', async () => {
    api.get.mockResolvedValue({ can_connect_own: false, is_admin: false });
    const d = await cloud.openCloudConnect();
    expect(d.el.textContent).toContain("hasn't allowed you");
    expect(d.el.querySelector('[data-cloud-look]')).toBeNull();
    d.el.querySelector('[data-cloud-close]').click();
    expect(document.getElementById('cloud-connect-modal')).toBeNull();
    api.get.mockRejectedValue(new Error('down'));
    expect(await cloud.openCloudConnect()).toBeNull();
    expect(toast.showToast).toHaveBeenLastCalledWith('down', 'error');
  });

  it('connects an account of your own', async () => {
    api.get.mockResolvedValue({ can_connect_own: true, is_admin: false });
    const emitted = vi.fn();
    KibotoEventBus.on('storage:mount_changed', emitted);
    const d = await cloud.openCloudConnect();
    const type = d.el.querySelector('[data-cloud-type]');
    expect(d.el.querySelector('[data-cloud-fields]').hidden).toBe(true);
    type.value = 'sftp';
    type.dispatchEvent(new Event('change'));
    expect(d.el.querySelector('[data-cloud-fields]').hidden).toBe(false);
    d.el.querySelector('[data-cloud-host]').value = '192.168.1.5';
    api.post.mockRejectedValueOnce(new Error('bad name')).mockResolvedValueOnce({});
    d.el.querySelector('[data-cloud-mine]').click();
    await vi.waitFor(() => expect(toast.showToast).toHaveBeenLastCalledWith('bad name', 'error'));
    expect(toast.showToast).toHaveBeenLastCalledWith('bad name', 'error');
    d.el.querySelector('[data-cloud-mine]').click();
    await vi.waitFor(() => expect(document.getElementById('cloud-connect-modal')).toBeNull());
    expect(api.post).toHaveBeenLastCalledWith('/api/cloud/mine', {
      name: 'my-cloud',
      type: 'sftp',
      parameters: { host: '192.168.1.5', user: '', pass: '' },
    });
    expect(emitted.mock.calls[0][0]).toEqual({ name: 'my-cloud', action: 'create' });
    expect(document.getElementById('cloud-connect-modal')).toBeNull();
  });

  it('lets an admin look for computers, add an NFS folder and allow kids', async () => {
    api.get.mockImplementation(async (url) => {
      if (url === '/api/cloud/folders') return { can_connect_own: true, is_admin: true, nfs_available: true };
      if (url === '/api/cloud/kids')
        return {
          kids: [
            { username: 'ben', allowed: false },
            { username: 'cy', allowed: true },
          ],
        };
      if (url.startsWith('/api/cloud/servers/exports')) return { exports: ['/srv/media'] };
      return {};
    });
    api.post.mockImplementation(async (url) => {
      if (url === '/api/cloud/discover')
        return { machines: [{ name: 'nas2', host: 'nas2', address: '192.168.1.9', services: ['nfs'] }] };
      return {};
    });
    const d = await cloud.openCloudConnect();
    const kids = d.el.querySelectorAll('[data-cloud-kid]');
    expect(kids).toHaveLength(2);
    kids[0].checked = true;
    kids[0].dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(toast.showToast).toHaveBeenCalledWith('Saved.', 'success'));
    expect(api.put).toHaveBeenCalledWith('/api/cloud/kids', { allowed: ['ben', 'cy'] });

    d.el.querySelector('[data-cloud-look]').click();
    await vi.waitFor(() => expect(d.el.querySelector('[data-cloud-pick]')).not.toBeNull());
    const pick = d.el.querySelector('[data-cloud-pick]');
    expect(pick).not.toBeNull();
    pick.click();
    await vi.waitFor(() => expect(d.el.querySelector('#cloud-exports').innerHTML).toContain('/srv/media'));
    expect(d.el.querySelector('[data-cloud-server]').value).toBe('nas2');
    expect(api.get).toHaveBeenCalledWith('/api/cloud/servers/exports?server=nas2');
    expect(d.el.querySelector('#cloud-exports').innerHTML).toContain('/srv/media');

    d.el.querySelector('[data-cloud-export]').value = '/srv/media';
    d.el.querySelector('[data-cloud-server-name]').value = 'media';
    d.el.querySelector('[data-cloud-ro]').checked = true;
    d.el.querySelector('[data-cloud-add-server]').click();
    await vi.waitFor(() => expect(document.getElementById('cloud-connect-modal')).toBeNull());
    expect(api.post).toHaveBeenCalledWith('/api/cloud/servers', {
      name: 'media',
      server: 'nas2',
      export: '/srv/media',
      read_only: true,
    });
    expect(document.getElementById('cloud-connect-modal')).toBeNull();
  });

  it('an admin with no kids, a failed search and a failed exports list', async () => {
    api.get.mockImplementation(async (url) => {
      if (url === '/api/cloud/folders') return { can_connect_own: true, is_admin: true, nfs_available: true };
      if (url === '/api/cloud/kids') throw new Error('x');
      throw new Error('no exports');
    });
    api.post.mockRejectedValue(new Error('no network'));
    api.put.mockRejectedValue(new Error('no'));
    const d = await cloud.openCloudConnect();
    expect(d.el.textContent).toContain('There are no kids');
    d.el.querySelector('[data-cloud-look]').click();
    await vi.waitFor(() => expect(d.el.querySelector('[data-cloud-found]').textContent).toContain('no network'));
    expect(d.el.querySelector('[data-cloud-found]').textContent).toContain('no network');
    const server = d.el.querySelector('[data-cloud-server]');
    server.value = 'nas3';
    server.dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(api.get).toHaveBeenCalledWith('/api/cloud/servers/exports?server=nas3'));
    expect(d.el.querySelector('#cloud-exports').innerHTML).toBe('');
    d.el.querySelector('[data-cloud-add-server]').click();
    await vi.waitFor(() => expect(toast.showToast).toHaveBeenLastCalledWith('no network', 'error'));
    expect(toast.showToast).toHaveBeenLastCalledWith('no network', 'error');
  });
});

describe('ADR 0021: files leaving an encrypted folder', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    transferCenter.tasks.clear();
    transferCenter.watch.clear();
    transferCenter.host = null;
  });

  it('asks first, then sends the copy again with the answer', async () => {
    const asked = Object.assign(new Error('Photos are encrypted here.'), { error: 'leaves_encryption' });
    api.post
      .mockRejectedValueOnce(asked)
      .mockResolvedValueOnce({ task_id: 't9', task: { id: 't9', status: 'completed' } });
    expect(
      await transferCenter.startTransfer({ sources: ['/mnt/user/Vault/a'], destinationDir: '/mnt/remotes/p' })
    ).toBeNull();
    expect(toast.showConfirmToast).toHaveBeenCalledWith(
      'Leave the encrypted folder?',
      'Photos are encrypted here.',
      expect.any(Function),
      null,
      expect.objectContaining({ okText: 'Copy anyway', destructive: true })
    );
    await toast.showConfirmToast.mock.calls[0][2]();
    expect(api.post).toHaveBeenLastCalledWith(
      '/api/fs/transfer/async',
      expect.objectContaining({ leave_encryption_ok: true, sources: ['/mnt/user/Vault/a'] })
    );
  });
});
