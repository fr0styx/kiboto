/**
 * Drive Health, a drive's page: "The signs that matter" and the parts of "Technical details" that
 * came from Settings > Storage > Disks (reading and writing now, an NVMe drive's wear).
 *
 * The signs are the counters large public drive studies found before failures (SMART 5, 187, 188,
 * 197, 198, plus 199 for the cable), in plain words, each with its value and how it moved over the
 * last week; for an NVMe drive its own health log. They say "no warning signs" when all are calm,
 * never more: some drives fail with no sign at all. Everything comes from the stored readings
 * (/api/drives/attributes) and the drive's last reading; reading and writing now comes from the
 * kernel's counters (/api/storage/disks/io). No drive is woken for any of it.
 */
import { api } from '../api.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { formatBytes, formatDate, formatFixed, formatNumber } from '../format.js';

const WEEK = 7 * 86400;

const ATA = () => [
  {
    id: '5',
    name: t('dhh.sg_realloc', 'Damaged spots moved aside'),
    note: t('dhh.sg_realloc_note', 'The drive swapped bad spots for spare ones'),
  },
  {
    id: '197',
    name: t('dhh.sg_pending', 'Spots waiting to be checked'),
    note: t('dhh.sg_pending_note', 'May turn into damaged spots'),
  },
  { id: '198', name: t('dhh.sg_offline', 'Spots that couldn’t be read'), note: '' },
  { id: '187', name: t('dhh.sg_reported', 'Read errors it couldn’t fix'), note: '' },
  { id: '188', name: t('dhh.sg_timeouts', 'Times it stopped answering'), note: '' },
  {
    id: '199',
    name: t('dhh.sg_cable', 'Cable hiccups'),
    note: t('dhh.sg_cable_note', 'Not the drive itself: reseat or swap the cable'),
  },
];

const NVME = () => [
  { id: 'nvme.media_errors', name: t('dhh.sg_media', 'Errors it couldn’t fix in its memory'), note: '' },
  { id: 'nvme.critical_warning', name: t('dhh.sg_warning', 'Warnings the drive raised'), note: '' },
];

/** A counter's value: Seagate packs three counters into 188, the count of timeouts is the low part. */
export function counterValue(id, raw) {
  const v = Number(raw);
  if (!Number.isFinite(v)) return null;
  return id === '188' && v > 0xffff ? v % 0x10000 : v;
}

/** The value a week ago from the stored points, when it was different: [value, unix seconds]. */
export function weekAgo(id, attr, now = Date.now() / 1000) {
  const pts = (attr && attr.points) || [];
  const old = pts.filter(([ts]) => ts <= now - WEEK + 86400).pop() || pts[0];
  if (!old) return null;
  const before = counterValue(id, old[1]);
  const latest = counterValue(id, attr.raw);
  return before != null && latest != null && before !== latest ? [before, old[0]] : null;
}

/**
 * The rows: [{id, name, note, value, was, level}] for each sign this drive has, from `values`
 * (latestValues: the stored values, else the live metrics) and `attrs` (the stored points).
 */
export function signRows(values, attrs, nvme, now = Date.now() / 1000) {
  const rows = [];
  for (const s of nvme ? NVME() : ATA()) {
    const v = values && values[s.id];
    const value = v ? counterValue(s.id, v.raw) : null;
    if (value == null) continue;
    rows.push({ ...s, value, was: weekAgo(s.id, attrs && attrs[s.id], now), level: value > 0 ? 'watch' : 'ok' });
  }
  return rows;
}

function rowHtml(r) {
  const was = r.was
    ? t('dhh.sg_was', 'was {n} on {date}', {
        n: formatNumber(r.was[0]),
        date: formatDate(r.was[1], { weekday: 'short', day: 'numeric', month: 'short' }),
      })
    : r.level === 'ok'
      ? t('dhh.sg_fine', 'fine')
      : '';
  return html`<li class="dh-sign is-${r.level}">
    <span class="dh-sign-name">${r.name}${r.note ? html`<span class="dh-sign-note">${r.note}</span>` : ''}</span>
    <span class="dh-sign-value">${formatNumber(r.value)}</span>
    <span class="dh-sign-was">${was}</span>
  </li>`;
}

/** The section: the rows, a calm line when all are at zero (never a promise), and why these. */
export function signsHtml(rows) {
  const title = html`<h4>${t('dhh.signs', 'The signs that matter')}</h4>`;
  if (!rows.length)
    return html`${title}
      <p class="dh-hint">
        ${t('dhh.signs_later', 'Shown after the drive has been read while awake; a sleeping drive keeps its last reading.')}
      </p>`;
  const calm = rows.every((r) => r.level === 'ok');
  return html`<div class="dh-box-head">${title}<span class="dh-hint">${t('dhh.signs_hint', 'For each of these, 0 is what you want.')}</span></div>
    <ul class="dh-signs">
      ${rows.map(rowHtml)}
    </ul>
    ${calm ? html`<p class="dh-allgood">${t('dhh.signs_calm', 'No warning signs in these readings.')}</p>` : ''}
    <p class="dh-hint dh-signs-why">
      ${t(
        'dhh.signs_why',
        'Why these: in large public drive studies, drives showing these signs failed far more often. Some drives fail with no sign at all, so backups still matter.'
      )}
    </p>`;
}

