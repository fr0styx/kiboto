/**
 * Drive Health: "Replace this drive", one step at a time (back up, check the others, size rules,
 * light up the bay, swap, pick the new drive, rebuild), for a drive whose verdict says it should go. Which bay it is in (and its light), which pool it belongs to and what the
 * pool's copies mean for the files right now, whether an empty drive is there to take its place,
 * then the steps for this kind of storage, and how to tell it worked. The steps are the ones Kiboto
 * already has: the pool's own "Replace a drive" where Kiboto runs the pools (drive-replace.js), the
 * other system's steps beside Unraid or TrueNAS (drive-guide.js). Loaded on demand
 * (window.openDriveReplace, set in direct-loaders.js).
 *
 * Opened from Drive Health, the guide fills the Drive Health window: the steps down the side with a
 * line each, the step shown with its cards beside it (what the pool's copies mean, a free bay or the
 * old drive kept, the size rule) and the steps still to come under it, the front of this Kiboto on the
 * bay step, and on the bay and swap steps the warning when one drive holds the only copy (board
 * DriveReplace, lookfix-10). Elsewhere it is a dialog, a full sheet on a phone.
 *
 * Taking it out (drivecv-d): while the NAS runs only where the host says the drive's port can be
 * swapped live (the guide's take_out), else after a shutdown; never guessed. The rebuild's time is
 * a range ("about 7–12 h") from what the pool copies onto the new drive and how fast its drives
 * read in their last timed full check, else the usual speed of that kind of drive (rebuild).
 * The swap step says how long from the swap until the pool has every copy again (swap), only
 * from the pool's own last rebuild or full check; with neither it says nothing (feat-swap-time).
 */
import '../styles/drive-tools-lazy.css';
import { api } from '../api.js';
import { KibotoEventBus } from '../event-bus.js';
import { html, raw } from '../html.js';
import { loadTexts, t } from '../i18n.js';
import { formatBytes, formatDate, formatTime } from '../format.js';
import { editionLine } from '../edition-line.js';
import { guideSteps } from './drive-guide.js';
import { progressText } from './drive-replace.js';
import { spareSaid, statusSaid } from './drive-spare-words.js';
// this window's words, before anything of it draws (langsplit-a; frontend/scripts/locale-parts.mjs)
await loadTexts('drives');

const POLL_MS = 5000;
const ARRIVAL_POLL_MS = 15000; // looking for the new drive: records only, a sleeping drive is not read

/** Where the drive sits, in words. */
export function placeSaid(bay) {
  if (!bay) return '';
  if (bay.kind === 'm2') return t('rg.place_m2', 'M.2 slot {n}', { n: bay.slot });
  return bay.label
    ? t('rg.place_bay_label', 'Bay {n} ({label})', { n: bay.slot, label: bay.label })
    : t('rg.place_bay', 'Bay {n}', { n: bay.slot });
}

/** What the pool's copies mean for the files now. */
export function redundancySaid(guide) {
  const r = guide.redundancy || {};
  switch (r.key) {
    case 'no_pool':
      return t('rg.r_no_pool', 'This drive is in no pool. Copy off anything you still need from it, then take it out.');
    case 'no_copy':
      return t(
        'rg.r_no_copy',
        'This pool keeps no second copy. If this drive fails, the files on it are lost: copy them to another drive or check your backup first.'
      );
    case 'none_left':
      return t(
        'rg.r_none_left',
        'This pool has no copy to spare right now: one more failure loses files. Make sure your backup is up to date before you change anything.'
      );
    case 'one_left':
      return t(
        'rg.r_one_left',
        'The pool keeps every file if this drive fails, but not if a second drive fails before the new one is filled. Replace it soon.'
      );
    default:
      return t(
        'rg.r_more_left',
        '{n, plural, one {The pool can lose # drive and still keep every file.} other {The pool can lose # drives and still keep every file.}}',
        { n: r.can_lose ?? 2 }
      );
  }
}

/** How soon, from the drive's verdict. */
export function urgencySaid(verdict) {
  if (verdict === 'now')
    return t('rg.u_now', 'Drive Health says this drive needs attention now: replace it as soon as you can.');
  if (verdict === 'soon') return t('rg.u_soon', 'Drive Health says this drive should be replaced soon.');
  return '';
}

function sizeOf(bytes) {
  return formatBytes(bytes || 0, { si: true });
}

function spareHtml(guide) {
  const spares = guide.spares || [];
  if (!spares.length)
    return html`<p>
      ${t(
        'rg.spare_none',
        'No empty drive at least as large ({size}) is connected. Get a NAS hard drive (CMR, not SMR, so rebuilds stay fast), put it in, and open this again.',
        { size: sizeOf(guide.size_bytes) }
      )}
    </p>`;
  return html`<ul class="rg-spares">
      ${spares.map(
        (s) =>
          html`<li>
            <span translate="no">${[s.model, s.serial].filter(Boolean).join(' · ') || s.dev}</span> ${sizeOf(s.size_bytes)}
            <button type="button" class="btn-pill-toggle" data-rg-check="${s.dev}">${t('rg.check_spare', 'Check it first')}</button>
          </li>`
      )}
    </ul>
    <p class="dh-hint">
      ${t('rg.spare_tip', 'A new drive is best checked before it holds data: the full new-drive check takes a day or more.')}
    </p>`;
}

function stepsHtml(guide) {
  const place = placeSaid(guide.bay) || guide.dev;
  if (!guide.pool)
    return html`<p>${t('rg.steps_no_pool', 'Shut the server down, take the drive out of {place}, and start the server again.', { place })}</p>`;
  if (guide.replaceable)
    return html`${copyHtml(guide)}<p>
        ${t(
          'rg.steps_kiboto',
          'Kiboto replaces it: choose this drive and the new one, and the pool rebuilds onto the new drive while it stays in use. Keep the old drive in until the rebuild has finished.'
        )}
      </p>
      ${editionLine(guide.edition) ? html`<p class="dr-edition">${editionLine(guide.edition)}</p>` : ''}
      <div class="drive-guide-actions">
        <button type="button" class="btn-pill-toggle is-primary" data-rg-replace>
          ${t('rg.replace_go', 'Replace a drive of {pool}', { pool: guide.pool.name })}
        </button>
      </div>`;
  if (guide.managed)
    return html`<p>
      ${t(
        'rg.steps_no_rebuild',
        'This pool cannot rebuild onto a new drive from the app. Make a new pool on the new drive and bring the files back from your backup.'
      )}
    </p>`;
  const drive = { model: guide.model, serial: guide.serial, dev: guide.dev, size_formatted: sizeOf(guide.size_bytes) };
  return html`<ol class="drive-guide-steps">
    ${guideSteps('replace', guide.platform, drive, place).map((s) => html`<li>${s}</li>`)}
  </ol>`;
}

