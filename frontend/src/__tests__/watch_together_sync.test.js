/** Watch together: the play state, the clock and drift correction (components/player/watch-sync.js). */
import { describe, it, expect, vi } from 'vitest';
import {
  HARD_S,
  NUDGE,
  POLL_MS,
  TICK_S,
  clockOffset,
  correction,
  createSync,
  expectedAt,
  localChange,
} from '../components/player/watch-sync.js';

function fakePlayer(pos = 0, playing = false) {
  const p = {
    pos,
    on: playing,
    rate: 1,
    seeks: [],
    now: () => p.pos,
    playing: () => p.on,
    play: vi.fn(() => {
      p.on = true;
    }),
    pause: vi.fn(() => {
      p.on = false;
    }),
    seek: vi.fn((s) => {
      p.pos = s;
      p.seeks.push(s);
    }),
    setRate: vi.fn((r) => {
      p.rate = r;
    }),
  };
  return p;
}

function fakeClock(start = 1000) {
  const c = { t: start, now: () => c.t };
  return c;
}

describe('where the film should be', () => {
  it('moves with the server clock while playing, never before its position', () => {
    const st = { playing: true, position: 10, rate: 1, at: 100 };
    expect(expectedAt(st, 104)).toBe(14);
    expect(expectedAt(st, 90)).toBe(10);
    expect(expectedAt({ ...st, playing: false }, 200)).toBe(10);
    expect(expectedAt(null, 5)).toBe(0);
  });

  it('works out the clock offset from the ping with the shortest round trip', () => {
    const samples = [
      { sent: 100, recv: 100.4, server: 150.3 }, // slow: says 50.1
      { sent: 200, recv: 200.02, server: 250.01 }, // quick: says 50.0
    ];
    expect(clockOffset(samples)).toBeCloseTo(50, 5);
    expect(clockOffset([])).toBe(0);
    expect(clockOffset([{ sent: 2, recv: 1, server: 9 }])).toBe(0);
  });
});

describe('correcting drift', () => {
  it('leaves a small difference, plays faster or slower for a middle one, jumps for a big one', () => {
    expect(correction(10, 10.1, true)).toEqual({ seek: null, rate: 1 });
    expect(correction(10, 10.8, true)).toEqual({ seek: null, rate: 1 + NUDGE });
    expect(correction(10.8, 10, true)).toEqual({ seek: null, rate: 1 - NUDGE });
    expect(correction(10, 10 + HARD_S + 1, true)).toEqual({ seek: 10 + HARD_S + 1, rate: 1 });
    expect(correction(10, 12, false)).toEqual({ seek: 12, rate: 1 });
    expect(correction(10, 10.3, false)).toEqual({ seek: null, rate: 1 });
  });

  it('tells a play, a pause and a seek apart from playing on', () => {
    const last = { playing: true, position: 10, at: 0 };
    expect(localChange(last, { playing: true, position: 11, at: 1 })).toBeNull();
    expect(localChange(last, { playing: false, position: 11, at: 1 })).toEqual({ action: 'pause', position: 11 });
    expect(localChange({ ...last, playing: false }, { playing: true, position: 10, at: 1 })).toEqual({
      action: 'play',
      position: 10,
    });
    expect(localChange(last, { playing: true, position: 60, at: 1 })).toEqual({ action: 'seek', position: 60 });
    expect(localChange(null, last)).toBeNull();
  });
});

