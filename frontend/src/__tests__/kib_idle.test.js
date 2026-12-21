import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { bindIdleGestures } from '../components/kib-idle.js';

let button, stop;
let reduced;
let onMotion;
beforeEach(() => {
  vi.useFakeTimers();
  vi.spyOn(Math, 'random').mockReturnValue(0);
  reduced = false;
  vi.stubGlobal('matchMedia', () => ({
    matches: reduced,
    addEventListener: (_evt, fn) => {
      onMotion = fn;
    },
    removeEventListener: () => {
      onMotion = null;
    },
  }));
  button = document.createElement('button');
  button.dataset.state = 'idle';
  document.body.append(button);
  stop = bindIdleGestures(button);
});
afterEach(() => {
  stop();
  button.remove();
  document.body.removeAttribute('data-performance-mode');
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
});
const tick = async (ms = 0) => {
  await Promise.resolve();
  await vi.advanceTimersByTimeAsync(ms);
};
it('lets the eyes lead the tilt, with a rest, even as identical telemetry arrives', async () => {
  for (let i = 0; i < 5; i++) {
    button.dataset.state = 'idle';
    await tick(1000);
  }
  expect(button.dataset.gesture).toBe('peek-left');
  await tick(2100);
  expect(button.dataset.gesture).toBeUndefined();
  await tick(10500);
  expect(button.dataset.gesture).toBe('tilt-right');
  await tick(12600);
  expect(button.dataset.gesture).toBe('bob');
  stop();
  expect(button.dataset.gesture).toBeUndefined();
  expect(vi.getTimerCount()).toBe(0);
  expect(onMotion).toBeNull();
});
it('releases the dock immediately to a real job, an alert, or standby', async () => {
  await tick(4600);
  expect(button.dataset.gesture).toBeTruthy();
  for (const state of ['indexing', 'thinking', 'alert']) {
    button.dataset.state = state;
    await tick(32000);
    expect(button.dataset.gesture).toBeUndefined();
    expect(vi.getTimerCount()).toBe(0);
  }
  button.dataset.state = 'standby';
  await tick(26100);
  expect(button.dataset.gesture).toBe('nod');
  button.dataset.alert = '1';
  await tick();
  expect(button.dataset.gesture).toBeUndefined();
  expect(vi.getTimerCount()).toBe(0);
});
it('yields to the pointer and keyboard, hides cleanly, and stops for reduced motion', async () => {
  await tick(4600);
  button.dispatchEvent(new Event('pointerenter'));
  expect(button.dataset.gesture).toBeUndefined();
  button.dispatchEvent(new Event('pointerleave'));
  button.focus();
  await tick(18000);
  expect(button.dataset.gesture).toBeUndefined();
  button.blur();
  await tick(10600);
  expect(button.dataset.gesture).toBeTruthy();
  reduced = true;
  onMotion({ matches: true });
  expect(button.dataset.gesture).toBeUndefined();
  expect(vi.getTimerCount()).toBe(0);
  reduced = false;
  onMotion({ matches: false });
  button.hidden = true;
  await tick(20000);
  expect(vi.getTimerCount()).toBe(0);
});
it('uses longer rests with Solid windows and no work in a hidden tab', async () => {
  document.body.dataset.performanceMode = 'eco';
  await tick(4600);
  expect(button.dataset.gesture).toBe('peek-left');
  await tick(20000);
  expect(button.dataset.gesture).toBeUndefined();
  await tick(9000);
  expect(button.dataset.gesture).toBe('tilt-right');
  vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
  document.dispatchEvent(new Event('visibilitychange'));
  expect(button.dataset.gesture).toBeUndefined();
  expect(vi.getTimerCount()).toBe(0);
});