/** "Copy to the spare now" (ADR 0018), offered first while the failing drive still reads. */
function copyHtml(guide) {
  const offer = guide.copy_offer;
  if (!offer || !offer.offered) return '';
  return html`<p>
      ${t('rg.copy_first', 'While this drive still reads, Kiboto can copy it onto the spare first: the pool keeps every copy the whole time.')}
      ${spareSaid(offer.spares[0])}
    </p>
    <div class="drive-guide-actions">
      <button type="button" class="btn-pill-toggle is-primary" data-rg-copy>${t('spc.button', 'Copy to the spare now')}</button>
    </div>`;
}

/** A new drive as the guide found it: name, size and its Drive Health words, or why it was not read. */
export function arrivalSaid(d) {
  const name = [d.model, d.serial].filter(Boolean).join(' · ') || d.dev;
  const size = sizeOf(d.size_bytes);
  if (d.health && d.health.label_key) {
    const label = t(`dh.label.${d.health.label_key}`, d.health.label_key);
    return d.health.score != null
      ? t('rg.arrived_score', 'New drive found: {name}, {size}. Drive Health: {label} ({score}/100).', {
          name,
          size,
          label,
          score: Math.round(d.health.score),
        })
      : t('rg.arrived', 'New drive found: {name}, {size}. Drive Health: {label}.', { name, size, label });
  }
  if (d.asleep)
    return t(
      'rg.arrived_asleep',
      'New drive found: {name}, {size}. It is asleep, so it was not read; it is checked once it wakes.',
      {
        name,
        size,
      }
    );
  return t('rg.arrived_unread', 'New drive found: {name}, {size}. Its health could not be read yet.', { name, size });
}

function afterHtml(guide, arrived) {
  const copied = statusSaid(guide.copy_offer);
  if (copied) return html`<p aria-live="polite">${copied}</p>`;
  const running = progressText(guide.progress);
  if (running) return html`<p aria-live="polite">${running}</p>`;
  // the last step is a check Kiboto does: it notices the new drive and reads it once
  const found = (arrived || []).map((d) => html`<li translate="no">${arrivalSaid(d)}</li>`);
  return html`<p>
      ${t(
        'rg.check_new',
        'When the new drive is in, Kiboto notices it here and reads its identity and health once (a sleeping drive is left alone). Keep the old drive until the pool shows as healthy again.'
      )}
    </p>
    ${found.length ? html`<ul class="rg-arrived" aria-live="polite">${found}</ul>` : html`<p class="dh-hint" aria-live="polite">${t('rg.watching', 'Waiting for the new drive…')}</p>`}`;
}

/** The pool's other drives and their last verdict: a second weak drive changes the plan. */
function othersHtml(guide) {
  const others = guide.others || [];
  if (!guide.pool)
    return html`<p>${t('rg.others_none', 'This drive is in no pool: no other drive depends on it.')}</p>`;
  if (!others.length) return html`<p>${t('rg.others_unknown', 'The pool’s other drives are not known yet.')}</p>`;
  const weak = others.filter((o) => ['watch', 'soon', 'now'].includes(o.verdict));
  return html`<ul class="rg-others">
      ${others.map(
        (o) =>
          html`<li><span translate="no">${placeSaid(o.bay) || o.dev}</span>: ${t(`dh.label.${o.verdict}`, verdictWord(o.verdict))}</li>`
      )}
    </ul>
    <p>
      ${
        weak.length
          ? t(
              'rg.others_weak',
              'Another drive of this pool shows warning signs too. Make sure your backup is current before you change anything, and replace the weaker drive first.'
            )
          : t('rg.others_fine', 'The pool’s other drives show no warning signs in their last reading.')
      }
    </p>`;
}

const verdictWord = (v) =>
  ({ ok: 'Healthy', watch: 'Keep an eye on it', soon: 'Replace soon', now: 'Replace now', unknown: 'Unknown' })[v] ||
  'Unknown';

/** What size and kind the new drive must be. */
function sizeRulesHtml(guide) {
  return html`<ul class="rg-rules">
    <li>${t('rg.size_min', 'At least as large as this one: {size} or more.', { size: sizeOf(guide.size_bytes) })}</li>
    <li>${t('rg.size_kind', 'A drive made for a NAS: for a hard drive, CMR, not SMR.')}</li>
    <li>
      ${t('rg.size_bigger', 'A bigger drive works; the extra room is used only once every drive of the pool is that big.')}
    </li>
  </ul>`;
}

/** Why the drive cannot be taken out of use, from the server's key (drive_out.why_not); '' when there is nothing to say. */
export function outWhySaid(why) {
  const said = {
    btrfs: () =>
      t(
        'rg.out_btrfs',
        'A btrfs pool cannot set one drive aside while it runs: shut this Kiboto down before you pull it.'
      ),
    no_copy: () => t('rg.out_no_copy', 'This pool keeps no second copy, so the drive stays in use until it comes out.'),
    degraded: () =>
      t(
        'rg.out_degraded',
        'Another drive of this pool is already missing or failing: taking this one out too would lose files.'
      ),
    busy: () => t('rg.out_busy', 'The pool is rebuilding a drive now. Wait until it has finished.'),
    system: () => t('rg.out_system', 'This is the system’s own drive: it stays in use.'),
    read_only: () => t('rg.out_read_only', 'This pool is read-only now. Allow changes to it first.'),
    no_status: () => t('rg.out_no_status', 'The pool’s state could not be read.'),
    not_there: () =>
      t('rg.out_not_there', 'That drive does not answer. Check that it is in its bay and plugged in, then try again.'),
    no_member: () => t('rg.out_no_member', 'This drive is not one of this pool’s drives.'),
    ambiguous: () =>
      t(
        'rg.out_ambiguous',
        'Another drive here reports the same serial number (two drives in one dock often do), so Kiboto cannot tell them apart. Shut this Kiboto down before you pull it.'
      ),
    not_out: () => t('rg.out_not_out', 'That drive is not out of use.'),
    elsewhere: () => t('rg.out_elsewhere', 'Take drives out of use in the host system’s own storage settings.'),
  }[why];
  return said ? said() : '';
}

/** "Bay 2 out of use since 15:32 · Tank keeps working from Bay 1" */
export function outLine(guide) {
  const place = placeSaid(guide.bay) || guide.dev;
  const since = guide.out && guide.out.since != null ? formatTime(guide.out.since, undefined, '') : '';
  const first = since
    ? t('rg.out_since', '{place} out of use since {time}', { place, time: since })
    : t('rg.out_now', '{place} is out of use', { place });
  const keep = (guide.others || []).map((o) => placeSaid(o.bay) || o.dev).join(', ');
  return guide.pool && keep
    ? `${first} · ${t('rg.out_keeps', '{pool} keeps working from {places}', { pool: guide.pool.name, places: keep })}`
    : first;
}

