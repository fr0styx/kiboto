// Instant refresh (reload-a): the wallpaper never flashes. Everyone's pictures keep one plain address
// (cached for good), the person's own one stays signed; a new picture is shown only once the browser
// has it whole; the page's first script shows the last address and the picture's colour under it.
import fs from 'node:fs';
import path from 'node:path';
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';

vi.mock('../management-dom.js', () => ({ onManagementDom: () => {} }));

const W = await import('../components/wallpapers.js');

const INDEX = fs.readFileSync(path.resolve(__dirname, '../../index.html'), 'utf8');
// the page's first script, the part that puts the last wallpaper up before anything loads
const EARLY = INDEX.slice(
  INDEX.indexOf('// Pre-initialize desktop wallpaper'),
  INDEX.indexOf('// Pre-initialize visual tokens')
);

/** The first script's wallpaper part on a fresh page with this in the browser's storage. */
function early(saved) {
  document.head.innerHTML = '';
  document.documentElement.style.removeProperty('--wallpaper-colour');
  localStorage.clear();
  for (const [k, v] of Object.entries(saved)) localStorage.setItem(k, v);
  new Function(EARLY)();
  return {
    css: document.getElementById('kiboto-wallpaper-early-style')?.textContent || '',
    colour: document.documentElement.style.getPropertyValue('--wallpaper-colour'),
  };
}

const SIGNED = '/api/wallpapers/mine/cat.png?v=9&kv=1765843200.0a1b2c3d4e5f';
const layer = () => document.getElementById('desktop-wallpaper').style.backgroundImage;

describe("the page's first script", () => {
  it('takes back the signed address of the person’s own picture, and the shared one’s plain address', () => {
    expect(EARLY).toContain('kiboto-wallpaper-early-style');
    expect(early({ kiboto_active_wallpaper_url: SIGNED }).css).toContain(`url("${SIGNED}")`);
    const plain = "/api/wallpapers/download/it's%20(old)!.png?v=1765000000";
    expect(early({ kiboto_active_wallpaper_url: plain }).css).toContain(`url("${plain}")`);
  });

  it('refuses any other address, and anything that could end the CSS string', () => {
    const hostile = [
      '/api/wallpapers/download/a.png?v=1");} body{display:none} #x{a:url("',
      "/api/wallpapers/download/a.png?v=1')",
      '/api/wallpapers/download/a.png?v=1\\")',
      '/api/wallpapers/download/a.png?v=1\n}',
      '/api/wallpapers/download/a.png?v=1&kv=2\n',
      '/api/wallpapers/download/a%22.png?v=1"',
      '/api/wallpapers/download/a b.png',
      '/api/wallpapers/download/../auth/me',
      '/api/wallpapers/thumb/a.png',
      '/api/files/download?path=/secret.png',
      '//evil.example/api/wallpapers/download/a.png',
      'https://evil.example/api/wallpapers/download/a.png',
      'javascript:alert(1)',
      ' /api/wallpapers/download/a.png',
      '/api/wallpapers/download/a.png#x',
      '/api/wallpapers/download/a.png?v=1;x',
    ];
    for (const url of hostile) expect(early({ kiboto_active_wallpaper_url: url }).css, url).toBe('');
    // the shared picture's name is still shown, from its own escaped address
    const { css } = early({ kiboto_active_wallpaper_url: hostile[0], kiboto_active_wallpaper: 'a").png' });
    expect(css).toContain('url("/api/wallpapers/download/a%22).png")');
  });

  it('paints the picture’s colour under it, and only a colour', () => {
    expect(early({ kiboto_wallpaper_colour: '#3a6f8e' }).colour).toBe('#3a6f8e');
    for (const bad of ['red', '#3a6f8', '#3a6f8e;x', '#3a6f8e}', 'url(x)', '#3A6F8E\n', 'var(--x)'])
      expect(early({ kiboto_wallpaper_colour: bad }).colour, bad).toBe('');
  });
});

