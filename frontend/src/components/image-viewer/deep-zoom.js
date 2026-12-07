import { signedUrl } from '../../signed-url.js';
/**
 * Deep zoom: a small tiled renderer for Deep Zoom (DZI) pyramids, so a 50-megapixel photo can be
 * looked at pixel by pixel without loading the whole file. The screen copy stays underneath;
 * tiles for the part on screen are drawn over it on a canvas as they arrive.
 *
 * DZI: level L is the picture scaled by 2^(L - maxLevel), maxLevel = ceil(log2(max(w, h))),
 * cut into TileSize squares with Overlap pixels shared on inner edges.
 */

/**
 * @typedef {{width: number, height: number, tileSize: number, overlap: number, format: string,
 *   url?: string}} Dzi
 */

/**
 * Reads a DZI description: the XML file, or JSON with the same fields. Kiboto's server answers
 * {tiles: true, Image: {...}, tile_url: ".../{level}/{col}_{row}.jpg?path=..."} ({tiles: false}
 * for a picture too small for tiles); its tile_url carries the photo's path, so it wins over
 * the descriptor's bare Url.
 * @returns {Dzi|null}
 */
export function parseDzi(/** @type {string} */ text) {
  const s = String(text || '').trim();
  if (!s) return null;
  if (s.startsWith('{')) {
    try {
      const j = JSON.parse(s);
      if (j.tiles === false) return null;
      const img = j.Image || j;
      const size = img.Size || img.size || {};
      return finish({
        width: Number(size.Width ?? img.width),
        height: Number(size.Height ?? img.height),
        tileSize: Number(img.TileSize ?? img.tile_size ?? img.tileSize),
        overlap: Number(img.Overlap ?? img.overlap ?? 0),
        format: String(img.Format ?? img.format ?? 'jpg'),
        url: j.tile_url || img.tile_url || img.Url || img.url || undefined,
      });
    } catch (_) {
      return null;
    }
  }
  const attr = (/** @type {string} */ tag, /** @type {string} */ name) => {
    const m = new RegExp(`<${tag}\\b[^>]*\\b${name}\\s*=\\s*"([^"]*)"`, 'i').exec(s);
    return m ? m[1] : '';
  };
  return finish({
    width: Number(attr('Size', 'Width')),
    height: Number(attr('Size', 'Height')),
    tileSize: Number(attr('Image', 'TileSize')),
    overlap: Number(attr('Image', 'Overlap') || 0),
    format: attr('Image', 'Format') || 'jpg',
    url: attr('Image', 'Url') || undefined,
  });
}

/** @param {Dzi} d */
function finish(d) {
  return d.width > 0 && d.height > 0 && d.tileSize > 0 ? d : null;
}

/** @param {number} w @param {number} h */
export const maxLevel = (w, h) => Math.ceil(Math.log2(Math.max(w, h, 1)));

/**
 * The pyramid level to draw: the smallest whose pixels are at least as fine as the screen's.
 * @param {number} screenPerImagePx device pixels per original pixel @param {number} top maxLevel
 */
export function levelFor(screenPerImagePx, top) {
  if (screenPerImagePx >= 1) return top;
  const below = Math.floor(-Math.log2(Math.max(screenPerImagePx, 1e-6)));
  return Math.max(0, top - below);
}

/**
 * Tiles of one level that cover a rectangle of the original picture.
 * @param {Dzi} d @param {number} level @param {{x0: number, y0: number, x1: number, y1: number}} r in original pixels
 */
export function tilesFor(d, level, r) {
  const scale = 2 ** (level - maxLevel(d.width, d.height));
  const lw = Math.ceil(d.width * scale);
  const lh = Math.ceil(d.height * scale);
  const ts = d.tileSize;
  const cols = Math.ceil(lw / ts);
  const rows = Math.ceil(lh / ts);
  const c0 = Math.max(0, Math.floor((r.x0 * scale) / ts));
  const c1 = Math.min(cols - 1, Math.floor((r.x1 * scale) / ts));
  const r0 = Math.max(0, Math.floor((r.y0 * scale) / ts));
  const r1 = Math.min(rows - 1, Math.floor((r.y1 * scale) / ts));
  const out = [];
  for (let row = r0; row <= r1; row++) {
    for (let col = c0; col <= c1; col++) {
      // where the tile's own pixels (without overlap) sit, in original pixels
      const x = (col * ts) / scale;
      const y = (row * ts) / scale;
      const w = Math.min(ts, lw - col * ts) / scale;
      const h = Math.min(ts, lh - row * ts) / scale;
      out.push({ level, col, row, x, y, w, h, scale });
    }
  }
  return out;
}

/**
 * The address of one tile. A description with a Url template ({level}, {col}, {row}, or the
 * DZI "_files/" base) wins; otherwise the tiles route takes them as query parameters.
 * @param {Dzi} d @param {string} path @param {number} level @param {number} col @param {number} row
 */
