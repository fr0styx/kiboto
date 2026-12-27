import '../../styles/overview-lazy.css';
// The Overview's status box (SET-12): one box, five states, each with an icon and a word.
//
// It used to be two boxes that could contradict each other (a green "Everything is fine" above an
// amber "No copy of your files outside this NAS yet"). A failed request removed the box, which
// reads as "nothing wrong". A check that crashed on the server was dropped, and the rest was
// drawn as fine. A failing drive and a late backup differed by the colour of a thin border.

import { escapeHtml } from '../../utils.js';
import { formatDateTime } from '../../format.js';
import { t } from '../../i18n.js';
import { hasScope } from '../../route-access.js';

export const LEVELS = ['checking', 'unknown', 'fine', 'look', 'problem'];

/**
 * The server's one verdict on the drives, as every page counts it (drivewords-1): how many need a
 * look (failing, early warning signs, needs attention) and how many Kiboto couldn't read (no
 * device answer: neither "needs a look" nor "fine"). null until the status answer is in.
 * @param {{ items?: Array<{ kind?: string }>, unchecked?: string[] } | null | undefined} summary
 * @returns {{ look: number, unread: number } | null}
 */
export function driveCounts(summary) {
  if (!summary || !Array.isArray(summary.items) || summary.unchecked?.includes('drives')) return null;
  const drives = summary.items.filter((i) => String(i.kind || '').startsWith('drive_'));
  const unread = drives.filter((i) => i.kind === 'drive_unreadable').length;
  return { look: drives.length - unread, unread };
}

/** The Storage mark in Settings' sidebar (setcv-a): the drives that need a look or couldn't be read,
 *  as a plain number; none when all are fine. Unchanged until the status answer is in. */
export function markStorage(summary, root = document) {
  const counts = driveCounts(summary);
  const badge = root.getElementById ? root.getElementById('mgmt-sidebar-storage-badge') : null;
  if (!badge || !counts) return null;
  const n = counts.look + counts.unread;
  badge.textContent = String(n);
  badge.hidden = !n;
  return n;
}

/** "2 drives need a look". */
export const drivesLook = (count) =>
  t('ov.tile_drives_bad', '{count, plural, one {# drive needs a look} other {# drives need a look}}', { count });
/** "Drives Kiboto couldn't read: 2": it can't say how they are, so neither "fine" nor "needs a look".
 *  No plural form: the English boot table has no room for another one. */
export const drivesUnread = (count) => t('ov.tile_drives_unread', "Drives Kiboto couldn't read: {count}", { count });

// Whether the list of things to look at is shown: closed until the heading is clicked (a problem
// opens it), and kept as the person left it while the page reads the status again.
let shown = /** @type {boolean | null} */ (null);

/** The list's state after a click on the heading: open or closed. */
export function setListShown(open) {
  shown = open === null ? null : Boolean(open);
}

/** Whether the list is shown now, for this box. */
export function listShown(level) {
  if (shown !== null) return shown;
  if (typeof document !== 'undefined' && document.body?.classList?.contains('phone-shell')) return false;
  return level === 'problem';
}

/** Whether this person can set up a copy outside the NAS: "Protect this NAS" is shown only then. */
export function canProtect(user) {
  if (!user) return true; // not known yet: shown until the account is, as for the pages
  return ['backup:manage', 'system:config'].some((s) => hasScope(user.scopes, s));
}

/** A configured job can be stale before its first successful run. */
export const awaitingFirstCopy = (p) => p?.level === 'stale' && !p.last_good;
export const noConfirmedCopy = () => t('overview.no_confirmed_copy', 'No confirmed copy outside this Kiboto yet');

/** The copy outside the NAS as a row of the same list, when there is none or it is old. */
export function protectionRow(p, user) {
  if (!p || !p.level || p.level === 'good') return null;
  const when = p.last_good ? formatDateTime(p.last_good * 1000) : '';
  const text =
    p.level === 'none'
      ? t('protect.none', 'No copy of your files outside this Kiboto yet.')
      : awaitingFirstCopy(p)
        ? noConfirmedCopy()
        : t('protect.stale', 'Your newest copy outside this Kiboto is from {when}.', { when: when || '?' });
  return { level: 'warning', text, protect: canProtect(user), tellAdmin: !canProtect(user) };
}

