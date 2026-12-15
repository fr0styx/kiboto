// The photo viewer is always dark (scrim), whatever the look: its pressed buttons (JPEG/RAW side,
// Favourite) keep the viewer's own light text and mark themselves with a stronger tint and a ring,
// so the light look's dark accent text never lands on the dark viewer.
import { describe, it, expect } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';

const css = fs.readFileSync(path.resolve(__dirname, '../styles/photos-app-lazy.css'), 'utf8');

describe('photo viewer pressed buttons', () => {
  for (const sel of [".pa-vw-side[aria-pressed='true']", ".pa-vw-act[aria-pressed='true']"]) {
    it(`${sel} keeps the viewer's light text`, () => {
      const rule = css.split('\n').find((l) => l.startsWith(sel + ' {'));
      expect(rule).toBeTruthy();
      expect(rule).toContain('color: inherit;');
      expect(rule).not.toContain('var(--focus-ring)');
      expect(rule).toContain('box-shadow: inset 0 0 0 1px rgba(var(--kb-on-scrim-rgb)');
    });
  }
});

describe('photo Adjust screen', () => {
  const rule = (sel) => css.split('\n').find((l) => l.startsWith(sel + ' {')) || '';
  it('keeps the photo area on the dark viewer colour in every look', () => {
    expect(rule('.pa-ra')).toContain('background: rgb(var(--kb-scrim-rgb));');
    expect(rule('.pa-ra')).toContain('color: rgb(var(--kb-on-scrim-rgb));');
    expect(rule('.pa-ra-crop')).toContain('rgba(var(--kb-scrim-rgb), 0.6)');
  });
  it('puts only the tools panel on the panel colour', () => {
    expect(rule('.pa-rawask, .pa-ra-tools')).toContain('background: var(--lt-b-132023e0, var(--kb-menu-surface));');
    expect(rule('.pa-ra-tools')).toContain('color: var(--kb-text-strong);');
  });
});
