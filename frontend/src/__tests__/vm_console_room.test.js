/** The console at a big browser zoom: a narrow window with a mouse and keyboard is not a phone. The row of
 *  special keys is for touch screens only, so the machine's screen keeps the room (a trial at 200% zoom had
 *  132 px of screen left under that row and the toolbar). */
import { describe, it, expect } from 'vitest';
import fs from 'node:fs';

/** The bodies of every @media block whose query is exactly `query`. */
function blocks(css, query) {
  const out = [];
  let at = css.indexOf(`@media ${query} {`);
  while (at >= 0) {
    let depth = 0;
    let i = css.indexOf('{', at);
    const start = i + 1;
    for (; i < css.length; i++) {
      if (css[i] === '{') depth++;
      else if (css[i] === '}' && --depth === 0) break;
    }
    out.push(css.slice(start, i));
    at = css.indexOf(`@media ${query} {`, i);
  }
  return out.join('\n');
}

const strip = (s) => s.replace(/\/\*[\s\S]*?\*\//g, '');
const rebuild = strip(fs.readFileSync('frontend/src/styles/90-vm-rebuild.css', 'utf8'));
const consoleCss = strip(fs.readFileSync('frontend/src/styles/40-vm-console.css', 'utf8'));
const NARROW = '(max-width: 768px), (pointer: coarse)';
const TOUCH = '(pointer: coarse)';

describe('the console keeps its room for the screen', () => {
  it('shows the special keys on touch screens only', () => {
    expect(rebuild).toMatch(/\.vmx-keybar\s*\{[^}]*display:\s*none/);
    expect(blocks(rebuild, TOUCH)).toMatch(/\.vmx-keybar\s*\{\s*display:\s*flex/);
    expect(blocks(rebuild, NARROW)).not.toContain('.vmx-keybar');
  });

  it('still wraps its toolbar in a narrow window', () => {
    expect(blocks(consoleCss, NARROW)).toMatch(/\.vm-console-toolbar\s*\{[^}]*flex-wrap:\s*wrap/);
  });

  it('lets the screen take what is left of the window', () => {
    expect(consoleCss).toMatch(/\.vm-console-viewport\s*\{[^}]*flex:\s*1/);
  });
});