/**
 * What the box shows.
 * @param {{ summary?: any, protection?: any, error?: any, user?: any, rowText?: (item: any) => string, canOpen?: (place: string) => boolean }} input
 * @returns {{ level: string, rows: any[], unchecked: number, missing?: string[], copies: any, reason: string, denied?: boolean }}
 */
export function statusState({ summary, protection, error, user, rowText, canOpen } = {}) {
  if (error) {
    // "no permission" is said in words: the server's own text named scopes and roles (kidview)
    const denied = error.status === 403;
    const reason = denied ? '' : String(error.message || error || '');
    return { level: 'unknown', rows: [], unchecked: 0, copies: null, reason, denied };
  }
  if (!summary) return { level: 'checking', rows: [], unchecked: 0, copies: null, reason: '' };
  const rows = (summary.items || []).map((i) => ({
    level: i.level === 'critical' ? 'critical' : 'warning',
    text: rowText ? rowText(i) : String(i.kind || ''),
    open: i.open && (!canOpen || canOpen(i.open)) ? i.open : null,
  }));
  const copy = protectionRow(protection, user);
  if (copy) rows.push(copy);
  const unchecked = (summary.unchecked || []).length;
  let level = 'fine';
  if (rows.some((r) => r.level === 'critical')) level = 'problem';
  else if (rows.length || unchecked) level = 'look';
  return {
    level,
    rows,
    unchecked,
    missing: summary.unchecked || [],
    copies: protection && protection.level === 'good' ? protection : null,
    reason: '',
  };
}

function rowHtml(r, mixed) {
  // the heading says what kind of box this is: a row names its kind only among rows of the other kind
  // ...and both kinds say it in a word, not in colour alone (ui-home-problem-rows-colour-only)
  const word = !mixed
    ? ''
    : r.level === 'critical'
      ? `<span class="ov-word">${escapeHtml(t('overview.word_problem', 'Problem'))}</span>`
      : `<span class="ov-word">${escapeHtml(t('overview.word_check', 'Check'))}</span>`;
  const tell = r.tellAdmin ? ` ${escapeHtml(t('overview.tell_admin', 'Tell the person who manages Kiboto.'))}` : '';
  let button = '';
  if (r.protect) {
    button = `<button type="button" class="btn-pill-toggle" data-ov-protect>${escapeHtml(t('protect.title', 'Protect this NAS'))}</button>`;
  } else if (r.open) {
    button = `<button type="button" class="btn-pill-toggle" data-ov-open="${escapeHtml(r.open)}" aria-label="${escapeHtml(t('overview.open_for', 'Open: {what}', { what: r.text }))}">${escapeHtml(t('overview.open', 'Open'))}</button>`;
  }
  return `<li class="ov-item ov-${r.level === 'critical' ? 'crit' : 'warn'}">${word}<span class="ov-text">${escapeHtml(r.text)}${tell}</span>${button}</li>`;
}

