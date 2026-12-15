// lightfix-b: the rest of the light look. Its controls and window parts come in light-lazy.css,
// which look.js loads with a light look (not with the first page), every rule under
// body.theme-light; the scripts' own colours read light-only roles with the dark colour as fallback.
import { describe, it, expect, beforeEach, vi } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';
vi.mock('../api.js', () => ({ api: { get: vi.fn(() => Promise.reject(new Error('offline'))) } }));
vi.mock('../styles/light-lazy.css', () => {
  globalThis.__kbLightSheet = (globalThis.__kbLightSheet || 0) + 1;
  return {};
});
import { applyLook, _resetForTests } from '../look.js';

const SRC = path.resolve(__dirname, '..');
const read = (f) => fs.readFileSync(path.join(SRC, f), 'utf8');
const STYLES = path.join(SRC, 'styles');
const LAZY = read('styles/light-lazy.css');
const strip = (css) => css.replace(/\/\*[\s\S]*?\*\//g, '');
// each rule's selector list and body (innermost blocks: @media wrappers drop out)
const rules = (css) => [...strip(css).matchAll(/([^{}]+)\{([^{}]*)\}/g)].map((m) => [m[1].trim(), m[2]]);
// a selector list split at its top-level commas
const split = (sel) => {
  const out = [''];
  let depth = 0;
  for (const ch of sel) {
    depth += ch === '(' ? 1 : ch === ')' ? -1 : 0;
    if (ch === ',' && depth === 0) out.push('');
    else out[out.length - 1] += ch;
  }
  return out.map((s) => s.trim());
};
const oneLine = (s) => s.replace(/\s+/g, ' ').replace(/'/g, '"').trim();

beforeEach(() => {
  _resetForTests();
  document.body.className = '';
  window.matchMedia = () => ({ matches: false, addEventListener() {} });
});

describe('the light sheet loads with the light look (lightfix-b)', () => {
  it('comes with Light, not with Dark', async () => {
    delete globalThis.__kbLightSheet;
    applyLook({ mode: 'dark' });
    await new Promise((r) => setTimeout(r, 0));
    expect(globalThis.__kbLightSheet).toBeUndefined();
    applyLook({ mode: 'light' });
    await vi.waitFor(() => expect(globalThis.__kbLightSheet).toBe(1));
    expect(document.body.classList.contains('theme-light')).toBe(true);
  });

  it('is not on the first page, and leaves the dark look alone', () => {
    expect(read('style.css')).not.toContain('light-lazy.css');
    expect(LAZY).toContain("@import './58-light-lcd-reset.css';");
    for (const [sel] of rules(LAZY)) {
      if (sel.startsWith('@')) continue;
      for (const one of split(sel)) expect(one, one).toMatch(/^body\.theme-light(?![\w-])/);
    }
  });

  it('keeps the light-only roles light-only, so var(--role-x, dark colour) stays dark in dark', () => {
    const lightOnly = /(--(?:role-(?!accent\b)[\w-]+|kb-(?:hover|pressed|wash|stroke-\d|elev-\w+|ai-ink|ai-glow))\s*:)/;
    const found = [];
    for (const f of fs.readdirSync(STYLES, { recursive: true }).filter((n) => String(n).endsWith('.css'))) {
      for (const [sel, body] of rules(fs.readFileSync(path.join(STYLES, String(f)), 'utf8'))) {
        if (lightOnly.test(body) && !split(sel).every((s) => s.includes('theme-light'))) found.push(`${f}: ${sel}`);
      }
    }
    expect(found).toEqual([]);
  });
});

describe('controls by role in light (lightfix-b)', () => {
  const css = oneLine(strip(LAZY));

  it('draws every switch off with a 3:1 edge and a text2 knob, on in the accent', () => {
    for (const sw of [
      '.sth-switch',
      '.aps-switch',
      '.kibc-switch',
      '.vset-sw',
      '.vmset-switch',
      '.pa-onoff',
      '.fm-switch-input',
      '.calx-switch',
      '.ncx-sw',
      '.fm-switch',
      '.toggle-slider',
    ]) {
      expect(css, sw).toContain(sw);
    }
    expect(css).toMatch(
      /:not\(:checked\)[^{]*\{ background: var\(--role-n3\); border-color: var\(--role-border\); box-shadow: inset 0 0 0 1px var\(--role-border\); \}/
    );
    expect(css).toMatch(/\{ background: var\(--role-n10\); box-shadow: none; \}/);
    expect(css).toContain('.switch input:checked + .toggle-slider { background: var(--role-primary);');
  });

  it('marks the chosen segment, tab or chip with the selected tint in every place that draws one', () => {
    // every selector that marks a chosen item with --kb-sel-mark gets the tint and strong words
    const marked = [];
    for (const f of fs.readdirSync(STYLES).filter((n) => n.endsWith('.css'))) {
      for (const [sel, body] of rules(fs.readFileSync(path.join(STYLES, f), 'utf8'))) {
        if (body.includes('var(--kb-sel-mark)') && !sel.startsWith('@')) marked.push(...split(sel).map(oneLine));
      }
    }
    const tint = rules(LAZY).filter(
      ([, b]) =>
        b.includes('background: var(--role-primary-selected);') && b.includes('color: var(--role-primary-strong);')
    );
    const covered = oneLine(tint.map(([s]) => s).join(' '));
    expect(marked.length).toBeGreaterThan(30);
    // each class the marked selector names (state classes aside) is in a tinted rule
    const STATE = new Set(['active', 'is-on', 'is-single']);
    const classes = (sel) => [...sel.matchAll(/\.([\w-]+)/g)].map((m) => m[1]).filter((c) => !STATE.has(c));
    const missing = marked.filter((m) => classes(m).some((c) => !new RegExp(`\\.${c}(?![\\w-])`).test(covered)));
    expect(missing).toEqual([]);
  });

  it('edges fields at 3:1 and leaves focus and errors theirs', () => {
    expect(css).toContain(':not(:focus, [aria-invalid="true"], [data-tone])');
    expect(css).toMatch(
      /\[data-tone\]\):not\([^{]*\) \{ border-color: var\(--role-border\); background-color: var\(--role-n0\); \}/
    );
    // a bare field inside a search box or the composer: the box takes the edge and the white
    expect(css).toMatch(
      /:is\(\.fm-search-wrap, \.mgmt-sidebar-search[^)]*\):not\(:focus-within\) \{ border-color: var\(--role-border\); background-color: var\(--role-n0\); \}/
    );
    expect(css).toContain('input[type="range"] { accent-color: var(--role-primary); }');
    expect(css).toContain(':is(input[type="checkbox"], input[type="radio"]) { accent-color: var(--role-primary); }');
  });

  it('gives the scripts’ SVG parts a light colour by class (network map, fan curve)', () => {
    const map = read('components/container-network-map.js');
    for (const c of ['nm-box', 'nm-name', 'nm-meta', 'nm-ink', 'nm-dot']) {
      expect(map).toContain(`class="${c}`);
      expect(css).toContain(`.${c}`);
    }
    expect(read('components/fan-control.js')).toContain('class="fan-pt"');
    expect(css).toContain('.fan-pt { stroke: var(--role-n0); }');
  });
});

describe('the scripts’ own colours (lightfix-b)', () => {
  it('reads light-only roles with the dark colour kept as the fallback', () => {
    expect(read('toast.js')).toContain("info: 'var(--role-primary, #4fd8c4)'");
    expect(read('components/desktop-shortcuts.js')).toContain('var(--role-primary-text, ${shortcut.color})');
    expect(read('components/dock/dock-manager.js')).toContain('var(--role-desktop, #0b1416)');
    expect(read('components/account-security.js')).toContain("'var(--role-border, rgba(255,255,255,0.12))'");
    expect(read('components/auth.js')).toContain('var(--role-primary, #0a7a70), var(--role-primary-pressed, #08695f)');
  });

  it('no longer paints the old light teal outside the app (installer, portal, offline page)', () => {
    const ROOT = path.resolve(SRC, '..', '..');
    for (const f of ['packaging/brand/installer/gtkrc', 'frontend/public/portal/portal.css', 'frontend/public/sw.js']) {
      expect(fs.readFileSync(path.join(ROOT, f), 'utf8').toLowerCase(), f).not.toContain('#0a7a70');
    }
  });
});
