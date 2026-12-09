import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('../components/fan-control.js', () => ({ initFanControl: vi.fn() }));
vi.mock('../components/led-control.js', () => ({ initLedControl: vi.fn() }));
vi.mock('../components/events.js', () => ({ initEvents: vi.fn() }));
vi.mock('../components/time-picker.js', () => ({ initGlassTimePickers: vi.fn() }));
vi.mock('../components/screensaver.js', () => ({ initScreensaverSystem: vi.fn() }));
vi.mock('../components/drive-health.js', () => ({ openDriveHealth: vi.fn() }));
vi.mock('../lcd-direct.css', () => ({}));
vi.mock('../vm-console-direct.css', () => ({}));

import { initFanControl as rawFan } from '../components/fan-control.js';
import { initLedControl as rawLed } from '../components/led-control.js';
import { initEvents as rawEvents } from '../components/events.js';
import { initGlassTimePickers as rawTp } from '../components/time-picker.js';
import { initScreensaverSystem as rawSs } from '../components/screensaver.js';
import { openDriveHealth as rawDh } from '../components/drive-health.js';
import { KibotoEventBus } from '../event-bus.js';
import {
  initDriveHealthLazy,
  initFanControl,
  initGlassTimePickersLazy,
  initLcdDirectStyles,
  initLedControl,
  initManagementExtrasLazy,
  initScreensaverLazy,
  initVmConsoleDirectStyles,
} from '../direct-loaders.js';

beforeEach(() => {
  vi.clearAllMocks();
});

describe('direct-loaders', () => {
  it('lazily initializes fan, LED, management extras, time picker, and screensaver modules', async () => {
    await initFanControl();
    await initLedControl();
    await initGlassTimePickersLazy();
    await initScreensaverLazy();
    await initManagementExtrasLazy();
    expect(rawFan).toHaveBeenCalledTimes(1);
    expect(rawLed).toHaveBeenCalledTimes(1);
    expect(rawEvents).toHaveBeenCalledTimes(1);
    expect(rawTp).toHaveBeenCalledTimes(2);
    expect(rawSs).toHaveBeenCalledTimes(1);
  });

  it('lazily loads direct-mode stylesheets without throwing', async () => {
    await expect(initLcdDirectStyles()).resolves.toBeDefined();
    await expect(initVmConsoleDirectStyles()).resolves.toBeDefined();
  });

  it('lazily opens Drive Health on modal:smart:open with object or string detail', async () => {
    initDriveHealthLazy();
    KibotoEventBus.emit('modal:smart:open', { dev: '/dev/sda' });
    KibotoEventBus.emit('modal:smart:open', '/dev/nvme0n1');
    await new Promise((r) => setTimeout(r, 0));
    KibotoEventBus.emit('modal:smart:open', { view: 'settings' });
    await new Promise((r) => setTimeout(r, 0));
    expect(rawDh).toHaveBeenCalledWith('/dev/sda', undefined);
    expect(rawDh).toHaveBeenCalledWith('/dev/nvme0n1', '');
    expect(rawDh).toHaveBeenCalledWith(undefined, 'settings'); // Drive Health's own Settings
  });
});
