/** The picture viewer's pieces that need no window: zoom arithmetic, Deep Zoom tiles, timeline, editor, look-alikes. */
import { describe, it, expect, vi } from 'vitest';
import {
  wheelFactor,
  clampPan,
  zoomAt,
  turnFit,
  orientedDims,
  parseDims,
  panByKey,
  canPan,
  oneToOne,
} from '../components/image-viewer/pan-zoom.js';
import { parseDzi, levelFor, tilesFor, tileUrl, maxLevel } from '../components/image-viewer/deep-zoom.js';
import { visibleRange } from '../components/image-viewer/filmstrip.js';
import { groupDays, layoutRows, dayOf } from '../components/image-viewer/timeline.js';
import { coverScale, cropForAspect, dragCrop } from '../components/image-viewer/editor.js';
import { normaliseGroups, suggestKeeper } from '../components/image-viewer/lookalikes.js';
import { shuffledOrder } from '../components/image-viewer/slideshow.js';
import { onMeteredConnection } from '../components/image-viewer/viewer.js';
import { worldMapSvg } from '../components/image-viewer/world-map.js';
import { needsConversion, formatWord, isPicture, serverFormats } from '../components/image-viewer/formats.js';
import { rotateRequest, getWholeTimeline, getPairs, resetPhotoApi } from '../components/image-viewer/photo-api.js';
import { api } from '../api.js';

const box = { viewW: 1000, viewH: 600, fitW: 900, fitH: 600 };

describe('zoom and pan', () => {
  it('zooms by how far the wheel or the pinch moved', () => {
    expect(wheelFactor({ deltaY: -100 })).toBeGreaterThan(1);
    expect(wheelFactor({ deltaY: 100 })).toBeLessThan(1);
    // a trackpad pinch (ctrlKey) zooms more per pixel than a scroll
    expect(wheelFactor({ deltaY: -10, ctrlKey: true })).toBeGreaterThan(wheelFactor({ deltaY: -10 }));
    // a wheel in lines counts as 16 px a line
    expect(wheelFactor({ deltaY: -3, deltaMode: 1 })).toBeCloseTo(wheelFactor({ deltaY: -48 }), 6);
    expect(wheelFactor({ deltaY: 0 })).toBe(1);
  });

  it('keeps the picture on screen when panning', () => {
    expect(clampPan({ zoom: 1, panX: 300, panY: -200 }, box)).toEqual({ zoom: 1, panX: 0, panY: 0 });
    const v = clampPan({ zoom: 2, panX: 5000, panY: -5000 }, box);
    expect(v.panX).toBe((900 * 2 - 1000) / 2);
    expect(v.panY).toBe(-(600 * 2 - 600) / 2);
  });

  it('zooms around the pointer: the point under it stays put', () => {
    const v = zoomAt({ zoom: 1, panX: 0, panY: 0 }, 2, 100, 50, box);
    expect(v.zoom).toBe(2);
    // the picture point under (100, 50) was at 100/1 from the centre; now (100 - panX)/2 = 100... it stays under the pointer
    expect((100 - v.panX) / v.zoom).toBeCloseTo(100, 6);
    expect(zoomAt({ zoom: 1, panX: 0, panY: 0 }, 1000, 0, 0, box).zoom).toBe(64);
  });

  it('fits a quarter-turned picture again', () => {
    expect(turnFit(0, 900, 600, 1000, 600)).toBe(1);
    expect(turnFit(90, 900, 600, 1000, 600)).toBeCloseTo(Math.min(1000 / 600, 600 / 900), 6);
    expect(turnFit(180, 900, 600, 1000, 600)).toBe(1);
  });

  it('knows the original size turned like the shown picture, and 1:1', () => {
    expect(parseDims('6240 × 4160')).toEqual({ w: 6240, h: 4160 });
    expect(parseDims('')).toBeNull();
    expect(orientedDims({ w: 6000, h: 4000 }, 800, 1200)).toEqual({ w: 4000, h: 6000 });
    expect(orientedDims({ w: 6000, h: 4000 }, 1200, 800)).toEqual({ w: 6000, h: 4000 });
    expect(oneToOne(6000, 900)).toBeCloseTo(6000 / 900, 6);
  });

  it('arrow keys pan a zoomed picture', () => {
    expect(canPan({ zoom: 1, panX: 0, panY: 0 }, box)).toBe(false);
    expect(canPan({ zoom: 2, panX: 0, panY: 0 }, box)).toBe(true);
    const v = panByKey({ zoom: 2, panX: 0, panY: 0 }, 'ArrowRight', box);
    expect(v.panX).toBeLessThan(0);
    expect(panByKey({ zoom: 2, panX: 0, panY: 0 }, 'x', box)).toBeNull();
  });
});

