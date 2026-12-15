// budgetmv2: two hidden dialogs left the first page (index.html) for the code that opens them, the
// way Settings' window did: the reading window (CPU, memory, storage, fans, network; it was the
// S.M.A.R.T. dialog) and the setup wizard. Each comes from src/windows/ the first time it is
// needed, is put where it stood, translated, and only then wired and shown.
import { describe, it, expect, vi, beforeAll } from 'vitest';
import { readFileSync, readdirSync } from 'node:fs';
import { join, relative } from 'node:path';

vi.mock('../components/dock.js', () => ({
  DockManager: { register: vi.fn(), restore: vi.fn(), unregister: vi.fn(), minimize: vi.fn() },
  bringToFront: vi.fn(),
  makeDraggable: vi.fn(),
}));
vi.mock('../api.js', () => ({
  api: { get: vi.fn(async () => ({})), put: vi.fn(), post: vi.fn() },
  auth: { setToken: vi.fn() },
}));
vi.mock('../i18n.js', async (importOriginal) => {
  const real = /** @type {any} */ (await importOriginal());
  return { ...real, applyTranslations: vi.fn(real.applyTranslations), textsComplete: () => Promise.resolve() };
});

const { DockManager, makeDraggable } = await import('../components/dock.js');
const { applyTranslations } = await import('../i18n.js');
const { KibotoEventBus } = await import('../event-bus.js');

const SRC = join(__dirname, '..');
const INDEX = readFileSync(join(SRC, '..', 'index.html'), 'utf8');
const READINGS = readFileSync(join(SRC, 'windows', 'smart-dialog.html'), 'utf8');
const WIZARD = readFileSync(join(SRC, 'windows', 'setup-wizard.html'), 'utf8');
const byId = (id) => document.getElementById(id);
const idsOf = (html) => [...html.matchAll(/\sid="([^"]+)"/g)].map((m) => m[1]);

// the page around the two slots, as index.html has it
const PAGE = `<div id="before"></div><template id="smart-modal-slot"></template><div id="between"></div>
  <template id="setup-wizard-slot"></template><div id="after"></div>`;

const STATS = {
  name: 'nas',
  ip: '192.0.2.10',
  uptime: '3 days',
  storage: { used: '1 TB', total: '4 TB', pct: 40 },
  disks: [],
  cpu: { temp: 50, util: 12 },
  mem: { used_gb: 6, total_gb: 16, pct: 37 },
  fans: [900, 800, 1200],
  net: { tx: '1 MB/s', rx: '2 MB/s' },
  security: { is_default_password: true },
};

function sourceFiles(dir) {
  return readdirSync(dir, { withFileTypes: true }).flatMap((d) => {
    const p = join(dir, d.name);
    if (d.isDirectory()) return ['__tests__', 'locales', 'types'].includes(d.name) ? [] : sourceFiles(p);
    return d.name.endsWith('.js') ? [p] : [];
  });
}

/** Every module that looks one of the ids up, by id or as a #selector. */
function modulesUsing(ids) {
  const found = new Set();
  for (const file of sourceFiles(SRC)) {
    const src = readFileSync(file, 'utf8');
    for (const id of ids) {
      if (new RegExp(`getElementById\\(\\s*['"\`]${id}['"\`]|#${id}(?![\\w-])`).test(src)) {
        found.add(relative(SRC, file).split('\\').join('/'));
      }
    }
  }
  return [...found].sort();
}

