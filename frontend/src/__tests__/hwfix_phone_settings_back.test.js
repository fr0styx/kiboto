import { describe, it, expect, afterEach } from 'vitest';
import { enablePhoneShell } from '../components/phone-shell.js';

const tick = () => new Promise((r) => setTimeout(r, 40));

// 15 Dec: on a phone, Settings › Hardware wrote #/settings/hardware/hardware on the entry under the
// page's Back entry. Closing the page went back to that entry, the address changed to the Settings
// page again and the router opened it again: the tabs and Back could not leave the page.
describe('a phone page opened from a #/settings address', () => {
  afterEach(() => {
    enablePhoneShell(false);
    history.replaceState(null, '', window.location.pathname);
  });

  it('leaves the address off the entry under its Back entry, and keeps it on the page entry', async () => {
    document.body.innerHTML = '';
    enablePhoneShell(true);
    history.replaceState(null, '', `${window.location.pathname}#/settings/hardware/hardware`);
    const w = document.createElement('div');
    w.className = 'os-window';
    w.id = 'management-window';
    w.style.zIndex = '1000';
    document.body.appendChild(w);
    await tick();
    expect(history.state).toEqual({ zettPhonePage: true });
    expect(window.location.hash).toBe('#/settings/hardware/hardware');
    history.back();
    await new Promise((r) => setTimeout(r, 80));
    expect(window.location.hash).toBe('');
  });
});
