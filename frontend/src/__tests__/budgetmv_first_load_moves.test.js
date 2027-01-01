// budgetmv: two things left the first page (index.html) for the code that needs them: Mission
// Control's early style for the page remembered from before a reload, and the icons no first screen
// shows. The page a reload had open still shows at once (not the Overview first), and every icon is
// there when its window draws.
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { readFileSync, readdirSync } from 'node:fs';
import { join, relative } from 'node:path';

vi.mock('../management-dom.js', async (importOriginal) => {
  const real = /** @type {any} */ (await importOriginal());
  return {
    ...real,
    // Appearance's and Performance's parts are still on their way, as on a reload that had one open
    isManagementSectionReady: (id) => id !== 'mgmt-sec-wallpaper' && id !== 'mgmt-sec-activity',
    ensureManagementSection: vi.fn(() => new Promise(() => {})),
  };
});

import { LATE_ICON_IDS, addLateIcons } from '../icons/late-icons.js';
import { initManagement } from '../components/management.js';

const SRC = join(__dirname, '..');
const INDEX = readFileSync(join(SRC, '..', 'index.html'), 'utf8');

// files that hold a late icon but draw nothing themselves, and the module that draws them
const LOADED_BY = {
  // Settings' markup shows only in the Settings window, whose code loads them
  [join('windows', 'management-window.html')]: join('components', 'management.js'),
  // User auth dialogs (#modal-reset-password, #modal-setup-2fa) load with users.js
  [join('windows', 'user-dialogs.html')]: join('components', 'users.js'),
  // App Center's icon beside "Find a setting"'s results (APP_ICONS)
  [join('components', 'settings-search', 'settings-extra.js')]: join(
    'components',
    'settings-search',
    'settings-search.js'
  ),
};

function sourceFiles(dir) {
  return readdirSync(dir, { withFileTypes: true }).flatMap((d) => {
    const p = join(dir, d.name);
    if (d.isDirectory()) return d.name === '__tests__' || d.name === 'locales' ? [] : sourceFiles(p);
    return /\.(js|html)$/.test(d.name) ? [p] : [];
  });
}

describe('the first page carries less (budgetmv)', () => {
  it('has no Mission Control early script and none of the late icons', () => {
    expect(INDEX).not.toContain('subToSec');
    expect(INDEX).not.toContain('kiboto-mgmt-early-style');
    for (const id of LATE_ICON_IDS) {
      expect(INDEX, id).not.toContain(`<symbol id="${id}"`);
      expect(INDEX, id).not.toContain(`#${id}"`); // nothing of the first page uses one
    }
    expect(INDEX).toContain('<symbol id="i-kib"'); // the rest of the sprite stays
  });

  it('loads the late icons with every module that draws one', () => {
    const users = [];
    for (const file of sourceFiles(SRC)) {
      const text = readFileSync(file, 'utf8');
      const rel = relative(SRC, file);
      if (rel === join('icons', 'late-icons.js')) continue;
      if (!LATE_ICON_IDS.some((id) => new RegExp(`#${id}(?![\\w-])`).test(text))) continue;
      users.push(rel);
      const loader = join(SRC, LOADED_BY[rel] || rel);
      expect(readFileSync(loader, 'utf8'), rel).toMatch(/^addLateIcons\(\);/m);
    }
    expect(users.length).toBeGreaterThan(5); // the scan found them
  });
});

describe('addLateIcons', () => {
  beforeEach(() => {
    document.body.innerHTML =
      '<svg width="0" height="0" aria-hidden="true"><defs><symbol id="i-kib" viewBox="0 0 24 24"></symbol></defs></svg>';
  });

  it("adds each icon once, into the page's sprite, as SVG", () => {
    addLateIcons();
    addLateIcons();
    const defs = document.getElementById('i-kib')?.parentElement;
    for (const id of LATE_ICON_IDS) {
      expect(document.querySelectorAll(`#${id}`).length, id).toBe(1);
      const symbol = document.getElementById(id);
      expect(symbol?.parentElement, id).toBe(defs);
      expect(symbol?.namespaceURI, id).toBe('http://www.w3.org/2000/svg');
      expect(symbol?.getAttribute('viewBox'), id).toBe('0 0 24 24');
      expect(symbol?.children.length, id).toBeGreaterThan(0);
    }
    expect(document.querySelectorAll('svg').length).toBe(1);
  });

  it('brings a hidden sprite of its own on a page without one', () => {
    document.body.innerHTML = '';
    addLateIcons();
    const svg = document.getElementById('i-plus')?.closest('svg');
    expect(svg?.hasAttribute('hidden')).toBe(true);
    expect(svg?.getAttribute('aria-hidden')).toBe('true');
  });
});