/** The box as markup. */
export function statusBoxHtml(state) {
  const s = state || { level: 'checking', rows: [], unchecked: 0 };
  if (s.level === 'checking') {
    return `<div class="ov-status ov-neutral" aria-busy="true"><strong><span aria-hidden="true">…</span> ${escapeHtml(t('overview.checking', 'Checking how things are'))}</strong>
      <span>${escapeHtml(t('overview.checking_desc', 'Drives, backups, power and the rest.'))}</span></div>`;
  }
  if (s.level === 'unknown' && s.denied) {
    return `<div class="ov-status ov-neutral"><strong>${escapeHtml(t('overview.not_yours', "The server's status is not shown for your account"))}</strong>
      <span>${escapeHtml(t('overview.not_yours_desc', 'Ask the person who manages Kiboto if you need it.'))}</span></div>`;
  }
  if (s.level === 'unknown') {
    return `<div class="ov-status ov-unknown" role="alert"><strong><span aria-hidden="true">?</span> ${escapeHtml(t('overview.unknown', 'Kiboto could not check how things are'))}</strong>
      <span>${escapeHtml(s.reason || t('overview.unknown_desc', 'The status could not be read. That does not mean all is well.'))}</span>
      <button type="button" class="btn-pill-toggle" data-ov-retry>${escapeHtml(t('common.try_again', 'Try again'))}</button></div>`;
  }
  const missed = s.unchecked
    ? `<span class="ov-missed">${escapeHtml(missedChecks(s))}</span>
       <button type="button" class="btn-pill-toggle" data-ov-retry>${escapeHtml(t('common.try_again', 'Try again'))}</button>`
    : '';
  if (s.level === 'fine') {
    const copies = s.copies
      ? `<span>🛡 ${escapeHtml(t('protect.good', '{n, plural, one {# current copy} other {# current copies}} outside this Kiboto', { n: s.copies.copies }))}${s.copies.last_good ? `. ${escapeHtml(t('protect.newest', 'The newest is from {when}.', { when: formatDateTime(s.copies.last_good * 1000) }))}` : ''}</span>`
      : '';
    return `<div class="ov-status ov-ok"><strong><span aria-hidden="true">✓</span> ${escapeHtml(t('overview.all_good', 'Everything is fine'))}</strong>
      <span>${escapeHtml(t('overview.all_good_desc', 'Nothing needs your attention.'))}</span>${copies}</div>`;
  }
  const n = s.rows.length;
  const problem = s.level === 'problem';
  const lead = problem
    ? escapeHtml(t('overview.word_problem', 'Problem'))
    : escapeHtml(t('overview.word_look', 'Needs a look'));
  const count = n
    ? `: ${escapeHtml(t('overview.attention', '{n, plural, one {# thing needs your attention} other {# things need your attention}}', { n }))}`
    : '';
  const cls = `ov-status ${problem ? 'ov-problem' : 'ov-attention'}`;
  if (!n) return `<div class="${cls}"><strong>${lead}</strong>${missed}</div>`;
  const open = listShown(s.level);
  const mixed = s.rows.some((r) => r.level === 'critical') && s.rows.some((r) => r.level !== 'critical');
  return `<div class="${cls}"><button type="button" class="ov-toggle" data-ov-toggle aria-expanded="${open}" aria-controls="ov-list"><strong>${lead}${count}</strong><span class="ov-chevron" aria-hidden="true"></span></button>${missed}
    <ul id="ov-list"${open ? '' : ' hidden'}>${s.rows.map((r) => rowHtml(r, mixed)).join('')}</ul></div>`;
}

function missedChecks(s) {
  const parts = [
    t(
      'overview.unchecked',
      '{n, plural, one {One check did not run} other {# checks did not run}}, so this may not be the whole picture.',
      { n: s.unchecked }
    ),
  ];
  if (s.missing?.includes('drives')) parts.push(t('overview.no_drives', 'Drive health is unknown.'));
  if (s.missing?.includes('offsite'))
    parts.push(t('overview.no_offsite', 'Kiboto could not check for copies outside this Kiboto.'));
  return parts.join(' ');
}

/** The status in one sentence, for screen readers. */
export function statusSaid(state) {
  const s = state || {};
  if (s.level === 'checking') return t('overview.checking', 'Checking how things are');
  if (s.level === 'unknown' && s.denied)
    return t('overview.not_yours', "The server's status is not shown for your account");
  if (s.level === 'unknown') return t('overview.unknown', 'Kiboto could not check how things are');
  const n = (s.rows || []).length;
  if (s.level === 'fine') return t('a11y.status_ok', 'All is well.');
  if (!n && s.unchecked) return missedChecks(s);
  const said = t('a11y.status_items', '{n, plural, one {# thing needs attention} other {# things need attention}}', {
    n: Math.max(n, 1),
  });
  const lead = s.level === 'problem' ? `${t('overview.word_problem', 'Problem')}: ${said}` : said;
  return s.unchecked ? lead + ' ' + missedChecks(s) : lead;
}
