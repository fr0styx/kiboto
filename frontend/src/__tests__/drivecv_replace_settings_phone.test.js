// Drive health to its boards (DriveReplace, DriveSettings, DrivesPhone): the replacement guide fills
// the Drive Health window with its steps down the side and the front of the NAS on the bay step;
// Settings is a page of cards with an Advanced list; on a phone the list starts with a big "Drives",
// the sentence with the drawn front, then a card per drive that needs a look and the others as chips.
// Nothing here wakes a drive.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), request: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn() }));
vi.mock('../components/dock.js', () => ({ bringToFront: vi.fn(), makeDraggable: vi.fn() }));
vi.mock('../components/drive-check.js', () => ({ mountDriveCheck: vi.fn(async () => false) }));
vi.mock('../components/chassis-visualizer.js', () => ({ triggerLocateDisk: vi.fn(async () => {}) }));

const { api } = await import('../api.js');
const home = await import('../components/drive-health-home.js');
const rg = await import('../components/drive-replace-guide.js');
const dh = await import('../components/drive-health.js');
const chassis = await import('../components/chassis-visualizer.js');

const flush = async (n = 6) => {
  for (let i = 0; i < n; i++) await new Promise((r) => setTimeout(r, 0));
};
const NOW = 1765000000;
const BAYS = {
  bays: [
    { slot_index: 1, is_populated: true, disk: { dev: 'sda' } },
    { slot_index: 2, is_populated: true, disk: { dev: 'sdb' } },
    { slot_index: 3, is_populated: false },
  ],
  nvme_slots: [{ slot_index: 1, disk: { dev: 'nvme0n1' } }],
};
const DRIVES = [
  { dev: 'sda', verdict: 'ok', label_key: 'ok', label: 'Healthy', kind: 'hdd', capacity_bytes: 8e12, temp: 38 },
  {
    dev: 'sdb',
    verdict: 'soon',
    label_key: 'soon_replace',
    label: 'Replace soon',
    summary: 'It moved damaged spots aside',
    kind: 'hdd',
    capacity_bytes: 8e12,
    temp: 41,
  },
  { dev: 'nvme0n1', verdict: 'ok', label_key: 'ok', label: 'Healthy', kind: 'nvme', temp: 52 },
  { dev: 'sdx', transport: 'usb', verdict: 'unknown', label: 'Not read yet', capacity_bytes: 5e12 },
];
const GUIDE = {
  dev: 'sdb',
  model: 'Tired 8T',
  serial: 'OLD1',
  size_bytes: 8e12,
  verdict: 'soon',
  bay: { kind: 'bay', slot: 2, label: '' },
  pool: { id: 'tank', name: 'Tank' },
  replaceable: true,
  managed: true,
  redundancy: { key: 'one_left', can_lose: 1 },
  others: [{ dev: 'sda', verdict: 'ok', bay: { kind: 'bay', slot: 1, label: '' } }],
  spares: [],
  checked_at: NOW,
};

describe('the bays in miniature', () => {
  it('draws a square per bay, M.2 and USB in each drive’s colour, with a word in a marked one', () => {
    const box = document.createElement('div');
    const marks = new Map([
      ['sdb', 'This one'],
      ['sda', 'Keep in'],
    ]);
    box.innerHTML = String(home.miniBaysHtml(DRIVES, BAYS, home.bayIndex(BAYS), marks));
    const cells = [...box.querySelectorAll('.dh-mini li')];
    expect(cells.map((li) => li.querySelector('.dh-mini-label').textContent)).toEqual(['1', '2', '3', 'M.2', 'USB']);
    expect(cells.map((li) => li.className.split(' ')[0])).toEqual([
      'is-ok',
      'is-soon',
      'is-empty',
      'is-ok',
      'is-unknown',
    ]);
    expect(cells[1].querySelector('.dh-mini-mark').textContent).toBe('This one');
    expect(cells[0].querySelector('.dh-mini-mark').textContent).toBe('Keep in');
    expect(box.querySelector('.dh-mini').getAttribute('aria-hidden')).toBe('true'); // the sentence says it in words
    expect(String(home.miniBaysHtml([], null, new Map()))).toBe('');
  });
});

