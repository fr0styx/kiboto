import { describe, it, expect, beforeEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

import { restoreSolidLook } from '../components/wallpapers.js';

// The Solid window look came back see-through after a refresh, until the Appearance pane opened.
describe('the Solid window look after a refresh', () => {
  beforeEach(() => {
    document.documentElement.removeAttribute('data-performance-mode');
    document.body.removeAttribute('data-performance-mode');
    localStorage.clear();
  });

  it('is set by the first script, before any window is drawn', () => {
    const html = readFileSync(resolve(__dirname, '../../index.html'), 'utf8');
    expect(html).toMatch(
      /localStorage\.getItem\('kiboto_eco_mode'\) === 'true'\) document\.documentElement\.setAttribute\('data-performance-mode', 'eco'\)/
    );
  });

  it('moves to <body> at load, where Appearance reads and changes it', () => {
    localStorage.setItem('kiboto_eco_mode', 'true');
    document.documentElement.setAttribute('data-performance-mode', 'eco');
    restoreSolidLook();
    expect(document.body.getAttribute('data-performance-mode')).toBe('eco');
    expect(document.documentElement.hasAttribute('data-performance-mode')).toBe(false);
  });

  it('stays glass when Solid is not chosen', () => {
    localStorage.setItem('kiboto_eco_mode', 'false');
    restoreSolidLook();
    expect(document.body.hasAttribute('data-performance-mode')).toBe(false);
  });
});
