/**
 * Timeline: the photos of this folder and the folders inside it, by the day they were taken,
 * newest first. Only the rows on screen are in the page, so a library of 50,000 photos scrolls
 * like a short one. Picking a photo shows it in the viewer with next/previous in date order.
 */
import { escapeHtml } from '../../utils.js';
import { t } from '../../i18n.js';
import { formatDate } from '../../format.js';
import { getWholeTimeline, thumbAddress } from './photo-api.js';
import { createPanel, statusHtml } from './panel.js';

const CELL = 112; // a square thumbnail with its gap
const HEAD = 40; // a day's heading

/** @typedef {{path: string, name: string, mtime?: number|string, taken_at?: string}} TPhoto */

/** The day (YYYY-MM-DD) a photo belongs to: when it was taken, else when the file was last changed. */
export function dayOf(/** @type {any} */ p) {
  const taken = p.taken_at || p.date || p.taken;
  if (typeof taken === 'string' && /^\d{4}-\d{2}-\d{2}/.test(taken)) return taken.slice(0, 10);
  if (typeof taken === 'string' && /^\d{4}:\d{2}:\d{2}/.test(taken)) return taken.slice(0, 10).replace(/:/g, '-');
  const m = Number(p.mtime);
  if (m > 0) {
    const d = new Date(m > 1e12 ? m : m * 1000);
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  }
  return '';
}

/**
 * Groups the server's answer by day, newest day first. Takes {days: [{date, items}]} or a flat list.
 * @returns {{day: string, items: TPhoto[]}[]}
 */
export function groupDays(/** @type {any} */ res) {
  const norm = (/** @type {any} */ p) =>
    p && typeof p.path === 'string' ? { ...p, name: p.name || p.path.split('/').pop() } : null;
  if (res && Array.isArray(res.days)) {
    return res.days
      .map((/** @type {any} */ d) => ({
        day: String(d.date || d.day || ''),
        items: (d.items || d.photos || []).map(norm).filter(Boolean),
      }))
      .filter((/** @type {any} */ d) => d.items.length);
  }
  const flat = Array.isArray(res)
    ? res
    : res && Array.isArray(res.items)
      ? res.items
      : res && Array.isArray(res.photos)
        ? res.photos
        : [];
  /** @type {Map<string, TPhoto[]>} */
  const by = new Map();
  for (const raw of flat) {
    const p = norm(raw);
    if (!p) continue;
    const day = dayOf(p);
    if (!by.has(day)) by.set(day, []);
    /** @type {TPhoto[]} */ (by.get(day)).push(p);
  }
  return [...by.entries()]
    .sort((a, b) => (a[0] < b[0] ? 1 : a[0] > b[0] ? -1 : 0))
    .map(([day, items]) => ({
      day,
      items: items.sort((x, y) => String(y.taken_at || '').localeCompare(String(x.taken_at || ''))),
    }));
}

/**
 * Rows to draw: a heading per day, then rows of thumbnails.
 * @param {{day: string, items: TPhoto[]}[]} days @param {number} cols
 */
export function layoutRows(days, cols) {
  /** @type {{top: number, h: number, kind: 'head'|'photos', day: string, count?: number, start?: number, items?: TPhoto[]}[]} */
  const rows = [];
  let top = 0;
  let flatIndex = 0;
  for (const d of days) {
    rows.push({ top, h: HEAD, kind: 'head', day: d.day, count: d.items.length });
    top += HEAD;
    for (let i = 0; i < d.items.length; i += cols) {
      rows.push({ top, h: CELL, kind: 'photos', day: d.day, start: flatIndex + i, items: d.items.slice(i, i + cols) });
      top += CELL;
    }
    flatIndex += d.items.length;
  }
  return { rows, height: top };
}

