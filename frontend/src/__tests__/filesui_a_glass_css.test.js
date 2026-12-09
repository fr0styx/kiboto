/**
 * Files redesign, step one: the list's rules load with the window, not on first paint, and the
 * window is the shared glass. The window carried a solid background with an id and an important
 * flag (the pattern the window-glass rule forbids), and fixed yellow, cyan and purple icons, a
 * black rename box and a neon AI button that ignored the light themes.
 */
import { describe, it, expect } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';

const SRC = path.resolve(__dirname, '..');
const read = (rel) => fs.readFileSync(path.join(SRC, rel), 'utf8');
const noComments = (text) => text.replace(/\/\*[\s\S]*?\*\//g, '');
const COLOUR = /#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?(?:[0-9a-fA-F]{2})?\b|\b(?:rgba?|hsla?)\((?!\s*var\()/;

describe('the list sheet', () => {
  const sheet = noComments(read('styles/25-file-explorer-list.css'));

  it('loads with the Files window, not with the first page', () => {
    expect(read('styles/files-lazy.css')).toMatch(/@import '\.\/25-file-explorer-list\.css';/);
    expect(read('style.css')).not.toMatch(/25-file-explorer-list/);
  });

  it('left the first-load sheets', () => {
    const first = noComments(read('styles/25-mobile-ergonomics.css'));
    for (const sel of [
      '.fm-row.selected',
      '.fm-grid-card {',
      '.fm-drag-ghost',
      '.fm-checkbox:checked',
      '.fm-toolbar {',
    ]) {
      expect(first.includes(sel), sel).toBe(false);
    }
    expect(noComments(read('styles/56-phone.css'))).not.toMatch(/fm-versions/);
  });

  it('uses tokens only: no important flag and no fixed colour', () => {
    expect(sheet).not.toMatch(/!important/);
    expect(sheet).not.toMatch(COLOUR);
  });

  it('gives the window no background of its own: Appearance glass shows', () => {
    for (const name of ['25-mobile-ergonomics.css', '25-file-explorer-list.css', '44-file-explorer.css']) {
      const text = noComments(read(`styles/${name}`));
      expect(text, name).not.toMatch(/#file-manager-window\.file-manager-window/);
      for (const m of text.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
        const sels = m[1].split(',').map((s) => s.trim());
        if (sels.some((s) => /^(?:#file-manager-window|\.file-manager-window)$/.test(s))) {
          expect(m[2], `${name}: ${m[1].trim()}`).not.toMatch(/background/);
        }
      }
    }
    for (const sel of ['.fm-content', '.fm-viewport', '.fm-list']) {
      const m = sheet.match(new RegExp(`(?:^|\\n)${sel.replace('.', '\\.')} \\{([^}]*)\\}`));
      expect(m?.[1], sel).toMatch(/background: transparent/);
    }
  });
});

describe('light themes', () => {
  const code = read('components/file-manager.js');

  it('folder, cloud and drive icons take the theme colour through a class', () => {
    expect(code).not.toMatch(/#eab308|#4fd8c4|#a855f7/);
    expect(code).toMatch(/class="fm-ico fm-ico-folder"/);
    expect(code).toMatch(/class="fm-ico fm-ico-cloud"/);
    expect(code).toMatch(/class="fm-ico fm-ico-disk"/);
  });

  it('the rename box and the AI button carry no fixed colours', () => {
    expect(code).not.toMatch(/rgba\(0,0,0,0\.6\)/);
    expect(code).not.toMatch(/3bf58b/);
    const sheet = noComments(read('styles/25-file-explorer-list.css'));
    expect(sheet).toMatch(/\.fm-inline-rename-input \{[^}]*var\(--card\)/);
    expect(sheet).toMatch(/\.fm-ai-search-toggle\.active \{[^}]*--kb-text-ai/);
  });
});
