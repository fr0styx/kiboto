// The first setup on Kiboto OS: empty drives are offered for a pool, and the name becomes the address.
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(async (_u, b) => ({ address: `${b.name}.local` })) },
  auth: { setToken: vi.fn(), whileSigningInAgain: (work) => work() },
}));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));
vi.mock('../components/restore-box.js', () => ({ openRestoreBox: vi.fn() }));
vi.mock('../components/pool-copy-card.js', () => ({ lookWhenShown: vi.fn() }));

const order = vi.hoisted(() => []);
vi.mock('../management-dom.js', () => ({
  onManagementDom: vi.fn(),
  ensureManagementDom: vi.fn(async () => void order.push('markup')),
}));
vi.mock('../components/chassis-visualizer.js', () => ({
  openCreateStoragePoolModal: vi.fn(async (made) => {
    order.push('dialog');
    openCreate.made = made;
  }),
}));
vi.mock('../styles/management-lazy.css', () => (order.push('styles'), { default: '' }));
const openCreate = vi.hoisted(() => ({ made: null }));

import { api } from '../api.js';
import { signIn } from './helpers/signed-in.js';
import { showToast } from '../toast.js';
import { initSetupWizard, loadStorageStep, openSetupWizard, saveSetupExtras } from '../components/setup-wizard.js';
import {
  addressLine,
  giveNetworkName,
  nameToGive,
  networkNameFrom,
  sayAddress,
  setNetworkName,
  wireAddressLine,
} from '../components/setup-network-name.js';

const pool = {
  id: 'main',
  name: 'main',
  pool_type: 'data',
  status: 'HEALTHY',
  mountpoint: '/mnt/main',
  share_eligible: true,
  free_bytes: 100,
  locked: false,
  read_only: false,
};
const systemDisk = { ...pool, id: 'system_flash', name: 'System disk (NVMe)', pool_type: 'os_boot' };
const platform = {
  platform: 'linux',
  capabilities: { is_observer_mode: false, can_manage_shares: true, can_create_pools: true },
};
const storage = { system_disk_kept_free: true, pools: [pool] };
const answers = (pools, host = platform) => {
  api.get.mockImplementation(async (url) =>
    url === '/api/storage/platform' ? host : url === '/api/storage/pools' ? pools : {}
  );
};
const $ = (id) => document.getElementById(id);

beforeEach(() => {
  vi.clearAllMocks();
  signIn();
  setNetworkName(null);
  document.body.innerHTML = `<div id="setup-storage-info"></div><button id="setup-make-pool" hidden></button>
    <button id="setup-storage-retry" hidden></button><button id="setup-share-retry" hidden></button>
    <div id="setup-share-host" hidden></div>
    <div id="setup-share-form"><input type="checkbox" id="setup-share-create" checked><input id="setup-share-name" value="Family"></div>
    <input id="setup-server-name"><div id="setup-server-address" hidden></div>`;
});

