import { describe, it, expect, vi } from 'vitest';
import {
  ICONS,
  renderMarkdown,
  srtToVtt,
  getResume,
  setResume,
  loadFolderGallery,
  displayImageUrl,
  attachGestures,
  thumbKind,
  renderCsvTable,
  renderJsonTree,
  isListableArchiveName,
  isPreviewableName,
} from '../components/viewer-kit.js';

function memStore() {
  const m = new Map();
  return { getItem: (k) => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, v) };
}

describe('viewer kit', () => {
  it('uses SVG icons, never bare Unicode glyphs', () => {
    for (const html of Object.values(ICONS)) expect(html.startsWith('<svg')).toBe(true);
  });

  it('renders Markdown safely', () => {
    const html = renderMarkdown(
      '# Title\n\nSome **bold** and `code`.\n\n- a\n- b\n\n[x](javascript:alert(1)) [ok](https://example.com)\n\n<script>alert(1)</script>'
    );
    expect(html).toContain('<h1>Title</h1>');
    expect(html).toContain('<strong>bold</strong>');
    expect(html).toContain('<ul>\n<li>a</li>');
    expect(html).toContain('<a href="https://example.com"');
    expect(html).not.toContain('<script>');
    expect(html).not.toContain('href="javascript');
  });

  it('converts SRT to VTT', () => {
    expect(srtToVtt('1\n00:00:01,500 --> 00:00:03,000\nHello')).toBe(
      'WEBVTT\n\n1\n00:00:01.500 --> 00:00:03.000\nHello\n'
    );
  });

  it('remembers where a video stopped, but not the start or the end', () => {
    const s = memStore();
    setResume('/v.mp4', 125, 600, s);
    expect(getResume('/v.mp4', 600, s)).toBe(125);
    setResume('/v.mp4', 595, 600, s);
    expect(getResume('/v.mp4', 600, s)).toBe(0);
    setResume('/w.mp4', 5, 600, s);
    expect(getResume('/w.mp4', 600, s)).toBe(0);
  });

  it('builds next/previous from the folder, in natural order', async () => {
    const apiGet = vi.fn(async () => ({
      dirs: [
        { name: 'IMG_10.jpg', path: '/p/IMG_10.jpg' },
        { name: 'IMG_2.jpg', path: '/p/IMG_2.jpg' },
        { name: 'notes.txt', path: '/p/notes.txt' },
        { name: 'clip.mp4', path: '/p/clip.mp4' },
        { name: 'sub', path: '/p/sub', is_dir: true },
      ],
    }));
    const g = await loadFolderGallery('/p/IMG_2.jpg', apiGet, { imagesOnly: true });
    expect(apiGet).toHaveBeenCalledWith('/api/browse?path=%2Fp&dirs_only=0');
    expect(g.map((x) => x.name)).toEqual(['IMG_2.jpg', 'IMG_10.jpg']);
  });

  it('shows big photos as screen-sized WebP but keeps GIFs as they are', () => {
    expect(displayImageUrl('/p/a.jpg', 2000)).toBe('/api/fs/preview/image?path=%2Fp%2Fa.jpg&max_dim=2000');
    expect(displayImageUrl('/p/a.gif', 2000)).toBe('/api/fs/download?path=%2Fp%2Fa.gif');
  });

  it('asks the server for a JPEG XL thumbnail like any photo (no libjxl: the icon stays)', () => {
    expect(thumbKind('IMG_0042.jxl')).toBe('image');
    expect(thumbKind('IMG_0042.JXL')).toBe('image');
    expect(thumbKind('logo.svg')).toBe('vector');
  });

  it('turns a horizontal swipe into next/previous only when not zoomed', () => {
    const el = document.createElement('div');
    const swipes = [];
    let zoom = 1;
    attachGestures(el, { get: () => ({ zoom }), onSwipe: (d) => swipes.push(d), onPinch: () => {} });
    const ev = (type, x, y) => {
      const e = new Event(type);
      Object.assign(e, { pointerId: 1, pointerType: 'touch', clientX: x, clientY: y });
      el.dispatchEvent(e);
    };
    ev('pointerdown', 300, 200);
    ev('pointerup', 150, 210);
    expect(swipes).toEqual([1]);
    zoom = 2;
    ev('pointerdown', 300, 200);
    ev('pointerup', 150, 210);
    expect(swipes).toEqual([1]);
  });

  it('renders escaped CSV/TSV tables capped at 200 rows and collapsible JSON trees', () => {
    const csv = ['name,note', '"Alice, A","<b>hi</b>"', 'Bob,"say ""ok"""'].join('\n');
    const html = renderCsvTable(csv);
    expect(html).toContain('<th>name</th>');
    expect(html).toContain('<td>Alice, A</td>');
    expect(html).toContain('&lt;b&gt;hi&lt;/b&gt;');
    expect(html).toContain('say &quot;ok&quot;');

    const many = ['col', ...Array.from({ length: 210 }, (_, i) => `row${i}`)].join('\n');
    const capped = renderCsvTable(many, { maxRows: 200, truncatedText: 'Capped at 200' });
    expect((capped.match(/<tr>/g) || []).length).toBe(201);
    expect(capped).toContain('Capped at 200');

    const tree = renderJsonTree(JSON.stringify({ ok: true, count: 3, list: ['<x>', null], deep: { a: { b: 1 } } }));
    expect(tree).toContain('<details class="ql-json-node" open>');
    expect(tree).toContain('&lt;x&gt;');
    expect(tree).toContain('ql-json-bool');
    expect(tree).toContain('ql-json-null');
    expect(renderJsonTree('{broken')).toBeNull();
    let deepObj = { leaf: 1 };
    for (let i = 0; i < 65; i += 1) deepObj = { nested: deepObj };
    const deepHtml = renderJsonTree(JSON.stringify(deepObj));
    expect(deepHtml).toContain('…');
    expect(isListableArchiveName('a.tar.gz')).toBe(true);
    expect(isListableArchiveName('a.rar')).toBe(false);
    expect(isPreviewableName('data.csv')).toBe(true);
    expect(isPreviewableName('config.json')).toBe(true);
    expect(isPreviewableName('bundle.zip')).toBe(true);
    expect(isPreviewableName('unknown.xyz')).toBe(false);
  });
});