/** The drive named for the confirm: place, model and the end of its serial. */
function driveNamed(guide) {
  const serial = String(guide.serial || '');
  return [placeSaid(guide.bay) || guide.dev, guide.model, serial ? `…${serial.slice(-4)}` : '']
    .filter(Boolean)
    .join(' · ');
}

const TICK = html`<svg class="rg-out-ic" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M5 12l5 5 9-10"/></svg>`;

/** Taking the drive out of use before the pull (administrators): offered, asked, done, or why not. */
export function outHtml(guide, asking = false) {
  const o = guide.out;
  if (!o || !guide.pool || !guide.managed) return '';
  const place = placeSaid(guide.bay) || guide.dev;
  if (o.out)
    return html`<div class="rg-out is-out" aria-live="polite">${TICK}<span>${outLine(guide)}</span>
      ${o.may ? html`<button type="button" class="btn-pill-toggle" data-rg-in>${t('rg.out_back', 'Put it back in use')}</button>` : ''}</div>`;
  if (!o.can) {
    const why = o.why === 'no_member' ? '' : outWhySaid(o.why); // the guide's drive in no pool says nothing here
    return why ? html`<p class="dh-hint rg-out-why">${why}</p>` : '';
  }
  if (!o.may)
    return html`<p class="dh-hint">${t('rg.out_admin', 'An administrator can stop using {place} before it is pulled.', { place })}</p>`;
  if (asking)
    return html`<div class="rg-out-ask" role="group" aria-labelledby="rg-out-q">
      <p id="rg-out-q">${t('rg.out_ask', 'Stop using {drive}? {pool} keeps working from its other drives, and Back puts it into use again until you pull it. Nothing is erased.', { drive: driveNamed(guide), pool: guide.pool.name })}</p>
      <div class="drive-guide-actions">
        <button type="button" class="btn-pill-toggle" data-rg-out-no>${t('common.cancel', 'Cancel')}</button>
        <button type="button" class="btn-pill-toggle is-primary" data-rg-out-yes>${t('rg.out_yes', 'Stop using it')}</button>
      </div>
    </div>`;
  return html`<p>${t('rg.out_offer', 'Kiboto can stop using {place} first, so it is safe to pull: {pool} keeps working from its other drives.', { place, pool: guide.pool.name })}</p>
    <div class="drive-guide-actions">
      <button type="button" class="btn-pill-toggle is-primary" data-rg-out>${t('rg.out_go', 'Stop using {place}', { place })}</button>
    </div>`;
}

/** Where the drive sits and its light; taking it out of use before the pull. In the Drive Health window
 *  (`view`) the front of this Kiboto is drawn as a card with this drive and the pool's others marked, the
 *  light and the out-of-use line in its foot (board DriveReplace). */
function bayStepHtml(guide, asking = false, view = null) {
  const place = placeSaid(guide.bay);
  const ident = [guide.model, guide.serial].filter(Boolean).join(' · ') || guide.dev;
  const noBay = place
    ? ''
    : html`<p class="dh-hint">${t('rg.no_bay', 'Kiboto does not know its bay. Set it in “Which drive is in which bay”, or match the serial number on its label.')}</p>`;
  const light = html`<button type="button" class="btn-pill-toggle" data-rg-locate>${t('rg.locate', 'Light its bay')}</button>`;
  if (view) {
    const pic = typeof view.bays === 'function' ? view.bays(frontMarks(guide)) : view.bays;
    const out = Boolean(guide.out?.out && guide.pool && guide.managed);
    return html`<div class="rg-front">
        ${pic ? raw(String(pic)) : ''}
        ${
          out
            ? html`<div class="rg-front-foot rg-out is-out" aria-live="polite">${TICK}<span>${outLine(guide)}</span> ${light}</div>`
            : html`<div class="rg-front-foot"><span class="dh-hint"><span translate="no">${ident}</span>, ${sizeOf(guide.size_bytes)}</span> ${light}</div>`
        }
      </div>
      ${noBay}${out ? '' : outHtml(guide, asking)}`;
  }
  return html`<p>
      <span translate="no">${ident}</span>,
      ${sizeOf(guide.size_bytes)}${place ? html`, ${place}` : ''}
    </p>
    ${noBay}
    <div class="drive-guide-actions">${light}</div>
    ${outHtml(guide, asking)}`;
}

/** The marks on the front of this Kiboto: this drive "Pull this one", the pool's others "Keep in" (with
 *  "only copy" when one other drive holds every file until the rebuild ends). dev -> {cls, word}. */
export function frontMarks(guide) {
  const marks = new Map([[guide.dev, { cls: 'is-pull', word: t('rg.mark_pull', 'Pull this one') }]]);
  const others = guide.others || [];
  const only = guide.redundancy?.key === 'one_left' && others.length === 1;
  const keep = only ? t('rg.mark_only', 'Keep in · only copy') : t('rg.mark_keep', 'Keep in');
  for (const o of others) marks.set(o.dev, { cls: 'is-keep', word: keep });
  return marks;
}

/** The warning that one drive (or a few) holds the only copy of the files, on the steps where a drive is
 *  pulled: {strong, rest}, or null when the pool keeps a copy to spare. */
export function onlyCopySaid(guide) {
  const key = guide?.pool ? guide.redundancy?.key : '';
  const place = placeSaid(guide?.bay) || guide?.dev;
  const others = (guide?.others || []).map((o) => placeSaid(o.bay) || o.dev);
  if (key === 'one_left' && others.length) {
    const places = others.join(', ');
    return {
      strong:
        others.length === 1
          ? t('rg.only_one', 'Until the rebuild finishes, {place} is the only copy.', { place: places })
          : t('rg.only_many', 'Until the rebuild finishes, {places} hold the only copy.', { places }),
      rest: t('rg.only_rest', 'Don’t pull {places}, don’t erase or format any drive, and keep this Kiboto on power.', {
        places,
      }),
    };
  }
  if (key === 'no_copy')
    return {
      strong: t('rg.only_this', '{place} holds the only copy of its files.', { place }),
      rest: t('rg.only_this_rest', 'Copy them to another drive or check your backup before you pull it.'),
    };
  if (key === 'none_left')
    return {
      strong: t('rg.only_none', 'This pool has no copy to spare right now.'),
      rest: t('rg.only_none_rest', 'Pulling any of its drives loses files. Make sure your backup is current first.'),
    };
  return null;
}

const WARN_IC = raw(
  '<svg class="rg-ic" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M12 3l10 18H2z"/><path d="M12 10v4M12 17v.5"/></svg>'
);