describe('the storage step', () => {
  it('never saves a share based on visible markup alone', async () => {
    await saveSetupExtras();
    expect(api.post).not.toHaveBeenCalled();
  });

  it('requires both the platform capability and permission, even after a successful check', async () => {
    for (const host of [
      {},
      { capabilities: { is_observer_mode: false } },
      { ...platform, capabilities: { ...platform.capabilities, can_manage_shares: false } },
      { ...platform, capabilities: { ...platform.capabilities, is_observer_mode: true } },
    ]) {
      answers(storage, host);
      await loadStorageStep();
      expect($('setup-share-form').hidden).toBe(true);
      await saveSetupExtras();
    }
    answers(storage);
    await loadStorageStep();
    expect($('setup-share-form').hidden).toBe(false);
    signIn({ scopes: ['system:view'] });
    await saveSetupExtras();
    await loadStorageStep();
    expect($('setup-share-form').hidden).toBe(true);
    expect(api.post).not.toHaveBeenCalled();
  });

  it('refuses missing, unusable and unconfirmed storage', async () => {
    for (const pools of [
      {},
      { pools: [systemDisk] },
      { ...storage, pools: [] },
      ...[
        { status: 'MISSING' },
        { status: 'OFFLINE' },
        { locked: true },
        { read_only: true },
        { mountpoint: null },
        { share_eligible: undefined },
        { share_eligible: false },
        { free_bytes: 0 },
      ].map((extra) => ({ ...storage, pools: [{ ...pool, ...extra }] })),
    ]) {
      answers(pools);
      await loadStorageStep();
      expect($('setup-share-form').hidden).toBe(true);
      expect($('setup-storage-info').textContent).not.toContain('Storage ready');
      await saveSetupExtras();
    }
    expect(api.post).not.toHaveBeenCalled();
  });

  it('revokes readiness immediately, offers retry on either failure and ignores superseded results', async () => {
    answers(storage);
    await loadStorageStep();
    let finish;
    const pending = new Promise((resolve) => {
      finish = resolve;
    });
    answers(pending);
    const old = loadStorageStep();
    expect($('setup-share-form').hidden).toBe(true);
    await saveSetupExtras();
    expect(api.post).not.toHaveBeenCalled();
    for (const failed of ['/api/storage/pools', '/api/storage/platform']) {
      api.get.mockImplementation(async (url) => {
        if (url === failed) throw new Error('offline');
        return url === '/api/storage/platform' ? platform : storage;
      });
      await loadStorageStep();
      expect($('setup-make-pool').hidden).toBe(true);
      expect($('setup-share-retry').hidden).toBe(false);
      expect($('setup-storage-retry').hidden).toBe(false);
      expect($('setup-storage-info').textContent).toContain('could not be read');
    }
    finish(storage);
    await old;
    expect($('setup-share-form').hidden).toBe(true);
    answers(storage);
    $('setup-share-retry').click();
    await vi.waitFor(() => expect($('setup-share-form').hidden).toBe(false));
    expect($('setup-share-retry').hidden).toBe(true);
  });

  it('skips an unmounted array with a display path and uses only a confirmed share destination', async () => {
    const array = {
      ...pool,
      id: 'md0',
      name: 'Array',
      pool_type: 'md_raid1',
      mountpoint: '/md0',
      share_eligible: false,
    };
    answers({ ...storage, pools: [array] });
    await loadStorageStep();
    await saveSetupExtras();
    expect(api.post).not.toHaveBeenCalled();
    expect($('setup-share-form').hidden).toBe(true);

    answers({ ...storage, pools: [array, pool] });
    await loadStorageStep();
    await saveSetupExtras();
    expect($('setup-storage-info').textContent).toBe('Storage ready: main.');
    expect(api.post).toHaveBeenCalledExactlyOnceWith('/api/storage/shares', {
      name: 'Family',
      path: '/mnt/main/Family',
      security: 'private',
    });
  });

  it('targets the usable pool explicitly when an older mounted pool is full or read-only', async () => {
    const older = { ...pool, id: 'older', mountpoint: '/mnt/older' };
    answers({ ...storage, pools: [{ ...older, read_only: true }, { ...older, free_bytes: 0 }, pool] });
    await loadStorageStep();
    expect($('setup-storage-info').textContent).toBe('Storage ready: main.');
    await saveSetupExtras();
    expect(api.post).toHaveBeenCalledWith('/api/storage/shares', {
      name: 'Family',
      path: '/mnt/main/Family',
      security: 'private',
    });
    $('setup-share-name').value = '../other';
    await saveSetupExtras();
    expect(api.post).toHaveBeenCalledTimes(1);
  });

  it('does not call the system disk ready storage, and offers to make a pool', async () => {
    answers({ system_disk_kept_free: true, pools: [systemDisk] });
    await loadStorageStep();
    expect($('setup-storage-info').textContent).not.toContain('System disk (NVMe)');
    expect($('setup-storage-info').textContent).toContain('No storage pool yet');
    expect($('setup-make-pool').hidden).toBe(false);
    expect($('setup-share-form').hidden).toBe(true);
    expect($('setup-share-host').hidden).toBe(false);
    await saveSetupExtras();
    expect(api.post).not.toHaveBeenCalledWith('/api/storage/shares', expect.anything());
  });

  it('says the pool once it is made, and lets the folder be made', async () => {
    answers({ system_disk_kept_free: true, pools: [pool] });
    await loadStorageStep();
    expect($('setup-storage-info').textContent).toBe('Storage ready: main.');
    expect($('setup-make-pool').hidden).toBe(true);
    expect($('setup-share-form').hidden).toBe(false);
  });

  it('brings the pool dialog into the page before it opens it, and reads the pools again after', async () => {
    order.length = 0;
    answers({ system_disk_kept_free: true, pools: [systemDisk] });
    await loadStorageStep();
    $('setup-make-pool').click();
    await vi.waitFor(() => expect(order).toContain('dialog'));
    // the dialog is Settings' own, not loaded in a first setup; without its styles the drives' boxes run together
    expect([...order].sort()).toEqual(['dialog', 'markup', 'styles']);
    expect(order.at(-1)).toBe('dialog');
    answers({ system_disk_kept_free: true, pools: [systemDisk, pool] });
    await openCreate.made();
    expect($('setup-storage-info').textContent).toBe('Storage ready: main.');
  });

  it('leaves a system whose disk is used for folders as it was', async () => {
    answers({ system_disk_kept_free: false, pools: [systemDisk] });
    await loadStorageStep();
    expect($('setup-storage-info').textContent).toBe('Storage ready: System disk (NVMe).');
    expect($('setup-share-form').hidden).toBe(false);
  });
});

