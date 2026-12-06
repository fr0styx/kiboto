// Every var(--name) the stylesheets and index.html use without a fallback must be defined
// somewhere: in a stylesheet (themes and the light_theme.py output included), in index.html, or
// written from JS. An undefined one makes the whole declaration invalid: the stacked-view button
// lost its background and drew its icon dark on the dark top bar through var(--accent), which
// nothing defines. A use with a fallback (var(--x, #fff)) still draws the fallback, so it is fine.
import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

// Set at runtime under a name this test cannot read from the source; each needs a reason.
// Every JS write today uses a literal name (setProperty('--x', ...) or `--x: ...` in a style
// string), which the scan below finds, so the list is empty. Keep it short.
const RUNTIME_ONLY = new Map(/** @type {[string, string][]} */ ([]));

const walk = (dir, ext) =>
  fs.readdirSync(dir, { withFileTypes: true }).flatMap((e) => {
    const p = path.join(dir, e.name);
    if (e.isDirectory()) return e.name === '__tests__' || e.name === 'vendor' ? [] : walk(p, ext);
    return p.endsWith(ext) ? [p] : [];
  });
const noComments = (text) => text.replace(/\/\*[\s\S]*?\*\//g, '');

function definedNames() {
  const names = new Set();
  const sources = [...walk('frontend/src', '.css'), 'frontend/index.html'];
  for (const file of sources) {
    for (const m of noComments(fs.readFileSync(file, 'utf8')).matchAll(/(--[\w-]+)\s*:/g)) names.add(m[1]);
  }
  for (const file of walk('frontend/src', '.js')) {
    const text = fs.readFileSync(file, 'utf8');
    for (const m of text.matchAll(/setProperty\(\s*['"`](--[\w-]+)/g)) names.add(m[1]);
    for (const m of text.matchAll(/(--[\w-]+)\s*:/g)) names.add(m[1]);
  }
  return names;
}

// var(--name) with nothing after the name but ")": no fallback to draw instead.
function usesWithoutFallback() {
  const files = [...walk('frontend/src/styles', '.css'), 'frontend/index.html'];
  const uses = [];
  for (const file of files) {
    noComments(fs.readFileSync(file, 'utf8'))
      .split('\n')
      .forEach((line, i) => {
        for (const m of line.matchAll(/var\(\s*(--[\w-]+)\s*\)/g)) uses.push({ name: m[1], at: `${file}:${i + 1}` });
      });
  }
  return uses;
}

describe('CSS custom properties', () => {
  it('every var(--name) used without a fallback is defined somewhere', () => {
    const defined = definedNames();
    const missing = usesWithoutFallback()
      .filter((u) => !defined.has(u.name) && !RUNTIME_ONLY.has(u.name))
      .map((u) => `${u.name} at ${u.at}`);
    expect(missing).toEqual([]);
  });

  it('the scan sees real uses and definitions', () => {
    const defined = definedNames();
    expect(defined.has('--brand')).toBe(true);
    expect(defined.has('--kb-tint')).toBe(true); // written from JS (look.js)
    expect(usesWithoutFallback().some((u) => u.name === '--brand')).toBe(true);
  });

  it('keeps the runtime-only list honest: each entry is used and not otherwise defined', () => {
    const defined = definedNames();
    const used = new Set(usesWithoutFallback().map((u) => u.name));
    for (const [name, reason] of RUNTIME_ONLY) {
      expect(reason.length).toBeGreaterThan(10);
      expect(used.has(name)).toBe(true);
      expect(defined.has(name)).toBe(false);
    }
  });
});
