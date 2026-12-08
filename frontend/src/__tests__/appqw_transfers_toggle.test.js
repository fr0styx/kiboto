/**
 * Transfers opened from Start, the top bar or a link: the panel connects to the live list itself
 * (before, only a File Explorer window connected it, so it stayed empty), and Start's entry closes
 * it again like the File Explorer's button. The transfers are shown in the top bar's ⇅ panel.
 */
import { describe, it, expect, vi } from 'vitest';

class FakeSource {
  static all = /** @type {FakeSource[]} */ ([]);
  constructor(url) {
    this.url = url;
    this.readyState = 1;
    FakeSource.all.push(this);
  }
  addEventListener() {}
  close() {
    this.readyState = 2;
  }
}

vi.stubGlobal('EventSource', FakeSource);
vi.mock('../api.js', () => ({ api: { get: vi.fn(async () => ({ active: [], history: [] })), post: vi.fn() } }));
vi.mock('../components/dock.js', () => ({
  bringToFront: vi.fn(),
  makeDraggable: vi.fn(),
  applyWindowSnap: vi.fn(),
  restoreWindowSnap: vi.fn(),
}));
const { transferCenter } = await import('../components/transfer-center.js');
const { ROUTES } = await import('../router.js');
const { KibotoEventBus } = await import('../event-bus.js');
await import('../components/jobs-centre.js'); // the top bar's ⇅ panel, where the transfers are shown
const panelShown = () => !(/** @type {HTMLElement} */ (document.getElementById('jobs-centre-window')).hidden);

describe('the Transfers panel on its own', () => {
  it('opening it connects to the live list once; closing it keeps the stream', () => {
    expect(transferCenter.source).toBeNull();
    expect(transferCenter.toggle()).toBe(true);
    expect(panelShown()).toBe(true);
    expect(FakeSource.all).toHaveLength(1);
    expect(FakeSource.all[0].url).toContain('/api/fs/transfers/stream');
    expect(transferCenter.toggle()).toBe(false);
    expect(panelShown()).toBe(false);
    expect(transferCenter.toggle(true)).toBe(true);
    expect(FakeSource.all).toHaveLength(1); // the open stream is reused
    transferCenter.toggle(false);
  });

  it("File Explorer's button opens it and, pressed again, closes it; #/transfers opens it", async () => {
    transferCenter.toggle(false);
    transferCenter.toggle();
    expect(transferCenter.isOpen).toBe(true);
    expect(panelShown()).toBe(true);
    transferCenter.toggle();
    expect(transferCenter.isOpen).toBe(false);
    expect(panelShown()).toBe(false);
    const asked = [];
    const off = KibotoEventBus.on('app:open', (d) => asked.push(d));
    ROUTES.transfers(); // Transfers left Start: its old link goes to the panel (VIEW_ALIASES)
    off?.();
    expect(asked).toEqual([{ id: 'transfers' }]);
  });
});