describe('the name becomes the address', () => {
  it('makes a network name from what people write', () => {
    expect(networkNameFrom('Beach House', 'en')).toBe('beach-house');
    expect(networkNameFrom("Sam's NAS!", 'en')).toBe('sams-nas');
    expect(networkNameFrom('Müllers Büro', 'de')).toBe('muellers-buero');
    expect(networkNameFrom('Café Straße', 'fr')).toBe('cafe-strasse');
    expect(networkNameFrom('  --  ', 'en')).toBe('');
    expect(networkNameFrom('家庭服务器', 'zh')).toBe('');
    expect(networkNameFrom('localhost', 'en')).toBe('');
    expect(networkNameFrom('x'.repeat(62) + ' yz', 'en')).toBe('x'.repeat(62));
  });

  it('shows it under the field while the name is typed', () => {
    setNetworkName({ address: 'kiboto.local', free: true });
    wireAddressLine(() => true);
    $('setup-server-name').value = 'Beach House';
    $('setup-server-name').dispatchEvent(new Event('input'));
    expect($('setup-server-address').hidden).toBe(false);
    expect($('setup-server-address').textContent).toContain('beach-house.local');
    expect($('setup-server-address').textContent).toContain('kiboto.local keeps working');
    expect(addressLine('家', true)).toContain('stays at kiboto.local');
    expect(addressLine('', true)).toContain('kiboto.local');
  });

  it('says nothing where the host decides the address', () => {
    setNetworkName(undefined);
    wireAddressLine(() => true);
    sayAddress();
    expect($('setup-server-address').hidden).toBe(true);
    expect(nameToGive('Beach House', true)).toBe('');
  });

  /** What the name service answers once it asked the network about each name. */
  const settled = (more = {}) => ({
    enabled: true,
    running: true,
    checked: true,
    error: '',
    name: 'attic',
    address: 'attic.local',
    also_answers: ['kiboto'],
    ...more,
  });
  const give = async (answer) => {
    setNetworkName({ address: 'kiboto.local', name: 'kiboto', free: true });
    api.put.mockImplementation(async () => {
      if (answer instanceof Error) throw answer;
      return answer;
    });
    const address = await giveNetworkName('Attic', true);
    return [address, ...(showToast.mock.lastCall || [])];
  };

  it('gives a new machine its name, and says the address it really got', async () => {
    expect(await give(settled())).toEqual(['attic.local', 'This Kiboto is now at attic.local.', 'success']);
    expect(api.put).toHaveBeenCalledWith('/api/network/nas-name', { name: 'attic', first: true });
    expect(await give(settled({ address: 'attic-2.local', also_answers: [] }))).toEqual([
      'attic-2.local',
      'Another device here has attic.local, so this Kiboto is now at attic-2.local. kiboto.local does not open this Kiboto.',
      'success',
    ]);
  });

  it('is not green when nothing answers to the name yet, and promises nothing of the old address', async () => {
    for (const more of [
      { error: 'The name service could not be started.', running: false },
      { running: false },
      { checked: false },
    ]) {
      const [address, text, kind] = await give(settled(more));
      expect([address, kind]).toEqual(['', 'warning']);
      expect(text).toContain('The name is saved, but attic.local does not open this Kiboto yet');
      expect(text).not.toContain('kiboto.local');
    }
    showToast.mockClear();
    expect(await give(settled({ enabled: false, running: false }))).toEqual(['']);
  });

  it('asks how it stands when the answer was an error: the name may be saved all the same', async () => {
    const busy = Object.assign(new Error('busy'), { status: 500, body: { error: 'busy' } });
    api.get.mockImplementation(async () => settled({ running: false }));
    expect((await give(busy))[1]).toContain('The name is saved');
    api.get.mockImplementation(async () => settled({ name: 'kiboto', address: 'kiboto.local' }));
    expect(await give(busy)).toEqual(['', 'The address stays kiboto.local: busy', 'warning']);
  });

  it('keeps asking while its own address is away for the rename, before it says anything', async () => {
    vi.useFakeTimers();
    try {
      const gone = Object.assign(new Error('Failed to fetch'), { status: 0 });
      const answers = [gone, gone, settled({ checked: false }), settled({ address: 'attic-2.local' })];
      api.get.mockImplementation(async () => {
        const a = answers.shift();
        if (a instanceof Error) throw a;
        return a;
      });
      let said = give(gone);
      await vi.advanceTimersByTimeAsync(4000);
      expect((await said).slice(0, 1)).toEqual(['attic-2.local']);
      expect(showToast).toHaveBeenLastCalledWith(expect.stringContaining('now at attic-2.local'), 'success');
      expect(showToast).toHaveBeenCalledTimes(1);

      api.get.mockImplementation(async () => {
        throw gone;
      });
      said = give(gone);
      await vi.advanceTimersByTimeAsync(20000);
      expect(await said).toEqual([
        '',
        'No answer since the rename. Open attic.local, or kiboto.local if that does not open.',
        'warning',
      ]);
    } finally {
      vi.useRealTimers();
    }
  });

  it('knows a machine that was given another address because its name is taken', () => {
    setNetworkName({ address: 'kiboto-2.local', name: 'kiboto', free: true });
    expect(nameToGive('Kiboto', true)).toBe('');
    expect(addressLine('Kiboto', true)).toContain('you find it at kiboto-2.local');
    expect(addressLine('Attic', true)).toContain('kiboto-2.local keeps working');
  });

  it('never renames one that finished setup or was named before', async () => {
    setNetworkName({ address: 'kiboto.local', name: 'kiboto', free: true });
    expect(await giveNetworkName('Beach House', false)).toBe(''); // "Run the first setup again"
    setNetworkName({ address: 'attic.local', name: 'attic', free: false });
    expect(await giveNetworkName('Beach House', true)).toBe('');
    expect(api.put).not.toHaveBeenCalled();
    expect(addressLine('Beach House', false)).toContain('stays attic.local');
  });

  it('knows the first setup from the account, before any statistics arrived', async () => {
    const html = readFileSync(resolve(process.cwd(), 'frontend/src/windows/setup-wizard.html'), 'utf8');
    let first = true;
    api.get.mockImplementation(async (url) =>
      url === '/api/auth/me'
        ? { id: 'admin', is_default_password: first }
        : url === '/api/system/machine'
          ? { managed: true, network_name: { address: 'kiboto.local', free: true } }
          : {}
    );
    for (const said of ['beach-house.local', 'stays kiboto.local']) {
      document.body.innerHTML = html;
      initSetupWizard();
      $('setup-server-name').value = 'Beach House';
      openSetupWizard(null, !first);
      await vi.waitFor(() => expect($('setup-server-address').textContent).toContain(said));
      first = false; // "Run the first setup again"
    }
  });
});

