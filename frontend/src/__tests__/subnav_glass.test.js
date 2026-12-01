// The tab strip at the top of a settings page (History / Right now, Drives / Cloud drives, ...) shows the
// window's glass at the opacity chosen in Appearance; only while the page is scrolled does it take the
// window's tint, so text passing under the tabs does not show through.
import { describe, it, expect, vi } from 'vitest';
import fs from 'fs';
import path from 'path';
import { watchSubnavScroll } from '../components/management.js';

const css = (f) => fs.readFileSync(path.resolve(__dirname, '../styles', f), 'utf8');

describe('settings tab strip and window glass', () => {
  it('is clear at rest and follows the window tint and opacity while scrolled', () => {
    const s = css('25-mobile-ergonomics.css');
    const rest = s.slice(s.indexOf('.mgmt-sticky-subnav {'), s.indexOf('}', s.indexOf('.mgmt-sticky-subnav {')));
    expect(rest).toMatch(/background: transparent/);
    expect(s).toMatch(
      /\.subnav-over \.mgmt-sticky-subnav,\s*\.foot-over \.mgmt-advanced-row \{\s*background: rgba\(var\(--win-tint[^)]*\), var\(--glass-opacity/
    );
  });

  it('runs from the sidebar to the window edge: no gap between the sidebar and the page', () => {
    const s = css('19-management-window.css');
    const body = s.slice(
      s.indexOf('.management-window-body {'),
      s.indexOf('}', s.indexOf('.management-window-body {'))
    );
    expect(body).toMatch(/gap: 0;/);
  });

  it('stays solid with Solid (eco) and reduced transparency', () => {
    const s = css('03-performance-a11y.css');
    expect(s).toMatch(
      /\[data-performance-mode="eco"\] \.subnav-over \.mgmt-sticky-subnav,\s*\[data-performance-mode="eco"\] \.foot-over \.mgmt-advanced-row \{\s*background: rgb\(var\(--win-tint/
    );
    expect(s).toMatch(/prefers-reduced-transparency: reduce\) \{\s*\.subnav-over \.mgmt-sticky-subnav/);
  });

  it('marks the pane while it is scrolled, with one listener however often the page opens', () => {
    const pane = document.createElement('div');
    let added = 0;
    const add = pane.addEventListener.bind(pane);
    pane.addEventListener = (...a) => {
      added += 1;
      add(...a);
    };
    watchSubnavScroll(pane);
    watchSubnavScroll(pane);
    expect(added).toBe(1);
    expect(pane.classList.contains('subnav-over')).toBe(false);
    pane.scrollTop = 120;
    pane.dispatchEvent(new Event('scroll'));
    expect(pane.classList.contains('subnav-over')).toBe(true);
    pane.scrollTop = 0;
    pane.dispatchEvent(new Event('scroll'));
    expect(pane.classList.contains('subnav-over')).toBe(false);
  });
});

describe('"Show advanced tools" and the Hardware panel follow the window glass', () => {
  it('the sidebar foot is clear and takes the tint only while entries are under it', async () => {
    expect(css('56-phone.css')).toMatch(/\.mgmt-advanced-row \{[^}]*background: transparent;/);
    expect(css('25-mobile-ergonomics.css')).toMatch(
      /\.foot-over \.mgmt-advanced-row \{\s*background: rgba\(var\(--win-tint/
    );
    const { watchSidebarFoot } = await import('../components/management/overview.js');
    const side = document.createElement('div');
    const nav = document.createElement('nav');
    side.append(nav);
    const size = { scrollHeight: 900, clientHeight: 500 };
    Object.defineProperty(side, 'scrollHeight', { get: () => size.scrollHeight });
    Object.defineProperty(side, 'clientHeight', { get: () => size.clientHeight });
    watchSidebarFoot(side, nav);
    expect(side.classList.contains('foot-over')).toBe(true); // entries run under the foot
    side.scrollTop = 400;
    side.dispatchEvent(new Event('scroll'));
    expect(side.classList.contains('foot-over')).toBe(false); // at the end: nothing under it
    size.scrollHeight = 480;
    side.scrollTop = 0;
    side.dispatchEvent(new Event('scroll'));
    expect(side.classList.contains('foot-over')).toBe(false); // everything fits
  });

  it('the Hardware panel has the windows’ glass, a dimming layer in dark themes, and is solid when asked', () => {
    const s = css('hardware-drawer.css');
    const panel = s.slice(s.indexOf('.hwd {'), s.indexOf('}', s.indexOf('.hwd {')));
    expect(panel).toMatch(/background: rgba\(var\(--win-tint, 14, 27, 29\), var\(--glass-opacity, 0\.72\)\)/);
    expect(panel).toMatch(/backdrop-filter: blur\(var\(--glass-blur, 24px\)\) saturate\(140%\)/);
    expect(s).toMatch(/\.hwd-backdrop \{[^}]*background: var\(--lt-b-000000b2, var\(--kb-shade-30\)\)/);
    const solid = css('03-performance-a11y.css');
    expect(solid).toMatch(/\.drawer-card,\s*\.hwd \{/);
    expect(solid).toMatch(/\[data-performance-mode="eco"\] \.hwd,/);
  });

  it('in Solid the strip is solid whether the page is scrolled or not', () => {
    expect(css('03-performance-a11y.css')).toMatch(
      /\[data-performance-mode="eco"\] \.mgmt-sticky-subnav,\s*\[data-performance-mode="eco"\] \.subnav-over/
    );
  });

  it('a page shown again already scrolled, with no scroll event, gets the tint (opened from a widget)', async () => {
    let seen = null;
    const observed = [];
    vi.stubGlobal(
      'ResizeObserver',
      class {
        constructor(cb) {
          seen = cb;
        }
        observe(el) {
          observed.push(el);
        }
      }
    );
    const pane = document.createElement('div');
    let top = 0;
    Object.defineProperty(pane, 'scrollTop', { get: () => top });
    watchSubnavScroll(pane);
    expect(pane.classList.contains('subnav-over')).toBe(false);
    top = 1447; // scrolled while hidden, or by a jump to a section: no scroll event
    seen();
    expect(pane.classList.contains('subnav-over')).toBe(true);
    expect(observed).toEqual([pane]);
    top = 0;
    watchSubnavScroll(pane); // watched once
    await new Promise((r) => requestAnimationFrame(r));
    expect(pane.classList.contains('subnav-over')).toBe(false);
    expect(observed).toHaveLength(1);
    vi.unstubAllGlobals();
  });
});
