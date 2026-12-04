/**
 * Drive Health: an NVMe drive's own error log, newest first (smartctl reads it with the drive's
 * normal reading; nothing is read for this page). Entries that are requests the drive refused
 * ("Invalid Field in Command") are marked harmless: the system asks such things at every start.
 * New real errors since the last weeks are also a finding (backend/drive_logs.py).
 */
import { escapeHtml } from '../utils.js';
import { t } from '../i18n.js';
import { formatNumber } from '../format.js';

const SHOWN = 8;

/** What an entry is, in words. */
export function entryKind(e) {
  if (e.harmless) return t('dhe.harmless', "Harmless: a request the drive doesn't support");
  if (e.media) return t('dhe.media', 'Could not read or write data');
  return t('dhe.other', 'A command failed');
}

function entryHtml(e, fresh) {
  const where = e.lba != null && !e.harmless ? ` ${t('dhe.lba', 'at block {lba}', { lba: formatNumber(e.lba) })}` : '';
  const status = e.status ? ` (${e.status})` : '';
  const cls = e.harmless ? 'is-ok' : e.media ? 'is-soon' : 'is-watch';
  return `<li class="dhe-entry ${cls}"><span class="dhe-count">#${escapeHtml(String(e.count))}</span> ${escapeHtml(entryKind(e) + where + status)}${
    fresh ? ` <span class="dh-badge is-watch">${escapeHtml(t('dhe.new_badge', 'New'))}</span>` : ''
  }</li>`;
}

/** The section for a drive's page, or '' for a drive without an error log. */
export function errorLogHtml(log) {
  if (!log || !Array.isArray(log.entries)) return '';
  const fresh = new Set((log.new || []).map((e) => e.count));
  const entries = log.entries.slice(0, SHOWN);
  const total = Number(log.total) || 0;
  const lines = [t('dhe.total', '{n, plural, one {# entry} other {# entries}} logged over its life.', { n: total })];
  if (fresh.size)
    lines.push(t('dhe.new', '{n, plural, one {# new error} other {# new errors}} lately.', { n: fresh.size }));
  return `<details class="dh-section dh-more" id="dh-errlog">
      <summary>${escapeHtml(t('dhe.title', 'Error log'))}</summary>
      <p class="dh-hint">${escapeHtml(t('dhe.hint', "The SSD's own list of errors, newest first. Requests it refused are harmless and not counted."))}</p>
      <p>${escapeHtml(lines.join(' '))}</p>
      ${
        entries.length
          ? `<ul class="dhe-list">${entries.map((e) => entryHtml(e, fresh.has(e.count))).join('')}</ul>`
          : `<p class="dh-hint">${escapeHtml(t('dhe.none', 'No entries.'))}</p>`
      }
    </details>`;
}