/** The only-copy warning as the board draws it: across the step, in the error colour. */
function onlyCopyHtml(guide) {
  const w = onlyCopySaid(guide);
  if (!w) return '';
  return html`<p class="rg-only" role="note" data-rg-only>${WARN_IC}<span><strong>${w.strong}</strong> ${w.rest}</span></p>`;
}

/** "about 7–12 h", "about 40–60 min", "about 3–4 days": a time range from seconds, always two ends. */
export function aboutRange(lo, hi) {
  const [a0, b0] = [Math.max(0, Number(lo) || 0), Math.max(0, Number(hi) || 0)];
  const [div, key, words] =
    b0 < 7200
      ? [60, 'rg.about_min', 'about {a}–{b} min']
      : a0 >= 72 * 3600
        ? [86400, 'rg.about_days', 'about {a}–{b} days']
        : [3600, 'rg.about_h', 'about {a}–{b} h'];
  const a = Math.max(1, Math.round(a0 / div));
  const b = Math.max(a + 1, Math.round(b0 / div));
  return t(key, words, { a, b });
}

/** How long the rebuild takes and what that is worked out from; '' when the server does not say. */
export function rebuildSaid(guide) {
  const r = guide && guide.rebuild;
  if (!r || r.high_s == null) return '';
  const size = sizeOf(r.bytes);
  const time = t('rg.rebuild_time', 'The rebuild takes {about}.', { about: aboutRange(r.low_s, r.high_s) });
  const why =
    r.basis === 'check'
      ? t(
          'rg.rebuild_check',
          'From the {size} it copies and how fast the pool’s drives read in their last full check.',
          { size }
        )
      : r.basis === 'pool_rebuild'
        ? t('rg.rebuild_pool_rebuild', 'From the {size} it copies and how fast the pool’s own last rebuild went.', {
            size,
          })
        : r.basis === 'pool_check'
          ? t('rg.rebuild_pool_check', 'From the {size} it copies and how long the pool’s own last full check took.', {
              size,
            })
          : t('rg.rebuild_usual', 'From the {size} it copies and the usual speed of this kind of drive.', { size });
  return `${time} ${why}`;
}

/** "6 h 10 min": how long the pool's last rebuild or full check took. */
export function tookSaid(secs) {
  const mins = Math.max(1, Math.round((Number(secs) || 0) / 60));
  return t('rg.took_hm', '{h} h {m} min', { h: Math.floor(mins / 60), m: mins % 60 });
}

/** The swap time (feat-swap-time): from the swap until the pool has every copy again, worked out
 *  from the pool's own last rebuild or full check; '' when the pool has no such record (no guess). */
export function swapSaid(guide) {
  const parts = swapParts(guide);
  return parts ? `${parts.time} ${parts.why}` : '';
}

/** The swap time's two lines: how long, and what that comes from; null without a record. */
function swapParts(guide) {
  const r = guide && guide.swap;
  if (!r || r.high_s == null) return null;
  const time = t('rg.swap_time', 'From the swap until the pool has every copy again: {about}.', {
    about: aboutRange(r.low_s, r.high_s),
  });
  const date = formatDate(r.at * 1000, { day: 'numeric', month: 'short' }, '');
  const took = tookSaid(r.took_s);
  const why =
    r.basis === 'pool_rebuild'
      ? t('rg.swap_by_rebuild', 'Worked out from the pool’s own last rebuild on {date}: {size} in {took}.', {
          date,
          size: sizeOf(r.done_bytes),
          took,
        })
      : t('rg.swap_by_check', 'Worked out from the pool’s own last full check on {date}, which took {took}.', {
          date,
          took,
        });
  return { time, why };
}

/** The swap time under the take-out steps, as a card with a clock, when there is one. */
function swapTimeHtml(guide) {
  const parts = swapParts(guide);
  if (!parts) return '';
  return html`<p class="rg-out rg-swap-time" data-rg-swap-time>
    ${raw('<svg class="rg-out-ic" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>')}
    <span><strong>${parts.time}</strong> <span class="rg-swap-why">${parts.why}</span></span>
  </p>`;
}

/** Whether this drive can be spun down and kernel-detached right now before pulling. */
export function canDetachDrive(guide) {
  if (!guide || !guide.out?.may) return false;
  if (typeof guide.can_detach === 'boolean') return guide.can_detach;
  const how = guide.take_out?.how;
  const dev = String(guide.dev || '');
  return Boolean(
    guide.managed && how === 'hot_swap' && !guide.system && /^sd[a-z]+$/.test(dev) && (!guide.pool || guide.out?.out)
  );
}

/** How the drive comes out: while the NAS runs where the host says its port allows it, else after a shutdown. */
export function takeOutHtml(guide, detached = false) {
  const place = placeSaid(guide.bay) || guide.dev;
  const how = guide.take_out || { how: 'power_off', host_says: null };
  const keep = (guide.others || []).map((o) => placeSaid(o.bay) || o.dev).join(', ');
  const btrfsLive = Boolean(
    how.how === 'hot_swap' &&
    /^sd[a-z]+$/.test(String(guide.dev || '')) &&
    (guide.btrfs_live_bay ?? (guide.pool?.fs === 'btrfs' && guide.replaceable))
  );
  const steps =
    how.how === 'hot_swap'
      ? [
          t('rg.to_hot', 'Pull {place} while this Kiboto runs: the host says its port can be swapped live.', { place }),
          t('rg.to_in', 'Slide the new drive in.'),
        ]
      : [
          how.host_says === false
            ? t('rg.to_off_no', 'Shut this Kiboto down first: the host says its port cannot be swapped while it runs.')
            : t(
                'rg.to_off',
                'Shut this Kiboto down first: the host does not say its port can be swapped while it runs.'
              ),
          t('rg.to_pull', 'Pull {place} and slide the new drive in.', { place }),
          t('rg.to_start', 'Start this Kiboto again.'),
        ];
  const detachUi =
    how.how === 'hot_swap' && canDetachDrive(guide)
      ? detached
        ? html`<div class="rg-out is-out" aria-live="polite" data-rg-detached>${TICK}<span>${t('rg.detached_ok', 'Drive spun down and detached — safe to pull.')}</span></div>`
        : html`<div class="drive-guide-actions"><button type="button" class="btn-pill-toggle" data-rg-detach>${t('rg.detach_go', 'Prepare to pull (spin down & detach)')}</button></div>`
      : '';
  const btrfsHint = btrfsLive
    ? html`<p class="dh-hint" data-rg-btrfs-live>${t('rg.btrfs_free_bay', 'With a free bay, you can slide the new drive in while this Kiboto runs, rebuild without downtime, and then spin down and detach the old drive once the rebuild finishes.')}</p>`
    : '';
  return html`<h4 class="rg-to-h">${t('rg.to_title', 'Taking it out')}</h4>
    ${btrfsHint}
    <ol class="drive-guide-steps rg-take-out" data-rg-how="${how.how}">
      ${steps.map((x) => html`<li>${x}</li>`)}
    </ol>
    ${detachUi}
    ${keep ? html`<p class="dh-hint">${t('rg.to_keep', 'Don’t pull {places}: the pool’s files are kept there.', { places: keep })}</p>` : ''}`;
}

