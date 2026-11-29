/**
 * Lazy loaders for direct-mode stylesheets (LCD / VM console) and drawer controls
 * so they stay off the sign-in and first-paint bundle (FE-01 / B6).
 */

export function initFanControl() {
  return import('./components/fan-control.js').then((m) => m.initFanControl()).catch(() => {});
}

export function initLedControl() {
  return import('./components/led-control.js').then((m) => m.initLedControl()).catch(() => {});
}

export function initLcdDirectStyles() {
  return import('./lcd-direct.css').catch(() => {});
}

export function initVmConsoleDirectStyles() {
  return import('./vm-console-direct.css').catch(() => {});
}
