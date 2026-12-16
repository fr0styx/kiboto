import '../styles/78-storage-analyzer.css';
/**
 * Where a share's space goes (storage analyzer): a treemap of its folders you can click into, the
 * kinds of files, and the biggest files, drawn in System › Diagnostics' side sheet (diag-tools.js),
 * which a shared folder's Space button opens too. The analysis runs on request, as a job (it reads
 * the share's folder listing); the last one is kept, so opening this again reads nothing.
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { escapeHtml } from '../utils.js';
import { formatBytes, formatDateTime, formatNumber, formatPercent } from '../format.js';
import { showToast } from '../toast.js';

const W = 600;
const r1 = (v) => Math.round(v * 10) / 10; // SVG coordinates to one decimal
const H = 260;
const KIND_NAMES = {
  video: () => t('space.kind_video', 'Videos'),
  photo: () => t('space.kind_photo', 'Photos'),
  audio: () => t('space.kind_audio', 'Music and audio'),
  document: () => t('space.kind_document', 'Documents'),
  archive: () => t('space.kind_archive', 'Archives'),
  disk_image: () => t('space.kind_disk_image', 'Disk images'),
  backup: () => t('space.kind_backup', 'Backups'),
  other: () => t('space.kind_other', 'Other'),
};

/** Squarified treemap: items [{bytes}] laid out in the rectangle; returns [{item, x, y, w, h}]. */
export function squarify(items, x = 0, y = 0, w = W, h = H) {
  const list = items.filter((i) => i.bytes > 0).sort((a, b) => b.bytes - a.bytes);
  const total = list.reduce((s, i) => s + i.bytes, 0);
  const out = [];
  if (!total) return out;
  const scale = (w * h) / total;
  let rest = list.map((item) => ({ item, area: item.bytes * scale }));
  let rx = x;
  let ry = y;
  let rw = w;
  let rh = h;
  const worst = (row, side) => {
    const sum = row.reduce((s, r) => s + r.area, 0);
    const max = Math.max(...row.map((r) => r.area));
    const min = Math.min(...row.map((r) => r.area));
    return Math.max((side * side * max) / (sum * sum), (sum * sum) / (side * side * min));
  };
  while (rest.length) {
    const side = Math.min(rw, rh);
    let row = [rest[0]];
    let i = 1;
    while (i < rest.length && worst([...row, rest[i]], side) <= worst(row, side)) {
      row.push(rest[i]);
      i += 1;
    }
    rest = rest.slice(i);
    const sum = row.reduce((s, r) => s + r.area, 0);
    if (rw >= rh) {
      const cw = sum / rh;
      let cy = ry;
      for (const r of row) {
        const ch = r.area / cw;
        out.push({ item: r.item, x: rx, y: cy, w: cw, h: ch });
        cy += ch;
      }
      rx += cw;
      rw -= cw;
    } else {
      const ch = sum / rw;
      let cx = rx;
      for (const r of row) {
        const cw = r.area / ch;
        out.push({ item: r.item, x: cx, y: ry, w: cw, h: ch });
        cx += cw;
      }
      ry += ch;
      rh -= ch;
    }
  }
  return out;
}

/** The folders directly inside `prefix` ('' = the share), with what lies loose in it. */
export function childrenOf(result, prefix) {
  const depth = prefix ? prefix.split('/').length + 1 : 1;
  const kids = (result.folders || []).filter(
    (f) => f.path.split('/').length === depth && (prefix ? f.path.startsWith(`${prefix}/`) : true)
  );
  const parentBytes = prefix ? ((result.folders || []).find((f) => f.path === prefix)?.bytes ?? 0) : result.bytes || 0;
  const inKids = kids.reduce((s, f) => s + f.bytes, 0);
  const loose = parentBytes - inKids;
  return loose > 0 ? [...kids, { path: prefix, bytes: loose, loose: true }] : kids;
}

/** `width` is the sheet's own width in pixels where known, so a phone's labels stay readable. */
function treemapSvg(result, prefix, width = W) {
  const height = width >= W ? H : Math.max(180, Math.round(width * 0.6));
  const cells = squarify(childrenOf(result, prefix), 0, 0, width, height);
  if (!cells.length)
    return `<p class="immich-note">${escapeHtml(t('space.empty', 'Nothing in here takes space.'))}</p>`;
  const rects = cells.map(({ item, x, y, w, h }, i) => {
    const name = item.loose ? t('space.loose', 'Files here') : item.path.split('/').pop();
    const label = `${name} · ${formatBytes(item.bytes)}`;
    const text =
      w > 70 && h > 22
        ? `<text x="${r1(x + 6)}" y="${r1(y + 16)}" class="space-cell-label">${escapeHtml(name.length > w / 7 ? `${name.slice(0, Math.max(3, Math.floor(w / 7) - 1))}…` : name)}</text>${h > 40 ? `<text x="${r1(x + 6)}" y="${r1(y + 32)}" class="space-cell-size">${escapeHtml(formatBytes(item.bytes))}</text>` : ''}`
        : '';
    const drill =
      item.loose || !(result.folders || []).some((f) => f.path.startsWith(`${item.path}/`))
        ? ''
        : ` data-space-open="${escapeHtml(item.path)}" role="button" tabindex="0" aria-label="${escapeHtml(label)}"`;
    return `<g class="space-cell${drill ? ' is-open' : ''}"${drill}><rect x="${r1(x)}" y="${r1(y)}" width="${r1(Math.max(0, w - 2))}" height="${r1(Math.max(0, h - 2))}" rx="3" class="space-cell-rect space-tone-${i % 6}"><title>${escapeHtml(label)}</title></rect>${text}</g>`;
  });
  return `<svg class="space-treemap" viewBox="0 0 ${width} ${height}" role="group" aria-label="${escapeHtml(t('space.folders', 'Biggest folders'))}" data-i18n-aria-label="space.folders">${rects.join('')}</svg>`;
}

