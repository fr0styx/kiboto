// The themes moved out of the telemetry dashboard (first-load headroom, 18 Nov): they still apply at
// start-up, leave the wallpaper alone, and colour the desktop from an own accent.
import { describe, it, expect, afterEach } from 'vitest';
import { applyDesktopTheme, hexToRgb } from '../components/desktop-theme.js';
import * as dashboard from '../components/dashboard.js';
import { fitAccent } from '../accent-fit.js';

const wp = () => document.getElementById('desktop-wallpaper');

describe('desktop themes, split from the dashboard', () => {
  afterEach(() => {
    try {
      localStorage.clear();
    } catch {
      /* no storage */
    }
    document.body.innerHTML = '';
    document.documentElement.removeAttribute('style');
  });

  it('the dashboard still offers the same functions to its callers', () => {
    expect(dashboard.applyDesktopTheme).toBe(applyDesktopTheme);
    expect(dashboard.hexToRgb).toBe(hexToRgb);
    expect(hexToRgb('#369')).toEqual({ r: 51, g: 102, b: 153 });
    expect(hexToRgb('nope')).toBeNull();
  });

  it('the theme leaves the wallpaper alone', () => {
    document.body.innerHTML = '<div id="desktop-wallpaper"></div>';
    wp().style.backgroundImage = 'url("a.jpg")';
    applyDesktopTheme('yak'); // a hidden theme, removed
    expect(document.body.classList.contains('theme-yak')).toBe(false);
    applyDesktopTheme('fjord');
    expect(wp().style.backgroundImage).toContain('a.jpg');
  });

  it('an own accent colours the desktop', () => {
    document.body.innerHTML = '<div id="desktop-wallpaper"></div>';
    applyDesktopTheme('lagoon', '#ffbe40'); // reads on dark panels as it is
    const styles = (document.documentElement.getAttribute('style') || '') + (document.body.getAttribute('style') || '');
    expect(styles).toContain('255, 190, 64');
    applyDesktopTheme('lagoon', '#336699'); // too dark for dark mode: lightened, same hue (A11-UX-1)
    expect(document.body.style.getPropertyValue('--brand')).toBe(fitAccent('#336699', true));
    expect(fitAccent('#336699', true)).not.toBe('#336699');
  });
});
