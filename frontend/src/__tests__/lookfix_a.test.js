// @vitest-environment jsdom
// lookfix-a: the three look changes from the accessibility audit (A11-UX-1, -2, -9).
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(() => new Promise(() => {})), put: vi.fn(async () => ({})), post: vi.fn() },
  auth: {},
  pageHeaders: () => ({}),
}));

import { fitAccent, luminance, paintAccent, rgbOf } from '../accent-fit.js';
import { applyLook, clearLook, _resetForTests } from '../look.js';
import { syncDesktopTwinPreview } from '../components/desktop-theme.js';
import { syncDesktopThemeUI } from '../components/settings.js';
import { state } from '../state.js';

const SRC = path.resolve(__dirname, '..');
const ROOT = path.resolve(SRC, '..', '..');
const read = (rel) => fs.readFileSync(path.join(SRC, rel), 'utf8');
const PAL = JSON.parse(fs.readFileSync(path.join(ROOT, 'scripts', 'theme_palettes.json'), 'utf8'));
const FITS = JSON.parse(fs.readFileSync(path.join(ROOT, 'tests', 'fixtures', 'accent_fit.json'), 'utf8')).fits;
const OFFERED = [
  ...read('windows/management-window.html').matchAll(/desktop-color-chip[^"]*" data-color="(#[0-9a-f]{6})"/gi),
].map((m) => m[1]);
const ratio = (a, b) => {
  const [x, y] = [luminance(rgbOf(a)), luminance(rgbOf(b))];
  return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05);
};
const win = (dark) => ({ matchMedia: () => ({ matches: dark, addEventListener() {} }) });
const brandOf = (el) => el.style.getPropertyValue('--brand');

beforeEach(() => {
  _resetForTests();
  document.body.className = '';
  document.body.removeAttribute('style');
  document.documentElement.removeAttribute('style');
});
afterEach(() => {
  document.body.innerHTML = '';
});

describe('A11-UX-1: an own accent keeps its hue and reads in both modes', () => {
  it('fits every offered accent so the theme words on it and it on every panel read at 4.5:1', () => {
    expect(OFFERED).toHaveLength(7);
    for (const accent of OFFERED) {
      for (const [mode, dark] of [
        ['dark', true],
        ['light', false],
      ]) {
        const fit = fitAccent(accent, dark);
        for (const theme of Object.keys(PAL.themes)) {
          const p = PAL.themes[theme][mode];
          expect(ratio(fit, p['on-primary']), `${accent} ${theme} ${mode} words`).toBeGreaterThanOrEqual(4.5);
          for (const panel of ['bg', 'surface', 'surface-raised', 'surface-overlay'])
            expect(ratio(fit, p[panel]), `${accent} ${theme} ${mode} ${panel}`).toBeGreaterThanOrEqual(4.5);
          expect(ratio(fit, p.surface)).toBeGreaterThanOrEqual(3); // the audit's floor for the accent on --card
        }
      }
    }
  });

  it('gives exactly what scripts/themes.py gives (tests/fixtures/accent_fit.json)', () => {
    for (const [accent, want] of Object.entries(FITS)) {
      expect(fitAccent(accent, true), `${accent} dark`).toBe(want.dark);
      expect(fitAccent(accent, false), `${accent} light`).toBe(want.light);
    }
    expect(fitAccent('red', true)).toBe('red'); // not a #rrggbb colour: given back
    expect(rgbOf('#12345')).toBeNull();
  });

  it('paints the fitted accent on html and body, and takes it off again', () => {
    paintAccent('#f59e0b', false, document);
    for (const el of [document.documentElement, document.body]) {
      expect(brandOf(el)).toBe(FITS['#f59e0b'].light);
      expect(el.style.getPropertyValue('--ok2')).toBe(FITS['#f59e0b'].light);
      expect(el.style.getPropertyValue('--accent-rgb')).toBe(rgbOf(FITS['#f59e0b'].light).join(', '));
      expect(el.style.getPropertyValue('--accent-glow')).toBe('rgba(var(--accent-rgb), 0.3)');
      // the words on it stay the theme's, which the fit is measured against
      expect(el.style.getPropertyValue('--accent-contrast-fg')).toBe('');
    }
    paintAccent('#f59e0b', true, document);
    expect(document.body.style.getPropertyValue('--accent-hover')).toBe('rgba(var(--accent-rgb), 0.15)');
    document.body.style.setProperty('--accent-contrast-fg', '#ffffff'); // left by an older page
    paintAccent('', true, document);
    expect(brandOf(document.body)).toBe('');
    expect(document.body.style.getPropertyValue('--accent-contrast-fg')).toBe('');
    paintAccent('#f59e0b', true, null); // no page: nothing to do
  });

  it('fits the accent again when the mode changes, and clears it with the look', () => {
    applyLook({ mode: 'light', accent: '#f59e0b' }, document, win(false));
    expect(brandOf(document.body)).toBe(FITS['#f59e0b'].light);
    applyLook({ mode: 'dark', accent: '#f59e0b' }, document, win(true));
    expect(brandOf(document.body)).toBe('#f59e0b');
    applyLook({ mode: 'auto', accent: '#a855f7' }, document, win(true));
    expect(brandOf(document.documentElement)).toBe(FITS['#a855f7'].dark);
    clearLook(document);
    expect(brandOf(document.body)).toBe('');
    expect(brandOf(document.documentElement)).toBe('');
  });

  it('measures the badge and the preview with the colour as it is drawn in this mode', () => {
    document.body.innerHTML = `<p><span id="desktop-custom-hex-val"></span> <span id="desktop-contrast-badge"></span></p>
      <div id="desktop-twin-viewport"><div id="dt-window"></div></div>`;
    document.body.classList.add('theme-light');
    state.desktopCustomAccent = '#f59e0b';
    syncDesktopThemeUI();
    expect(document.getElementById('desktop-custom-hex-val').textContent).toBe(FITS['#f59e0b'].light.toUpperCase());
    expect(document.getElementById('desktop-contrast-badge').className).toContain('kb-tag--ok');
    syncDesktopTwinPreview({ theme: 'lagoon', accent: '#f59e0b' });
    expect(document.getElementById('dt-window').style.getPropertyValue('--preview-accent-rgb')).toBe(
      rgbOf(FITS['#f59e0b'].light).join(', ')
    );
    syncDesktopTwinPreview({ theme: 'lagoon', accent: '' });
    expect(document.getElementById('dt-window').style.getPropertyValue('--preview-accent-rgb')).toBe('10, 122, 112');
    state.desktopCustomAccent = '';
  });
});