describe('the whole setup', () => {
  const machine = { managed: true, network_name: { address: 'kiboto.local', name: 'kiboto', free: true } };
  const wizard = async () => {
    document.body.innerHTML = readFileSync(resolve(process.cwd(), 'frontend/src/windows/setup-wizard.html'), 'utf8');
    sessionStorage.clear();
    vi.resetModules(); // a page wires setup once
    const fresh = await import('../components/setup-wizard.js');
    const { api } = await import('../api.js');
    api.get.mockImplementation(async (url) =>
      url === '/api/storage/platform'
        ? platform
        : url === '/api/storage/pools'
          ? storage
          : url === '/api/auth/me'
            ? { id: 'admin', role: 'superadmin', is_default_password: true }
            : url === '/api/system/machine'
              ? machine
              : url === '/api/notifications/config'
                ? { apprise_urls: [] }
                : {}
    );
    const { signIn } = await import('./helpers/signed-in.js');
    signIn();
    fresh.initSetupWizard();
    fresh.openSetupWizard(null, false);
    await vi.waitFor(() => expect($('setup-server-address').textContent).toContain('kiboto.local'));
    return api;
  };

  it('gives the name last, with the folder, the person and the alert saved', async () => {
    const api = await wizard();
    const calls = [];
    api.post.mockImplementation(async (url) => void calls.push(url));
    api.put.mockImplementation(async (url) => (calls.push(url), {}));
    const word = 'w'.repeat(12);
    for (const [id, value] of [
      ['setup-server-name', 'Attic'],
      ['setup-current-pwd', word],
      ['setup-new-pwd', word + 'n'],
      ['setup-confirm-pwd', word + 'n'],
      ['setup-share-name', 'Family'],
      ['setup-person-name', 'sam'],
      ['setup-person-pwd', word],
      ['setup-notif-url', 'ntfy://example.org/home'],
    ])
      $(id).value = value;
    const fresh = await import('../components/setup-wizard.js');
    await fresh.loadStorageStep();
    $('setup-share-create').checked = true;
    $('setup-wizard-submit').click();
    await vi.waitFor(() => expect(calls).toContain('/api/network/nas-name'));
    expect(calls).toEqual(
      expect.arrayContaining(['/api/storage/shares', '/api/users', '/api/notifications/config', '/api/system/identity'])
    );
    expect(calls.at(-1)).toBe('/api/network/nas-name');
  });

  it('builds the structured address only when saving and clears secrets on completion', async () => {
    const api = await wizard();
    api.post.mockResolvedValue({ tested_channels: { apprise: true } });
    api.put.mockResolvedValue({});
    const fields = ['setup-current-pwd', 'setup-new-pwd', 'setup-confirm-pwd', 'setup-person-pwd'];
    fields.forEach((id) => {
      $(id).value = 'w'.repeat(12);
    });
    document.querySelector('[data-alert-preset^="mailto"]').click();
    const password = $('setup-alert-mailto-pass');
    $('setup-alert-mailto-email').value = 'sam@example.org';
    password.value = 'p@ss';
    password.dispatchEvent(new Event('input'));
    expect($('setup-notif-url').value).toBe('');
    expect($('setup-notif-url').hidden).toBe(true);
    $('setup-wizard-submit').click();
    await vi.waitFor(() => expect($('setup-wizard-modal').classList.contains('open')).toBe(false));
    expect(api.post).toHaveBeenCalledWith(
      '/api/notifications/test',
      expect.objectContaining({ apprise_urls: ['mailto://sam:p%40ss@example.org'] })
    );
    expect(password.value).toBe('');
    fields.forEach((id) => expect($(id).value).toBe(''));
  });

  it('masks credentials and clears them on preset switches and dismiss, including a later reopen', async () => {
    await wizard();
    const choose = (scheme) => document.querySelector('[data-alert-preset^="' + scheme + '"]').click();
    const input = $('setup-notif-url');
    expect(input.type).toBe('password');
    for (const [scheme, id] of [
      ['tgram', 'token'],
      ['discord', 'hook'],
      ['ntfy', 'topic'],
    ]) {
      choose(scheme);
      const field = $('setup-alert-' + scheme + '-' + id);
      expect(field.type).toBe('password');
      field.value = 'private';
      choose('json');
      expect(field.value).toBe('');
      expect(input.hidden).toBe(false);
    }
    input.value = 'ntfy://private';
    $('setup-person-pwd').value = 'private';
    $('setup-wizard-skip').click();
    expect(input.value).toBe('');
    expect($('setup-person-pwd').value).toBe('');
    const fresh = await import('../components/setup-wizard.js');
    fresh.openSetupWizard(null, true);
    choose('tgram');
    $('setup-alert-tgram-token').value = 'private';
    $('setup-wizard-close').click();
    expect($('setup-alert-structured').childElementCount).toBe(0);
    expect(input.hidden).toBe(false);
  });

  it('ignores a pending storage success after leaving the folder step or closing setup', async () => {
    const api = await wizard();
    const fresh = await import('../components/setup-wizard.js');
    const word = 'w'.repeat(12);
    for (const id of ['setup-current-pwd', 'setup-new-pwd', 'setup-confirm-pwd']) $(id).value = word;
    const next = () => $('setup-wizard-next').click();
    next();
    next();
    await vi.waitFor(() => expect($('setup-storage-info').textContent).toContain('Storage ready'));
    let finish;
    const pending = new Promise((resolve) => {
      finish = resolve;
    });
    api.get.mockImplementation(async (url) => (url === '/api/storage/platform' ? platform : pending));
    next();
    expect($('setup-share-form').hidden).toBe(true);
    next();
    finish(storage);
    await pending;
    await fresh.saveSetupExtras();
    expect(api.post).not.toHaveBeenCalledWith('/api/storage/shares', expect.anything());
    const loading = fresh.loadStorageStep();
    $('setup-wizard-close').click();
    await loading;
    expect($('setup-share-form').hidden).toBe(true);
  });

  it.each(['box', 'drives'])('Back cancels the %s shortcut without dismissing first setup', async (which) => {
    const api = await wizard();
    const { state } = await import('../state.js');
    const previous = state.stats;
    state.stats = { security: { is_default_password: true } };
    try {
      $('setup-restore-' + which).click();
      expect($('setup-restore-note').hidden).toBe(false);
      $('setup-wizard-back').click();
      $('setup-wizard-next').click();
      expect($('setup-restore-note').hidden).toBe(true);
      expect($('setup-wizard-next').textContent).toBe('Next');
      for (const id of ['setup-current-pwd', 'setup-new-pwd', 'setup-confirm-pwd']) $(id).value = 'w'.repeat(12);
      $('setup-wizard-next').click();
      await vi.waitFor(() => expect($('setup-storage-info').textContent).toContain('Storage ready'));
      expect($('setup-wizard-modal').classList.contains('open')).toBe(true);
      expect(api.post).toHaveBeenCalledWith('/api/security', expect.anything(), { signsIn: true });
    } finally {
      state.stats = previous;
    }
  });

  it.each(['box', 'drives'])('clears the %s restore shortcut on dismiss and keeps it on success', async (which) => {
    const api = await wizard();
    const fresh = await import('../components/setup-wizard.js');
    const { openRestoreBox } = await import('../components/restore-box.js');
    const { lookWhenShown } = await import('../components/pool-copy-card.js');
    const launch = () => $('setup-restore-' + which).click();
    const advance = () => {
      for (const id of ['setup-current-pwd', 'setup-new-pwd', 'setup-confirm-pwd']) $(id).value = 'w'.repeat(12);
      $('setup-wizard-next').click();
    };
    launch();
    expect($('setup-restore-note').hidden).toBe(false);
    $('setup-wizard-close').click();
    fresh.openSetupWizard(null, true);
    $('setup-wizard-next').click();
    expect($('setup-restore-note').hidden).toBe(true);
    expect($('setup-wizard-next').textContent).toBe('Next');
    advance();
    await vi.waitFor(() => expect($('setup-storage-info').textContent).toContain('Storage ready'));
    expect(api.post).not.toHaveBeenCalled();
    $('setup-wizard-skip').click();
    fresh.openSetupWizard(null, true);
    launch();
    advance();
    await vi.waitFor(() => expect(which === 'box' ? openRestoreBox : lookWhenShown).toHaveBeenCalledTimes(1));
    expect(which === 'box' ? lookWhenShown : openRestoreBox).not.toHaveBeenCalled();
    expect($('setup-wizard-modal').classList.contains('open')).toBe(false);
  });

  it('stays when Escape is meant for a dialog on top of it', async () => {
    await wizard();
    const escape = () => document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    const setup = $('setup-wizard-modal');
    document.body.insertAdjacentHTML('beforeend', '<div class="smart-modal-backdrop open" id="pool"></div>');
    escape();
    expect(setup.classList.contains('open')).toBe(true);
    $('pool').remove();
    document.body.insertAdjacentHTML('beforeend', '<div id="confirm-toast-modal" style="display: flex"></div>');
    escape();
    expect(setup.classList.contains('open')).toBe(true);
    expect(sessionStorage.getItem('kiboto_wizard_dismissed')).toBeNull();
    $('confirm-toast-modal').style.display = 'none';
    escape();
    expect(setup.classList.contains('open')).toBe(false);
    expect(sessionStorage.getItem('kiboto_wizard_dismissed')).toBe('1');
  });
});