export function tileUrl(d, path, level, col, row) {
  const u = d.url;
  if (u && /\{level\}/.test(u)) {
    return u
      .replace('{level}', String(level))
      .replace('{col}', String(col))
      .replace('{x}', String(col))
      .replace('{row}', String(row))
      .replace('{y}', String(row));
  }
  if (u) return `${u.replace(/\/?$/, '/')}${level}/${col}_${row}.${d.format}`;
  return `/api/fs/image/tiles?path=${encodeURIComponent(path)}&level=${level}&col=${col}&row=${row}`;
}

/**
 * Draws the tiles for the part of the picture on screen. place() gets where the whole picture
 * sits in the viewport (CSS pixels); it redraws as tiles arrive.
 */
export class TileLayer {
  /** @param {HTMLElement} viewport @param {Dzi} dzi @param {string} path */
  constructor(viewport, dzi, path) {
    this.viewport = viewport;
    this.dzi = dzi;
    this.path = path;
    this.canvas = document.createElement('canvas');
    this.canvas.className = 'iv-tiles';
    this.canvas.setAttribute('aria-hidden', 'true');
    viewport.appendChild(this.canvas);
    /** @type {Map<string, HTMLImageElement>} */
    this.cache = new Map();
    /** @type {{left: number, top: number, width: number, height: number}|null} */
    this.rect = null;
    this.frame = 0;
    this.hidden = false;
  }

  /** @param {{left: number, top: number, width: number, height: number}} rect */
  place(rect) {
    this.rect = rect;
    this.schedule();
  }

  /** Hide while a zoom animates (the tiles would lag behind the picture), show after. */
  setHidden(/** @type {boolean} */ hidden) {
    this.hidden = hidden;
    this.canvas.classList.toggle('is-hidden', hidden);
    if (!hidden) this.schedule();
  }

  schedule() {
    if (this.frame || typeof requestAnimationFrame !== 'function') return;
    this.frame = requestAnimationFrame(() => {
      this.frame = 0;
      this.draw();
    });
  }

  draw() {
    const r = this.rect;
    const vw = this.viewport.clientWidth;
    const vh = this.viewport.clientHeight;
    if (!r || !vw || !vh || this.hidden) return;
    const dpr = Math.min(3, window.devicePixelRatio || 1);
    if (this.canvas.width !== Math.round(vw * dpr) || this.canvas.height !== Math.round(vh * dpr)) {
      this.canvas.width = Math.round(vw * dpr);
      this.canvas.height = Math.round(vh * dpr);
    }
    const ctx = this.canvas.getContext('2d');
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, vw, vh);
    const d = this.dzi;
    const perPx = r.width / d.width; // CSS px per original px
    const level = levelFor(perPx * dpr, maxLevel(d.width, d.height));
    // the part of the original that is on screen
    const view = {
      x0: Math.max(0, -r.left / perPx),
      y0: Math.max(0, -r.top / perPx),
      x1: Math.min(d.width, (vw - r.left) / perPx),
      y1: Math.min(d.height, (vh - r.top) / perPx),
    };
    if (view.x1 <= view.x0 || view.y1 <= view.y0) return;
    for (const tile of tilesFor(d, level, view)) {
      const img = this.tile(level, tile.col, tile.row);
      if (!img.complete || !img.naturalWidth) continue;
      // skip the overlap on the tile's left/top edges when it has neighbours there
      const ox = tile.col > 0 ? d.overlap : 0;
      const oy = tile.row > 0 ? d.overlap : 0;
      const sw = Math.min(img.naturalWidth - ox, tile.w * tile.scale);
      const sh = Math.min(img.naturalHeight - oy, tile.h * tile.scale);
      ctx.drawImage(
        img,
        ox,
        oy,
        sw,
        sh,
        r.left + tile.x * perPx,
        r.top + tile.y * perPx,
        tile.w * perPx + 0.5,
        tile.h * perPx + 0.5
      );
    }
  }

  /** @param {number} level @param {number} col @param {number} row */
  tile(level, col, row) {
    const key = `${level}/${col}/${row}`;
    let img = this.cache.get(key);
    if (img) {
      this.cache.delete(key); // most recently used goes last
      this.cache.set(key, img);
      return img;
    }
    img = new Image();
    img.decoding = 'async';
    img.onload = () => this.schedule();
    img.src = signedUrl(tileUrl(this.dzi, this.path, level, col, row));
    this.cache.set(key, img);
    if (this.cache.size > 400) {
      const oldest = this.cache.keys().next().value;
      if (oldest !== undefined) this.cache.delete(oldest);
    }
    return img;
  }

  destroy() {
    if (this.frame && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(this.frame);
    this.canvas.remove();
    this.cache.clear();
  }
}