describe('Deep Zoom tiles', () => {
  const xml =
    '<?xml version="1.0"?><Image xmlns="http://schemas.microsoft.com/deepzoom/2008" TileSize="254" Overlap="1" Format="jpg"><Size Width="8000" Height="6000"/></Image>';

  it('reads the XML and the JSON description', () => {
    expect(parseDzi(xml)).toEqual({
      width: 8000,
      height: 6000,
      tileSize: 254,
      overlap: 1,
      format: 'jpg',
      url: undefined,
    });
    expect(
      parseDzi('{"Image": {"TileSize": 256, "Overlap": 0, "Format": "webp", "Size": {"Width": 100, "Height": 50}}}')
    ).toMatchObject({ width: 100, tileSize: 256, format: 'webp' });
    expect(parseDzi('nonsense')).toBeNull();
  });

  it('picks the level fine enough for the screen and only the tiles in view', () => {
    const d = /** @type {any} */ (parseDzi(xml));
    const top = maxLevel(8000, 6000);
    expect(top).toBe(13);
    expect(levelFor(1, top)).toBe(13);
    expect(levelFor(0.5, top)).toBe(12);
    expect(levelFor(0.1, top)).toBe(10);
    const tiles = tilesFor(d, top, { x0: 0, y0: 0, x1: 500, y1: 300 });
    expect(tiles.length).toBe(Math.ceil(500 / 254) * Math.ceil(300 / 254));
    expect(tiles[0]).toMatchObject({ col: 0, row: 0, x: 0, y: 0 });
  });

  it('builds tile addresses from a template, a DZI base or the route', () => {
    const d = /** @type {any} */ (parseDzi(xml));
    expect(tileUrl(d, '/p/a.jpg', 12, 3, 4)).toBe('/api/fs/image/tiles?path=%2Fp%2Fa.jpg&level=12&col=3&row=4');
    expect(tileUrl({ ...d, url: '/t/{level}/{col}_{row}.jpg' }, '/p', 1, 2, 3)).toBe('/t/1/2_3.jpg');
    expect(tileUrl({ ...d, url: '/t/a_files' }, '/p', 1, 2, 3)).toBe('/t/a_files/1/2_3.jpg');
  });
});

describe('filmstrip window', () => {
  it('draws only the thumbnails in view of 807', () => {
    const r = visibleRange(807, 52 * 400, 520, 400);
    expect(r.last - r.first + 1).toBeLessThan(30);
    expect(r.first).toBeLessThanOrEqual(400);
    const before = visibleRange(807, 0, 0, 806); // no layout yet: around the current one
    expect(before.last).toBe(806);
    expect(before.last - before.first + 1).toBe(40);
  });
});

describe('timeline', () => {
  it('groups by the day taken, newest first, falling back to the file date', () => {
    const days = groupDays([
      { path: '/p/a.jpg', taken_at: '2025-06-01T10:00:00' },
      { path: '/p/b.jpg', taken_at: '2025-06-03T09:00:00' },
      { path: '/p/c.jpg', taken_at: '2025-06-01T18:00:00' },
      { path: '/p/d.jpg', taken_at: '2025:06:02 12:00:00' },
    ]);
    expect(days.map((d) => d.day)).toEqual(['2025-06-03', '2025-06-02', '2025-06-01']);
    expect(days[2].items.map((p) => p.name)).toEqual(['c.jpg', 'a.jpg']);
    expect(dayOf({ mtime: 0 })).toBe('');
    expect(groupDays({ days: [{ date: '2025-01-01', items: [{ path: '/x.jpg' }] }] })[0].items[0].name).toBe('x.jpg');
  });

  it('lays out a heading and rows of photos per day', () => {
    const { rows, height } = layoutRows(
      [{ day: '2025-06-01', items: Array.from({ length: 7 }, (_, i) => ({ path: `/${i}.jpg`, name: `${i}` })) }],
      3
    );
    expect(rows.map((r) => r.kind)).toEqual(['head', 'photos', 'photos', 'photos']);
    expect(rows[3].items.length).toBe(1);
    expect(height).toBe(40 + 3 * 112);
  });
});

