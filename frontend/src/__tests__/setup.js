import { afterAll, vi } from 'vitest';

// 1. Global ResizeObserver mock for jsdom test isolation
if (typeof globalThis.ResizeObserver === 'undefined') {
  globalThis.ResizeObserver = class ResizeObserver {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
}

// jsdom has no scrollIntoView; code that scrolls a row into view would throw in whichever test runs next
if (typeof Element !== 'undefined' && !Element.prototype.scrollIntoView) {
  Element.prototype.scrollIntoView = function scrollIntoView() {};
}

// 2. Global HTMLCanvasElement 2D Context mock to eliminate jsdom canvas warning spam
if (typeof HTMLCanvasElement !== 'undefined') {
  HTMLCanvasElement.prototype.getContext = vi.fn(() => ({
    fillRect: vi.fn(),
    clearRect: vi.fn(),
    fillText: vi.fn(),
    strokeText: vi.fn(),
    getImageData: vi.fn(() => ({ data: new Uint8ClampedArray(4) })),
    putImageData: vi.fn(),
    createImageData: vi.fn(() => []),
    setTransform: vi.fn(),
    drawImage: vi.fn(),
    save: vi.fn(),
    restore: vi.fn(),
    beginPath: vi.fn(),
    moveTo: vi.fn(),
    lineTo: vi.fn(),
    closePath: vi.fn(),
    stroke: vi.fn(),
    strokeRect: vi.fn(),
    fill: vi.fn(),
    arc: vi.fn(),
    measureText: vi.fn(() => ({ width: 0 })),
    canvas: { width: 640, height: 172 },
  }));
}

// English strings load lazily in the app (first-load budget); tests read them right away
const { loadLanguage, loadRestOfLanguage } = await import('../i18n.js');
await loadLanguage('en');
// tests run as someone signed in: a language loads whole, not only its sign-in words (UI-19)
await loadRestOfLanguage();

// A timer or promise a test file left behind can still log after its last test. Vitest sends
// each console line to the main process, and a line sent while the worker is closing fails the
// whole run ("Closing rpc while onUserConsoleLog was pending") although every test passed.
// Once a file's tests are done, its late console output is dropped instead.
afterAll(() => {
  for (const level of ['log', 'info', 'warn', 'error', 'debug']) console[level] = () => {};
});

// A test that calls code which starts an import() it doesn't wait for (a route, a lazy window) left
// that import running after the file's last test; on a slow machine it then failed the run ("Vite
// module runner has been closed") although every test passed. Every file now waits for them first.
afterAll(() => vi.dynamicImportSettled());