/** Putting the new drive in: next to the old one where there is room, else in its place. In the Drive
 *  Health window the taking out and the swap time sit in one card (board DriveReplaceSwap), and the first
 *  sentence is the step's lead (swapLead). */
function swapHtml(guide, view = null, detached = false) {
  if (!guide.pool) return takeOutHtml(guide, detached);
  if (!guide.replaceable) return html`${stepsHtml(guide)}${swapTimeHtml(guide)}`;
  if (view)
    return html`${copyHtml(guide)}<div class="rg-front rg-panel">${takeOutHtml(guide, detached)}${swapTimeHtml(guide)}</div>`;
  return html`${copyHtml(guide)}<p>${swapLead(guide)}</p>
    ${takeOutHtml(guide, detached)}${swapTimeHtml(guide)}`;
}

/** The swap step's first sentence: where the new drive goes ('' where Kiboto does not replace it). */
function swapLead(guide) {
  return guide.pool && guide.replaceable
    ? t(
        'rg.swap_first',
        'Put the new drive in a free bay and keep the old one in until the rebuild has finished. With no free bay, take the old one out first.'
      )
    : '';
}

/** The bay step's first sentence in the Drive Health window. */
function bayLead(guide) {
  const place = placeSaid(guide.bay) || guide.dev;
  return guide.out?.out && guide.pool && guide.managed
    ? t(
        'rg.bay_lead_out',
        'Kiboto has stopped using {place}, so it is safe to take out. Light its bay so you pull the right drive.',
        { place }
      )
    : t('rg.bay_lead', 'Light its bay so you pull the right drive.');
}

/** The steps, in order: [key, title, body, lead]. `view`: drawn in the Drive Health window, where the
 *  bay step shows the front of this Kiboto and the bay and swap steps open with a lead. */
const STEPS = (guide, arrived, asking = false, view = null, detached = false) => [
  [
    'backup',
    t('rg.s_backup', 'Back up'),
    html`${guide.pool ? html`<p translate="no">${guide.pool.name}</p>` : ''}
      <p>${redundancySaid(guide)}</p>
      ${guide.system ? html`<p class="bi-warn">${t('rg.system', 'This is the system’s own drive. Replacing it means installing Kiboto again; your settings copy brings the rest back.')}</p>` : ''}`,
  ],
  ['others', t('rg.s_others', 'Check the others'), othersHtml(guide)],
  ['size', t('rg.s_size', 'Size rules'), sizeRulesHtml(guide)],
  ['bay', t('rg.s_bay', 'Light up the bay'), bayStepHtml(guide, asking, view), view ? bayLead(guide) : ''],
  ['swap', t('rg.s_swap', 'Swap'), swapHtml(guide, view, detached), view ? swapLead(guide) : ''],
  [
    'pick',
    t('rg.s_pick', 'Pick the new drive'),
    html`${spareHtml(guide)}
    ${
      guide.managed && guide.out?.may
        ? html`<div class="drive-guide-actions"><button type="button" class="btn-pill-toggle" data-rg-rescan>${t('rg.rescan_go', 'Scan for new drive')}</button></div>`
        : ''
    }
    ${
      guide.used_drives
        ? html`<p class="dh-hint">${t('rg.used', '{n, plural, one {# drive holds something that nothing uses: Replace a drive can erase it first.} other {# drives hold something that nothing uses: Replace a drive can erase one first.}}', { n: guide.used_drives })}</p>`
        : ''
    }`,
  ],
  [
    'rebuild',
    t('rg.s_rebuild', 'Rebuild'),
    html`${guide.pool && guide.replaceable ? stepsHtml(guide) : ''}${rebuildSaid(guide) ? html`<p class="rg-rebuild-time">${rebuildSaid(guide)}</p>` : ''}${afterHtml(guide, arrived)}`,
  ],
];

/** The step a guide opens on: the rebuild while one runs, else the first. */
export function firstStep(guide) {
  const copying = guide?.copy_offer?.copy?.state === 'running';
  return guide && (copying || progressText(guide.progress)) ? 6 : 0;
}

/** The line under each step's name in the window's list of steps: what it found, where known. */
export function stepLines(guide) {
  const others = (guide.others || [])
    .map((o) => `${placeSaid(o.bay) || o.dev}: ${t(`dh.label.${o.verdict}`, verdictWord(o.verdict))}`)
    .join(' · ');
  return {
    backup: guide.pool ? guide.pool.name : '',
    others,
    size: t('rg.size_min', 'At least as large as this one: {size} or more.', { size: sizeOf(guide.size_bytes) }),
    bay: placeSaid(guide.bay),
    swap: guide.take_out
      ? guide.take_out.how === 'hot_swap'
        ? t('rg.rail_hot', 'While this Kiboto runs')
        : t('rg.rail_off', 'After a shutdown')
      : '',
    rebuild:
      progressText(guide.progress) ||
      (guide.rebuild && guide.rebuild.high_s != null ? aboutRange(guide.rebuild.low_s, guide.rebuild.high_s) : ''),
  };
}

const CHECK = html`<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M5 12l5 5 9-10"/></svg>`;

/** The steps down the side of the window, each with its line; the ones before the shown step ticked. */
function railHtml(steps, at, lines) {
  return html`<ol class="rg-stepper rg-rail">
    ${steps.map(
      ([key, title], i) =>
        html`<li class="${i < at ? 'is-done' : i === at ? 'is-current' : ''}">
          <button type="button" class="rg-stepper-btn" data-rg-step="${i}" aria-current="${i === at ? 'step' : 'false'}">
            <span class="rg-stepper-n">${i < at ? CHECK : i + 1}</span>
            <span class="rg-rail-text"><span class="rg-rail-title">${title}</span>${lines[key] ? html`<span class="rg-rail-line">${lines[key]}</span>` : ''}</span>
          </button>
        </li>`
    )}
  </ol>`;
}

const SIDE_IC = {
  ok: '<path d="M5 12l5 5 9-10"/>',
  warn: '<path d="M12 3l10 18H2z"/><path d="M12 10v4M12 17v.5"/>',
  box: '<path d="M3 7l9-4 9 4v10l-9 4-9-4z"/><path d="M3 7l9 4 9-4M12 11v10"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8v.5"/>',
};

