/**
 * What compression saves on a pool (later-compression): the line on its card in Settings › Storage
 * and the item in its details. From the pools answer: ZFS's own numbers, read with the pool rows. A
 * btrfs pool's need a walk over every file, so its details offer "Measure savings" to administrators
 * and show the measurement kept with its date (pool-savings-measure.js runs it, lazily).
 */
import { formatBytes, formatDate, formatNumber, formatTime } from '../format.js';
import { t } from '../i18n.js';
import { escapeHtml } from '../utils.js';

const ratioOf = (s) => formatNumber(Number(s?.ratio) || 1, { minimumFractionDigits: 1, maximumFractionDigits: 1 });

/** "Compression saves 120 GB (1.4×)", or '' while it saves nothing or the pool can't say. */
export function savingsLine(p) {
  const s = p?.compress_savings;
  if (!s?.shown || !(Number(s.saved_bytes) > 0)) return '';
  return t('psave.line', 'Compression saves {size} ({ratio}×)', {
    size: formatBytes(s.saved_bytes),
    ratio: ratioOf(s),
  });
}

/** The same for the pool's details, which also say why there is no number: compression off, nothing
 *  saved yet, or a filesystem that can't tell here. '' for a pool with no compression at all. */
export function savingsDetail(p) {
  const s = p?.compress_savings;
  if (!s) return '';
  if (!s.shown) return measuredText(s);
  if (Number(s.saved_bytes) > 0) return savingsLine(p);
  return String(p?.compression || 'off') === 'off'
    ? t('psave.off', 'Compression: off')
    : t('psave.none', 'Compression saves nothing yet');
}

/** A shared folder that is its own ZFS dataset: what its compression saves on the drives. */
export function shareSavings(info) {
  const saved = Number(info?.saved_bytes);
  return saved > 0 ? t('psave.share', 'Saves {size} on the drives', { size: formatBytes(saved) }) : '';
}

/** A btrfs pool's line: the measurement under way, the one kept with its date, or why there is none. */
export function measuredText(s) {
  if (s?.measuring)
    return t('psave.measuring', 'Measuring what compression saves (started {time})', {
      time: formatTime(s.measuring.since),
    });
  const m = s?.measured;
  if (m) {
    const date = formatDate(m.at, { day: 'numeric', month: 'short' });
    const saved = Math.max(0, Number(m.uncompressed_bytes) - Number(m.disk_bytes)) || 0;
    if (!(saved > 0)) return t('psave.measured_none', 'Measured {date}: compression saves nothing', { date });
    return t('psave.measured', 'Measured {date}: compression saves {size} ({ratio}×)', {
      date,
      size: formatBytes(saved),
      ratio: ratioOf(m),
    });
  }
  if (s && s.can_measure === false) return t('psave.os_only', 'Compression savings can be measured on Kiboto OS only');
  return t('psave.not_yet', 'Compression savings: not measured yet');
}

const may = (need) => {
  const list = /** @type {any} */ (globalThis).kibotoUser?.scopes;
  if (!Array.isArray(list)) return false; // not known yet: no button the server may refuse
  if (list.includes('*') || list.includes(need)) return true;
  return list.includes(`${need.split(':')[0]}:*`);
};

/** The item in a pool's details: the line, and for a btrfs pool an administrator's Measure savings
 *  (or Cancel while it runs), the bar while it runs, and why the last measurement failed. */
export function savingsHtml(p) {
  const s = p?.compress_savings;
  const text = savingsDetail(p);
  if (!s || s.shown !== false) return text ? `<div class="topo-pool-saves">${escapeHtml(text)}</div>` : '';
  const id = escapeHtml(String(p.id || ''));
  const name = escapeHtml(String(p.name || p.id || ''));
  let button = '';
  if (may('storage:admin') && s.can_measure !== false) {
    button = s.measuring
      ? `<button type="button" class="btn-pool-measure-cancel btn-pill-toggle" data-pool-id="${id}" data-pool-name="${name}">${escapeHtml(t('confirm.cancel', 'Cancel'))}</button>`
      : `<button type="button" class="btn-pool-measure btn-pill-toggle" data-pool-id="${id}" data-pool-name="${name}">${escapeHtml(s.measured ? t('psave.measure_again', 'Measure again') : t('psave.measure', 'Measure savings'))}</button>`;
  }
  const bar = s.measuring
    ? `<div class="jobs-bar" role="progressbar" aria-label="${escapeHtml(text)}"><span class="jobs-bar-fill is-indeterminate"></span></div>`
    : '';
  const failed = s.failed
    ? `<div class="pool-measure-failed">${escapeHtml(t('psave.failed', 'The last measurement did not finish: {error}', { error: s.failed.error || '' }))}</div>`
    : '';
  return `<div class="topo-pool-saves pool-measure" data-pool-id="${id}"><div class="pool-measure-row"><span class="pool-measure-text">${escapeHtml(text)}</span>${button}</div>${bar}${failed}</div>`;
}
