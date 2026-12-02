import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() } }));
const { api } = await import('../api.js');
const { ownVersionsBar } = await import('../components/fm-own-versions.js');
const { ownDaysHtml, openOwnVersions, openSnapshotBrowser } = await import('../components/snapshot-browser.js');

function fmWith() {
  document.body.innerHTML = '<div id="w"><div class="fm-header-row"><span id="mt"></span></div></div>';
  return { windowEl: document.getElementById('w'), colMtime: document.getElementById('mt') };
}

describe("a person's own folder offers its earlier versions (E3)", () => {
  beforeEach(() => vi.clearAllMocks());

  it('shows the bar only at the top of their own folder', () => {
    const fm = fmWith();
    const open = vi.fn();
    expect(ownVersionsBar(fm, { own_folder: false }, open)).toBeNull();
    const bar = ownVersionsBar(fm, { own_folder: true }, open);
    expect(bar.hidden).toBe(false);
    bar.querySelector('button').click();
    expect(open).toHaveBeenCalled();
    ownVersionsBar(fm, {}, open);
    expect(bar.hidden).toBe(true);
  });

  it('lists the days, or says there are none', () => {
    expect(ownDaysHtml([])).toContain('No earlier versions');
    const html = ownDaysHtml([{ name: 'homes.alice@auto-20261201-0100', created_at: 1764550800 }]);
    expect(html).toContain('data-snap-own="homes.alice@auto-20261201-0100"');
  });

  it('opens a day through the person’s own routes, with no rollback', async () => {
    HTMLDialogElement.prototype.showModal ||= function () {
      this.setAttribute('open', '');
    };
    api.get.mockImplementation((url) =>
      Promise.resolve(
        url === '/api/snapshots/mine'
          ? { snapshots: [{ name: 'homes.alice@auto-20261201-0100', created_at: 1764550800 }] }
          : { snapshot: 'x', path: '', entries: [] }
      )
    );
    await openOwnVersions();
    document.querySelector('[data-snap-own]').click();
    await Promise.resolve();
    expect(api.get).toHaveBeenCalledWith('/api/snapshots/mine/homes.alice%40auto-20261201-0100/browse?path=');
    expect(document.querySelector('[data-snap-rollback]')).toBeNull();
  });

  it('an administrator’s browser keeps the share routes', async () => {
    api.get.mockResolvedValue({ snapshot: 'x', path: '', entries: [] });
    await openSnapshotBrowser('Media@auto-20261201-0100');
    expect(api.get).toHaveBeenCalledWith('/api/snapshots/Media%40auto-20261201-0100/browse?path=');
    expect(document.querySelector('[data-snap-rollback]')).not.toBeNull();
  });
});