// --- Technical details: reading and writing now, and an NVMe drive's wear ---

/** "Reading 12.3 MB/s · writing 0.4 MB/s · busy 3 %" for one drive from /api/storage/disks/io. */
export function ioWords(d) {
  if (!d) return '';
  return t('dhh.io_now', 'Reading {r} MB/s · writing {w} MB/s · busy {b} %', {
    r: formatFixed(d.read_mb_s || 0, 1),
    w: formatFixed(d.write_mb_s || 0, 1),
    b: formatFixed(d.busy_percent || 0, 0),
  });
}

export function ioHtml(d) {
  if (!d) return html`<p class="dh-hint">${t('dhh.io_none', 'The system did not report this drive’s activity.')}</p>`;
  return html`<p>${ioWords(d)}</p>
    <p class="dh-hint">
      ${t('dhh.io_total', 'Since the machine started: {read} read, {written} written.', {
        read: formatBytes(d.total_read_bytes || 0, { si: true }),
        written: formatBytes(d.total_write_bytes || 0, { si: true }),
      })}
    </p>`;
}

/** Reads this drive's activity now into `host` (the kernel's counters: a sleeping drive stays asleep). */
export async function mountIo(host, dev) {
  if (!host) return;
  const body = host.querySelector('.dh-io-body');
  if (!body) return;
  body.innerHTML = html`<p class="dh-hint">${t('dh.loading', 'Loading…')}</p>`;
  try {
    const data = await api.get('/api/storage/disks/io');
    const d = ((data && data.disks) || []).find((x) => x.name === dev);
    body.innerHTML = ioHtml(d || null);
  } catch (e) {
    body.innerHTML = html`<p class="dh-hint">${t('dhh.io_failed', 'Could not read the activity now.')}</p>`;
  }
}

/** The section's frame; "Read again" reads it once more. */
export const ioSectionHtml = () =>
  html`<section class="dh-io" id="dh-io">
    <h5>${t('dhh.io_title', 'Reading and writing now')}</h5>
    <div class="dh-io-body"></div>
    <button type="button" class="btn-pill-toggle is-small" data-dh-io>${t('dhh.io_again', 'Read again')}</button>
  </section>`;

/**
 * An NVMe drive's wear, in words: from the controller's own health log
 * (/api/storage/disks/nvme-health, with its firmware and PCIe link) when it is there, else from the
 * drive's last reading (disk_detail's nvme_endurance).
 */
export function wearHtml(e, c = null) {
  if (!e && !c) return '';
  const pct = (v) => (v != null ? `${formatNumber(v)} %` : '');
  const spare = c ? c.available_spare_pct : e?.available_spare;
  const rows = [
    [t('dhh.w_used', 'Rated life used'), pct(c ? c.percentage_used : e?.percentage_used)],
    [
      t('dhh.w_spare', 'Spare memory left'),
      spare != null && !c && e?.spare_threshold != null
        ? t('dhh.w_spare_val', '{p} % (it warns below {min} %)', { p: spare, min: e.spare_threshold })
        : pct(spare),
    ],
    [
      t('dhh.sg_media', 'Errors it couldn’t fix in its memory'),
      c && c.media_errors != null ? formatNumber(c.media_errors) : '',
    ],
    [
      t('dhh.w_written', 'Written over its life'),
      c && c.bytes_written != null
        ? formatBytes(Number(c.bytes_written), { si: true })
        : e?.tbw_tb != null
          ? `${formatNumber(e.tbw_tb)} TB`
          : '',
    ],
    [
      t('dhh.w_read', 'Read over its life'),
      c && c.bytes_read != null
        ? formatBytes(Number(c.bytes_read), { si: true })
        : e?.tbr_tb != null
          ? `${formatNumber(e.tbr_tb)} TB`
          : '',
    ],
    [t('dh.a_cycles', 'Times switched on'), !c && e?.power_cycles != null ? formatNumber(e.power_cycles) : ''],
    [t('dhh.w_firmware', 'Firmware version'), (c && c.firmware) || ''],
    [t('dhh.w_link', 'PCIe link'), c ? [c.link_speed, c.link_width].filter(Boolean).join(' ') : ''],
  ].filter(([, v]) => v);
  if (!rows.length) return '';
  return html`<h5>${t('dhh.w_title', 'Wear')}</h5>
    <table class="dh-readings">
      ${rows.map(([k, v]) => html`<tr><th scope="row">${k}</th><td>${v}</td></tr>`)}
    </table>`;
}

/** The controller row of an NVMe drive (nvme0n1 → nvme0, or by serial). */
export function controllerOf(rows, dev, serial = '') {
  const ctrl = String(dev || '').replace(/n\d+$/, '');
  return (rows || []).find((c) => c.controller === ctrl || (serial && c.serial === serial)) || null;
}

/** Fills the wear section of an NVMe drive once "Technical details" opens. */
export async function mountWear(host, dev, serial, endurance) {
  if (!host) return;
  let row = null;
  try {
    const data = await api.get('/api/storage/disks/nvme-health');
    row = controllerOf(data && data.controllers, dev, serial);
  } catch (e) {
    /* an older server or no rights: the last reading's numbers */
  }
  if (host.isConnected) host.innerHTML = wearHtml(endurance, row);
}