describe('index.html no longer holds them', () => {
  it('keeps only an empty slot where each stood', () => {
    expect(INDEX).not.toContain('id="smart-modal-overlay"');
    expect(INDEX).not.toContain('id="setup-wizard-modal"');
    expect(INDEX).toContain('<template id="smart-modal-slot"></template>');
    expect(INDEX).toContain('<template id="setup-wizard-slot"></template>');
    expect(READINGS.trim().startsWith('<div id="smart-modal-overlay"')).toBe(true);
    expect(WIZARD.trim().startsWith('<div id="setup-wizard-modal"')).toBe(true);
  });

  it('every module that looks up their parts is one that loads them first, or one that copes without', () => {
    // dock-manager closes the window with its close button only once the window registered (it opened);
    // snap, snap-assist and window-drag name it in selector lists that match whatever is in the page
    expect(modulesUsing(idsOf(READINGS))).toEqual([
      'components/dock/dock-manager.js',
      'components/dock/snap-assist.js',
      'components/dock/snap.js',
      'components/dock/window-drag.js',
      'modals.js',
    ]);
    expect(modulesUsing(idsOf(WIZARD))).toEqual(['components/setup-wizard-gate.js', 'components/setup-wizard.js']);
  });

  it('the wizard opens only through the gate that brings its markup', () => {
    const importers = sourceFiles(SRC)
      .filter((f) => /['"]\.{1,2}\/(components\/)?setup-wizard\.js['"]/.test(readFileSync(f, 'utf8')))
      .map((f) => relative(SRC, f).split('\\').join('/'));
    expect(importers).toEqual(['components/setup-wizard-gate.js']);
  });
});

describe('the reading window comes with its first opening', () => {
  let tick;
  beforeAll(async () => {
    document.body.innerHTML = PAGE;
    await import('../modals.js');
    window.dispatchEvent(new Event('DOMContentLoaded')); // nothing to wire yet: the window is not in the page
    tick = (detail) => KibotoEventBus.dispatchEvent(new CustomEvent('stats_tick', { detail }));
  });

  it('is not in the page before anything opens it', () => {
    expect(byId('smart-modal-overlay')).toBeNull();
    expect(makeDraggable).not.toHaveBeenCalled();
  });

  it('the first opening puts it in its old place, translated and draggable, once', async () => {
    tick(STATS);
    KibotoEventBus.emit('modal:metric:open', 'storage');
    KibotoEventBus.emit('modal:metric:open', 'storage'); // a second click while it loads
    await vi.waitFor(() => expect(byId('smart-modal-overlay')?.classList.contains('open')).toBe(true));
    const overlay = byId('smart-modal-overlay');
    expect(byId('smart-modal-slot')).toBeNull();
    expect(overlay.previousElementSibling.id).toBe('before');
    expect(overlay.nextElementSibling.id).toBe('between');
    expect(document.querySelectorAll('#smart-modal-overlay')).toHaveLength(1);
    expect(applyTranslations).toHaveBeenCalledWith(overlay);
    expect(makeDraggable).toHaveBeenCalledTimes(1);
    expect(makeDraggable).toHaveBeenCalledWith(
      overlay.querySelector('.smart-modal-window'),
      overlay.querySelector('.smart-modal-header'),
      'smart'
    );
  });

  // every opener (the desktop's cards, the screen's rows, the window's own refresh button, a language
  // change) asks for it with modal:metric:open
  it.each([
    ['storage', 'Storage array diagnostics', 'In use'],
    ['cpu', 'Processor diagnostics', 'Heat'],
    ['mem', 'Memory distribution', 'Usage'],
    ['fans', 'Cooling & fan tachometers', 'Processor fan'],
    ['net', 'Network throughput diagnostics', 'Connection'],
  ])('opens for %s with its words and numbers', async (type, title, label3) => {
    tick(STATS);
    KibotoEventBus.emit('modal:metric:open', type);
    const overlay = byId('smart-modal-overlay');
    expect(overlay.classList.contains('open')).toBe(true);
    expect(makeDraggable).not.toHaveBeenCalled(); // wired once, not on every opening
    expect(byId('smart-modal-title').textContent).toContain(title);
    expect(byId('smart-lbl-3').textContent).toBe(label3);
    expect(byId('smart-meta-model').textContent).not.toBe('--'); // filled at once, not on the next reading
    expect(DockManager.register).toHaveBeenCalledWith('diagnostics', overlay, '#i-disk', 'Diagnostics');
  });

  it('its own buttons work: refresh, minimise, close', () => {
    KibotoEventBus.emit('modal:metric:open', 'cpu');
    byId('smart-lbl-1').textContent = '';
    byId('smart-modal-refresh').click();
    expect(byId('smart-lbl-1').textContent).toBe('Temperature');
    byId('smart-modal-min').click();
    expect(DockManager.minimize).toHaveBeenCalledWith('diagnostics');
    byId('smart-modal-close').click();
    expect(byId('smart-modal-overlay').classList.contains('open')).toBe(false);
    expect(DockManager.unregister).toHaveBeenCalledWith('diagnostics');
  });

  it('a self-test part nothing shows stays hidden without inline styles', () => {
    for (const id of ['smart-standby-banner', 'smart-progress-card', 'smart-latest-report-card']) {
      expect(byId(id).hidden).toBe(true);
    }
  });
});

describe('the setup wizard comes with its code', () => {
  it('a first run (default password) shows it with its markup in place, never an empty window', async () => {
    document.body.innerHTML = PAGE;
    const seen = [];
    const watch = new MutationObserver(() => {
      const modal = byId('setup-wizard-modal');
      if (modal?.classList.contains('open')) seen.push(Boolean(byId('setup-wizard-submit') && byId('setup-timezone')));
    });
    watch.observe(document.body, { subtree: true, attributes: true, attributeFilter: ['class'] });
    const gate = await import('../components/setup-wizard-gate.js');
    sessionStorage.removeItem('kiboto_wizard_dismissed');
    await gate.checkAndTriggerSetupWizard(STATS);
    const modal = byId('setup-wizard-modal');
    expect(modal).not.toBeNull();
    expect(byId('setup-wizard-slot')).toBeNull();
    expect(modal.previousElementSibling.id).toBe('between');
    expect(modal.nextElementSibling.id).toBe('after');
    expect(applyTranslations).toHaveBeenCalledWith(modal);
    await vi.waitFor(() => expect(modal.classList.contains('open')).toBe(true), { timeout: 3000 });
    watch.disconnect();
    expect(seen.length).toBeGreaterThan(0);
    expect(seen.every(Boolean)).toBe(true);
    // the default password must be changed: no way to skip it
    expect(byId('setup-wizard-skip').style.display).toBe('none');
    expect(byId('setup-wizard-err').textContent).toBe('');
  });

  it("Settings' button and window.openSetupWizard open the same one, once in the page", async () => {
    const gate = await import('../components/setup-wizard-gate.js');
    byId('setup-wizard-modal').classList.remove('open');
    gate.initSetupWizardLauncher();
    await window.openSetupWizard(null, true);
    expect(byId('setup-wizard-modal').classList.contains('open')).toBe(true);
    expect(document.querySelectorAll('#setup-wizard-modal')).toHaveLength(1);
    expect(byId('setup-wizard-skip').style.display).toBe('inline-block');
  });

  it('putWizardInPage does nothing when the wizard is already there', async () => {
    const { putWizardInPage } = await import('../components/setup-wizard-gate.js');
    putWizardInPage('<div id="setup-wizard-modal"></div>');
    expect(document.querySelectorAll('#setup-wizard-modal')).toHaveLength(1);
  });
});
