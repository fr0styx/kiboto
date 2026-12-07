/** Messages are in front of every dialog and its blurred backdrop (VM trial 18: an error behind a
 *  dialog's blur could not be read), and never in front of the lock or sign-in screen. */
import { describe, it, expect } from 'vitest';
import { readFileSync, readdirSync } from 'node:fs';
import { resolve } from 'node:path';

const STYLES = resolve(__dirname, '..', 'styles');
const sheets = readdirSync(STYLES)
  .filter((f) => f.endsWith('.css'))
  .map((f) => [f, readFileSync(resolve(STYLES, f), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '')]);
const toastZ = Number(readFileSync(resolve(STYLES, '00-tokens.css'), 'utf8').match(/--z-toast: (\d+);/)[1]);
// the screens that hide everything, and the invite page (a page of its own, not a dialog)
const IN_FRONT = /#(lock|login)-overlay|\.invite-landing/;

/** [sheet, selector, z-index] of every rule with a number z-index. */
function layers() {
  const out = [];
  for (const [file, css] of sheets)
    for (const m of css.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
      const z = m[2].match(/z-index:\s*(\d+)/);
      if (z) out.push([file, m[1].trim(), Number(z[1])]);
    }
  return out;
}

describe('the message layer', () => {
  it('is in front of every dialog, sheet and backdrop', () => {
    const dialogs = layers().filter(
      ([, sel]) => /modal|backdrop|overlay|dialog|sheet/i.test(sel) && !IN_FRONT.test(sel)
    );
    expect(dialogs.length).toBeGreaterThan(10);
    const behind = dialogs.filter(([, , z]) => z >= toastZ);
    expect(behind).toEqual([]);
  });

  it('stays behind the lock and sign-in screens', () => {
    const screens = layers().filter(([, sel]) => /^#(lock|login)-overlay$/.test(sel));
    expect(screens.length).toBeGreaterThan(0);
    expect(Math.max(...screens.map(([, , z]) => z))).toBeGreaterThan(toastZ);
  });

  it('every message container uses it', () => {
    const toasts = sheets.flatMap(([, css]) => [...css.matchAll(/#top-toast-container[^{]*\{([^}]*)\}/g)]);
    for (const [, body] of toasts) {
      const z = body.match(/z-index:\s*([^;!]+)/);
      if (z) expect(z[1].trim()).toMatch(/^var\(--z-toast/);
    }
  });
});