/** A card beside the step: its icon, a short title and a line (board DriveReplace). */
function tipHtml(kind, tone, title, line) {
  return html`<div class="rg-card rg-tip ${tone}">
    ${raw(`<svg class="rg-ic" viewBox="0 0 24 24" aria-hidden="true" focusable="false">${SIDE_IC[kind]}</svg>`)}
    <span class="rg-tip-text">${title ? html`<strong>${title}</strong> ` : ''}<span>${line}</span></span>
  </div>`;
}

/** What the pool's copies mean for the files now, as the first card: its title and line. */
function filesTip(guide) {
  const key = guide.redundancy?.key || 'no_pool';
  const keep = (guide.others || []).map((o) => placeSaid(o.bay) || o.dev).join(', ');
  if (key === 'no_copy' || key === 'none_left')
    return tipHtml(
      'warn',
      'is-warn',
      key === 'no_copy' ? t('rg.c_no_copy', 'No second copy') : t('rg.c_none_left', 'No copy to spare'),
      redundancySaid(guide)
    );
  if (key === 'no_pool') return tipHtml('info', '', t('rg.c_no_pool', 'In no pool'), redundancySaid(guide));
  const line =
    key === 'one_left' && keep
      ? t('rg.c_usable_from', 'From {places} while {place} is out and during the rebuild, a little slower.', {
          places: keep,
          place: placeSaid(guide.bay) || guide.dev,
        })
      : redundancySaid(guide);
  return tipHtml('ok', 'is-ok', t('rg.c_usable', 'Your files stay usable'), line);
}

/** Beside the step: the drive out of use (on the other steps; the bay step says it in place), what the
 *  pool's copies mean for the files now, the old drive kept (on the swap step) or a free bay to put the
 *  new one in first (`free`: its name, from the Drive Health window), and that a bigger drive is fine. */
function sideHtml(guide, key = '', free = '') {
  const middle =
    key === 'swap' && guide.pool
      ? tipHtml(
          'box',
          'is-accent',
          t('rg.c_keep_old', 'Keep the old drive'),
          t('rg.c_keep_old_line', 'Don’t erase it until the rebuild is done.')
        )
      : free && guide.pool && guide.replaceable && key !== 'rebuild'
        ? tipHtml(
            'box',
            'is-accent',
            t('rg.c_free', 'Got a new drive already in {bay}?', { bay: free }),
            t(
              'rg.c_free_line',
              'Then skip the swap: Kiboto can copy straight onto it and keep {place} in until the end.',
              {
                place: placeSaid(guide.bay) || guide.dev,
              }
            )
          )
        : '';
  return html`<aside class="rg-side">
    ${guide.out?.out && key !== 'bay' ? tipHtml('warn', 'is-warn', '', outLine(guide)) : ''}
    ${filesTip(guide)}${middle}
    ${tipHtml('info', '', t('rg.c_bigger', 'Bigger is fine'), t('rg.size_bigger', 'A bigger drive works; the extra room is used only once every drive of the pool is that big.'))}
  </aside>`;
}

/** What each step does, in a line, for the cards of the steps still to come. */
function nextLine(key, guide) {
  const size = sizeOf(guide.size_bytes);
  const place = placeSaid(guide.bay);
  switch (key) {
    case 'others':
      return t('rg.n_others', 'See whether the pool’s other drives show warning signs.');
    case 'size':
      return t('rg.n_size', '{size} or bigger, a drive made for a NAS.', { size });
    case 'bay':
      return place
        ? t('rg.n_bay', 'Light up {place} so you pull the right drive.', { place })
        : t('rg.n_bay_label', 'Match the serial number on its label.');
    case 'swap':
      return t('rg.n_swap', 'Keep the old drive. Don’t erase it until the rebuild is done.');
    case 'pick':
      return t('rg.n_pick', 'Only empty drives of {size} or more are offered.', { size });
    case 'rebuild':
      return guide.pool && guide.managed
        ? t('rg.n_rebuild', 'You get a notice when {pool} has every copy again.', { pool: guide.pool.name })
        : t('rg.n_rebuild_new', 'Kiboto notices the new drive and reads its health once.');
    default:
      return '';
  }
}

/** The steps still to come (up to three) as cards under the step, each with what it does (board
 *  DriveReplace "What comes next"); the swap and rebuild say how and how long in their title. */
function nextHtml(steps, at, guide) {
  const rest = steps.map(([key, title], i) => [key, title, i]).slice(at + 1, at + 4);
  if (!rest.length) return '';
  const r = guide.rebuild;
  const named = {
    swap: guide.take_out
      ? guide.take_out.how === 'hot_swap'
        ? t('rg.next_swap_hot', 'Swap (while this Kiboto runs)')
        : t('rg.next_swap_off', 'Swap (after a shutdown)')
      : '',
    rebuild:
      r && r.high_s != null && !progressText(guide.progress)
        ? t('rg.next_rebuild', 'Rebuild ({about})', { about: aboutRange(r.low_s, r.high_s) })
        : '',
  };
  const label = t('rg.next_label', 'What comes next');
  return html`<section class="rg-next" aria-label="${label}">
    <ul class="rg-next-list">
      ${rest.map(
        ([key, title, i]) => html`<li>
          <span class="rg-next-n">${i + 1}</span>
          <span class="rg-tip-text"><strong>${named[key] || title}</strong> <span>${nextLine(key, guide)}</span></span>
        </li>`
      )}
    </ul>
  </section>`;
}

/**
 * The guide's body for an answer of GET /api/drives/{dev}/replace-guide, as a stepper: the steps
 * named in a row, one step shown, Back and Next. `arrived`: the new drives found since it opened
 * (GET /api/drives/arrivals); `step`: the step shown (0-6). `view` (in the Drive Health window):
 * {bays, free}, the front of this Kiboto for the bay step (a string, or a function of the marks from
 * frontMarks) and the name of a free bay; the steps then run down the side with a line each, the step
 * shows its cards beside it, and the steps still to come as cards under it. On the bay and swap steps
 * a warning says which drive holds the only copy, when one does.
 */