describe('the replacement guide in the Drive Health window', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    vi.clearAllMocks();
  });

  it('lists the steps down the side, each with its line, the ones before ticked', () => {
    expect(rg.stepLines(GUIDE)).toEqual({
      backup: 'Tank',
      others: 'Bay 1: Healthy',
      size: 'At least as large as this one: 8 TB or more.',
      bay: 'Bay 2',
      swap: '',
      rebuild: '',
    });
    const box = document.createElement('div');
    box.innerHTML = String(rg.bodyHtml(GUIDE, null, 3, { bays: '<ul class="dh-mini"><li>2</li></ul>' }));
    const rail = [...box.querySelectorAll('.rg-rail > li')];
    expect(rail.map((li) => li.className)).toEqual(['is-done', 'is-done', 'is-done', 'is-current', '', '', '']);
    expect(rail[1].querySelector('.rg-rail-line').textContent).toBe('Bay 1: Healthy');
    const step = box.querySelector('.rg-step:not([hidden])');
    expect(step.querySelector('.rg-eyebrow').textContent).toBe('Step 4 of 7');
    expect(step.querySelector('h3').textContent.trim()).toBe('Light up the bay');
    expect(step.querySelector('.rg-bays .dh-mini')).not.toBeNull(); // the front of the NAS, as drawn
    // what the copies mean, as a warning while only one copy is left
    expect(box.querySelector('.rg-side .rg-card.is-warn').textContent).toContain('not if a second drive fails');
    // a dialog keeps its row of steps
    box.innerHTML = String(rg.bodyHtml(GUIDE, null, 3));
    expect(box.querySelector('.rg-rail')).toBeNull();
    expect(box.querySelector('.rg-step:not([hidden]) h3').textContent).toContain('Step 4 of 7: Light up the bay');
  });

  it('fills the open window in place of its page, and Close gives the page back', async () => {
    document.body.innerHTML = '<div id="drive-health-window"><div class="dh-body"></div></div>';
    api.get.mockImplementation(async (url) => {
      if (url.includes('/replace-guide')) return GUIDE;
      return { drives: [] };
    });
    const onClose = vi.fn();
    const view = await rg.openReplaceGuide('sdb', { bays: '<ul class="dh-mini"></ul>', onClose });
    const win = document.getElementById('drive-health-window');
    expect(view.tagName).toBe('SECTION');
    expect(view.parentElement).toBe(win);
    expect(win.classList.contains('dh-guiding')).toBe(true);
    expect(view.querySelector('#rg-title').textContent).toBe('Replace the drive in Bay 2');
    expect(view.querySelector('.dh-sub').textContent).toContain('nothing changes until you choose it');
    view.querySelector('[data-rg-step="3"]').click();
    expect(view.querySelector('.rg-step:not([hidden])').dataset.rgKey).toBe('bay');
    expect(view.querySelector('.rg-bays .dh-mini')).not.toBeNull();
    view.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    expect(view.isConnected).toBe(false);
    expect(win.classList.contains('dh-guiding')).toBe(false);
    expect(onClose).toHaveBeenCalled();
  });
});