describe('A11-UX-2: windows with words never go more see-through than 0.88', () => {
  const css = (f) => read(`styles/${f}`);

  it('floors the window glass in the tokens and makes it solid under More contrast', () => {
    expect(css('00-tokens.css')).toContain('--win-glass: max(var(--glass-opacity), 0.88);');
    const a11y = css('03-performance-a11y.css');
    const solid = a11y.match(/@media \(prefers-reduced-transparency: reduce\), \(prefers-contrast: more\) \{([^}]*)\}/);
    expect(solid?.[1]).toContain('.os-window');
    expect(solid?.[1]).toContain('.management-window');
    expect(solid?.[1]).toMatch(/background: rgb\(var\(--win-tint/);
    expect(a11y).toMatch(/\(prefers-contrast: more\) \{\s*\.subnav-over \.mgmt-sticky-subnav/);
  });

  it('gives every window with words the floored glass, never the slider value itself', () => {
    const windows = {
      '25-mobile-ergonomics.css': ['.os-window {', '.subnav-over .mgmt-sticky-subnav {'],
      '19-management-window.css': ['.management-window'],
      'hardware-drawer.css': ['.hwd'],
      'start-lazy.css': ['.kb-start'],
      'my-account-lazy.css': ['.acc-index'],
    };
    for (const [file, sels] of Object.entries(windows)) {
      const src = css(file);
      for (const sel of sels) expect(src, `${file} ${sel}`).toContain(sel);
      expect(src, file).toContain('var(--win-glass, 0.88)');
      expect(src, file).not.toMatch(/rgba\(var\(--win-tint[^)]*\), var\(--glass-opacity/);
    }
    // the Appearance preview shows the same floor
    expect(css('34-desktop-twin-preview.css')).toContain(
      'max(var(--preview-glass-opacity, var(--glass-opacity, 0.72)), 0.88)'
    );
  });
});

describe('A11-UX-9: a selected tab or segment has an edge and an accent underline', () => {
  it('defines the mark where the theme and the accent are set, as a shadow (nothing moves)', () => {
    expect(read('styles/00-tokens.css')).toContain(
      'body { --kb-sel-mark: inset 0 0 0 1px var(--c-border), inset 0 -2px 0 var(--brand); }'
    );
  });

  it("puts it on the audit's tabs, segments and filters", () => {
    const want = {
      'calendar-app-lazy.css': ['.calx-seg-b.is-on', '.calx-mini-d.is-on'],
      'notif-lazy.css': ['.ncx-seg-btn[aria-selected="true"]'],
      'jobs-app-lazy.css': ['.jobsapp-tab[aria-selected="true"]', '.jobsapp-seg[aria-checked="true"]'],
      'front-screen-lazy.css': ['.fsapp-tab[aria-selected="true"]', '.fsapp-seg-btn[aria-checked="true"]'],
      'drive-health-lazy.css': [".dh-seg-b[aria-pressed='true']"],
      'activity-lazy.css': ['.actset-seg-b[aria-pressed="true"]', '.actapp-tabs:not(.is-single) .actapp-tab.active'],
      'videos-lazy.css': ['.vset-part-b[aria-pressed="true"]', '.vset-seg-o input:checked + span'],
      'photos-app-lazy.css': ['.pa-seg-btn:is(', '.pa-zoom-btn[aria-pressed="true"]'],
      'app-page-lazy.css': [".apc-file[aria-selected='true']"],
      'apps-store-lazy.css': [".aps-seg[aria-checked='true']", ".aps-set-parts .aps-seg[aria-pressed='true']"],
      '27-file-explorer-board.css': ['.fm-seg-btn[aria-checked="true"]'],
      'management-lazy.css': ['.look-card .effects-style.active'],
      '90-image-viewer.css': [".iv-show-btn[aria-pressed='true'] {"],
    };
    for (const [file, sels] of Object.entries(want)) {
      const lines = read(`styles/${file}`).split('\n');
      for (const sel of sels) {
        const rule = lines.find((l) => l.includes(sel) && l.includes('box-shadow'));
        expect(rule, `${file} ${sel}`).toContain('box-shadow: var(--kb-sel-mark)');
      }
    }
  });
});