export function bodyHtml(
  guide,
  arrived = null,
  step = firstStep(guide),
  view = null,
  asking = false,
  detached = false
) {
  const urgent = urgencySaid(guide.verdict);
  const steps = STEPS(guide, arrived, asking, view, detached);
  const at = Math.max(0, Math.min(steps.length - 1, step));
  const pulling = ['bay', 'swap'].includes(steps[at][0]);
  const sections = steps.map(([key, title, body, lead], i) => {
    const here = i === at;
    return html`<section class="rg-step" data-rg-key="${key}" aria-labelledby="rg-h-${key}" ${here ? '' : 'hidden'}>
        ${
          view
            ? html`<p class="rg-eyebrow">${t('rg.step_count', 'Step {n} of {all}', { n: i + 1, all: steps.length })}</p>
                <h3 id="rg-h-${key}" tabindex="-1">${title}</h3>
                ${lead ? html`<p class="rg-lead">${lead}</p>` : ''}
                <div class="rg-step-cols">
                  <div class="rg-step-body">${body}</div>
                  ${here ? sideHtml(guide, key, view.free || '') : ''}
                </div>
                ${here && pulling ? onlyCopyHtml(guide) : ''}
                ${here ? nextHtml(steps, at, guide) : ''}`
            : html`<h3 id="rg-h-${key}" tabindex="-1">
                  ${t('rg.step_of', 'Step {n} of {all}: {title}', { n: i + 1, all: steps.length, title })}
                </h3>
                ${here && pulling ? onlyCopyHtml(guide) : ''}
                ${body}`
        }
      </section>`;
  });
  // out of use on its bay step: Back puts it into use again, Next is "I've pulled it"
  const pulled = steps[at][0] === 'bay' && guide.out?.out;
  const backIn = pulled && guide.out.may;
  const nextWord = pulled
    ? t('rg.out_pulled', 'I’ve pulled it · next')
    : steps[at][0] === 'swap' && guide.pool && guide.replaceable
      ? t('rg.swap_next', 'The new drive is in · next')
      : t('rg.next', 'Next');
  const nav = html`<div class="drive-guide-actions rg-nav">
      <button
        type="button"
        class="btn-pill-toggle"
        data-rg-step="${at - 1}"
        ${backIn ? 'data-rg-in' : ''}
        title="${t('rg.back_hint', 'The step before')}"
        data-i18n-title="rg.back_hint"
        ${at === 0 ? 'disabled' : ''}
      >
        ${t('rg.back', 'Back')}
      </button>
      ${backIn ? html`<span class="dh-hint rg-nav-hint">${t('rg.out_undo', 'Changed your mind? Back puts {place} into use again.', { place: placeSaid(guide.bay) || guide.dev })}</span>` : ''}
      <button
        type="button"
        class="btn-pill-toggle is-primary"
        data-rg-step="${at + 1}"
        title="${t('rg.next_hint', 'The next step')}"
        data-i18n-title="rg.next_hint"
        ${at === steps.length - 1 ? 'disabled' : ''}
      >
        ${nextWord}
      </button>
    </div>`;
  if (view)
    return html`<div class="rg-grid">
      ${railHtml(steps, at, stepLines(guide))}
      <div class="rg-main">
        <div class="rg-main-step">${sections}</div>
        ${nav}
      </div>
    </div>`;
  return html`${urgent ? html`<p class="bi-warn" role="note">${urgent}</p>` : ''}
    <ol class="rg-stepper">
      ${steps.map(
        ([, title], i) =>
          html`<li>
            <button type="button" class="rg-stepper-btn" data-rg-step="${i}" aria-current="${i === at ? 'step' : 'false'}">
              <span class="rg-stepper-n">${i + 1}</span> ${title}
            </button>
          </li>`
      )}
    </ol>
    ${sections}
    ${nav}`;
}

/** The Drive Health window the guide fills, when it is open. */
function healthWindow() {
  const win = document.getElementById('drive-health-window');
  return win && !win.hidden && win.style.display !== 'none' && win.querySelector('.dh-body') ? win : null;
}

async function locate(dev, button) {
  const { triggerLocateDisk } = await import('./chassis-visualizer.js');
  await triggerLocateDisk(dev, button);
}

/**
 * Opens the replacement guide for a drive: in the Drive Health window when it is open (`opts.bays`:
 * the front of this Kiboto, a function of the marks (frontMarks) that draws it, for the bay step;
 * `opts.free`: the name of a free bay), else as a dialog (a full sheet on a phone). Returns its root.
 */
