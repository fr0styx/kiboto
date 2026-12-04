/** Live folders (ADR 0019): the transfers stream's dir_changed reaches File Explorer as fm:live. */
import { describe, it, expect, vi, afterEach } from 'vitest';

class FakeSource {
  static last = /** @type {FakeSource | null} */ (null);
  constructor(url) {
    this.url = url;
    /** @type {Record<string, (e: any) => void>} */
    this.handlers = {};
    FakeSource.last = this;
  }
  addEventListener(name, fn) {
    this.handlers[name] = fn;
  }
  close() {}
}

describe('the transfers stream and live folders', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('passes a followed folder’s change on, and ignores a malformed one', async () => {
    vi.stubGlobal('EventSource', FakeSource);
    const { transferCenter } = await import('../components/transfer-center.js');
    const { KibotoEventBus } = await import('../event-bus.js');
    const seen = vi.fn();
    KibotoEventBus.on('fm:live', seen);
    transferCenter.connect();
    const source = /** @type {FakeSource} */ (FakeSource.last);
    expect(source.url).toBe('/api/fs/transfers/stream');
    source.handlers.dir_changed({ data: JSON.stringify({ event: 'dir_changed', dirs: ['/a'], asleep: true }) });
    expect(seen.mock.calls[0][0]).toEqual({ event: 'dir_changed', dirs: ['/a'], asleep: true });
    source.handlers.dir_changed({ data: '{not json' });
    source.handlers.dir_changed({ data: JSON.stringify({ event: 'dir_changed' }) });
    expect(seen).toHaveBeenCalledTimes(1);
    KibotoEventBus.off('fm:live', seen);
  });
});
