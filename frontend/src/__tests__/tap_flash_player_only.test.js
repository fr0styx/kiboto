import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

// The browser's tap flash (Chrome on Android) is turned off only over the video player, where a
// tap shows the controls and the flash covered the whole picture. Buttons, links, phone tiles and
// tabs keep the normal flash, so a tap is seen even with Reduce motion on.
const SRC = path.resolve(__dirname, '..');

function cssFiles(dir) {
  return fs.readdirSync(dir, { withFileTypes: true }).flatMap((e) => {
    const full = path.join(dir, e.name);
    if (e.isDirectory()) return e.name === '__tests__' || e.name === 'vendor' ? [] : cssFiles(full);
    return e.name.endsWith('.css') ? [full] : [];
  });
}

// every "selector { ... -webkit-tap-highlight-color ... }" block, with its file
function tapHighlightRules() {
  const rules = [];
  for (const file of cssFiles(SRC)) {
    const css = fs.readFileSync(file, 'utf8').replace(/\/\*[\s\S]*?\*\//g, '');
    for (const m of css.matchAll(/([^{}]*)\{([^{}]*-webkit-tap-highlight-color[^{}]*)\}/g)) {
      rules.push({ file: path.relative(SRC, file), selector: m[1].trim(), body: m[2] });
    }
  }
  return rules;
}

describe('tap flash', () => {
  it('is turned off only on the video player', () => {
    const rules = tapHighlightRules();
    expect(rules.map((r) => `${r.file}: ${r.selector}`)).toEqual(['styles/76-player.css: .kbp-player']);
    expect(rules[0].body).toContain('-webkit-tap-highlight-color: transparent');
  });

  it('keeps the double-tap delay fix on touch controls', () => {
    const touch = fs.readFileSync(path.join(SRC, 'styles', '61-touch.css'), 'utf8');
    expect(touch).toMatch(/summary \{\s*touch-action: manipulation;\s*\}/);
    expect(touch).toMatch(/\.phone-section-all \{\s*touch-action: manipulation;\s*\}/);
  });
});