export async function openReplaceGuide(dev, opts = {}) {
  if (!dev) {
    // #/drives/out (the Overview's Open beside a drive taken out of use): that drive, in Drive Health
    const s = await api.get('/api/system/status-summary').catch(() => null);
    dev = (s?.items || []).find((i) => i.kind === 'drive_out_of_use')?.dev || null;
    KibotoEventBus.emit('modal:smart:open', dev);
    if (!dev) return null;
  }
  document.getElementById('drive-replace-guide-dialog')?.remove();
  const win = healthWindow();
  const dlg = /** @type {HTMLDialogElement} */ (document.createElement(win ? 'section' : 'dialog')); // a section has no showModal/close: checked below
  dlg.id = 'drive-replace-guide-dialog';
  dlg.className = win ? 'rg-view rg-replace' : 'drive-guide dt-dialog rg-replace';
  dlg.setAttribute('aria-labelledby', 'rg-title');
  let timer = null;
  let watch = null;
  /** @type {any} */
  let guide = null;
  /** @type {number | null} */
  let since = null;
  /** @type {any[]} */
  let arrived = [];
  /** @type {number | null} */
  let step = null; // the step shown; null until the guide is read (then the rebuild while one runs)
  let asking = false; // "Stop using Bay 2?" asked on the bay step
  let detached = false;
  let error = '';
  /** @type {(() => void) | null} */
  let unsubDisks = null;
  const close = () => {
    if (timer) clearTimeout(timer);
    if (watch) clearTimeout(watch);
    if (unsubDisks) {
      unsubDisks();
      unsubDisks = null;
    }
    if (typeof dlg.close === 'function' && dlg.open) dlg.close();
    dlg.remove();
    win?.classList.remove('dh-guiding');
    opts.onClose?.();
  };
  const viewHead = () => {
    const place = (guide && placeSaid(guide.bay)) || '';
    const urgent = guide ? urgencySaid(guide.verdict) : '';
    return html`<div class="dh-dhead rg-head">
      <button type="button" class="dh-back dh-hbtn dh-ibtn" data-rg-close aria-label="${t('dg.close', 'Close')}" data-i18n-aria-label="dg.close">${raw('<svg class="dh-hbtn-icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M15 18l-6-6 6-6"/></svg>')}</button>
      <div class="dh-dhead-text">
        <h2 id="rg-title" class="dh-ptitle" tabindex="-1">${place ? t('rg.title_place', 'Replace the drive in {place}', { place }) : t('rg.title', 'Replace this drive')}</h2>
        <p class="dh-sub">${urgent} ${t('rg.nothing_yet', 'Stop at any step: nothing changes until you choose it.')}</p>
      </div>
      <button type="button" class="dh-hbtn" data-rg-close title="${t('rg.later_hint', 'Close the guide. Opening it again starts at step 1; a rebuild that runs is picked up.')}" data-i18n-title="rg.later_hint">${t('rg.later', 'Finish later')}</button>
    </div>`;
  };
  const draw = (said = error) => {
    error = said;
    dlg.innerHTML = win
      ? html`${viewHead()}
          ${guide ? bodyHtml(guide, arrived, step ?? firstStep(guide), { bays: opts.bays || '', free: opts.free || '' }, asking, detached) : html`<p class="dh-hint">${t('dh.loading', 'Loading…')}</p>`}
          <p class="fw-error" id="rg-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>`
      : html`<h2 id="rg-title" class="drive-guide-title">${t('rg.title', 'Replace this drive')}</h2>
      ${guide ? bodyHtml(guide, arrived, step ?? firstStep(guide), null, asking, detached) : ''}
      <p class="fw-error" id="rg-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
      <div class="drive-guide-actions">
        <button type="button" class="btn-pill-toggle" data-rg-close>${t('dg.close', 'Close')}</button>
      </div>`;
    if (timer) clearTimeout(timer);
    const copying = guide?.copy_offer?.copy?.state === 'running';
    timer = guide && (progressText(guide.progress) || copying) ? setTimeout(refresh, POLL_MS) : null;
  };
  // looks for drives that came in since the guide opened, until one is in and read or the guide closes
  const lookForNewDrive = async () => {
    watch = null;
    if (!dlg.isConnected || since == null) return;
    try {
      const r = await api.get(`/api/drives/arrivals?since=${since}`);
      arrived = (r && r.drives) || [];
    } catch (e) {
      /* an older server, or a moment's error: look again next time */
    }
    if (!dlg.isConnected) return;
    if (arrived.length) draw();
    // until a new drive is in and read (a sleeping one is read once it wakes)
    if (!arrived.length || arrived.some((d) => !d.health)) watch = setTimeout(lookForNewDrive, ARRIVAL_POLL_MS);
  };
  const refresh = async () => {
    timer = null;
    if (!dlg.isConnected) return;
    try {
      guide = await api.get(`/api/drives/${encodeURIComponent(dev)}/replace-guide`);
      draw();
    } catch (e) {
      // the old drive taken out: the guide stays as it was and keeps looking for the new one
      if (!guide) draw(e instanceof Error ? e.message : String(e));
    }
    if (since == null && guide && guide.checked_at != null) {
      since = guide.checked_at;
      watch = setTimeout(lookForNewDrive, ARRIVAL_POLL_MS);
    }
  };
  // takes the drive out of use (asked first, naming it) or puts it back; then reads the guide again
  const use = async (out, then = null) => {
    try {
      await api.post(
        `/api/drives/${encodeURIComponent(dev)}/${out ? 'out-of-use' : 'back-in-use'}`,
        {},
        { confirmed: true }
      );
      asking = false;
      error = '';
      if (then != null) step = then;
      await refresh();
      return true;
    } catch (err) {
      const key = String(/** @type {any} */ (err)?.error || '').replace(/^drive_out_/, '');
      draw(outWhySaid(key) || (err instanceof Error ? err.message : String(err)));
      return false;
    }
  };
  dlg.addEventListener('click', async (e) => {
    const target = /** @type {HTMLElement} */ (e.target);
    if (target.closest('[data-rg-close]')) return close();
    if (target.closest('[data-rg-out]')) {
      asking = true;
      draw('');
      /** @type {HTMLElement | null} */ (dlg.querySelector('[data-rg-out-yes]'))?.focus();
      return undefined;
    }
    if (target.closest('[data-rg-out-no]')) {
      asking = false;
      return void draw('');
    }
    if (target.closest('[data-rg-out-yes]')) return void (await use(true));
    const backIn = target.closest('[data-rg-in]');
    if (backIn) {
      const to = backIn.getAttribute('data-rg-step'); // Back on the bay step: into use again, then the step before
      return void (await use(false, to != null ? Number(to) : null));
    }
    const to = target.closest('[data-rg-step]')?.getAttribute('data-rg-step');
    if (to != null && guide) {
      asking = false;
      error = '';
      step = Number(to);
      draw();
      /** @type {HTMLElement | null} */ (dlg.querySelector('.rg-step:not([hidden]) h3'))?.focus();
      return undefined;
    }
    const button = /** @type {HTMLElement | null} */ (target.closest('button'));
    // the bay's light: the pulled bay in the picture blinks with it while it is lit
    if (target.closest('[data-rg-locate]')) return locate(dev, dlg.querySelector('.rg-bay.is-pull') || button);
    const spare = target.closest('[data-rg-check]')?.getAttribute('data-rg-check');
    if (spare) {
      close();
      const { openDriveCheck } = await import('./drive-burn-in.js');
      return openDriveCheck(spare);
    }
    if (target.closest('[data-rg-copy]') && guide?.copy_offer?.offered) {
      const { openSpareDialog } = await import('./drive-health-spare.js');
      return openSpareDialog(guide.copy_offer, refresh);
    }
    if (target.closest('[data-rg-detach]') && guide) {
      const btn = /** @type {HTMLButtonElement | null} */ (target.closest('[data-rg-detach]'));
      if (btn) btn.disabled = true;
      try {
        await api.post(`/api/storage/disks/${encodeURIComponent(guide.dev)}/detach`, { serial: guide.serial || '' });
        detached = true;
        draw('');
      } catch (err) {
        if (btn) btn.disabled = false;
        draw(err instanceof Error ? err.message : String(err));
      }
      return undefined;
    }
    if (target.closest('[data-rg-rescan]')) {
      const btn = /** @type {HTMLButtonElement | null} */ (target.closest('[data-rg-rescan]'));
      if (btn) btn.disabled = true;
      try {
        await api.post('/api/storage/disks/rescan', {});
        error = '';
        await refresh();
        await lookForNewDrive();
      } catch (err) {
        draw(err instanceof Error ? err.message : String(err));
      } finally {
        if (btn) btn.disabled = false;
      }
      return undefined;
    }
    if (target.closest('[data-rg-replace]') && guide?.pool) {
      const { openDriveReplace } = await import('./drive-replace.js');
      return openDriveReplace(guide.pool.id, guide.pool.name, refresh);
    }
    return undefined;
  });
  unsubDisks = KibotoEventBus.on('disks:changed', () => {
    if (!dlg.isConnected) return;
    void refresh();
    void lookForNewDrive();
  });
  dlg.addEventListener('cancel', (e) => {
    e.preventDefault();
    close();
  });
  if (win) {
    dlg.addEventListener('keydown', (e) => {
      if (/** @type {KeyboardEvent} */ (e).key === 'Escape') close();
    });
    win.querySelector('.dh-body')?.after(dlg);
    win.classList.add('dh-guiding');
    draw();
    /** @type {HTMLElement | null} */ (dlg.querySelector('#rg-title'))?.focus();
    await refresh();
    return dlg;
  }
  document.body.append(dlg);
  draw();
  if (typeof dlg.showModal === 'function') dlg.showModal();
  else dlg.setAttribute('open', '');
  await refresh();
  return dlg;
}
