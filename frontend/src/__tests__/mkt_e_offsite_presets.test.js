import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn(), showDangerConfirm: vi.fn() }));
const { api } = await import('../api.js');
const { showToast } = await import('../toast.js');
const presets = await import('../components/offsite-presets.js');
const { renderOffsite } = await import('../components/offsite-backup.js');

const B2 = {
  id: 'b2',
  name: 'Backblaze B2',
  kind: 'b2',
  fields: [
    { name: 'key_id', secret: false, optional: false },
    { name: 'app_key', secret: true, optional: false },
    { name: 'bucket', secret: false, optional: false },
  ],
  regions: [],
  lockable: true,
  price: { currency: 'USD', per_gb: 0.00695, free_gb: 10 },
};
const WASABI = {
  id: 'wasabi',
  name: 'Wasabi',
  kind: 's3',
  fields: [
    { name: 'region', secret: false, optional: false },
    { name: 'access_key', secret: false, optional: false },
    { name: 'secret_key', secret: true, optional: false },
    { name: 'bucket', secret: false, optional: false },
  ],
  regions: ['us-east-1', 'eu-central-1'],
  lockable: true,
  price: { currency: 'USD', per_gb: 0.00799, min_gb: 1000 },
};
const BOX = {
  id: 'hetzner_box',
  name: 'Hetzner Storage Box',
  kind: 'sftp',
  fields: [
    { name: 'user', secret: false, optional: false },
    { name: 'password', secret: true, optional: false },
  ],
  regions: [],
  lockable: false,
  price: {
    currency: 'EUR',
    tiers: [
      [1, 3.2],
      [5, 10.9],
    ],
  },
};
const FRIEND = {
  id: 'kiboto',
  name: 'Kiboto',
  kind: 'rest',
  fields: [
    { name: 'address', secret: false, optional: false },
    { name: 'rest_user', secret: false, optional: false },
    { name: 'rest_password', secret: true, optional: true },
  ],
  regions: [],
  lockable: false,
  price: null,
};
const OTHER = { ...B2, id: 's3_other', name: 'S3', kind: 's3', price: null, fields: [{ name: 'endpoint' }] };
const TABLE = {
  checked: '2026-12-15',
  presets: [B2, WASABI, BOX, FRIEND, OTHER],
  sizes: { '/mnt/user/photos': 200e9, '/mnt/user/docs': 50e9, '/mnt/user/isos': null },
};
const SHARES = [
  { name: 'photos', mountpoint: '/mnt/user/photos' },
  { name: 'docs', mountpoint: '/mnt/user/docs' },
  { name: 'isos', mountpoint: '/mnt/user/isos' },
];

