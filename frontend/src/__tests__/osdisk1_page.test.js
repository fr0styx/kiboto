// osdisk-1: Settings › System › System disk: what the page promises, when it can't start, and what it says after.
import { beforeEach, describe, expect, it, vi } from 'vitest';

const api = { get: vi.fn(), post: vi.fn(), put: vi.fn() };
const asked = [];
vi.mock('../api.js', () => ({ api }));
vi.mock('../toast.js', async (real) => ({
  ...(await real()),
  showToast: vi.fn(),
  showConfirmToast: (title, msg, ok, _no, options) => asked.push({ title, msg, ok, options }),
}));

const { askHtml, renderSystemDisk, staysFull, systemDiskHtml, waitSaid } =
  await import('../components/management/system-disk.js');

const NOV = (d) => Date.UTC(new Date().getUTCFullYear(), 10, d, 12) / 1000;
const items = (over = {}) => [
  { id: 'packages', count: 387, bytes: 1.9e9, held: 1.3e9, about: false, ...over.packages },
  { id: 'logs', count: 12, bytes: 0.7e9, held: 0, about: false, from: NOV(2), to: NOV(27), ...over.logs },
  { id: 'versions', count: 0, bytes: 0, held: 0, about: false, copies: 0, ...over.versions },
];
const seen = (over = {}) => ({
  disk: { total: 250e9, used: 112e9, free: 137e9, pct: 45 },
  drive: {
    kind: 'nvme',
    size: 250e9,
    place: { kind: 'm2', slot: 1 },
    worn: 3,
    verdict: 'ok',
    label: 'Healthy',
    label_key: 'ok',
    count: 1,
  },
  waits: '',
  items: items(),
  bytes: 2.6e9,
  about: false,
  running: false,
  by_itself: true,
  full_at: 85,
  last: { at: NOV(12), by_itself: true, bytes: 1.4e9, about: false },
  ...over,
});
const words = (markup) => {
  const el = document.createElement('div');
  el.innerHTML = String(markup).replaceAll('><', '> <');
  return el.textContent.replace(/\s+/g, ' ').trim();
};
const none = { packages: { count: 0, bytes: 0, held: 0 }, logs: { count: 0, bytes: 0 } };
const mount = () => /** @type {HTMLElement} */ (document.getElementById('system-disk-mount'));

beforeEach(() => {
  asked.length = 0;
  for (const f of Object.values(api)) f.mockReset();
  document.body.innerHTML = '<div id="system-disk-mount" hidden></div>';
});

describe('the System disk page', () => {
  it('says how full the disk is, what can go and what a copy still holds', () => {
    const said = words(systemDiskHtml(seen()));
    for (const line of [
      'NVMe SSD, 250 GB',
      'M.2 slot 1 · 3% worn',
      'Healthy',
      'In use 112 GB',
      '2.6 GB of it can go',
      '137 GB free',
      '45% full',
      '1.3 GB more is held by the copies to start from.',
      'Old versions',
      '2.6 GB comes free now',
      'What always stays',
      'by itself. 1.4 GB came free.',
    ])
      expect(said).toContain(line);
    expect(said).not.toContain('almost full');
  });

  it('says about where the figure is not exact, and that a copy’s size is known afterwards', () => {
    expect(words(systemDiskHtml(seen({ about: true })))).toContain('About 2.6 GB comes free now');
    const copy = seen({ items: items({ versions: { count: 1, copies: 1 } }) });
    const said = words(systemDiskHtml(copy));
    expect(said).toContain('One copy of the system more than the 5 that are kept. known afterwards');
    expect(said).toContain('2.6 GB comes free now, and what the old copy holds');
  });

  it('never promises room that copies still hold', () => {
    const held = seen({ bytes: 0, items: items({ packages: { bytes: 0, held: 2e9 }, logs: { count: 0, bytes: 0 } }) });
    expect(words(systemDiskHtml(held))).toContain('Nothing comes free yet');
  });

  it('leads to the two pages that free more when the clean-up is not enough', () => {
    const full = seen({ disk: { used: 242e9, free: 7e9, pct: 97.2 }, bytes: 1.2e9 });
    expect(staysFull(full)).toBe(true);
    expect(staysFull(seen({ disk: { used: 215e9, free: 35e9, pct: 86 }, bytes: 6e9 }))).toBe(false);
    const el = document.createElement('div');
    el.innerHTML = String(systemDiskHtml(full));
    expect(el.textContent).toContain('The system disk is almost full');
    expect([...el.querySelectorAll('a')].map((a) => a.getAttribute('href'))).toEqual([
      '#/apps/settings',
      '#/settings/system/boot',
    ]);
  });

  it('has nothing to press when nothing can go, and says why it waits', () => {
    const empty = document.createElement('div');
    empty.innerHTML = String(systemDiskHtml(seen({ bytes: 0, items: items(none) })));
    expect(empty.textContent).toContain('Nothing to clean up');
    expect(empty.querySelector('#sdk-clean')).toBeNull();
    for (const why of ['debian', 'kiboto', 'copy', 'promote', 'offline', 'disk']) {
      const el = document.createElement('div');
      el.innerHTML = String(systemDiskHtml(seen({ waits: why })));
      const button = /** @type {HTMLButtonElement} */ (el.querySelector('#sdk-clean'));
      expect(button.disabled).toBe(true);
      expect(button.title).toBe(waitSaid(why));
      if (why !== 'kiboto') expect(waitSaid(why)).not.toBe(waitSaid('kiboto'));
      expect(el.querySelector('#sdk-foot-said')?.textContent).toBe(waitSaid(why));
    }
    expect(words(systemDiskHtml(seen({ running: true })))).toContain('Cleaning up. On a very full disk');
  });
});

