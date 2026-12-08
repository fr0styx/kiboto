/** Photo settings is a solid panel inside the Photos window: under the title bar (its buttons stay in
 *  reach), smaller than the window on a computer, the whole app area on a phone. Solid, because a blur
 *  inside the see-through window shows the photos through its text. */
import { describe, it, expect } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';

const css = fs.readFileSync(path.resolve(__dirname, '..', 'styles', 'photos-app-lazy.css'), 'utf8');
const js = fs.readFileSync(path.resolve(__dirname, '..', 'components', 'photos-app', 'settings.js'), 'utf8');
const rule = (css.match(/\.pa-settings \{[^}]*\}/) || [''])[0];

describe('Photo settings panel', () => {
  it('has a solid background, not the see-through surface alone', () => {
    expect(rule).toMatch(/background: linear-gradient\(var\(--kb-surface\), var\(--kb-surface\)\), var\(--card\);/);
    expect(rule).not.toMatch(/background: var\(--kb-surface\);/);
    expect(rule).not.toContain('backdrop-filter');
    expect(rule).not.toContain('!important');
  });

  it('is smaller than the window and sits inside the app area', () => {
    expect(rule).toMatch(/width: min\(\d+px, calc\(100% - \d+px\)\)/);
    expect(rule).not.toMatch(/inset: 0/);
    expect(css).toMatch(/\.pa-layout \{ position: relative;/);
    expect(js).toContain("win.querySelector('.pa-layout') || win");
  });

  it('fills the app area on a phone', () => {
    const phone = css.split('@media (max-width: 768px)').slice(1).join('');
    expect(phone).toMatch(/\.pa-settings \{ inset: 0; width: auto;/);
  });
});
