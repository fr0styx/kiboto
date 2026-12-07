import fs from 'node:fs';
import path from 'node:path';
import { describe, it, expect } from 'vitest';

describe('video player on phones', () => {
  it('shows no blue tap flash over the whole player when tapped for its controls', () => {
    const css = fs.readFileSync(path.join(process.cwd(), 'frontend/src/styles/76-player.css'), 'utf8');
    const rule = css.match(/^\.kbp-player \{[^}]*\}/m)?.[0] || '';
    expect(rule).toContain('-webkit-tap-highlight-color: transparent');
  });

  it('keeps the keyboard focus ring', () => {
    const css = fs.readFileSync(path.join(process.cwd(), 'frontend/src/styles/76-player.css'), 'utf8');
    expect(css).toMatch(/\.kbp-player:focus-visible \{[^}]*outline: 2px solid/);
  });
});