describe('Settings and the phone, to the boards', () => {
  beforeEach(() => {
    document.body.innerHTML = '<div id="desktop"></div>';
    document.body.className = '';
    vi.clearAllMocks();
    dh._test.reset();
    globalThis.kibotoUser = { scopes: ['*'] };
  });
  afterEach(() => {
    dh._test.reset();
    delete globalThis.kibotoUser;
    delete window.openDriveReplace;
    delete window.openManagementSection;
  });

  function route(notify = { notify_on_smart: true, drive_digest: true, hdd_temp_threshold: 50 }) {
    api.request.mockResolvedValue({ ok: true, json: async () => BAYS });
    api.get.mockImplementation(async (url) => {
      if (url.startsWith('/api/drives/health')) return { drives: DRIVES, checked_at: NOW, limits: { hdd: [50, 55] } };
      if (url.startsWith('/api/storage/pools'))
        return { pools: [{ name: 'Tank', fs_profile: 'mirror', members: [{ device: 'sda' }, { device: 'sdb' }] }] };
      if (url.startsWith('/api/notifications/config')) {
        if (!notify) throw Object.assign(new Error('Forbidden'), { status: 403 });
        return notify;
      }
      if (url.startsWith('/api/disk_detail')) return { is_standby: false, metrics: {}, drive_health: DRIVES[1] };
      if (url.startsWith('/api/disk/smart_tests')) return { active_test: null, history: [] };
      throw Object.assign(new Error('Not Found'), { status: 404 });
    });
  }

  it('Settings: back, the title, cards for the household, the monthly report its own, the links out last', async () => {
    route();
    await dh.openDriveHealth(null, 'settings');
    await flush();
    const p = document.getElementById('dh-detail');
    expect(p.querySelector('.dh-dhead [data-dh-back]')).not.toBeNull();
    expect(p.querySelector('#dh-detail-title').textContent).toBe('Settings');
    const cards = [...p.querySelectorAll('.dh-set-grid > .dh-set')].map((c) => c.id);
    expect(cards[0]).toBe('dh-set-read');
    expect(cards.at(-1)).toBe('dh-set-sleep');
    expect(p.querySelector('#dh-set-report [data-dh-set="drive_digest"]').checked).toBe(true);
    const links = [...p.querySelectorAll('#dh-set-sleep .dh-set-link')].map((l) =>
      [...l.children].map((c) => c.textContent.trim()).join(' | ')
    );
    expect(links).toEqual([
      'Drive sleep | Open Power settings ›',
      'Where they sit | Storage ›',
      'Readings kept | 90 days, then one a day for a year',
    ]);
    window.openManagementSection = vi.fn();
    p.querySelector('#dh-set-sleep [data-dh-open="bays"]').click();
    expect(window.openManagementSection).toHaveBeenCalledWith('mgmt-sec-storage');
    // the back button goes to the overview
    p.querySelector('[data-dh-back]').click();
    await flush();
    expect(p.dataset.view).toBe('home');
  });

  it('Settings without the notification settings leaves out the alerts and the monthly report', async () => {
    route(null);
    await dh.openDriveHealth(null, 'settings');
    await flush();
    expect(document.getElementById('dh-set-alerts').hidden).toBe(true);
    expect(document.getElementById('dh-set-report').hidden).toBe(true);
  });

  it('on a phone: "Drives" with its last check, the drawn front, a card for the drive that needs a look, chips for the rest', async () => {
    document.body.classList.add('phone-shell');
    route();
    window.openDriveReplace = vi.fn();
    await dh.openDriveHealth();
    await flush();
    const win = document.getElementById('drive-health-window');
    const bar = win.querySelector('.dh-phonebar');
    expect(bar.querySelector('.dh-ptitle').textContent).toBe('Drives');
    expect(bar.querySelector('#dh-phone-checked').textContent).toMatch(/^Checked /);
    expect(bar.querySelector('[data-dh-nav="settings"]')).not.toBeNull();
    // the drawn front, small: a sled per bay, the M.2 stick inside, the USB disk beside
    const front = win.querySelector('#dh-overall .dhf.is-phone');
    expect(front.querySelectorAll('.dhf-bays > li')).toHaveLength(3);
    expect(front.querySelectorAll('.dhf-stick')).toHaveLength(1);
    expect(front.querySelectorAll('.dhf-usb')).toHaveLength(1);
    const cards = [...win.querySelectorAll('#dh-list .dhl-card')];
    expect(cards.map((c) => c.dataset.dhDev)).toEqual(['sdb']);
    expect(cards[0].querySelector('.dhl-name').textContent).toBe('Bay 2 · 8 TB hard drive · Tank');
    expect(cards[0].getAttribute('aria-label')).toContain(
      'Bay 2: 8 TB hard drive · Tank · copy of Bay 1. Replace soon'
    );
    // the USB disk whose case hides its readings is no news: a chip with the others, in the order they sit
    const chips = [...win.querySelectorAll('#dh-list .dhl-chip')];
    expect(chips.map((c) => c.querySelector('.dhl-chip-name').textContent)).toEqual(['Bay 1', 'Slot 1', 'USB']);
    expect(win.querySelector('#dhl-rest-h').textContent).toBe('The other 3');
    // the card opens its page, and its light is there
    cards[0].click();
    await flush();
    expect(win.classList.contains('dh-show-detail')).toBe(true);
    win.querySelector('#dh-detail [data-dh-find]').click();
    await flush();
    expect(chassis.triggerLocateDisk).toHaveBeenCalledWith('sdb');
    expect(api.get.mock.calls.some(([u]) => u.includes('wake'))).toBe(false);
    // Replace this drive hands the guide the bays with this drive and its mirror marked
    dh.syncHooks(document.getElementById('dh-detail'), { replace: true });
    document.querySelector('[data-dh-hook="replace"]').click();
    const [dev, opts] = window.openDriveReplace.mock.calls[0];
    expect(dev).toBe('sdb');
    expect(opts.bays).toContain('This one');
    expect(opts.bays).toContain('Keep in');
  });
});
