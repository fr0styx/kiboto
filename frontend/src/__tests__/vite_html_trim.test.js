import { describe, it, expect } from 'vitest';
import { withRenderBlocking, withSmallScripts, withoutComments, withoutIndent } from '../../../vite.config.mjs';

describe('index.html is trimmed at build time (FE-01 budget)', () => {
  it('drops comments, even nested ones, but keeps conditional comments', () => {
    expect(withoutComments('a<!-- note -->\nb')).toBe('ab');
    expect(withoutComments('<!<!-- x -->-- y -->z')).toBe('z');
    expect(withoutComments('<!--[if IE]>x<![endif]-->')).toBe('<!--[if IE]>x<![endif]-->');
  });

  it('drops leading indentation but not where whitespace matters', () => {
    const html =
      '<div>\n    <span>a</span>\n\t<b>b</b>\n  <pre>\n  keep\n    this</pre>\n  <textarea>\n  x</textarea>\n  <script>\n  const s = `\n    y`;</script>\n  </div>';
    expect(withoutIndent(html)).toBe(
      '<div>\n<span>a</span>\n<b>b</b>\n<pre>\n  keep\n    this</pre>\n<textarea>\n  x</textarea>\n<script>\n  const s = `\n    y`;</script>\n</div>'
    );
    expect(withoutIndent('<PRE>\n  x</PRE>')).toBe('<PRE>\n  x</PRE>');
  });

  it('minifies the inline scripts, which still do what they did, and leaves module scripts alone', () => {
    const html =
      '<script>\n  // a note for us\n  var answer = 6 * 7; /* and another */\n  window.kbAnswer = answer;\n</script>' +
      '<script type="module" src="/a.js"></script>';
    const out = withSmallScripts(html);
    expect(out).not.toContain('note');
    expect(out).toContain('<script type="module" src="/a.js"></script>');
    const code = /** @type {RegExpMatchArray} */ (out.match(/<script>([\s\S]*?)<\/script>/))[1];
    expect(code.length).toBeLessThan(40);
    const win = /** @type {any} */ ({});
    new Function('window', code)(win);
    expect(win.kbAnswer).toBe(42);
  });

  it('stops the build on a script it cannot read', () => {
    expect(() => withSmallScripts('<script>var = ;</script>')).toThrow(/inline script/);
  });

  it("holds the first paint for the desktop's own script only (instant refresh)", () => {
    const html =
      '<script type="module" crossorigin src="/assets/main-Ab_1-x.js"></script>' +
      '<script type="module" crossorigin src="/assets/watch-Cd2.js"></script>';
    expect(withRenderBlocking(html)).toBe(
      '<script type="module" crossorigin blocking="render" src="/assets/main-Ab_1-x.js"></script>' +
        '<script type="module" crossorigin src="/assets/watch-Cd2.js"></script>'
    );
  });
});
