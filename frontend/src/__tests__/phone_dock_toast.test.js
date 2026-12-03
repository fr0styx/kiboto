import { describe, it, expect, afterEach } from 'vitest';

const { showDockToast } = await import('../components/dock/notifications.js');

describe('a dock message on a phone', () => {
  afterEach(() => {
    document.body.className = '';
    document.body.innerHTML = '';
  });

  it('comes in under the top bar, never 76px from the bottom under the tab bar', () => {
    document.body.classList.add('phone-shell');
    showDockToast('Saved');
    const c = document.getElementById('global-toast-container');
    expect(c.style.bottom).toBe('auto');
    expect(c.style.bottom).not.toBe('76px');
    expect(c.style.transform).toBe('translateX(-50%)');
  });

  it('keeps its place above the dock on a desktop', () => {
    showDockToast('Saved');
    const c = document.getElementById('global-toast-container');
    expect(c.style.top).toBe('auto');
    expect(c.style.bottom).toMatch(/px$/);
  });
});