describe('a guest follows the host', () => {
  it('starts, jumps and nudges to stay in step, and plays and pauses with the state', () => {
    const p = fakePlayer(0, false);
    const c = fakeClock();
    const sync = createSync({ player: p, send: vi.fn(), clock: c.now, me: 'g1' });
    sync.setOffset(5); // the server is 5 s ahead
    sync.receive({ playing: true, position: 30, rate: 1, at: 1005 });
    expect(p.play).toHaveBeenCalled();
    expect(p.seeks).toEqual([30]);
    c.t += 4; // after the settle time, the player fell behind by 0.6 s
    p.pos = 33.4;
    sync.step();
    expect(p.rate).toBe(1 + NUDGE);
    p.pos = 34;
    sync.step();
    expect(p.rate).toBe(1);
    sync.receive({ playing: false, position: 34, rate: 1, at: 1009, action: 'pause', who: 'host' });
    expect(p.pause).toHaveBeenCalled();
    expect(sync.offset).toBe(5);
  });

  it('puts back a guest who pauses on their own while the host keeps control', () => {
    const p = fakePlayer(10, true);
    const c = fakeClock();
    const send = vi.fn();
    const sync = createSync({ player: p, send, clock: c.now });
    sync.receive({ playing: true, position: 10, rate: 1, at: 1000 });
    c.t += 4;
    p.pos = 14;
    p.on = false;
    sync.step();
    expect(send).not.toHaveBeenCalled();
    expect(p.on).toBe(true);
  });

  it('waits for a player that is still loading', () => {
    const p = { ...fakePlayer(0, false), settled: () => false };
    const c = fakeClock();
    const sync = createSync({ player: p, send: vi.fn(), clock: c.now });
    sync.receive({ playing: true, position: 0, rate: 1, at: 1000 });
    c.t += 10;
    sync.step();
    expect(p.seek).not.toHaveBeenCalled();
  });

  it('sends its own changes while the host shares control, and does not apply them again', () => {
    const p = fakePlayer(10, true);
    const c = fakeClock();
    const send = vi.fn();
    const sync = createSync({ player: p, send, clock: c.now, me: 'g1', canControl: () => true });
    sync.receive({ playing: true, position: 10, rate: 1, at: 1000 });
    c.t += 4;
    sync.step(); // nothing changed yet: last look is taken
    p.pos = 14;
    p.on = false;
    c.t += 0.5;
    sync.step();
    expect(send).toHaveBeenCalledWith('pause', 14);
    expect(p.on).toBe(false); // the guest's own pause is not undone
    sync.receive({ playing: false, position: 99, rate: 1, at: c.t, action: 'pause', who: 'g1' });
    expect(p.seeks).toEqual([]);
  });
});

describe('the host leads', () => {
  it('sends play, pause and seek, and says where it is every few seconds', () => {
    const p = fakePlayer(0, false);
    const c = fakeClock();
    const send = vi.fn();
    const sync = createSync({ player: p, send, clock: c.now, host: true, me: 'host' });
    sync.receive({ playing: false, position: 0, rate: 1, at: 1000, action: 'tick' });
    sync.start();
    p.on = true;
    c.t += 0.5;
    sync.step();
    expect(send).toHaveBeenLastCalledWith('play', 0);
    c.t += TICK_S;
    p.pos = TICK_S;
    sync.step();
    expect(send).toHaveBeenLastCalledWith('tick', TICK_S);
    p.pos = 300;
    c.t += 0.5;
    sync.step();
    expect(send).toHaveBeenLastCalledWith('seek', 300);
    sync.stop();
    expect(p.setRate).not.toHaveBeenCalled(); // the host is never corrected
  });

  it("follows someone else's seek while sharing control, but not its own echo or ticks", () => {
    const p = fakePlayer(50, true);
    const c = fakeClock();
    const send = vi.fn();
    const sync = createSync({ player: p, send, clock: c.now, host: true, me: 'host' });
    sync.receive({ playing: true, position: 50, rate: 1, at: 1000, action: 'tick', who: 'host' });
    sync.receive({ playing: true, position: 500, rate: 1, at: 1000, action: 'seek', who: 'host' });
    expect(p.seeks).toEqual([]);
    sync.receive({ playing: true, position: 200, rate: 1, at: 1000, action: 'seek', who: 'g7' });
    expect(p.seeks).toEqual([200]);
    c.t += 0.5;
    p.pos = 200.5;
    sync.step();
    expect(send).not.toHaveBeenCalledWith('seek', expect.anything()); // the jump it was told to make is not sent back
  });

  it('polls on a timer until stopped', () => {
    const timers = { setInterval: vi.fn(() => 7), clearInterval: vi.fn() };
    const sync = createSync({ player: fakePlayer(), send: vi.fn(), timers });
    sync.start();
    expect(timers.setInterval).toHaveBeenCalledWith(expect.any(Function), POLL_MS);
    sync.stop();
    expect(timers.clearInterval).toHaveBeenCalledWith(7);
    sync.receive(null);
    expect(sync.remote).toBeNull();
  });
});
