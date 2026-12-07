/** Photo settings is a sheet over the Photos window: it blurs what is under it, so the sidebar and
 *  the empty view do not read through its text, and it keeps the see-through surface (no solid fill). */
import { describe, it, expect } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';

const css = fs.readFileSync(path.resolve(__dirname, '..', 'styles', 'photos-app-lazy.css'), 'utf8');
const rule = (css.match(/\.pa-settings \{[^}]*\}/) || [''])[0];

describe('Photo settings sheet', () => {
  it('blurs the app under it and keeps the see-through surface', () => {
    expect(rule).toMatch(/[^-]backdrop-filter: blur\(\d+px\)/);
    expect(rule).toMatch(/-webkit-backdrop-filter: blur\(\d+px\)/);
    expect(rule).toContain('background: var(--kb-surface);');
    expect(rule).not.toContain('!important');
  });
});