/** First row whose bottom is below y (binary search). */
function firstRowAt(/** @type {{top: number, h: number}[]} */ rows, /** @type {number} */ y) {
  let lo = 0;
  let hi = rows.length - 1;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (rows[mid].top + rows[mid].h <= y) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

function dayTitle(/** @type {string} */ day) {
  if (!day) return t('iv.tl_undated', 'No date');
  return formatDate(`${day}T12:00:00`, { weekday: 'long', year: 'numeric', month: 'long', day: 'numeric' }, day);
}

function rowHtml(/** @type {any} */ row, /** @type {string} */ current) {
  if (row.kind === 'head') {
    return `<h3 class="iv-tl-head" data-top="${row.top}">${escapeHtml(dayTitle(row.day))} <span>${escapeHtml(t('iv.tl_count', '{n, plural, one {# photo} other {# photos}}', { n: row.count }))}</span></h3>`;
  }
  const cells = row.items
    .map((/** @type {TPhoto} */ p, /** @type {number} */ n) => {
      const label = escapeHtml(`${p.name}, ${dayTitle(row.day)}`);
      return `<button type="button" class="iv-tl-cell${p.path === current ? ' is-current' : ''}" data-i="${row.start + n}" aria-label="${label}" title="${escapeHtml(p.name)}"><img src="${escapeHtml(thumbAddress(p))}" alt="" loading="lazy" decoding="async" /></button>`;
    })
    .join('');
  return `<div class="iv-tl-row" data-top="${row.top}">${cells}</div>`;
}

const POLL_MS = 5000; // while the server reads the folder's dates: asked again this often
const POLL_TIMES = 24; // for two minutes at most

/** A line over the timeline: the dates are still being read, or come from Kib's index (drive asleep). */
function stateNote(/** @type {any} */ res) {
  if (res && res.state === 'scanning')
    return t('iv.tl_scanning', 'Still reading the dates of photos here; the timeline fills in as it goes.');
  if (res && res.state === 'asleep')
    return t('iv.tl_asleep', "The drive is asleep: these dates come from Kib's photo index.");
  return '';
}

/**
 * @param {{body: HTMLElement, folder: string, item: {path: string}, onClose: () => void,
 *   setOrder: (items: TPhoto[], i: number) => void}} ctx
 */
export async function openTimeline(ctx) {
  /** @type {Array<() => void>} */
  const teardowns = [];
  const panel = createPanel(
    ctx.body,
    t('iv.timeline_title', 'Timeline: {folder}', { folder: ctx.folder.split('/').pop() || ctx.folder }),
    {
      onClose: () => {
        while (teardowns.length) teardowns.pop()?.();
        ctx.onClose?.();
      },
      cls: 'iv-timeline',
    }
  );
  /** @type {any} */ (panel)._teardowns = teardowns;
  panel.content.innerHTML = statusHtml(t('iv.tl_loading', 'Sorting photos by date…'));
  let res;
  try {
    res = await getWholeTimeline(ctx.folder);
  } catch (err) {
    panel.content.innerHTML = statusHtml(
      t('iv.tl_failed', "The timeline couldn't load: {error}", { error: /** @type {any} */ (err)?.message || '' })
    );
    return panel;
  }
  if (panel.closed) return panel;
  if (res === null) {
    panel.content.innerHTML = statusHtml(t('iv.tl_unavailable', "This server can't sort photos by date yet."));
    return panel;
  }
  const view = drawTimeline(panel, ctx, res);
  if (res && res.state === 'scanning') pollTimeline(panel, ctx, view);
  return panel;
}

/** Asks again, politely, until the server has read the folder's dates; then draws the new days. */
function pollTimeline(/** @type {any} */ panel, /** @type {any} */ ctx, /** @type {any} */ view) {
  let left = POLL_TIMES;
  const tick = async () => {
    if (panel.closed || left-- <= 0) return;
    const res = await getWholeTimeline(ctx.folder).catch(() => null); // a failed ask: asked again next time
    if (panel.closed) return;
    if (res && res.state !== 'scanning') {
      view.update(res);
      return;
    }
    setTimeout(tick, POLL_MS);
  };
  setTimeout(tick, POLL_MS);
}

/** Draws the days (only the rows on screen); update() draws a newer answer in the same place. */
function drawTimeline(/** @type {any} */ panel, /** @type {any} */ ctx, /** @type {any} */ first) {
  const note = document.createElement('p');
  note.className = 'iv-note iv-tl-note';
  const scroller = document.createElement('div');
  scroller.className = 'iv-tl-scroll';
  scroller.setAttribute('role', 'list');
  const canvas = document.createElement('div');
  canvas.className = 'iv-tl-canvas';
  scroller.appendChild(canvas);
  panel.content.innerHTML = '';
  panel.content.append(note, scroller);

  let days = groupDays(first);
  let flat = days.flatMap((d) => d.items);
  let layout = layoutRows(days, 1);
  let cols = 0;
  let drawn = '';
  const draw = () => {
    const w = scroller.clientWidth || 800;
    const c = Math.max(2, Math.floor((w - 16) / CELL));
    if (c !== cols) {
      cols = c;
      layout = layoutRows(days, cols);
      canvas.style.height = `${layout.height}px`;
      drawn = '';
    }
    const h = scroller.clientHeight || 600;
    const from = firstRowAt(layout.rows, Math.max(0, scroller.scrollTop - 400));
    let to = from;
    while (to < layout.rows.length && layout.rows[to].top < scroller.scrollTop + h + 400) to++;
    const key = `${from}-${to}-${cols}`;
    if (key === drawn) return;
    drawn = key;
    canvas.innerHTML = layout.rows
      .slice(from, to)
      .map((r) => rowHtml(r, ctx.item.path))
      .join('');
    canvas.querySelectorAll('[data-top]').forEach((el) => {
      /** @type {HTMLElement} */ (el).style.top = `${/** @type {HTMLElement} */ (el).dataset.top}px`;
    });
  };
  const show = (/** @type {any} */ res) => {
    days = groupDays(res);
    flat = days.flatMap((d) => d.items);
    note.textContent = stateNote(res);
    note.hidden = !note.textContent;
    scroller.hidden = !flat.length;
    if (!flat.length) {
      note.textContent = note.textContent || t('iv.tl_empty', 'No photos here or in the folders inside.');
      note.hidden = false;
    }
    cols = 0;
    draw();
  };
  let drawRaf = 0;
  const scheduleDraw = () => {
    if (drawRaf || panel.closed) return;
    const run = () => {
      drawRaf = 0;
      if (!panel.closed) draw();
    };
    if (typeof requestAnimationFrame === 'function') drawRaf = requestAnimationFrame(run);
    else run();
  };
  scroller.addEventListener('scroll', scheduleDraw, { passive: true });
  /** @type {ResizeObserver | null} */
  let ro = null;
  if (typeof ResizeObserver !== 'undefined') {
    let lastW = scroller.clientWidth || 0;
    let lastH = scroller.clientHeight || 0;
    ro = new ResizeObserver(() => {
      if (panel.closed) {
        ro?.disconnect();
        return;
      }
      const w = scroller.clientWidth || 0;
      const h = scroller.clientHeight || 0;
      if (w === lastW && h === lastH) return;
      lastW = w;
      lastH = h;
      scheduleDraw();
    });
    ro.observe(scroller);
  }
  panel._teardowns?.push(() => {
    if (drawRaf && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(drawRaf);
    drawRaf = 0;
    ro?.disconnect();
    ro = null;
  });
  canvas.addEventListener('click', (e) => {
    const cell = /** @type {HTMLElement|null} */ (/** @type {HTMLElement} */ (e.target).closest('.iv-tl-cell'));
    if (!cell) return;
    const i = Number(cell.dataset.i);
    if (!Number.isInteger(i) || !flat[i]) return;
    panel.close();
    ctx.setOrder(flat, i);
  });
  show(first);
  // start at the photo being looked at
  const at = flat.findIndex((p) => p.path === ctx.item.path);
  if (at >= 0) {
    const row = layout.rows.find(
      (r) =>
        r.kind === 'photos' &&
        /** @type {number} */ (r.start) <= at &&
        at < /** @type {number} */ (r.start) + (r.items || []).length
    );
    if (row) {
      scroller.scrollTop = Math.max(0, row.top - 80);
      draw();
    }
  }
  /** @type {HTMLElement|null} */ (
    canvas.querySelector('.iv-tl-cell.is-current') || canvas.querySelector('.iv-tl-cell')
  )?.focus({ preventScroll: true });
  return { update: show };
}