describe('the clean-up', () => {
  it('names what goes before it asks the server, then says what came free', async () => {
    api.get.mockResolvedValue(seen());
    api.post.mockResolvedValue({
      waits: '',
      items: items(),
      bytes: 2.6e9,
      about: false,
      before: 45,
      after: 44,
      disk: { used: 109e9, free: 140e9, pct: 44 },
    });
    await renderSystemDisk();
    expect(mount().hidden).toBe(false);
    /** @type {HTMLElement} */ (mount().querySelector('#sdk-clean')).click();
    expect(api.post).not.toHaveBeenCalled();
    expect(asked[0].options).toMatchObject({ okText: 'Free 2.6 GB', destructive: false });
    const said = words(asked[0].msg);
    expect(said).toContain('387 update packages');
    expect(said).toContain('System logs from November 2 to November 27 Everything since November 28 stays.');
    expect(said).not.toContain('old version');
    const cleaned = asked[0].ok();
    expect(mount().querySelector('#sdk-foot-said')?.textContent).toContain('Cleaning up.');
    await cleaned;
    expect(api.post).toHaveBeenCalledWith('/api/system/disk/clean', {}, { confirmed: true, timeout: 0 });
    const page = words(mount().innerHTML);
    expect(page).toContain('2.6 GB came free');
    expect(page).toContain('The disk was 45% full and is now 44% full.');
    expect(page).toContain('387 update packages Removed');
    expect(mount().querySelector('#sdk-clean')).toBeNull();
  });

  it('says so when an update began meanwhile, and when the server fails', async () => {
    api.get.mockResolvedValue(seen());
    api.post.mockResolvedValueOnce({ waits: 'debian' });
    await renderSystemDisk();
    /** @type {HTMLElement} */ (mount().querySelector('#sdk-clean')).click();
    await asked[0].ok();
    expect(mount().textContent).toContain('Debian’s updates are being installed.');
    api.post.mockRejectedValueOnce(new Error('no answer'));
    await renderSystemDisk();
    /** @type {HTMLElement} */ (mount().querySelector('#sdk-clean')).click();
    await asked[1].ok();
    expect(/** @type {HTMLButtonElement} */ (mount().querySelector('#sdk-clean')).disabled).toBe(false);
  });

  it('says a clean-up runs, not that it has to wait for itself, and one sentence for everything else', () => {
    const busy = 'Kiboto is changing its own files. Try again in a few minutes.';
    const running = words(String(systemDiskHtml(seen({ waits: 'kiboto', running: true }))));
    expect(running).toContain('Cleaning up.');
    expect(running).not.toContain(busy);
    expect(words(String(systemDiskHtml(seen({ waits: 'kiboto' }))))).toContain(busy);
  });

  it('escapes what the server names', () => {
    const bad = seen({ drive: { ...seen().drive, label: '<img src=x>', label_key: 'none-such' } });
    expect(String(systemDiskHtml(bad))).not.toContain('<img');
    expect(askHtml(seen())).toContain('This goes, and does not come back:');
  });

  it('puts the switch back when it was not saved', async () => {
    api.get.mockResolvedValue(seen());
    api.put.mockRejectedValueOnce(new Error('no'));
    await renderSystemDisk();
    const itself = /** @type {HTMLInputElement} */ (mount().querySelector('#sdk-by-itself'));
    expect(itself.checked).toBe(true);
    itself.click();
    await vi.waitFor(() => expect(itself.disabled).toBe(false));
    expect(api.put).toHaveBeenCalledWith('/api/system/disk/by-itself', { on: false });
    expect(itself.checked).toBe(true);
  });

  it('offers another try when the disk could not be looked at', async () => {
    api.get.mockRejectedValueOnce(new Error('no answer')).mockResolvedValue(seen());
    await renderSystemDisk();
    /** @type {HTMLElement} */ (mount().querySelector('[data-try-again]')).click();
    await vi.waitFor(() => expect(mount().textContent).toContain('Make room'));
  });
});
