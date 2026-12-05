import {
  initSpotlight,
  openSpotlight,
  spotlightMatches,
  registerSpotlightItem,
  loadSpotlightPages,
} from '../components/spotlight.js';
import { initDesktopLasso, initDraggableDesktopIcons } from '../components/dock.js';

describe('Phase 4: Spotlight index & Desktop Workspace', () => {
  beforeEach(() => {
    document.body.innerHTML = `
      <div id="os-dock-container"><div id="os-dock"></div></div>
      <div id="desktop-icons-container">
        <div class="chassis-hero-box" id="management-desktop-icon" style="position:fixed; left:50px; top:50px; width:100px; height:100px;"></div>
        <div class="chassis-hero-box" id="fm-desktop-icon" style="position:fixed; left:200px; top:50px; width:100px; height:100px;"></div>
      </div>
      <div class="os-context-menu" id="desktop-ctx-menu" style="display:none;"></div>
    `;
    vi.restoreAllMocks();
  });

  it('has no window of its own: openSpotlight goes to Start, window.openSpotlight is set', () => {
    initSpotlight();
    expect(document.getElementById('spotlight-palette-overlay')).toBeNull();
    expect(document.getElementById('spotlight-input')).toBeNull();
    expect(/** @type {any} */ (window).openSpotlight).toBe(openSpotlight);
    expect(() => openSpotlight('words')).not.toThrow(); // nothing opens before the account is known
    expect(document.getElementById('spotlight-palette-overlay')).toBeNull();
  });

  it('finds items by keyword, title, and prefix syntax', async () => {
    initSpotlight();
    await loadSpotlightPages(); // the matcher Start's search shares loads on first use
    const found = (q) => spotlightMatches(q).map((i) => i.title);

    expect(found('health')).toContain('Drive Health');
    expect(found('>refresh')).toContain('Refresh system readings');

    // SET-00: commands that called nothing, or an address the server never had, are gone
    for (const gone of ['quiet', '>turbo', 'oled', 'spindown', 'isolate']) {
      expect(found(gone).join(' '), gone).not.toMatch(/Fan mode|Theme:|Spin down|Isolate/);
    }
  });

  it('registers custom spotlight items and runs them', async () => {
    initSpotlight();
    const customFn = vi.fn();
    registerSpotlightItem({
      id: 'custom-backup-run',
      title: 'Run Cloud Backup',
      subtitle: 'Trigger offsite snapshot sync',
      category: 'action',
      keywords: ['backup', 'sync'],
      run: customFn,
    });

    await loadSpotlightPages();
    const [top] = spotlightMatches('Cloud Backup');
    expect(top.id).toBe('custom-backup-run');
    top.run();
    expect(customFn).toHaveBeenCalled();
  });

  it('initializes desktop lasso marquee selection engine', () => {
    initDesktopLasso();
    // Simulate pointerdown on empty wallpaper area
    const downEvt = new PointerEvent('pointerdown', {
      bubbles: true,
      cancelable: true,
      clientX: 20,
      clientY: 20,
      button: 0,
    });
    document.body.dispatchEvent(downEvt);

    const lasso = document.getElementById('desktop-lasso-rect');
    expect(lasso).toBeTruthy();

    // Move pointer over management icon (left: 50, top: 50)
    const moveEvt = new PointerEvent('pointermove', {
      bubbles: true,
      clientX: 120,
      clientY: 120,
    });
    document.dispatchEvent(moveEvt);

    const upEvt = new PointerEvent('pointerup', { bubbles: true });
    document.dispatchEvent(upEvt);

    expect(document.getElementById('desktop-lasso-rect')).toBeNull();
  });

  it('desktop context menu contains Search, Mission Control, and Refresh', () => {
    initDraggableDesktopIcons();
    const evt = new MouseEvent('contextmenu', {
      bubbles: true,
      cancelable: true,
      pageX: 300,
      pageY: 300,
    });
    document.body.dispatchEvent(evt);

    const menu = document.getElementById('desktop-ctx-menu');
    expect(menu.style.display).toBe('block');
    expect(menu.querySelector('#ctx-spotlight')).toBeTruthy();
    expect(menu.querySelector('#ctx-open-mc')).toBeTruthy();
    expect(menu.querySelector('#ctx-open-fm')).toBeTruthy();
    expect(menu.querySelector('#ctx-refresh-telemetry')).toBeTruthy();
  });
});