describe('a page whose part still loads (a reload that had it open)', () => {
  const PAGES = [
    ['mgmt-sec-wallpaper', 'Look', true],
    ['mgmt-sec-activity', 'Performance', true],
    ['mgmt-sec-system-group', 'System', false],
    ['mgmt-sec-hardware', 'Hardware', false],
  ];
  beforeEach(() => {
    const items = PAGES.map(
      ([id, name]) => `<button class="mgmt-sidebar-item" data-mgmt-target="${id}">${name}</button>`
    );
    const cards = PAGES.map(
      ([id, , lazy]) =>
        `<div id="${id}" class="mgmt-detail-card"${lazy ? ' data-lazy-section' : ''} style="display: none;"></div>`
    );
    document.body.innerHTML = `
      <div id="management-modal-overlay" class="smart-modal-backdrop" style="display: none;">
        <div id="management-window" class="smart-modal-window">
          <div id="management-window-header"></div>
          <div id="management-header-nav" style="display: none;"></div>
          <button id="management-back-btn" style="display: none;"></button>
          <button id="management-close"></button>
          <aside class="mgmt-sidebar">
            <button class="mgmt-sidebar-item active" data-mgmt-target="management-hub-view">Overview</button>
            ${items.join('')}
          </aside>
          <div id="management-hub-view"></div>
          <div id="management-detail-container" style="display: none;">${cards.join('')}</div>
        </div>
      </div>`;
    document.getElementById('mgmt-sec-hardware')?.style.setProperty('display', 'block'); // the page before
    initManagement();
  });

  const shown = () => PAGES.map(([id]) => id).filter((id) => document.getElementById(id)?.style.display === 'block');
  const active = () => [...document.querySelectorAll('.mgmt-sidebar-item.active')].map((b) => b.textContent);

  it('keeps the most recent selection when an earlier section finishes late', async () => {
    const { ensureManagementSection } = await import('../management-dom.js');
    const first = Promise.withResolvers();
    vi.mocked(ensureManagementSection).mockReturnValueOnce(first.promise);
    window.openManagementWindow('mgmt-sec-wallpaper');
    document.getElementById('management-modal-overlay').classList.add('open');
    document.querySelector('[data-mgmt-target="mgmt-sec-activity"]').click();
    expect(active()).toEqual(['Performance']);
    first.resolve();
    await first.promise;
    expect(active()).toEqual(['Performance']);
    expect(shown()).toEqual(['mgmt-sec-activity']);
  });

  it("shows that page's place and sidebar entry, not the Overview", () => {
    window.openManagementWindow('mgmt-sec-wallpaper');

    expect(document.getElementById('management-modal-overlay')?.style.display).toBe('flex');
    expect(document.getElementById('management-hub-view')?.style.display).toBe('none');
    expect(document.getElementById('management-detail-container')?.style.display).toBe('block');
    expect(shown()).toEqual(['mgmt-sec-wallpaper']);
    expect(document.querySelector('#mgmt-sec-wallpaper .kb-section-loading')).not.toBeNull(); // its rows wait in place
    expect(active()).toEqual(['Look']);
  });

  it('a reload on History shows Performance, not System', () => {
    window.openManagementWindow('mgmt-pane-events'); // the page the reload remembered (window-state.js)

    expect(document.getElementById('management-hub-view')?.style.display).toBe('none');
    expect(shown()).toEqual(['mgmt-sec-activity']);
    expect(active()).toEqual(['Performance']);
  });
});