function kindsSvg(result) {
  const total = result.bytes || 0;
  if (!total) return '';
  let x = 0;
  const bars = [];
  const legend = [];
  for (const [kind, v] of Object.entries(result.kinds || {})) {
    const w = (v.bytes / total) * W;
    const tone = `space-kind-${KIND_NAMES[kind] ? kind : 'other'}`;
    const name = (KIND_NAMES[kind] || KIND_NAMES.other)();
    bars.push(
      `<rect x="${r1(x)}" y="0" width="${r1(w)}" height="14" class="${tone}"><title>${escapeHtml(`${name}: ${formatBytes(v.bytes)}`)}</title></rect>`
    );
    legend.push(
      `<li title="${escapeHtml(formatBytes(v.bytes))}"><svg class="space-swatch" viewBox="0 0 10 10" aria-hidden="true"><rect width="10" height="10" rx="2" class="${tone}"/></svg>${escapeHtml(name)} <span class="immich-note">${escapeHtml(formatPercent((v.bytes / total) * 100))}</span></li>`
    );
    x += w;
  }
  return `<svg class="space-kinds" viewBox="0 0 ${W} 14" preserveAspectRatio="none" aria-hidden="true">${bars.join('')}</svg><ul class="space-legend">${legend.join('')}</ul>`;
}

/** A biggest file: its name, the folders it is in (Videos › 2019), its size and Show. */
function largestRow(f, canShow) {
  const parts = String(f.path || '').split('/');
  const name = parts.pop() || '';
  return `<li><span class="space-file"><strong class="space-path">${escapeHtml(name)}</strong><span class="immich-note space-path">${escapeHtml(parts.join(' › '))}</span></span><span class="space-size">${escapeHtml(formatBytes(f.bytes))}</span>${canShow ? `<button type="button" class="dgs-link" data-space-show="${escapeHtml(f.path)}">${escapeHtml(t('space.show', 'Show'))}</button>` : ''}</li>`;
}

/** The analysis drawn in the sheet's body, in the board's order: folders, kinds, files. */
export function analysisHtml(share, data, prefix = '', canShow = true, width = W) {
  const r = data?.result;
  const running = data?.running
    ? `<p class="immich-note" data-space-running>${escapeHtml(t('space.running', 'Adding up… It carries on in Tasks if you close this.'))}</p>`
    : '';
  const note = `<p class="dgs-foot">${escapeHtml(t('space.note', 'Adding up reads only the folder list, not the files. Its drives wake up if they are asleep.'))}</p>`;
  if (!r)
    return `${running || `<p class="immich-note">${escapeHtml(t('space.none', 'Nothing added up for this folder yet.'))}</p>`}${note}`;
  const crumbs = prefix
    ? `<p class="space-crumbs"><button type="button" class="btn-pill-toggle is-small" data-space-up>${escapeHtml(t('space.up', 'Up'))}</button> <strong>${escapeHtml(`${share}/${prefix}`)}</strong></p>`
    : '';
  const largest = (r.largest || [])
    .slice(0, 20)
    .map((f) => largestRow(f, canShow))
    .join('');
  return `${running}
    <h3 class="dgs-h">${escapeHtml(t('space.folders', 'Biggest folders'))} <span class="dgs-h-note">${escapeHtml(t('space.folders_in', 'in {share} · choose one to look inside', { share: prefix ? `${share}/${prefix}` : share }))}</span></h3>${crumbs}<div data-space-map>${treemapSvg(r, prefix, width)}</div>
    ${r.complete === false ? `<p class="immich-note">${escapeHtml(t('space.incomplete', 'Stopped before the end: these numbers are for part of the share.'))}</p>` : ''}
    <h3 class="dgs-h">${escapeHtml(t('space.kinds', 'Kinds of files'))}</h3>${kindsSvg(r)}
    <div class="dgs-h-row"><h3 class="dgs-h">${escapeHtml(t('space.largest', 'Biggest files'))}</h3><button type="button" class="dgs-link" data-space-dups>${escapeHtml(t('space.duplicates', 'Find duplicates'))} <span aria-hidden="true">›</span></button></div><ul class="space-largest">${largest}</ul>${note}`;
}