describe('editor', () => {
  it('enlarges a straightened picture just enough to cover the frame', () => {
    expect(coverScale(0, 300, 200)).toBe(1);
    expect(coverScale(10, 300, 200)).toBeGreaterThan(1);
    expect(coverScale(-10, 300, 200)).toBe(coverScale(10, 300, 200));
  });

  it('crops to a shape and keeps a dragged crop inside the frame', () => {
    expect(cropForAspect(1, 300, 200)).toEqual({ x: (1 - 2 / 3) / 2, y: 0, w: 2 / 3, h: 1 });
    expect(cropForAspect(0, 300, 200)).toEqual({ x: 0, y: 0, w: 1, h: 1 });
    const c = dragCrop({ x: 0.1, y: 0.1, w: 0.5, h: 0.5 }, 'se', 1, 1);
    expect(c.x + c.w).toBeCloseTo(1, 6);
    expect(c.y + c.h).toBeCloseTo(1, 6);
    const m = dragCrop({ x: 0.1, y: 0.1, w: 0.5, h: 0.5 }, 'move', -1, 0);
    expect(m.x).toBe(0);
    const tiny = dragCrop({ x: 0.1, y: 0.1, w: 0.5, h: 0.5 }, 'nw', 1, 1);
    expect(tiny.w).toBeCloseTo(0.05, 6);
  });
});

describe('look-alikes', () => {
  it('suggests the photo with the most pixels, then the largest file, unless the server picked one', () => {
    const m = [
      { path: '/a', name: 'a', width: 100, height: 100, size: 5 },
      { path: '/b', name: 'b', width: 200, height: 100, size: 1 },
      { path: '/c', name: 'c', width: 200, height: 100, size: 9 },
    ];
    expect(suggestKeeper(m, undefined)).toBe('/c');
    expect(suggestKeeper(m, '/a')).toBe('/a');
    expect(suggestKeeper(m, '/zzz')).toBe('/c');
  });

  it('reads groups as lists of paths or objects and drops singles', () => {
    const g = normaliseGroups({
      groups: [
        ['/a.jpg', '/b.jpg'],
        { members: [{ path: '/c.jpg' }], keeper: '/c.jpg' },
        { members: ['/d.jpg', '/e.jpg'], keeper: '/e.jpg' },
      ],
    });
    expect(g.length).toBe(2);
    expect(g[0].keeper).toBe('/a.jpg');
    expect(g[1].keeper).toBe('/e.jpg');
  });
});

describe('small helpers', () => {
  it('shuffles every other photo once', () => {
    const order = shuffledOrder(6, 2, () => 0.3);
    expect(order.length).toBe(5);
    expect(new Set(order).size).toBe(5);
    expect(order).not.toContain(2);
  });

  it('asks before a big original only on a costly or slow connection', () => {
    expect(onMeteredConnection(/** @type {any} */ ({}))).toBe(false);
    expect(onMeteredConnection(/** @type {any} */ ({ connection: { type: 'wifi', effectiveType: '4g' } }))).toBe(false);
    expect(onMeteredConnection(/** @type {any} */ ({ connection: { type: 'cellular' } }))).toBe(true);
    expect(onMeteredConnection(/** @type {any} */ ({ connection: { saveData: true } }))).toBe(true);
    expect(onMeteredConnection(/** @type {any} */ ({ connection: { effectiveType: '3g' } }))).toBe(true);
  });

  it('draws the place on a map made here, without map tiles', () => {
    const svg = worldMapSvg(52.52, 13.4);
    expect(svg).toContain('<svg');
    expect(svg).toContain('cx="193.4"');
    expect(svg).not.toMatch(/https?:/);
  });

  it('knows which formats need a converted full size', () => {
    expect(needsConversion('IMG_1.HEIC')).toBe(true);
    expect(needsConversion('DSC_1.NEF')).toBe(true);
    expect(needsConversion('a.jpg')).toBe(false);
    expect(formatWord('x.cr3')).toBe('RAW');
    expect(formatWord('x.tif')).toBe('TIFF');
    expect(isPicture('x.avif')).toBe(true);
    expect(isPicture('x.txt')).toBe(false);
  });
});