describe('the new password', () => {
  it('leaves setup in front when another request is refused before the page has signed in again', async () => {
    const real = await vi.importActual('../api.js');
    document.body.innerHTML = '<div id="login-overlay" style="display: none"></div>';
    const refused = () => new Response('{}', { status: 401 });
    const fetchSpy = vi.spyOn(window, 'fetch').mockImplementation(async () => refused());
    const front = () => $('login-overlay').style.display;
    try {
      await real.auth.whileSigningInAgain(async () => {
        await expect(real.api.get('/api/host/stats')).rejects.toThrow('Unauthorized');
        expect(front()).toBe('none');
      });
      // the new sign-in is refused as well: now it has to be asked for
      await real.auth.whileSigningInAgain(() => real.api.get('/api/auth/login')).catch(() => {});
      expect(front()).toBe('flex');
      $('login-overlay').style.display = 'none';
      await real.api.get('/api/host/stats').catch(() => {});
      expect(front()).toBe('flex');
    } finally {
      fetchSpy.mockRestore();
    }
  });

  it('is changed and signed in with as one piece', () => {
    const src = readFileSync(resolve(__dirname, '../components/setup-wizard.js'), 'utf8');
    expect(src).toContain('auth.whileSigningInAgain(changeWizardPassword)');
    expect(src.match(/\{ signsIn: true \}/g)).toHaveLength(2); // its own calls do not wait for themselves
  });
});
