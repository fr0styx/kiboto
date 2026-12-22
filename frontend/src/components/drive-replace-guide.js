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
 * line each, the step shown beside them with what the pool's copies mean and the size rule, and the
 * front of the NAS on the bay step. Elsewhere it is a dialog.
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
        'No empty drive at least as large ({size}) is connected. Get one (a NAS drive, CMR, not SMR), put it in, and open this again.',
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
      t('rg.out_btrfs', 'A btrfs pool cannot set one drive aside while it runs: shut the NAS down before you pull it.'),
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
        'Another drive here reports the same serial number (two drives in one dock often do), so Kiboto cannot tell them apart. Shut the NAS down before you pull it.'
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

/** Where the drive sits and its light; taking it out of use before the pull. */
function bayStepHtml(guide, asking = false) {
  const place = placeSaid(guide.bay);
  return html`<p>
      <span translate="no">${[guide.model, guide.serial].filter(Boolean).join(' · ') || guide.dev}</span>,
      ${sizeOf(guide.size_bytes)}${place ? html`, ${place}` : ''}
    </p>
    ${
      place
        ? ''
        : html`<p class="dh-hint">${t('rg.no_bay', 'Kiboto does not know its bay. Set it in “Which drive is in which bay”, or match the serial number on its label.')}</p>`
    }
    <div class="drive-guide-actions">
      <button type="button" class="btn-pill-toggle" data-rg-locate>${t('rg.locate', 'Light its bay')}</button>
    </div>
    ${outHtml(guide, asking)}`;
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

/** How the drive comes out: while the NAS runs where the host says its port allows it, else after a shutdown. */
export function takeOutHtml(guide) {
  const place = placeSaid(guide.bay) || guide.dev;
  const how = guide.take_out || { how: 'power_off', host_says: null };
  const keep = (guide.others || []).map((o) => placeSaid(o.bay) || o.dev).join(', ');
  const steps =
    how.how === 'hot_swap'
      ? [
          t('rg.to_hot', 'Pull {place} while the NAS runs: the host says its port can be swapped live.', { place }),
          t('rg.to_in', 'Slide the new drive in.'),
        ]
      : [
          how.host_says === false
            ? t('rg.to_off_no', 'Shut the NAS down first: the host says its port cannot be swapped while it runs.')
            : t('rg.to_off', 'Shut the NAS down first: the host does not say its port can be swapped while it runs.'),
          t('rg.to_pull', 'Pull {place} and slide the new drive in.', { place }),
          t('rg.to_start', 'Start the NAS again.'),
        ];
  return html`<h4 class="rg-to-h">${t('rg.to_title', 'Taking it out')}</h4>
    <ol class="drive-guide-steps rg-take-out" data-rg-how="${how.how}">
      ${steps.map((x) => html`<li>${x}</li>`)}
    </ol>
    ${keep ? html`<p class="dh-hint">${t('rg.to_keep', 'Don’t pull {places}: the pool’s files are kept there.', { places: keep })}</p>` : ''}`;
}

/** Putting the new drive in: next to the old one where there is room, else in its place. */
function swapHtml(guide) {
  if (!guide.pool) return takeOutHtml(guide);
  if (!guide.replaceable) return html`${stepsHtml(guide)}${swapTimeHtml(guide)}`;
  return html`${copyHtml(guide)}<p>
      ${t(
        'rg.swap_first',
        'Put the new drive in a free bay and keep the old one in until the rebuild has finished. With no free bay, take the old one out first.'
      )}
    </p>
    ${takeOutHtml(guide)}${swapTimeHtml(guide)}`;
}

/** The steps, in order: [key, title, body]. */
const STEPS = (guide, arrived, asking = false) => [
  [
    'backup',
    t('rg.s_backup', 'Back up'),
    html`${guide.pool ? html`<p translate="no">${guide.pool.name}</p>` : ''}
      <p>${redundancySaid(guide)}</p>
      ${guide.system ? html`<p class="bi-warn">${t('rg.system', 'This is the system’s own drive. Replacing it means installing Kiboto again; your settings copy brings the rest back.')}</p>` : ''}`,
  ],
  ['others', t('rg.s_others', 'Check the others'), othersHtml(guide)],
  ['size', t('rg.s_size', 'Size rules'), sizeRulesHtml(guide)],
  ['bay', t('rg.s_bay', 'Light up the bay'), bayStepHtml(guide, asking)],
  ['swap', t('rg.s_swap', 'Swap'), swapHtml(guide)],
  [
    'pick',
    t('rg.s_pick', 'Pick the new drive'),
    html`${spareHtml(guide)}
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
        ? t('rg.rail_hot', 'While the NAS runs')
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

/** Beside the step: the drive out of use (on the other steps; the bay step says it in place), what the
 *  pool's copies mean for the files now, and the size rule. */
function sideHtml(guide, onBay = false) {
  const risky = ['no_copy', 'none_left', 'one_left'].includes(guide.redundancy?.key);
  return html`<aside class="rg-side">
    ${guide.out?.out && !onBay ? html`<p class="rg-card is-warn">${outLine(guide)}</p>` : ''}
    <p class="rg-card ${risky ? 'is-warn' : 'is-ok'}">${redundancySaid(guide)}</p>
    <p class="rg-card">${t('rg.size_bigger', 'A bigger drive works; the extra room is used only once every drive of the pool is that big.')}</p>
  </aside>`;
}

/**
 * The guide's body for an answer of GET /api/drives/{dev}/replace-guide, as a stepper: the steps
 * named in a row, one step shown, Back and Next. `arrived`: the new drives found since it opened
 * (GET /api/drives/arrivals); `step`: the step shown (0-6). `view` (in the Drive Health window):
 * {bays}, the front of the NAS for the bay step; the steps then run down the side with a line each.
 */
export function bodyHtml(guide, arrived = null, step = firstStep(guide), view = null, asking = false) {
  const urgent = urgencySaid(guide.verdict);
  const steps = STEPS(guide, arrived, asking);
  const at = Math.max(0, Math.min(steps.length - 1, step));
  const sections = steps.map(
    ([key, title, body], i) =>
      html`<section class="rg-step" data-rg-key="${key}" aria-labelledby="rg-h-${key}" ${i === at ? '' : 'hidden'}>
        ${
          view
            ? html`<p class="rg-eyebrow">${t('rg.step_count', 'Step {n} of {all}', { n: i + 1, all: steps.length })}</p>
                <h3 id="rg-h-${key}" tabindex="-1">${title}</h3>
                ${key === 'bay' && view.bays ? html`<div class="rg-bays">${raw(view.bays)}</div>` : ''}`
            : html`<h3 id="rg-h-${key}" tabindex="-1">
                ${t('rg.step_of', 'Step {n} of {all}: {title}', { n: i + 1, all: steps.length, title })}
              </h3>`
        }
        ${body}
      </section>`
  );
  // out of use on its bay step: Back puts it into use again, Next is "I've pulled it"
  const pulled = steps[at][0] === 'bay' && guide.out?.out;
  const backIn = pulled && guide.out.may;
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
        ${pulled ? t('rg.out_pulled', 'I’ve pulled it · next') : t('rg.next', 'Next')}
      </button>
    </div>`;
  if (view)
    return html`<div class="rg-grid">
      ${railHtml(steps, at, stepLines(guide))}
      <div class="rg-main">
        <div class="rg-main-cols">
          <div class="rg-main-step">${sections}</div>
          ${sideHtml(guide, steps[at][0] === 'bay')}
        </div>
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
 * the front of the NAS with this drive marked, for the bay step), else as a dialog. Returns its root.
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
  dlg.className = win ? 'rg-view' : 'drive-guide dt-dialog';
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
  let error = '';
  const close = () => {
    if (timer) clearTimeout(timer);
    if (watch) clearTimeout(watch);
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
          ${guide ? bodyHtml(guide, arrived, step ?? firstStep(guide), { bays: opts.bays || '' }, asking) : html`<p class="dh-hint">${t('dh.loading', 'Loading…')}</p>`}
          <p class="fw-error" id="rg-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>`
      : html`<h2 id="rg-title" class="drive-guide-title">${t('rg.title', 'Replace this drive')}</h2>
      ${guide ? bodyHtml(guide, arrived, step ?? firstStep(guide), null, asking) : ''}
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
    if (target.closest('[data-rg-locate]')) return locate(dev, button);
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
    if (target.closest('[data-rg-replace]') && guide?.pool) {
      const { openDriveReplace } = await import('./drive-replace.js');
      return openDriveReplace(guide.pool.id, guide.pool.name, refresh);
    }
    return undefined;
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
