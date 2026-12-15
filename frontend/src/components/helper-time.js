// How long a helper's sign-in still works (mkt-g), in the reader's language: "5 hr", "2 days 4 hr",
// "40 min". Shared by People (the mark on a helper's row) and the helper's own note at the top.
import { currentLocale } from '../format.js';
import { t } from '../i18n.js';

/** Helper sign-ins, in the order the dialog offers them; 24 hours is chosen first. */
export const LENGTHS = ['1h', '24h', '3d', '7d'];
export const DEFAULT_LENGTH = '24h';

function unit(value, name) {
  try {
    return new Intl.NumberFormat(currentLocale(), { style: 'unit', unit: name, unitDisplay: 'short' }).format(value);
  } catch {
    return `${value} ${name}`;
  }
}

/** A time left in seconds, coarse: days and hours, hours (to the nearest), or minutes. */
export function timeLeft(secs) {
  const s = Math.max(0, Math.floor(Number(secs) || 0));
  if (s < 3600) return unit(Math.max(1, Math.ceil(s / 60)), 'minute');
  const hours = Math.round(s / 3600); // 24 hours just given reads 1 day, not 23 hr
  if (hours < 24) return unit(hours, 'hour');
  const d = Math.floor(hours / 24);
  return hours % 24 ? `${unit(d, 'day')} ${unit(hours % 24, 'hour')}` : unit(d, 'day');
}

/** The words of one length, for the dialogs' choice. */
export function lengthName(id) {
  return (
    {
      '1h': t('hlp.len_1h', '1 hour'),
      '24h': t('hlp.len_24h', '24 hours'),
      '3d': t('hlp.len_3d', '3 days'),
      '7d': t('hlp.len_7d', '7 days (the longest)'),
    }[id] || id
  );
}

/** The mark on a helper's row in People: "Helper · ends in 5 hr", or that the time is over. */
export function helperMark(endsAt, now = Date.now() / 1000) {
  const left = Number(endsAt || 0) - now;
  return left > 0
    ? t('hlp.mark_ends', 'Helper · ends in {time}', { time: timeLeft(left) })
    : t('hlp.mark_over', 'Helper · time is over');
}
