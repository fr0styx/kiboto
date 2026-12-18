import { describe, it, expect, vi } from 'vitest';
import { lazyWindow } from '../lazy-windows.js';
import { OPEN_WINDOWS_KEY } from '../components/dock.js';

describe('lazy windows (FE-02)', () => {
  it('loads the module on first click, then forwards to the real opener', async () => {
    document.body.innerHTML = '<div id="x-icon"></div>';
    const real = vi.fn();
    const init = vi.fn(() => {
      window.openX = real;
    });
    const load = vi.fn(() => Promise.resolve({ initX: init }));
    lazyWindow({ id: 'x', iconId: 'x-icon', load, init: 'initX', globals: ['openX'], openGlobal: 'openX' });
    expect(load).not.toHaveBeenCalled();
    document.getElementById('x-icon').click();
    await vi.waitFor(() => expect(real).toHaveBeenCalledTimes(1));
    await window.openX();
    expect(load).toHaveBeenCalledTimes(1);
    expect(init).toHaveBeenCalledTimes(1);
  });

  it('does not double-launch saved windows on registration (window-session owns restoration)', async () => {
    localStorage.setItem(OPEN_WINDOWS_KEY, JSON.stringify({ windows: { y: { open: true } } }));
    const load = vi.fn(() => Promise.resolve({ initY: vi.fn() }));
    lazyWindow({
      id: 'y',
      load,
      init: 'initY',
      globals: ['openY'],
      openGlobal: 'openY',
    });
    await new Promise((r) => setTimeout(r, 20));
    expect(load).not.toHaveBeenCalled();
    localStorage.removeItem(OPEN_WINDOWS_KEY);
  });
});