describe('the server contract', () => {
  it('asks the server for the turn the screen showed (mirror first there, turn first on the server)', () => {
    // the same table as tests/test_photo_rotate.py SCREEN_TO_REQUEST, which checks the saved pixels
    const table = {
      '0,true': { turns: 0, flip: 'h' },
      '1,true': { turns: 3, flip: 'h' },
      '2,true': { turns: 2, flip: 'h' },
      '3,true': { turns: 1, flip: 'h' },
      '1,false': { turns: 1 },
      '2,false': { turns: 2 },
      '3,false': { turns: 3 },
    };
    for (const [k, want] of Object.entries(table)) {
      const [t, m] = k.split(',');
      expect(rotateRequest(Number(t), m === 'true')).toEqual(want);
    }
    expect(rotateRequest(-1, false)).toEqual({ turns: 3 });
  });

  it("reads the server's deep zoom answer: its tile address carries the photo", () => {
    const answer = {
      tiles: true,
      Image: {
        Url: '/api/fs/image/tiles/',
        Format: 'jpg',
        Overlap: '0',
        TileSize: '512',
        Size: { Width: '9000', Height: '6000' },
      },
      width: 9000,
      height: 6000,
      tile_size: 512,
      tile_url: '/api/fs/image/tiles/{level}/{col}_{row}.jpg?path=/p/big.tif',
    };
    const d = /** @type {any} */ (parseDzi(JSON.stringify(answer)));
    expect(d).toMatchObject({ width: 9000, height: 6000, tileSize: 512, overlap: 0 });
    expect(tileUrl(d, '/p/big.tif', 14, 2, 3)).toBe('/api/fs/image/tiles/14/2_3.jpg?path=/p/big.tif');
    expect(parseDzi(JSON.stringify({ tiles: false }))).toBeNull();
  });

  it('takes the formats this server can show from /api/fs/formats', () => {
    const res = {
      image: ['jpg', 'jxl', 'heic', 'cr3'],
      formats: {
        jpg: { group: 'native', thumbnail: true },
        jxl: { group: 'convert', thumbnail: false },
        heic: { group: 'convert', thumbnail: true },
        cr3: { group: 'raw', thumbnail: true },
      },
    };
    expect(serverFormats(res)).toEqual(['.jpg', '.heic', '.cr3']);
    expect(isPicture('IMG_1.CR3')).toBe(true);
    expect(isPicture('IMG_1.ERF')).toBe(true); // the generated list, RAW files of every make
  });

  it('reads pairs as the server sends them: {folder, asleep, groups}', async () => {
    resetPhotoApi();
    const groups = [{ primary: '/a/1.jpg', members: ['/a/1.jpg', '/a/1.cr2'], kind: 'raw_jpeg' }];
    const get = vi.spyOn(api, 'get').mockResolvedValue({ folder: '/a', asleep: false, groups });
    expect(await getPairs('/a')).toEqual(groups);
    get.mockRestore();
  });

  it('joins the timeline pages, a day split over two pages becoming one', async () => {
    resetPhotoApi();
    const day = (/** @type {string} */ date, /** @type {string[]} */ paths) => ({
      date,
      count: 3,
      items: paths.map((p) => ({ path: p, name: p.slice(1), taken_at: `${date}T10:00:00` })),
    });
    const get = vi.spyOn(api, 'get').mockImplementation(async (/** @type {string} */ url) =>
      url.includes('offset=0')
        ? { state: 'ready', total: 4, next_offset: 1000, days: [day('2026-05-02', ['/a', '/b'])] }
        : {
            state: 'ready',
            total: 4,
            next_offset: null,
            days: [day('2026-05-02', ['/c']), day('2026-05-01', ['/d'])],
          }
    );
    const res = await getWholeTimeline('/photos');
    expect(get).toHaveBeenCalledTimes(2);
    expect(String(get.mock.calls[1][0])).toContain('offset=1000');
    expect(groupDays(res).map((d) => [d.day, d.items.length])).toEqual([
      ['2026-05-02', 3],
      ['2026-05-01', 1],
    ]);
    get.mockRestore();
  });
});