/** The sheet's head: which shared folder, and Add up (again). */
function headHtml(shares, share, data) {
  const opts = shares
    .map(
      (s) =>
        `<option value="${escapeHtml(s.name)}"${s.name === share ? ' selected' : ''}>${escapeHtml(s.name)}</option>`
    )
    .join('');
  const label = escapeHtml(t('space.folder', 'Shared folder'));
  const start = data?.result ? t('space.again', 'Add up again') : t('space.start', 'Add up');
  return `<select class="dgs-select" data-space-share aria-label="${label}" title="${label}">${opts}</select><button type="button" class="btn-pill-toggle is-small" data-space-start${data?.running ? ' disabled' : ''}>${escapeHtml(start)}</button>`;
}

/**
 * Draws where a shared folder's space goes into `host`, the Diagnostics side sheet: the folder menu
 * and Add up in the sheet's head, the summary under its title. Adding up runs only when asked, as a
 * job (it reads the folder list); the last result is kept, so opening this reads nothing new.
 * @param {HTMLElement} host
 * @param {{tools: HTMLElement, sub: HTMLElement}} sheet
 * @param {{share?: string, root?: string}} [first] the folder to show first and where it lives
 */
export async function mountTool(host, sheet, { share = '', root = '' } = {}) {
  /** @type {{name: string, mountpoint?: string}[]} */
  let shares = share ? [{ name: share, mountpoint: root }] : [];
  try {
    const list = (await api.get('/api/storage/shares'))?.shares;
    if (Array.isArray(list) && list.length) shares = list.filter((s) => s && s.name);
  } catch {
    // the folder it opened for is still there
  }
  let current = share || shares[0]?.name || '';
  let data = null;
  let prefix = '';
  let timer = null;
  const rootOf = () => shares.find((s) => s.name === current)?.mountpoint || (current === share ? root : '') || '';
  const render = () => {
    sheet.tools.innerHTML = current ? headHtml(shares, current, data) : '';
    const r = data?.result;
    sheet.sub.textContent = r
      ? t('space.summary', '{share} · {size} in {files} files · added up {when}', {
          share: current,
          files: formatNumber(r.files || 0),
          size: formatBytes(r.bytes || 0),
          when: formatDateTime((r.scanned_at || 0) * 1000),
        })
      : current;
    const width = host.clientWidth >= 200 && host.clientWidth < W ? Math.round(host.clientWidth) : W;
    host.innerHTML = current ? analysisHtml(current, data, prefix, Boolean(rootOf()), width) : '';
  };
  const load = async () => {
    clearTimeout(timer);
    if (!current) return render();
    try {
      data = await api.get(`/api/storage/analysis/${encodeURIComponent(current)}`);
    } catch (err) {
      data = null;
      host.innerHTML = `<p class="fw-error" role="alert">${escapeHtml(err?.message || '')}</p>`;
      return;
    }
    render();
    if (data?.running && host.isConnected) timer = setTimeout(load, 2000);
  };
  sheet.tools.addEventListener('change', (e) => {
    const sel = /** @type {HTMLSelectElement} */ (e.target);
    if (!sel.matches('[data-space-share]')) return;
    current = sel.value;
    prefix = '';
    data = null;
    load();
  });
  const onClick = async (e) => {
    const target = /** @type {Element} */ (e.target);
    if (target.closest('[data-space-start]')) {
      try {
        await api.post('/api/storage/analysis', { share: current });
        data = { ...(data || {}), running: true };
        render();
        timer = setTimeout(load, 1500);
      } catch (err) {
        showToast(t('space.failed', "Couldn't start: {error}", { error: err?.message || '' }), 'error');
      }
      return;
    }
    const drill = target.closest('[data-space-open]');
    if (drill) {
      prefix = drill.getAttribute('data-space-open') || '';
      return render();
    }
    if (target.closest('[data-space-up]')) {
      prefix = prefix.includes('/') ? prefix.slice(0, prefix.lastIndexOf('/')) : '';
      return render();
    }
    const show = target.closest('[data-space-show]');
    if (show && rootOf()) {
      const rel = show.getAttribute('data-space-show') || '';
      const folder = rel.includes('/') ? `${rootOf()}/${rel.slice(0, rel.lastIndexOf('/'))}` : rootOf();
      const { KibotoEventBus } = await import('../event-bus.js');
      KibotoEventBus.emit('window:open', { id: 'file-manager-window', path: folder });
      return;
    }
    if (target.closest('[data-space-dups]')) {
      // File Explorer's Free up space (D3): identical files of every kind, wherever the person may read
      const { KibotoEventBus } = await import('../event-bus.js');
      KibotoEventBus.emit('app:open', { id: 'duplicates' });
    }
  };
  host.addEventListener('click', onClick);
  sheet.tools.addEventListener('click', onClick);
  // a folder you choose to look inside opens with Enter or Space too, as its role says
  host.addEventListener('keydown', (e) => {
    if ((e.key === 'Enter' || e.key === ' ') && /** @type {Element} */ (e.target).closest('[data-space-open]')) {
      e.preventDefault();
      onClick(e);
    }
  });
  await load();
  return null; // Add up again is its refresh: a read again would show the same kept result
}
