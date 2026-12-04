/**
 * Copy to the spare (ADR 0018), in words: why it is not offered, the spare in one sentence, how long
 * it takes, and a copy that runs or has ended. Shared by Drive Health (drive-health-spare.js), the
 * replacement guide (drive-replace-guide.js) and Storage's replace dialog. Every sentence is built
 * from GET /api/drives/{dev}/copy-to-spare; nothing here asks the server.
 */
import { t } from '../i18n.js';
import { formatBytes, formatDate } from '../format.js';

/** @type {Intl.DateTimeFormatOptions} */
const DATE = { day: 'numeric', month: 'short' };

/** The bay a drive sits in, when Kiboto knows it (an M.2 slot or an unknown place: null). */
const bayOf = (bay) => (bay && bay.kind === 'bay' ? bay.slot : null);

/** The spare in one sentence: where it is and whether it passed the full new-drive check. */
export function spareSaid(spare) {
  if (!spare) return '';
  const n = bayOf(spare.bay);
  const date = spare.checked_at ? formatDate(spare.checked_at, DATE, '') : '';
  if (spare.checked)
    return n
      ? t('spc.spare_checked_bay', 'The spare in bay {bay} passed its check on {date}.', { bay: n, date })
      : t('spc.spare_checked', 'The spare {serial} passed its check on {date}.', { serial: spare.serial, date });
  return n
    ? t('spc.spare_new_bay', 'The empty drive in bay {bay} has not been checked yet.', { bay: n })
    : t('spc.spare_new', 'The empty drive {serial} has not been checked yet.', { serial: spare.serial });
}

/** How long the copy takes, about. */
export function durationSaid(secs) {
  const s = Math.max(0, Number(secs) || 0);
  if (s < 3600)
    return t('spc.time_minutes', 'about {n, plural, one {# minute} other {# minutes}}', {
      n: Math.max(1, Math.round(s / 60)),
    });
  if (s < 48 * 3600)
    return t('spc.time_hours', 'about {n, plural, one {# hour} other {# hours}}', { n: Math.round(s / 3600) });
  return t('spc.time_days', 'about {n, plural, one {# day} other {# days}}', { n: Math.round(s / 86400) });
}

const WHY = {
  busy_scrub: (pool) =>
    t('spc.why_busy_scrub', 'Pool {pool} is being checked now. Copying to a spare is offered once that has finished.', {
      pool,
    }),
  busy_balance: (pool) =>
    t(
      'spc.why_busy_balance',
      'Pool {pool} is being rebalanced now. Copying to a spare is offered once that has finished.',
      { pool }
    ),
  busy_rebuild: (pool) => t('spc.why_busy_rebuild', 'A drive of pool {pool} is being rebuilt or copied now.', { pool }),
  hot: (pool) => t('spc.why_hot', 'This drive is too hot to be copied now. Let it cool down first.', { pool }),
  needs_key: (pool) =>
    t(
      'spc.why_needs_key',
      'Pool {pool} asks for its recovery key at every start, so Kiboto keeps no key to encrypt a spare with. Turn on automatic unlock for the pool, or replace this drive once it is gone.',
      { pool }
    ),
  busy_key: (pool) =>
    t(
      'spc.why_busy_key',
      'A new recovery key for pool {pool} waits to be confirmed. Confirm or cancel it, then copy this drive.',
      { pool }
    ),
  incomplete: (pool) => t('spc.why_incomplete', 'Pool {pool} is missing a drive: rebuild that one first.', { pool }),
  gone: (pool) =>
    t('spc.why_gone', 'This drive no longer reads in its pool: replace it with Replace this drive.', { pool }),
  read_only: (pool) => t('spc.why_closed', 'Pool {pool} is locked or read-only: open it for changes first.', { pool }),
  locked: (pool) => t('spc.why_closed', 'Pool {pool} is locked or read-only: open it for changes first.', { pool }),
  no_copy: (pool) =>
    t(
      'spc.why_no_copy',
      'Pool {pool} keeps no second copy: copy what matters on this drive to another drive or a backup now.',
      { pool }
    ),
};

/** Why it is not offered, for the reasons worth telling; "" for the rest (a healthy drive, no pool). */
export function whyNotSaid(offer) {
  const pool = offer?.pool?.name || '';
  if (offer?.why_not === 'no_spare')
    return t(
      'spc.why_no_spare',
      'Put in an empty drive at least as large ({size}), and Kiboto offers to copy this drive onto it while it still reads.',
      { size: formatBytes(offer.size_bytes || 0, { si: true }) }
    );
  const said = WHY[offer?.why_not];
  return said ? said(pool) : '';
}

function runningSaid(offer, c, isSpare) {
  const p = offer.progress || {};
  if (isSpare)
    return t('spc.filling', 'This drive is being filled with the data of drive {failing}. Keep the server on.', {
      failing: c.failing,
    });
  return typeof p.percent === 'number'
    ? t(
        'spc.running',
        'Copying to the spare {spare}: {percent}% done. Keep the server on; this drive stays in until it has finished.',
        { spare: c.spare, percent: Math.floor(p.percent) }
      )
    : t(
        'spc.running_unknown',
        'Copying to the spare {spare}. Keep the server on; this drive stays in until it has finished.',
        { spare: c.spare }
      );
}

function doneSaid(c, isSpare) {
  if (isSpare)
    return t('spc.joined', 'This drive joined pool {pool} in the place of drive {failing}.', {
      pool: c.pool_name || c.pool,
      failing: c.failing,
    });
  if (c.kind === 'hot_spare')
    return t(
      'spc.done_hot',
      'The hot spare {spare} holds the data of this drive now. Replace this drive in Storage with a new one; the hot spare then waits again.',
      { spare: c.spare }
    );
  const n = bayOf(c.failing_bay);
  return n
    ? t('spc.done_bay', 'The data of this drive is on the spare {spare}. Take this drive out of bay {bay}.', {
        spare: c.spare,
        bay: n,
      })
    : t('spc.done', 'The data of this drive is on the spare {spare}. Take this drive out.', { spare: c.spare });
}

/** A copy this drive is in: running, ended, stopped; "" when there is none. */
export function statusSaid(offer) {
  const c = offer?.copy;
  if (!c) return '';
  const isSpare = String(c.spare || '').toUpperCase() === String(offer.serial || '').toUpperCase();
  if (c.state === 'running') return runningSaid(offer, c, isSpare);
  if (c.state === 'done') return doneSaid(c, isSpare);
  if (isSpare) return '';
  return t('spc.stopped', 'The copy to the spare {spare} stopped before it finished. Look at the pool in Storage.', {
    spare: c.spare,
  });
}
