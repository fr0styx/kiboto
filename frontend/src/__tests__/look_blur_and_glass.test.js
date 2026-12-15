import { describe, it, expect, beforeEach } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';
import {
  applyWallpaperReadability,
  blurFromPosition,
  positionFromBlur,
  WALLPAPER_BLUR_MAX,
} from '../components/wallpapers.js';

describe('background blur: a curve in half pixels', () => {
  it('the first half of the slider covers the light blurs, the end is the strongest', () => {
    expect(blurFromPosition(0)).toBe(0);
    expect(blurFromPosition(10)).toBe(0.5);
    expect(blurFromPosition(25)).toBe(2);
    expect(blurFromPosition(50)).toBe(7.5);
    expect(blurFromPosition(100)).toBe(WALLPAPER_BLUR_MAX);
    for (let p = 0; p <= 100; p++) expect((blurFromPosition(p) * 2) % 1).toBe(0); // half pixels
    for (const px of [0, 0.5, 2, 7.5, 15, 30])
      expect(Math.abs(blurFromPosition(positionFromBlur(px)) - px)).toBeLessThanOrEqual(0.5);
  });

  beforeEach(() => {
    document.body.innerHTML =
      '<span id="wallpaper-blur-val"></span><input type="range" id="wallpaper-blur-slider" min="0" max="100">';
  });

  it('a stored half-pixel blur is kept, shown and placed on the slider', () => {
    applyWallpaperReadability(15, 2.5, true);
    expect(document.documentElement.style.getPropertyValue('--wallpaper-blur')).toBe('2.5px');
    expect(document.getElementById('wallpaper-blur-val').textContent).toBe('2.5 px');
    expect(document.getElementById('wallpaper-blur-slider').value).toBe(String(positionFromBlur(2.5)));
    expect(localStorage.getItem('kiboto_wallpaper_blur')).toBe('2.5');
    applyWallpaperReadability(15, 99, false);
    expect(document.documentElement.style.getPropertyValue('--wallpaper-blur')).toBe('30px');
  });
});

describe('window glass and the wallpaper blur in the stylesheets', () => {
  const css = (f) => fs.readFileSync(path.resolve(__dirname, '../styles', f), 'utf8');
  it('the wallpaper is blurred once, not again by the dimmer', () => {
    expect(css('35-glass-context-menu.css')).not.toMatch(/#desktop-wallpaper-dimmer\s*\{[^}]*backdrop-filter:\s*blur/);
  });
  it("the windows' inner panels are clear, so the window's glass shows", () => {
    const mw = css('19-management-window.css');
    for (const sel of ['.management-window-body', '.mgmt-content-pane']) {
      const rule = mw.slice(mw.indexOf(`${sel} {`), mw.indexOf('}', mw.indexOf(`${sel} {`)));
      expect(rule).toContain('background: transparent');
    }
    expect(mw).toContain('rgba(var(--win-tint, 14, 27, 29), var(--win-glass, 0.88))'); // the slider, floored at 0.88 (A11-UX-2)
    expect(css('57-light-surfaces.css')).toMatch(/body\.theme-light \{\s*--win-tint:/);
    // Solid (Eco) and "reduce transparency" are fully opaque now that the panels inside are clear
    expect(
      css('03-performance-a11y.css').match(/background: rgb\(var\(--win-tint, 18, 31, 33\)\) !important/g)
    ).toHaveLength(4); // the windows, and the scrolled tab strip on settings pages
  });
});

describe('Fine-tune is part of the Windows card', () => {
  it('sits at the bottom of the card, after the three looks and Corners (SettingsLook, setcv-c)', () => {
    const html = fs.readFileSync(path.resolve(__dirname, '../windows/management-window.html'), 'utf8');
    const looks = html.indexOf('data-window-style="solid"');
    const fine = html.indexOf('<details class="effects-fine effects-fine--inside look-fine">');
    const corners = html.indexOf('id="effects-corners-label"');
    expect(looks).toBeGreaterThan(0);
    expect(corners).toBeGreaterThan(looks);
    expect(fine).toBeGreaterThan(corners);
    const between = html.slice(looks, fine);
    expect(between).not.toContain('<div class="drawer-card'); // no new card opened in between
  });
});