describe('setWallpaper', () => {
  /** Pictures that decode when the test says so. */
  let decoding;
  beforeEach(() => {
    decoding = [];
    localStorage.clear();
    document.head.innerHTML = '';
    document.body.innerHTML = '<div id="desktop-wallpaper"></div>';
    vi.stubGlobal(
      'Image',
      class {
        decode() {
          return new Promise((resolve, reject) => decoding.push({ src: this.src, resolve, reject }));
        }
      }
    );
    localStorage.setItem('kiboto_page_key', 'k'.repeat(64)); // gitleaks:allow (a made-up page key)
  });
  afterEach(() => {
    W.setWallpaper(null);
    vi.unstubAllGlobals();
  });
  // the colour's module loads on the way (wallpaper-colour.js), which takes longer on a busy machine:
  // what should show is waited for; settle() only gives a late answer its chance to (wrongly) show
  const settle = () => new Promise((r) => setTimeout(r, 50));
  const until = (check) => vi.waitFor(check, { timeout: 5000, interval: 20 });

  it('keeps the picture on screen until the new one is decoded, and the last asked wins', async () => {
    W.setWallpaper('/api/wallpapers/download/lake.png?v=3', 'lake.png');
    expect(layer()).toBe('');
    W.setWallpaper('/api/wallpapers/download/home.png?v=4', 'home.png');
    decoding[1].resolve();
    await until(() => expect(layer()).toContain('home.png?v=4'));
    decoding[0].resolve(); // the earlier one arrives late: it is not shown
    await settle();
    expect(layer()).toContain('home.png?v=4');
    expect(localStorage.getItem('kiboto_active_wallpaper')).toBe('home.png');
  });

  it('gives everyone’s pictures their plain address and signs the person’s own', async () => {
    W.setWallpaper('/api/wallpapers/download/lake.png?v=3', 'lake.png');
    expect(decoding[0].src).toBe('/api/wallpapers/download/lake.png?v=3');
    W.setWallpaper('/api/wallpapers/mine/cat.png?v=9');
    expect(decoding[1].src).toMatch(/^\/api\/wallpapers\/mine\/cat\.png\?v=9&kv=\d+\.[0-9a-f]+$/);
  });

  it('shows the address already up at once, without loading it again', () => {
    localStorage.setItem('kiboto_active_wallpaper_url', '/api/wallpapers/download/lake.png?v=3');
    const style = document.createElement('style');
    style.id = 'kiboto-wallpaper-early-style';
    document.head.appendChild(style);
    W.setWallpaper('/api/wallpapers/download/lake.png?v=3', 'lake.png');
    expect(decoding).toHaveLength(0);
    expect(layer()).toContain('lake.png?v=3');
    expect(document.getElementById('kiboto-wallpaper-early-style')).toBeNull();
    W.setWallpaper('/api/wallpapers/download/lake.png?v=3', 'lake.png');
    expect(decoding).toHaveLength(0);
  });

  it('a picture that does not load is still asked for, so the layer shows what the server has', async () => {
    W.setWallpaper('/api/wallpapers/download/gone.png?v=3', 'gone.png');
    decoding[0].reject(new Error('404'));
    await until(() => expect(layer()).toContain('gone.png'));
  });

  it('keeps the picture’s colour for the next hard refresh, and forgets it with the picture', async () => {
    const getContext = vi
      .spyOn(HTMLCanvasElement.prototype, 'getContext')
      .mockReturnValue(
        /** @type {any} */ ({ drawImage: vi.fn(), getImageData: () => ({ data: [58, 111, 142, 255] }) })
      );
    W.setWallpaper('/api/wallpapers/download/lake.png?v=3', 'lake.png');
    decoding[0].resolve();
    await until(() => expect(localStorage.getItem('kiboto_wallpaper_colour')).toBe('#3a6f8e'));
    expect(document.documentElement.style.getPropertyValue('--wallpaper-colour')).toBe('#3a6f8e');
    W.setWallpaper(null);
    expect(localStorage.getItem('kiboto_wallpaper_colour')).toBeNull();
    expect(document.documentElement.style.getPropertyValue('--wallpaper-colour')).toBe('');
    getContext.mockRestore();
  });

  it('each picture keeps its own version in its address, which the first script takes back', () => {
    const view = { files: ["it's (1).png"], versions: { "it's (1).png": 5 }, version: 4, mine: ['c.png'] };
    const url = W.resolveWallpaper("shared:it's (1).png", view).url;
    expect(url).toBe("/api/wallpapers/download/it's%20(1).png?v=5");
    expect(early({ kiboto_active_wallpaper_url: url }).css).toContain(`url("${url}")`);
    expect(W.resolveWallpaper('mine:c.png', { ...view, mine_versions: { 'c.png': 8 }, mine_version: 9 }).url).toBe(
      '/api/wallpapers/mine/c.png?v=8'
    );
  });
});
