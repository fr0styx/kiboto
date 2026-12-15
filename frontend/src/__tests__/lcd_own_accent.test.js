/** Owner photo, 15 Dec: "Your own colour" must reach every accent of the screen, as the device's drawer does. */
import { describe, it, expect } from 'vitest';

const { ownAccent, applyLcdTheme } = await import('../components/desktop-theme.js');

describe('the screen under "Your own colour"', () => {
  it('sets rings and bars (--ok) too, and leans the quiet text and tracks towards it', () => {
    const own = ownAccent('#FFD000', '#94a3b8', '#0b1118');
    expect(own['--ok']).toBe('#ffd000');
    expect(own['--ok2']).toBe('#ffd000');
    expect(own['--brand']).toBe('#ffd000');
    expect(own['--muted']).toBe('#caba5c'); // the same numbers as lcd_pil.own_accent
    expect(own['--track']).toBe('#413b13');
  });

  it('is put on the web screen, and taken off again when the own colour is cleared', () => {
    document.body.innerHTML = '<div id="screen"></div>';
    const screen = /** @type {HTMLElement} */ (document.getElementById('screen'));
    applyLcdTheme('cyber', '#ffd000', true);
    expect(screen.style.getPropertyValue('--ok')).toBe('#ffd000');
    expect(screen.style.getPropertyValue('--track')).not.toBe('');
    applyLcdTheme('cyber', '', true);
    expect(screen.style.getPropertyValue('--ok')).toBe('');
    expect(screen.style.getPropertyValue('--muted')).toBe('');
  });
});
