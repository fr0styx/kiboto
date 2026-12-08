/**
 * Phones: the top bar's ⇅ panel (Jobs) is a sheet from the bottom, as tall as its list, above the
 * tabs or the dock, not a full page; the phone's Back closes it; its switches and a transfer's
 * buttons are big enough for a finger, and a row's buttons wrap under its title instead of
 * squeezing it.
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(async () => ({ active: [], history: [], ok: true, items: [] })), post: vi.fn() },
  auth: {},
}));
vi.mock('../components/hardware-drawer.js', () => ({ closeHardwareDrawer: vi.fn() }));
vi.mock('../components/dock.js', () => ({
  bringToFront: vi.fn((el) => {
    el.style.display = 'flex';
  }),
  makeDraggable: vi.fn(),
  applyWindowSnap: vi.fn(),
  restoreWindowSnap: vi.fn(),
}));

const { enablePhoneShell, onPhoneBack } = await import('../components/phone-shell.js');
const jobs = await import('../components/jobs-centre.js');
const SRC = path.resolve(__dirname, '..');
const read = (rel) => fs.readFileSync(path.join(SRC, rel), 'utf8');
const css = (rel) => read(rel).replace(/\/\*[\s\S]*?\*\//g, '');

/** The declarations of the first rule whose selector list holds `selector`, or ''. */
function rule(text, selector) {
  for (const m of text.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
    const sels = m[1].split(',').map((s) => s.trim().replace(/\s+/g, ' '));
    if (sels.includes(selector)) return m[2];
  }
  return '';
}

describe('the sheet', () => {
  const JOBS = css('styles/52-jobs-centre.css');
  const STACKED = css('styles/24-tablet-bottom-sheet.css');

  it('the stacked layout’s full-page window rule leaves the panel out, keeping that rule’s weight', () => {
    const page = rule(STACKED, 'body.mobile-mode .os-window:where(:not(.jobs-centre-window))');
    expect(page).toMatch(/top:\s*48px\s*!important/);
    expect(rule(STACKED, 'body.mobile-mode .os-window')).not.toMatch(/top:\s*48px/); // no other copy of it
  });

  it('the phone layout’s full-page window rule leaves the panel out too (it forced top: 48px)', () => {
    const PHONE = css('styles/23-mobile-stacked.css');
    expect(rule(PHONE, '.os-window:where(:not(.jobs-centre-window))')).toMatch(/top:\s*48px\s*!important/);
    expect(rule(PHONE, '.os-window')).not.toMatch(/top:\s*48px/);
    expect(rule(PHONE, '.file-manager-window')).toMatch(/top:\s*48px\s*!important/); // the other windows stay pages
  });

  it('is anchored to the bottom, as tall as its list up to the top bar, with round top corners', () => {
    for (const sel of [
      'body.mobile-mode .os-window.jobs-centre-window',
      ':root body.phone-shell .os-window.jobs-centre-window',
    ]) {
      const r = rule(JOBS, sel);
      expect(r, sel).toMatch(/top:\s*auto/);
      expect(r, sel).toMatch(/bottom:\s*calc\(56px/);
      expect(r, sel).toMatch(/height:\s*auto/);
      expect(r, sel).toMatch(/max-height:\s*calc\(100dvh - 104px/);
      expect(r, sel).toMatch(/width:\s*100%/);
      expect(r, sel).toMatch(/border-radius:\s*16px 16px 0 0/);
      expect(r, sel).not.toMatch(/!important|background/); // no !important, and the window's own glass
    }
    // the phone layout's pages start under the top bar (.phone-shell .os-window inset: 48px ...);
    // the sheet's rule outweighs it: 4 classes against 2
    expect(css('styles/56-phone.css')).toMatch(/\.phone-shell \.os-window, [^{]*\{\s*position: fixed;\s*inset: 48px/);
  });

  it('gives fingers room: the switches and buttons are 40 px tall on a touch screen', () => {
    const touch = JOBS.match(/@media \(pointer: coarse\)\s*\{([\s\S]*?)\}\s*\}/)?.[1] || '';
    expect(touch).toMatch(/\.jobs-seg-btn, \.jobs-act, \.jobs-cancel, \.jobs-clear \{ min-height: 40px; \}/);
  });

  it("a row's buttons wrap under its title instead of squeezing it", () => {
    expect(rule(JOBS, '.jobs-row-head')).toMatch(/flex-wrap:\s*wrap/);
    expect(rule(JOBS, '.jobs-title')).toMatch(/min-width:\s*160px/);
    expect(rule(JOBS, '.jobs-acts')).toMatch(/flex-wrap:\s*wrap/);
    expect(rule(JOBS, '.jobs-switches')).toMatch(/flex-wrap:\s*wrap/);
  });
});

describe("the phone's Back", () => {
  afterEach(() => {
    jobs.closeJobsCentre();
    enablePhoneShell(false);
    document.body.className = '';
  });

  it('closes the panel, as it closes a page', async () => {
    jobs._resetJobsCentreForTesting();
    document.body.innerHTML = '';
    enablePhoneShell(true);
    jobs.openJobsCentre();
    const win = /** @type {HTMLElement} */ (document.getElementById('jobs-centre-window'));
    expect(win.hidden).toBe(false);
    onPhoneBack();
    expect(win.hidden).toBe(true);
  });
});
