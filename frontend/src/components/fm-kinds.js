/**
 * What a file looks like in Files' lists (filesui-b): an icon for each kind (pictures, videos,
 * music, documents, spreadsheets, archives, code), coloured from the theme's tokens, and dates said
 * the way people say them ("5 minutes ago", "Yesterday, 14:02", "3 Dec") with the full date on
 * hover. Every file had the same grey page icon and every date said its year, hour and minute.
 */
import { t, getLanguage } from '../i18n.js';
import { formatDateTime, formatTime, toDate } from '../format.js';

/** @type {Array<[RegExp, string]>} extension → kind; the same groups as file-kind.js's words */
const KIND_OF = [
  [/^(jpe?g|png|webp|gif|bmp|tiff?|avif|heic|heif|jxl|dng|raw|cr2|nef|arw|svg|ico)$/, 'picture'],
  [/^(mp4|m4v|mov|mkv|webm|avi|3gp|mts|m2ts|wmv|mpe?g)$/, 'video'],
  [/^(mp3|flac|wav|m4a|aac|ogg|opus|wma|aiff?)$/, 'audio'],
  [/^(pdf|docx?|odt|rtf|pages|txt|md|nfo|pptx?|odp|key|epub)$/, 'document'],
  [/^(xlsx?|ods|csv|numbers)$/, 'sheet'],
  [/^(zip|7z|rar|tar|gz|tgz|bz2|xz|zst|iso|img|dmg)$/, 'archive'],
  [/^(js|mjs|ts|py|sh|json|ya?ml|toml|ini|conf|cfg|xml|html?|css|go|rs|c|h|cpp|java|php|rb|sql|log)$/, 'code'],
];

/**
 * The kind of an entry: 'folder', 'picture', 'video', 'audio', 'document', 'sheet', 'archive',
 * 'code' or 'file'.
 * @param {{ name?: string, is_dir?: boolean }} file
 */
export function kindOf(file) {
  if (!file) return 'file';
  if (file.is_dir) return 'folder';
  const name = String(file.name || '');
  const dot = name.lastIndexOf('.');
  const ext = dot > 0 ? name.slice(dot + 1).toLowerCase() : '';
  for (const [re, kind] of KIND_OF) if (re.test(ext)) return kind;
  return 'file';
}

const PAGE =
  '<path d="M13 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"></path><polyline points="13 2 13 9 20 9"></polyline>';
/** What each kind draws on the page (a folder draws its own shape). */
const MARK = {
  picture: '<circle cx="9.5" cy="12.5" r="1.5"></circle><polyline points="17 19 13 14 7 19"></polyline>',
  video: '<polygon points="10 11.5 15 14.5 10 17.5"></polygon>',
  audio: '<circle cx="10" cy="17" r="1.6"></circle><polyline points="11.6 17 11.6 11 15 12"></polyline>',
  document: '<line x1="8" y1="13" x2="16" y2="13"></line><line x1="8" y1="17" x2="14" y2="17"></line>',
  sheet:
    '<rect x="7.5" y="12" width="9" height="6"></rect><line x1="12" y1="12" x2="12" y2="18"></line><line x1="7.5" y1="15" x2="16.5" y2="15"></line>',
  archive:
    '<line x1="11" y1="11" x2="11" y2="12.5"></line><line x1="11" y1="14" x2="11" y2="15.5"></line><rect x="9.8" y="16.5" width="2.4" height="2.4"></rect>',
  code: '<polyline points="10 12.5 8 15 10 17.5"></polyline><polyline points="14 12.5 16 15 14 17.5"></polyline>',
  file: '',
};
const FOLDER = '<path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"></path>';

/**
 * The icon of a kind: 18 pixels in the list, `size` in the icon view.
 * @param {string} kind from kindOf
 * @param {number} [size]
 */
export function kindIcon(kind, size = 18) {
  const k = kind in MARK || kind === 'folder' ? kind : 'file';
  const width = size > 24 ? 1.5 : 2;
  const body = k === 'folder' ? FOLDER : PAGE + MARK[k];
  return `<svg class="fm-ico fm-ico-${k}" viewBox="0 0 24 24" width="${size}" height="${size}" stroke="currentColor" stroke-width="${width}" fill="none" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>`;
}

const DAY = 86400;

/** "5 minutes ago" in the person's language, or null where the browser can't say it. */
function ago(n, unit) {
  try {
    return new Intl.RelativeTimeFormat(getLanguage(), { numeric: 'auto' }).format(-n, unit);
  } catch {
    return null;
  }
}

function startOfDay(d) {
  return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime() / 1000;
}

/**
 * A date as people say it: "Just now", "5 minutes ago", "Today, 14:02", "Yesterday, 09:10", "3 Dec",
 * "3 Dec 2023" in another year. A date in the future (a clock out of step) is said in full.
 * @param {number} ts seconds
 * @param {number} [now] seconds
 */
export function relativeDate(ts, now = Date.now() / 1000) {
  const d = toDate(ts);
  if (!d || !Number(ts)) return '';
  const secs = now - Number(ts);
  if (secs < -60) return absoluteDate(ts);
  if (secs < 60) return t('fmdate.now', 'Just now');
  if (secs < 3600) return ago(Math.floor(secs / 60), 'minute') || absoluteDate(ts);
  const today = startOfDay(new Date(now * 1000));
  const time = formatTime(ts);
  if (Number(ts) >= today) return t('fmdate.today', 'Today, {time}', { time });
  if (Number(ts) >= today - DAY) return t('fmdate.yesterday', 'Yesterday, {time}', { time });
  const sameYear = d.getFullYear() === new Date(now * 1000).getFullYear();
  return formatDateTime(
    ts,
    sameYear ? { month: 'short', day: 'numeric' } : { year: 'numeric', month: 'short', day: 'numeric' }
  );
}

/** A date alone, "9 Dec 2026": the person's choice of dates in Files' Settings (filescv-c). */
export function shortDate(ts) {
  return Number(ts) ? formatDateTime(ts, { year: 'numeric', month: 'short', day: 'numeric' }) : '';
}

/** The full date and time, for the hover. */
export function absoluteDate(ts) {
  return formatDateTime(ts, { year: 'numeric', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
}

/**
 * "27 days left" for an item of the bin, "Goes within a day" for one that goes today; '' when the
 * server does not know when it goes.
 * @param {{ leaves_at?: number }} file
 */
export function daysLeft(file, now = Date.now() / 1000) {
  const at = Number(file && file.leaves_at) || 0;
  if (!at) return '';
  const days = Math.floor((at - now) / DAY);
  if (days < 1) return t('fm.bin_goes_today', 'Goes within a day');
  return t('fmdate.days_left', '{n, plural, one {# day left} other {# days left}}', { n: days });
}
