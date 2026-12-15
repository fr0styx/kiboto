// lightfix-a: a light look paints light from the first frame (index.html's first scripts and
// look.js's memory of the last paint), and the light surfaces are drawn from the role tokens.
import { describe, it, expect, beforeEach, vi } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';
vi.mock('../api.js', () => ({ api: { get: vi.fn(() => Promise.reject(new Error('offline'))) } }));
import { applyLook, _resetForTests } from '../look.js';

const ROOT = path.resolve(__dirname, '..', '..');
const HTML = fs.readFileSync(path.join(ROOT, 'index.html'), 'utf8');
const read = (f) => fs.readFileSync(path.join(ROOT, 'src', f), 'utf8');
// the first-paint part of the head script, run as the browser runs it
const FIRST = HTML.slice(
  HTML.indexOf('// A light look paints light'),
  HTML.indexOf('// Pre-initialize desktop wallpaper')
);
const BODY_LINE = /<body[^>]*>\n<script>([^<]*)<\/script>/.exec(HTML);

function firstPaint({ look, painted, prefersDark = true }) {
  localStorage.clear();
  if (look) localStorage.setItem('kiboto_look', JSON.stringify(look));
  if (painted) localStorage.setItem('kiboto_look_painted', painted);
  window.matchMedia = (q) => ({ matches: q.includes('dark') ? prefersDark : !prefersDark });
  document.documentElement.className = '';
  document.body.className = '';
  document.head.innerHTML = '<meta name="color-scheme" content="dark"><meta name="theme-color" content="#0a0a0a">';
  new Function(FIRST)();
  new Function(BODY_LINE[1])();
  return {
    light: document.body.classList.contains('theme-light'),
    scheme: document.querySelector('meta[name="color-scheme"]').getAttribute('content'),
    bar: document.querySelector('meta[name="theme-color"]').getAttribute('content'),
  };
}

beforeEach(() => _resetForTests());

describe('the first paint of a light look (lightfix-a)', () => {
  it('is light for Light, for Auto on a light device, and as last painted for By sunset', () => {
    expect(firstPaint({ look: { mode: 'light' } })).toEqual({ light: true, scheme: 'light', bar: '#0a0a0a' });
    expect(firstPaint({ look: { mode: 'light' }, painted: 'light #f7fbfa' }).bar).toBe('#f7fbfa');
    expect(firstPaint({ look: { mode: 'auto' }, prefersDark: false }).light).toBe(true);
    expect(firstPaint({ look: { mode: 'sun' }, painted: 'light #fdf9f8' })).toEqual({
      light: true,
      scheme: 'light',
      bar: '#fdf9f8',
    });
  });

  it('stays dark for Dark, Auto on a dark device, a first visit, and a dark last paint', () => {
    expect(firstPaint({ look: { mode: 'dark' }, painted: 'light #f7fbfa' }).light).toBe(false);
    expect(firstPaint({ look: { mode: 'auto' }, painted: 'light #f7fbfa', prefersDark: true }).light).toBe(false);
    expect(firstPaint({})).toEqual({ light: false, scheme: 'dark', bar: '#0a0a0a' });
    expect(firstPaint({ look: { mode: 'sun' }, painted: 'dark' }).light).toBe(false);
  });

  it('runs before anything paints and needs no new script permission', () => {
    // the head script is the CSP-hashed one (backend/csp.py hashes each inline script of the build)
    expect(HTML.indexOf('// A light look paints light')).toBeLessThan(HTML.indexOf('</head>'));
    expect(BODY_LINE).not.toBeNull(); // the very first thing in <body>
    expect(read('styles/01-themes.css')).toContain('html.kb-light-first { color-scheme: light; background: #f7fbfa; }');
  });

  it('look.js remembers what it painted and hands over from the first-paint mark', () => {
    document.head.innerHTML = '<meta name="color-scheme" content="light"><meta name="theme-color" content="#000">';
    document.documentElement.classList.add('kb-light-first');
    applyLook({ theme: 'moss', mode: 'light' });
    expect(localStorage.getItem('kiboto_look_painted')).toBe('light #f9fbf8');
    expect(document.documentElement.classList.contains('kb-light-first')).toBe(false);
    applyLook({ theme: 'moss', mode: 'dark' });
    expect(localStorage.getItem('kiboto_look_painted')).toBe('dark');
    expect(document.querySelector('meta[name="color-scheme"]').getAttribute('content')).toBe('dark');
  });
});

describe('light surfaces by role (lightfix-a)', () => {
  // the first page's light surfaces, and the window parts that come with the light look (lightfix-b)
  const light = read('styles/57-light-surfaces.css') + read('styles/light-lazy.css');

  it('gives the top bar, sidebars, widgets, dock and windows their glass level', () => {
    expect(light).toContain('background: rgba(var(--role-n1-rgb), 0.8);');
    expect(light).toContain('backdrop-filter: blur(30px) saturate(180%);');
    expect(light).toContain('background: rgba(var(--role-n2-rgb), 0.88);');
    expect(light).toContain('--win-glass: max(var(--glass-opacity), 0.94);');
    expect(light).toContain('background: rgba(var(--role-n1-rgb), 0.86);');
    // the three widget glass settings differ again
    const subtle = /glass-subtle \.desktop-widget \{ background: ([^;]+);/.exec(light)[1];
    const standard = /glass-standard \.desktop-widget \{ background: ([^;]+);/.exec(light)[1];
    const solid = /glass-solid \.desktop-widget \{ background: ([^;]+);/.exec(light)[1];
    expect(new Set([subtle, standard, solid]).size).toBe(3);
  });

  it('is opaque without see-through (Reduce transparency, More contrast, no backdrop-filter)', () => {
    expect(light).toContain('@media (prefers-reduced-transparency: reduce), (prefers-contrast: more) {');
    expect(light).toContain('@supports not ((backdrop-filter: blur(1px)) or (-webkit-backdrop-filter: blur(1px))) {');
  });

  it('draws the scripts’ own colours from tokens whose dark value is the old literal', () => {
    expect(read('toast.js')).not.toContain("closeBtn.style.color = '#fff'");
    expect(read('components/widgets.js')).toContain("topDot.style.background = 'var(--kb-ai-dot, #33cdb8)'");
    expect(read('components/widgets.js')).not.toContain("'#c084fc'");
    expect(read('components/dock/notifications.js')).toContain('background:rgba(var(--role-n0-rgb, 19,32,34),0.92)');
    expect(HTML).toContain('background: var(--kb-widget-subtle, rgba(14, 27, 29, 0.4)) !important;');
  });
});
