/** OS9-UI-4: a transfers stream the browser closed for good (423 after a lock) is opened again. */
import { describe, it, expect, vi, afterEach } from 'vitest';

class FakeSource {
  static all = /** @type {FakeSource[]} */ ([]);
  constructor(url) {
    this.url = url;
    this.readyState = 1;
    /** @type {Record<string, (e: any) => void>} */
    this.handlers = {};
    FakeSource.all.push(this);
  }
  addEventListener(name, fn) {
    this.handlers[name] = fn;
  }
  close() {
    this.readyState = 2;
  }
}

vi.stubGlobal('EventSource', FakeSource);
// loaded before the clock is faked, so nothing the modules start at import waits on it
const { transferCenter } = await import('../components/transfer-center.js');
const { KibotoEventBus } = await import('../event-bus.js');

describe('the transfers stream after a lock', () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it('reconnects after a growing wait, and at once after unlocking', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    transferCenter.connect();
    const first = FakeSource.all.at(-1);
    const count = () => FakeSource.all.length;
    const before = count();

    // a dropped connection the browser retries itself: nothing to do
    first.handlers.error({});
    expect(transferCenter.source).toBe(first);

    // closed for good (a proxy's 502): reconnects after 2 s, then after 4 s
    first.readyState = 2;
    first.handlers.error({});
    expect(transferCenter.source).toBeNull();
    vi.advanceTimersByTime(1999);
    expect(count()).toBe(before);
    vi.advanceTimersByTime(1);
    expect(count()).toBe(before + 1);
    const second = FakeSource.all.at(-1);
    second.readyState = 2;
    second.handlers.error({});
    vi.advanceTimersByTime(3999);
    expect(count()).toBe(before + 1);
    vi.advanceTimersByTime(1);
    expect(count()).toBe(before + 2);

    // locked: the refused stream waits for unlocking instead of retrying
    const third = FakeSource.all.at(-1);
    third.handlers.snapshot({ data: JSON.stringify({ tasks: [] }) }); // opened: the wait starts over
    KibotoEventBus.emit('auth:locked');
    third.readyState = 2;
    third.handlers.error({});
    vi.advanceTimersByTime(120000);
    expect(count()).toBe(before + 2);
    KibotoEventBus.emit('auth:unlocked');
    expect(count()).toBe(before + 3);
    expect(transferCenter.source).toBe(FakeSource.all.at(-1));

    // unlocking with a stream still open leaves it alone
    KibotoEventBus.emit('auth:unlocked');
    expect(count()).toBe(before + 3);
  });
});
