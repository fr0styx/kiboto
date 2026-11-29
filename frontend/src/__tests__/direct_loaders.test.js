import { describe, expect, it, vi } from 'vitest';

vi.mock('../components/fan-control.js', () => ({ initFanControl: vi.fn() }));
vi.mock('../components/led-control.js', () => ({ initLedControl: vi.fn() }));
vi.mock('../lcd-direct.css', () => ({}));
vi.mock('../vm-console-direct.css', () => ({}));

import { initFanControl as rawFan } from '../components/fan-control.js';
import { initLedControl as rawLed } from '../components/led-control.js';
import { initFanControl, initLcdDirectStyles, initLedControl, initVmConsoleDirectStyles } from '../direct-loaders.js';

describe('direct-loaders', () => {
  it('lazily initializes fan and LED controls', async () => {
    await initFanControl();
    await initLedControl();
    expect(rawFan).toHaveBeenCalledTimes(1);
    expect(rawLed).toHaveBeenCalledTimes(1);
  });

  it('lazily loads direct-mode stylesheets without throwing', async () => {
    await expect(initLcdDirectStyles()).resolves.toBeDefined();
    await expect(initVmConsoleDirectStyles()).resolves.toBeDefined();
  });
});