describe('mkt-e: what a place costs a month', () => {
  it('counts the free part, the minimum billed and the plans', () => {
    expect(presets.monthlyCost(null, 5)).toBeNull();
    expect(presets.monthlyCost(B2.price, 5e9).amount).toBe(0); // inside the free 10 GB
    expect(presets.monthlyCost(B2.price, 1010e9).amount).toBeCloseTo(6.95);
    expect(presets.monthlyCost(WASABI.price, 1e9).amount).toBeCloseTo(7.99); // at least 1 TB billed
    expect(presets.monthlyCost(WASABI.price, 2000e9).amount).toBeCloseTo(15.98);
    expect(presets.monthlyCost(BOX.price, 2e12)).toEqual({ amount: 10.9, currency: 'EUR', plan: 5 });
    expect(presets.monthlyCost(BOX.price, 6e12)).toMatchObject({ tooBig: true });
    expect(presets.monthlyCost(BOX.price, 'x')).toEqual({ amount: 3.2, currency: 'EUR', plan: 1 });
  });

  it('adds up what the ticked folders send and names the ones not known', () => {
    const names = { '/mnt/user/isos': 'isos' };
    expect(presets.sendSize(['/mnt/user/photos', '/mnt/user/docs', '/mnt/user/isos'], TABLE.sizes, names)).toEqual({
      bytes: 250e9,
      unknown: ['isos'],
    });
    expect(presets.sendSize(['/mnt/x'], null)).toEqual({ bytes: 0, unknown: ['/mnt/x'] });
  });

  it('says the cost, the date of the prices and that they change', () => {
    const text = presets.costText(B2, { bytes: 250e9, unknown: ['isos'] }, '2026-12-15');
    expect(text).toMatch(/About .*1\.67.* a month for your 250 GB\./);
    expect(text).toContain('Left out, their size is not known yet: isos.');
    expect(text).toMatch(/Prices from the providers' pages on .*2026.*; they may change\./);
    expect(presets.costText(BOX, { bytes: 2e12, unknown: [] }, '2026-12-15')).toMatch(/the 5 TB plan holds your 2 TB/);
    expect(presets.costText(BOX, { bytes: 30e12, unknown: [] }, '2026-12-15')).toContain('more than the largest plan');
    expect(presets.costText(B2, { bytes: 0, unknown: [] }, '2026-12-15')).toContain('Tick the folders');
    // only folders whose size is not known yet: no "About $0.00 a month for your 0 B" (lookfix-4)
    const unknownOnly = presets.costText(B2, { bytes: 0, unknown: ['Family'] }, '2026-12-15');
    expect(unknownOnly).not.toMatch(/0\.00|0 B/);
    expect(unknownOnly).toMatch(/^Left out, their size is not known yet: Family/);
    expect(presets.costText(FRIEND, { bytes: 1, unknown: [] }, 'x')).toContain('No provider fee');
    expect(presets.costText(OTHER, { bytes: 1, unknown: [] }, 'x')).toContain('no price');
  });
});

describe('mkt-e: the "Where to" picker in the off-site form', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
    api.get.mockImplementation((url) =>
      Promise.resolve(
        url === '/api/offsite'
          ? { available: true, repos: [] }
          : url === '/api/offsite/presets'
            ? TABLE
            : url === '/api/storage/shares'
              ? { shares: SHARES }
              : null
      )
    );
    api.put.mockResolvedValue({});
  });

  const open = async () => {
    const mount = document.createElement('div');
    document.body.appendChild(mount);
    await renderOffsite(mount, () => Promise.resolve(presets));
    await vi.waitFor(() => expect(mount.querySelector('select[name="where"]')).not.toBeNull());
    return mount;
  };
  const pick = (mount, id) => {
    const sel = /** @type {HTMLSelectElement} */ (mount.querySelector('select[name="where"]'));
    sel.value = id;
    sel.dispatchEvent(new Event('change', { bubbles: true }));
  };
  const fill = (mount, name, value) => {
    /** @type {HTMLInputElement} */ (mount.querySelector(`[name="${name}"]`)).value = value;
  };
  const submit = (mount) =>
    mount.querySelector('form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));

  it('starts by hand, as the form always was', async () => {
    const mount = await open();
    const loc = /** @type {HTMLInputElement} */ (mount.querySelector('[name="location"]'));
    expect(/** @type {HTMLElement} */ (mount.querySelector('[data-opre-panel]')).hidden).toBe(true);
    expect(loc.closest('label').hidden).toBe(false);
    expect(loc.required).toBe(true);
    expect([...mount.querySelectorAll('select[name="where"] option')].map((o) => o.textContent)).toEqual([
      'Other / by hand',
      'Backblaze B2',
      'Wasabi',
      'Hetzner Storage Box',
      "A friend's Kiboto",
      'Another S3 service',
    ]);
    // by hand: the place is the destination field, nothing is made on the server
    fill(mount, 'name', 'USB');
    fill(mount, 'location', '/mnt/disks/usb/kb');
    submit(mount);
    await vi.waitFor(() => expect(api.put).toHaveBeenCalled());
    expect(api.put.mock.calls[0][1]).toMatchObject({ location: '/mnt/disks/usb/kb', lock_days: 0 });
    expect(api.post.mock.calls.some(([u]) => u.includes('/presets/'))).toBe(false);
  });

  it('asks a place only for its account fields, explains them and estimates the cost', async () => {
    const mount = await open();
    pick(mount, 'wasabi');
    const panel = /** @type {HTMLElement} */ (mount.querySelector('[data-opre-panel]'));
    expect(panel.hidden).toBe(false);
    expect(mount.querySelector('[name="location"]').closest('label').hidden).toBe(true);
    expect(/** @type {HTMLInputElement} */ (mount.querySelector('[name="location"]')).required).toBe(false);
    expect([...panel.querySelectorAll('[name^="p_"]')].map((i) => i.getAttribute('name'))).toEqual([
      'p_region',
      'p_access_key',
      'p_secret_key',
      'p_bucket',
    ]);
    expect(panel.querySelector('[name="p_secret_key"]').getAttribute('type')).toBe('password');
    expect([...panel.querySelectorAll('[name="p_region"] option')].map((o) => o.textContent)).toEqual([
      'us-east-1',
      'eu-central-1',
    ]);
    expect(panel.querySelector('[data-opre-help]').textContent).toContain('Access Keys');
    expect(/** @type {HTMLInputElement} */ (mount.querySelector('[name="name"]')).value).toBe('Wasabi');
    expect(/** @type {HTMLElement} */ (mount.querySelector('[data-off-lock]')).hidden).toBe(false);
    expect(panel.querySelector('[data-opre-cost]').textContent).toContain('Tick the folders');
    const box = /** @type {HTMLInputElement} */ (mount.querySelector('input[name="paths"][value="/mnt/user/photos"]'));
    box.checked = true;
    box.dispatchEvent(new Event('change', { bubbles: true }));
    expect(panel.querySelector('[data-opre-cost]').textContent).toMatch(/About .*7\.99.* a month for your 200 GB/);
    const isos = /** @type {HTMLInputElement} */ (mount.querySelector('input[name="paths"][value="/mnt/user/isos"]'));
    isos.checked = true;
    isos.dispatchEvent(new Event('change', { bubbles: true }));
    expect(panel.querySelector('[data-opre-cost]').textContent).toContain('not known yet: isos');
    // another place: its own fields, the name follows while it is still the one filled in
    pick(mount, 'hetzner_box');
    expect(/** @type {HTMLInputElement} */ (mount.querySelector('[name="name"]')).value).toBe('Hetzner Storage Box');
    expect(/** @type {HTMLElement} */ (mount.querySelector('[data-off-lock]')).hidden).toBe(true);
    expect(mount.querySelector('[name="p_password"]').getAttribute('type')).toBe('password');
    fill(mount, 'name', 'My box');
    pick(mount, 'b2');
    expect(/** @type {HTMLInputElement} */ (mount.querySelector('[name="name"]')).value).toBe('My box');
    // back to by hand: the destination comes back
    pick(mount, presets.BY_HAND);
    expect(panel.hidden).toBe(true);
    expect(mount.querySelector('[name="location"]').closest('label').hidden).toBe(false);
  });

  it('tries the place with the fields filled in and says the answer', async () => {
    const mount = await open();
    pick(mount, 'b2');
    fill(mount, 'p_key_id', '005abc');
    fill(mount, 'p_app_key', 'K005secretvalue');
    fill(mount, 'p_bucket', 'family');
    api.post.mockResolvedValueOnce({ ok: false, error: '401 bad_auth_token' });
    /** @type {HTMLElement} */ (mount.querySelector('[data-opre-test]')).click();
    await vi.waitFor(() => expect(mount.querySelector('[data-opre-said]').textContent).toBe('401 bad_auth_token'));
    expect(api.post).toHaveBeenCalledWith('/api/offsite/presets/b2/test', {
      fields: { key_id: '005abc', app_key: 'K005secretvalue', bucket: 'family' },
    });
    api.post.mockResolvedValueOnce({ ok: true, error: '' });
    /** @type {HTMLElement} */ (mount.querySelector('[data-opre-test]')).click();
    await vi.waitFor(() => expect(mount.querySelector('[data-opre-said]').textContent).toBe('Connected.'));
    api.post.mockRejectedValueOnce(new Error('offline'));
    /** @type {HTMLElement} */ (mount.querySelector('[data-opre-test]')).click();
    await vi.waitFor(() => expect(mount.querySelector('[data-opre-said]').textContent).toBe('offline'));
    expect(await presets.tryPlace(document.createElement('form'))).toBe(false);
  });

  it('makes the place on the server, then saves the backup there', async () => {
    const mount = await open();
    pick(mount, 'b2');
    fill(mount, 'p_key_id', '005abc');
    fill(mount, 'p_app_key', 'K005secretvalue');
    fill(mount, 'p_bucket', 'family');
    fill(mount, 'lock_days', '30');
    // no folder ticked: refused before anything is made
    submit(mount);
    await vi.waitFor(() =>
      expect(showToast).toHaveBeenCalledWith('Tick at least one folder to back up first.', 'error')
    );
    expect(api.post).not.toHaveBeenCalled();
    /** @type {HTMLInputElement} */ (mount.querySelector('input[name="paths"]')).checked = true;
    api.post.mockImplementation((url) =>
      Promise.resolve(
        url.endsWith('/connect')
          ? { location: 'rclone:backup-b2:family/kiboto-backup', remote: 'backup-b2', lockable: true }
          : {}
      )
    );
    submit(mount);
    await vi.waitFor(() => expect(api.put).toHaveBeenCalled());
    expect(api.post.mock.calls[0]).toEqual([
      '/api/offsite/presets/b2/connect',
      { fields: { key_id: '005abc', app_key: 'K005secretvalue', bucket: 'family' } },
    ]);
    const body = api.put.mock.calls[0][1];
    expect(body).toMatchObject({
      location: 'rclone:backup-b2:family/kiboto-backup',
      lock_days: 30,
      paths: ['/mnt/user/photos'],
    });
    expect(body.rest_password).toBeUndefined();
    expect(JSON.stringify(body)).not.toContain('K005secretvalue'); // the key went to the remote, not the backup
  });

  it("a friend's Kiboto keeps its sign-in with the backup", async () => {
    const mount = await open();
    pick(mount, 'kiboto');
    expect(/** @type {HTMLElement} */ (mount.querySelector('[data-off-rest]')).hidden).toBe(true);
    expect(mount.querySelector('[data-opre-cost]').textContent).toContain('No provider fee');
    fill(mount, 'p_address', '192.168.1.20');
    fill(mount, 'p_rest_user', ' sam ');
    fill(mount, 'p_rest_password', 'pw');
    /** @type {HTMLInputElement} */ (mount.querySelector('input[name="paths"]')).checked = true;
    api.post.mockImplementation((url) =>
      Promise.resolve(
        url.endsWith('/connect') ? { location: 'rest:http://192.168.1.20:8000/sam/', lockable: false } : {}
      )
    );
    submit(mount);
    await vi.waitFor(() => expect(api.put).toHaveBeenCalled());
    expect(api.put.mock.calls[0][1]).toMatchObject({
      location: 'rest:http://192.168.1.20:8000/sam/',
      rest_user: 'sam',
      rest_password: 'pw',
      lock_days: 0,
    });
  });

  it('a failed try saves nothing and lets the person send again', async () => {
    const mount = await open();
    pick(mount, 'hetzner_box');
    fill(mount, 'p_user', 'u123456');
    fill(mount, 'p_password', 'pw');
    /** @type {HTMLInputElement} */ (mount.querySelector('input[name="paths"]')).checked = true;
    api.post.mockRejectedValueOnce(new Error('permission denied'));
    submit(mount);
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('permission denied', 'error'));
    expect(api.put).not.toHaveBeenCalled();
    expect(/** @type {HTMLButtonElement} */ (mount.querySelector('button[type="submit"]')).disabled).toBe(false);
  });

  it('without the table the form stays by hand', async () => {
    api.get.mockImplementation((url) =>
      url === '/api/offsite/presets'
        ? Promise.reject(new Error('403'))
        : Promise.resolve(url === '/api/offsite' ? { available: true, repos: [] } : { shares: SHARES })
    );
    const mount = document.createElement('div');
    await renderOffsite(mount, () => Promise.resolve(presets));
    expect(mount.querySelector('select[name="where"]')).toBeNull();
    expect(mount.querySelector('[name="location"]')).not.toBeNull();
    // a second mount is never given a second picker
    const form = /** @type {HTMLFormElement} */ (mount.querySelector('form'));
    api.get.mockResolvedValue(TABLE);
    await presets.mountWhereTo(form, { shares: [] });
    await presets.mountWhereTo(form, { shares: [] });
    expect(form.querySelectorAll('select[name="where"]').length).toBe(1);
    await presets.mountWhereTo(document.createElement('form'), { shares: [] });
    presets.showPlace(document.createElement('form'));
    expect(await presets.placeOf(document.createElement('form'))).toBeNull();
  });
});
