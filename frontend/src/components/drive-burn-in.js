/**
 * Drive Health: the full new-drive check (burn-in) for a drive that is in no pool. The drive's own
 * counters, its long self-test, a read of every part, on Kiboto OS and only when chosen a write
 * pass that erases it, a second long self-test, the counters again; then "Ready to use" or
 * "Return it" and a certificate kept in the drive's history. Runs on the server: the window can
 * close. Loaded on demand (window.openDriveCheck, set in direct-loaders.js).
 *
 * Opened from Drive Health, it fills the Drive Health window as a stepper (board DriveBurnIn): the
 * steps down the side with a line each, the step that runs with its percent, a surface grid drawn
 * from the percent alone (red only where the check already knows a place it could not read), its
 * speed and the drive's temperature, the counters it watches, and how it can end. Before it starts,
 * the choice (with or without erasing, the typed serial inline) is step 0. Elsewhere it is a dialog.
 */
import '../styles/drive-tools-lazy.css';
import { api } from '../api.js';
import { html, raw } from '../html.js';
import { loadTexts, t } from '../i18n.js';
import { formatBytes, formatDateTime, formatTime, formatUptime } from '../format.js';
// this window's words, before anything of it draws (langsplit-a; frontend/scripts/locale-parts.mjs)
await loadTexts('drives');

const POLL_MS = 5000;

/** A step of the check, in words. */
export function stepSaid(step) {
  switch (step) {
    case 'smart_before':
      return t('bi.step_smart_before', 'Read what the drive says about itself');
    case 'test_1':
      return t('bi.step_test_1', 'The drive tests itself (long self-test)');
    case 'read':
      return t('bi.step_read', 'Read every part of the drive');
    case 'write':
      return t('bi.step_write', 'Write a pattern over the whole drive (erases it)');
    case 'verify':
      return t('bi.step_verify', 'Read the pattern back and compare');
    case 'test_2':
      return t('bi.step_test_2', 'The drive tests itself again');
    default:
      return t('bi.step_smart_after', 'Compare what the drive says now with before');
  }
}

/** Why a check paused (or a start or resume was refused), in words. */
export function whySaid(why, params = {}) {
  const map = {
    stopped: () => t('bi.why_stopped', 'You paused it.'),
    restart: () => t('bi.why_restart', 'Kiboto restarted while it ran.'),
    too_hot: () =>
      t('bi.why_too_hot', 'The drive reached {temp} °C. Let it cool and see to its airflow, then resume.', {
        temp: params.temp ?? '?',
      }),
    stopped_answering: () =>
      t('bi.why_stopped_answering', 'The drive stopped answering. Check its cable, then resume, or send it back.'),
    other_drive: () =>
      t('bi.why_other_drive', 'Another drive answers under this name now. Put the right drive back, then resume.'),
    test_aborted: () => t('bi.why_test_aborted', 'The drive broke off its self-test three times.'),
    test_unknown: () => t('bi.why_test_unknown', 'The drive never said how its self-test ended.'),
    in_use_pool: () => t('bi.why_in_use_pool', 'The drive is in a pool now.'),
    in_use_mounted: () => t('bi.why_in_use_mounted', 'Something on the drive is in use now.'),
    in_use_held: () => t('bi.why_in_use_held', 'The drive is part of an array or an encrypted volume now.'),
    in_use_os: () => t('bi.why_in_use_os', "This is the system's own drive."),
    signatures: () => t('bi.why_signatures', 'Something is written on the drive now, so it is not erased.'),
    partitions: () => t('bi.why_partitions', 'The drive has partitions now, so it is not erased.'),
    confirm: () => t('bi.why_confirm', 'The serial number did not match the drive.'),
    edition: () => t('bi.why_edition', 'Erasing during the check is for Kiboto OS only.'),
    still_writing: () =>
      t(
        'bi.why_still_writing',
        'The drive is still busy with the part it was writing before. Wait a few minutes, then resume.'
      ),
  };
  return (map[why] || (() => t('bi.why_other', 'It was refused: {why}', { why: why || '?' })))();
}

/** Why erasing is not offered for this drive. */
export function eraseWhySaid(why) {
  switch (why) {
    case 'edition':
      return t(
        'bi.erase_no_edition',
        'Erasing during the check is for Kiboto OS only. Here the check reads the drive and never writes to it.'
      );
    case 'partitions':
    case 'signatures':
      return t(
        'bi.erase_no_signatures',
        'Something is written on this drive, so the check will not erase it. To include the write pass, erase it first in Storage.'
      );
    case 'no_identity':
      return t('bi.erase_no_identity', 'This drive reports no serial number or model, so the check will not erase it.');
    default:
      return '';
  }
}

/** Why a finished check says "Return it", or a note beside the result. */
export function reasonSaid(r) {
  const p = r.params || {};
  switch (r.key) {
    case 'grew_5':
      return t('bi.r_grew_5', 'Moved sectors grew from {before} to {after}.', p);
    case 'grew_187':
      return t('bi.r_grew_187', 'Errors the drive could not correct grew from {before} to {after}.', p);
    case 'grew_197':
      return t('bi.r_grew_197', 'Sectors waiting to be moved grew from {before} to {after}.', p);
    case 'grew_198':
      return t('bi.r_grew_198', 'Sectors the drive could not read grew from {before} to {after}.', p);
    case 'grew_media_errors':
      return t('bi.r_grew_media', 'Media errors grew from {before} to {after}.', p);
    case 'nvme_warning':
      return t('bi.r_nvme_warning', 'The drive raised a critical warning.');
    case 'smart_failed':
      return t('bi.r_smart_failed', 'The drive reports itself as failing.');
    case 'test_failed':
      return t('bi.r_test_failed', 'A long self-test failed (first bad block {lba}).', p);
    case 'unreadable':
      return t(
        'bi.r_unreadable',
        '{count, plural, one {# place could not be read.} other {# places could not be read.}}',
        p
      );
    case 'write_errors':
      return t(
        'bi.r_write',
        '{count, plural, one {# place could not be written.} other {# places could not be written.}}',
        p
      );
    case 'verify_errors':
      return t(
        'bi.r_verify',
        '{count, plural, one {# place did not read back what was written.} other {# places did not read back what was written.}}',
        p
      );
    case 'cable':
      return t(
        'bi.r_cable',
        '{count, plural, one {# transfer was damaged on the way to the drive.} other {# transfers were damaged on the way to the drive.}} That is usually the cable or the bay: reseat it.',
        p
      );
    default:
      return r.key;
  }
}

/** "Ready to use" / "Return it", with what to do. */
export function resultSaid(cert) {
  return cert.result === 'ready'
    ? t('bi.ready', 'Ready to use: every step passed and nothing got worse.')
    : t('bi.return', 'Return it: this drive should not hold your files. Send it back while you can.');
}

/** The certificate as plain lines in the reader's language (shown, copied, or saved as a file). */
export function certificateText(cert) {
  const skipped = cert.skipped || [];
  const lines = [
    t('bi.cert_title', 'Kiboto new-drive check'),
    t('bi.cert_drive', 'Drive: {model}, serial {serial}, {size}', {
      model: cert.model || '?',
      serial: cert.serial || '?',
      size: formatBytes(cert.size_bytes || 0, { si: true }),
    }),
    t('bi.cert_when', 'Checked from {start} to {end}', {
      start: formatDateTime(cert.started),
      end: formatDateTime(cert.ended),
    }),
    t('bi.cert_steps', 'Steps: {steps}', {
      steps: (cert.steps || [])
        .filter((s) => !skipped.includes(s))
        .map(stepSaid)
        .join('; '),
    }),
    resultSaid(cert),
    ...[...(cert.reasons || []), ...(cert.notes || [])].map((r) => `- ${reasonSaid(r)}`),
  ];
  const before = (cert.before || {}).counts || {};
  const after = (cert.after || {}).counts || {};
  for (const k of Object.keys({ ...before, ...after }).sort())
    lines.push(
      t('bi.cert_counter', 'Counter {id}: {before} before, {after} after', {
        id: k,
        before: before[k] ?? '-',
        after: after[k] ?? '-',
      })
    );
  if (skipped.length)
    lines.push(
      t('bi.cert_skipped', 'Not run, as the result was already clear: {steps}', {
        steps: skipped.map(stepSaid).join('; '),
      })
    );
  return lines.join('\n');
}

/** "Step 3 of 5: Read every part of the drive · 42 % · about 1 day 3 h left". */
export function progressSaid(run) {
  const steps = run.steps || [];
  const parts = [
    t('bi.p_step', 'Step {n} of {all}: {step}', {
      n: Math.min(steps.length, (run.step || 0) + 1),
      all: steps.length,
      step: stepSaid(steps[run.step]),
    }),
    t('bi.p_pct', '{value} %', { value: Math.floor(run.step_pct || 0) }),
  ];
  if (run.eta_secs) parts.push(t('bi.p_left', 'about {time} left in all', { time: formatUptime(run.eta_secs) }));
  return parts.join(' · ');
}

function stepsList(run) {
  return html`<ol class="bi-steps">
    ${(run.steps || []).map(
      (s, i) => html`<li class="${i < run.step ? 'is-done' : i === run.step ? 'is-now' : ''}">${stepSaid(s)}</li>`
    )}
  </ol>`;
}

function runHtml(run) {
  const paused = run.state === 'paused';
  const needsSerial = run.erase && run.step <= (run.steps || []).indexOf('verify');
  return html`<p class="bi-progress" aria-live="polite">${progressSaid(run)}</p>
    <progress class="dc-bar" max="100" value="${Math.floor(run.step_pct || 0)}" data-i18n-aria-label="bi.title" aria-label="${t('bi.title', 'Full new-drive check')}"></progress>
    ${stepsList(run)}
    ${
      paused
        ? html`<p class="bi-paused" role="status">${t('bi.paused', 'Paused.')} ${whySaid(run.why, run.why_params || {})}</p>
            ${
              needsSerial
                ? html`<label class="bi-confirm"
                    >${t('bi.resume_type', 'Erasing is still ahead. Type {confirm} again to go on.', { confirm: run.serial || run.model || '' })}
                    <input type="text" id="bi-confirm" autocomplete="off" spellcheck="false" maxlength="128"
                  /></label>`
                : ''
            }
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle" data-bi-act="discard">${t('bi.discard', 'Discard the check')}</button>
              <button type="button" class="btn-pill-toggle is-primary" data-bi-act="resume">${t('bi.resume', 'Resume')}</button>
            </div>`
        : html`<p class="dh-hint">${t('bi.closing_ok', 'You can close this window: the check goes on, and Drive Health shows the result.')}</p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle" data-bi-act="stop">${t('bi.stop', 'Pause the check')}</button>
            </div>`
    }`;
}

function startHtml(drive) {
  const erase = drive.erase || {};
  return html`<p class="dh-hint">
      ${t(
        'bi.intro',
        'For a drive that holds nothing yet. Kiboto runs the drive’s own long self-test twice and reads every part of it in between, then compares what the drive says about itself before and after. It takes a day or more on a large drive, and the drive stays awake and busy until it ends. Only this drive is read.'
      )}
    </p>
    ${stepsList({ steps: ['smart_before', 'test_1', 'read', 'test_2', 'smart_after'], step: -1 })}
    <div class="drive-guide-actions">
      <button type="button" class="btn-pill-toggle is-primary" data-bi-act="start">${t('bi.start', 'Check without erasing')}</button>
    </div>
    <fieldset class="dr-set bi-erase">
      <legend>${t('bi.erase_title', 'Also write to every part (erases the drive)')}</legend>
      ${
        erase.ok
          ? html`<p class="bi-warn" role="note">
                ${t(
                  'bi.erase_warn',
                  'This erases the drive: a pattern is written over all of it and read back, which finds parts that do not keep what is written to them. Anything on the drive is gone for good. It adds two passes over the whole drive.'
                )}
              </p>
              <label class="bi-confirm"
                >${
                  erase.confirm_kind === 'model'
                    ? t('bi.erase_type_model', 'Type the drive’s model, {confirm}, to erase it.', {
                        confirm: erase.confirm,
                      })
                    : t('bi.erase_type', 'Type the drive’s serial number, {confirm}, to erase it.', {
                        confirm: erase.confirm,
                      })
                }
                <input type="text" id="bi-confirm" autocomplete="off" spellcheck="false" maxlength="128"
              /></label>
              <div class="drive-guide-actions">
                <button type="button" class="btn-pill-toggle is-danger" data-bi-act="erase" data-confirm="${erase.confirm}" disabled>
                  ${t('bi.erase_go', 'Check and erase')}
                </button>
              </div>`
          : html`<p class="dh-hint">${eraseWhySaid(erase.why)}</p>`
      }
    </fieldset>`;
}

function certHtml(cert) {
  return html`<div class="bi-cert is-${cert.result}">
    <p class="dc-verdict">${resultSaid(cert)}</p>
    <ul class="bi-reasons">
      ${[...(cert.reasons || []), ...(cert.notes || [])].map((r) => html`<li>${reasonSaid(r)}</li>`)}
    </ul>
    <p class="dh-hint">${t('bi.cert_on', 'Checked {when}', { when: formatDateTime(cert.ended) })}</p>
    <div class="drive-guide-actions">
      <button type="button" class="btn-pill-toggle" data-bi-cert="${cert.id}">${t('bi.cert_save', 'Save the certificate')}</button>
    </div>
  </div>`;
}

/** The dialog's body for a drive of GET /api/drives/check. */
export function bodyHtml(drive) {
  if (!drive) return html`<p>${t('bi.gone', 'That drive is not connected now.')}</p>`;
  const run = drive.burn_in;
  const last = (drive.certificates || [])[0];
  let main;
  if (run) main = runHtml(run);
  else if (drive.check)
    main = html`<p class="dh-hint">${t('bi.busy_plain', 'The plain read check runs on this drive now.')}</p>`;
  else if (drive.free) main = startHtml(drive);
  else
    main = html`<p class="dh-hint">${t('bi.not_free', 'This drive is in use (in a pool, mounted or the system’s own), so it is not checked this way.')}</p>`;
  return html`${main}${last ? certHtml(last) : ''}`;
}

// --- the stepper in the Drive Health window (board DriveBurnIn) -----------------------------------

const STEPS_READ = ['smart_before', 'test_1', 'read', 'test_2', 'smart_after'];
const STEPS_ERASE = ['smart_before', 'test_1', 'read', 'write', 'verify', 'test_2', 'smart_after'];
const PASSES = ['read', 'write', 'verify']; // the steps that go over the whole surface
const HEAT_MARGIN_C = 3; // the check pauses this far under the too-hot level (drive_check.HEAT_MARGIN_C)
const GRID_COLS = 28;
const GRID_ROWS = 5;
const CHECK = raw('<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M5 12l5 5 9-10"/></svg>');

/** What a step does, in a line (under its name in the list, and under its title while it runs). */
export function stepWhat(step) {
  switch (step) {
    case 'smart_before':
      return t('bi.v_d_smart_before', 'Its own counters are noted, to compare at the end.');
    case 'test_1':
      return t('bi.v_d_test_1', 'The drive’s own long self-test.');
    case 'read':
      return t(
        'bi.v_d_read',
        'Each part is read once, start to end, to find places the drive can’t read. Your other drives aren’t touched and can sleep.'
      );
    case 'write':
      return t('bi.v_d_write', 'Erases the drive. You chose this.');
    case 'verify':
      return t('bi.v_d_verify', 'Finds parts that don’t keep what is written.');
    case 'test_2':
      return t('bi.v_d_test_2', 'A second long self-test.');
    default:
      return t('bi.v_d_smart_after', 'Did anything get worse? Then the verdict.');
  }
}

/** Places a pass could not read, write or read back so far. */
function badCount(run, step) {
  const r = run[step] || {};
  return step === 'read' ? Number(r.unreadable) || 0 : (Number(r.errors) || 0) + (Number(r.mismatched) || 0);
}

/** The line under a step in the list: what it found once done, how far it is while it runs, else what it does. */
export function railLine(run, step, i) {
  if (i > run.step) return stepWhat(step);
  if (i === run.step) {
    const pct = t('bi.p_pct', '{value} %', { value: Math.floor(run.step_pct || 0) });
    if (!PASSES.includes(step)) return pct;
    const bad = badCount(run, step);
    return bad
      ? `${pct} · ${t('bi.v_bad', 'Places it couldn’t read: {n}', { n: bad })}`
      : `${pct} · ${t('bi.v_none_yet', 'nothing unreadable so far')}`;
  }
  if (step === 'smart_before' && run.before?.taken)
    return t('bi.v_noted', 'Noted at {time}.', { time: formatTime(run.before.taken) });
  const test = (run.tests || []).find((x) => x.step === step);
  if (test?.result === 'passed') return t('bi.v_test_passed', 'Passed.');
  if (test?.result === 'not_run') return t('bi.v_test_not_run', 'The drive would not run it.');
  if (PASSES.includes(step) && badCount(run, step))
    return t('bi.v_bad', 'Places it couldn’t read: {n}', { n: badCount(run, step) });
  return '';
}

/** The steps down the side; `at` is the step shown (the one that runs), `zero` adds the choice as step 0. */
function railHtml(steps, at, line, zero = false) {
  const all = zero ? ['choose', ...steps] : steps;
  return html`<ol class="rg-stepper rg-rail bi-rail">
    ${all.map((step, i) => {
      const n = zero ? i : i + 1;
      const title = step === 'choose' ? t('bi.v_choose', 'Choose how to check') : stepSaid(step);
      const sub = line(step, zero ? i - 1 : i);
      return html`<li class="${i < at ? 'is-done' : i === at ? 'is-current' : ''}" ${i === at ? raw('aria-current="step"') : ''}>
        <span class="rg-stepper-btn"><span class="rg-stepper-n">${i < at ? CHECK : n}</span>
          <span class="rg-rail-text"><span class="rg-rail-title">${title}</span>${sub ? html`<span class="rg-rail-line">${sub}</span>` : ''}</span></span>
      </li>`;
    })}
  </ol>`;
}

/** The surface as squares, filled from the step's percent; red where the check knows a place it could not read. */
export function gridHtml(run, step) {
  const n = GRID_COLS * GRID_ROWS;
  const done = Math.floor(((run.step_pct || 0) / 100) * n);
  const size = Number(run.size_bytes) || 0;
  const bad = new Set(
    step === 'read' && size
      ? ((run.read || {}).bad_places || []).map((o) => Math.min(n - 1, Math.floor((o / size) * n)))
      : []
  );
  const cells = [];
  for (let i = 0; i < n; i++) {
    const cls = bad.has(i) ? 'is-bad' : i < done ? 'is-done' : i === done ? 'is-now' : '';
    cells.push(
      `<rect x="${(i % GRID_COLS) * 10}" y="${Math.floor(i / GRID_COLS) * 10}" width="8.4" height="8.4" rx="1.6" class="${cls}"/>`
    );
  }
  return raw(
    `<svg class="bi-grid" viewBox="0 0 ${GRID_COLS * 10 - 1.6} ${GRID_ROWS * 10 - 1.6}" aria-hidden="true" focusable="false">${cells.join('')}</svg>`
  );
}

/** The temperature it pauses at: the too-hot level of its kind, less the check's margin. */
function pauseAt(dev, limits) {
  const l = limits && (String(dev).startsWith('nvme') ? limits.nvme : limits.hdd);
  return l && l[1] != null ? Number(l[1]) - HEAT_MARGIN_C : null;
}

/** The running step's card: the percent, the bar, the grid on a surface pass, speed, temperature and bad places. */
function progressCard(run, step, ctx) {
  const pct = Math.floor(run.step_pct || 0);
  const speed = run.state === 'running' && run.speeds && run.speeds[step]; // a paused check reads nothing
  const left = PASSES.includes(step) && speed ? ((Number(run.size_bytes) || 0) * (1 - pct / 100)) / speed : 0;
  const reading = ctx.reading ? ctx.reading() : null;
  const stop = pauseAt(run.dev, ctx.limits);
  const deg = ctx.degrees || ((c) => `${Math.round(c)} °C`);
  const stat = (label, value, extra = '') =>
    html`<div class="bi-stat"><span class="dh-hint">${label}</span><strong>${value}</strong>${extra ? html` <span class="dh-hint">${extra}</span>` : ''}</div>`;
  return html`<div class="bi-card bi-now">
    <p class="bi-big"><strong>${t('bi.p_pct', '{value} %', { value: pct })}</strong>
      <span class="dh-hint">${t('bi.v_of_step', 'of this step')}${left > 60 ? ` · ${t('bi.v_ends', 'ends in about {time}', { time: formatUptime(left) })}` : ''}</span></p>
    <progress class="dc-bar" max="100" value="${pct}" aria-label="${stepSaid(step)}"></progress>
    ${PASSES.includes(step) ? gridHtml(run, step) : ''}
    <div class="bi-stats">
      ${speed ? stat(t('bi.v_speed', 'Reading at'), `${formatBytes(speed, { si: true })}/s`) : ''}
      ${reading && reading.temp != null ? stat(t('bi.v_temp', 'Drive is at'), deg(reading.temp), stop ? t('bi.v_pauses', 'pauses at {temp}', { temp: deg(stop) }) : '') : ''}
      ${PASSES.includes(step) ? stat(t('bi.v_bad_h', 'Places it couldn’t read'), String(badCount(run, step))) : ''}
    </div>
  </div>`;
}

/** The counters it watches: now (after the last step) and before. */
function countersHtml(run) {
  // in the board's order: moved, waiting, unreadable, not corrected, the cable; an NVMe drive's media errors
  /** @type {Array<[string, () => string]>} */
  const names = [
    ['5', () => t('dh.r_realloc', 'Replaced sectors')],
    ['197', () => t('dh.r_pending', 'Sectors waiting to be replaced')],
    ['198', () => t('dh.r_offline', 'Unreadable sectors')],
    ['187', () => t('dh.r_reported', 'Errors it could not correct')],
    ['199', () => t('dh.r_crc', 'Cable transfer errors')],
    ['media_errors', () => t('dh.r_media', 'Media errors')],
  ];
  const before = (run.before || {}).counts || {};
  const after = (run.after || {}).counts || {};
  const shown = names.filter(([k]) => k in before || k in after);
  if (!shown.length) return '';
  return html`<section class="bi-counters" aria-labelledby="bi-counters-h">
    <h4 id="bi-counters-h">${t('bi.v_counters', 'What the drive says about itself')} <span class="dh-hint">${t('bi.v_counters_hint', 'Watched for growth: any rise means Return it.')}</span></h4>
    <ul>${shown.map(([k, name]) => {
      const now = after[k] ?? before[k];
      const grew = k in after && k in before && after[k] > before[k];
      return html`<li class="${grew ? 'is-grew' : ''}"><span class="dh-hint">${name()}</span><strong>${now ?? '–'}</strong> <span class="dh-hint">${t('bi.v_before', 'before {n}', { n: before[k] ?? '–' })}</span></li>`;
    })}</ul>
  </section>`;
}

/** How it can end: ready, return, paused (the one that holds now marked; a paused check says why). */
function endsHtml(drive, run) {
  const cert = (drive.certificates || [])[0];
  const paused = run && run.state === 'paused';
  return html`<ul class="bi-ends">
    <li class="is-ok${!run && cert?.result === 'ready' ? ' is-on' : ''}"><strong>${t('bi.v_ready_h', 'Ready to use')}</strong>
      <span>${t('bi.v_ready', 'Every step passed and nothing got worse. A certificate is kept in the drive’s history.')}</span>
      ${cert && cert.result === 'ready' ? html`<button type="button" class="dh-link" data-bi-cert="${cert.id}">${t('bi.cert_save', 'Save the certificate')} ›</button>` : ''}</li>
    <li class="is-crit${!run && cert?.result === 'return' ? ' is-on' : ''}"><strong>${t('bi.v_return_h', 'Return it')}</strong>
      <span>${t('bi.v_return', 'Places it couldn’t read or keep, or counters that grew. Send it back while you can.')}</span></li>
    <li class="is-warn${paused ? ' is-on' : ''}"><strong>${t('bi.v_paused_h', 'Paused')}</strong>
      <span>${paused ? whySaid(run.why, run.why_params || {}) : t('bi.v_paused', 'Too hot, a cable that dropped, or Kiboto restarted: it says why, and Resume carries on.')}</span></li>
  </ul>`;
}

/** Beside the step: you can close this window, too hot pauses it, and the drive stays out of use. */
function sideHtml(run, name, ctx) {
  const stop = pauseAt(run.dev, ctx.limits);
  const deg = ctx.degrees || ((c) => `${Math.round(c)} °C`);
  return html`<aside class="rg-side bi-side">
    <p class="rg-card is-ok">${t('bi.closing_ok', 'You can close this window: the check goes on, and Drive Health shows the result.')}</p>
    <p class="rg-card"><strong>${t('bi.v_hot_h', 'Too hot? It pauses by itself')}</strong><br />
      ${stop ? t('bi.v_hot', 'At {temp} it stops, tells you, and waits for you to resume.', { temp: deg(stop) }) : t('bi.v_hot_any', 'It stops, tells you, and waits for you to resume.')}</p>
    <p class="rg-card"><strong>${t('bi.v_out_h', '{name} stays out of use', { name })}</strong><br />
      ${t('bi.v_out', 'No pool can take it while the check runs.')}</p>
  </aside>`;
}

/** Step 0: the two ways to check as radio cards, the typed serial inline under the erasing one. */
function chooseHtml(drive, erase) {
  const offer = drive.erase || {};
  const typed =
    offer.confirm_kind === 'model'
      ? t('bi.erase_type_model', 'Type the drive’s model, {confirm}, to erase it.', { confirm: offer.confirm })
      : t('bi.erase_type', 'Type the drive’s serial number, {confirm}, to erase it.', { confirm: offer.confirm });
  return html`<p>${t('bi.intro', 'For a drive that holds nothing yet. Kiboto runs the drive’s own long self-test twice and reads every part of it in between, then compares what the drive says about itself before and after. It takes a day or more on a large drive, and the drive stays awake and busy until it ends. Only this drive is read.')}</p>
    <fieldset class="bi-how">
      <legend class="sr-only">${t('bi.v_choose', 'Choose how to check')}</legend>
      <label class="bi-opt"><input type="radio" name="bi-how" value="read" ${erase ? '' : raw('checked')} />
        <span><strong>${t('bi.start', 'Check without erasing')}</strong><span class="dh-hint">${t('bi.v_read_only', 'Reads every part and never writes to the drive.')}</span></span></label>
      <label class="bi-opt${offer.ok ? '' : ' is-off'}"><input type="radio" name="bi-how" value="erase" ${erase ? raw('checked') : ''} ${offer.ok ? '' : raw('disabled')} />
        <span><strong>${t('bi.erase_title', 'Also write to every part (erases the drive)')}</strong>
          <span class="dh-hint">${offer.ok ? t('bi.erase_warn', 'This erases the drive: a pattern is written over all of it and read back, which finds parts that do not keep what is written to them. Anything on the drive is gone for good. It adds two passes over the whole drive.') : eraseWhySaid(offer.why)}</span></span></label>
      ${offer.ok && erase ? html`<label class="bi-confirm">${typed}<input type="text" id="bi-confirm" autocomplete="off" spellcheck="false" maxlength="128" /></label>` : ''}
    </fieldset>`;
}

/** The view's head: back, the title with the drive, when it started, the step count and Pause or Resume. */
function headHtml(drive, run, name, ctx) {
  const sub = [
    ctx.kind || (drive.size_bytes ? formatBytes(drive.size_bytes, { si: true }) : ''),
    run?.started ? t('bi.v_started', 'Started {when}', { when: formatDateTime(run.started) }) : '',
    run?.erase ? t('bi.v_erasing', 'you chose to include erasing') : '',
  ].filter(Boolean);
  const steps = run ? run.steps || [] : [];
  return html`<div class="dh-dhead rg-head">
    <button type="button" class="dh-back dh-hbtn dh-ibtn" data-bi-close aria-label="${t('dg.close', 'Close')}" data-i18n-aria-label="dg.close">${raw('<svg class="dh-hbtn-icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M15 18l-6-6 6-6"/></svg>')}</button>
    <div class="dh-dhead-text">
      <h2 id="bi-title" class="dh-ptitle" tabindex="-1">${t('bi.v_title', 'Full new-drive check: {name}', { name })}</h2>
      ${sub.length ? html`<p class="dh-sub">${sub.join(' · ')}</p>` : ''}
    </div>
    ${run ? html`<span class="dh-hint">${t('rg.step_count', 'Step {n} of {all}', { n: Math.min(steps.length, (run.step || 0) + 1), all: steps.length })}</span>` : ''}
    ${run && run.state === 'running' ? html`<button type="button" class="dh-hbtn" data-bi-act="stop">${t('bi.stop', 'Pause the check')}</button>` : ''}
    ${run && run.state === 'paused' ? html`<button type="button" class="dh-hbtn is-primary" data-bi-act="resume">${t('bi.resume', 'Resume')}</button>` : ''}
  </div>`;
}

/**
 * The stepper for a drive of GET /api/drives/check, in the Drive Health window. `ui`: {erase} (the
 * choice on step 0); `ctx`: {name, kind, reading() (the drive as Drive Health last read it), limits,
 * degrees (°C or °F, as the person chose)}.
 */
export function viewHtml(drive, ui = {}, ctx = {}) {
  if (!drive) return html`<p class="dh-hint">${t('bi.gone', 'That drive is not connected now.')}</p>`;
  const name = ctx.name || drive.model || drive.dev;
  const run = drive.burn_in;
  if (!run && (drive.check || !drive.free))
    return html`${headHtml(drive, null, name, ctx)}<p class="dh-hint">${drive.check ? t('bi.busy_plain', 'The plain read check runs on this drive now.') : t('bi.not_free', 'This drive is in use (in a pool, mounted or the system’s own), so it is not checked this way.')}</p>
      <div class="drive-guide-actions rg-nav"><span></span><button type="button" class="btn-pill-toggle" data-bi-close>${t('dg.close', 'Close')}</button></div>`;
  if (!run) {
    const steps = ui.erase ? STEPS_ERASE : STEPS_READ;
    const offer = drive.erase || {};
    const cert = (drive.certificates || [])[0];
    return html`${headHtml(drive, null, name, ctx)}
      <div class="rg-grid">
        ${railHtml(steps, 0, (step) => (step === 'choose' ? '' : stepWhat(step)), true)}
        <div class="rg-main">
          <section class="rg-step" aria-labelledby="bi-h">
            <p class="rg-eyebrow">${t('bi.v_before_start', 'Before you start')}</p>
            <h3 id="bi-h" tabindex="-1">${t('bi.v_choose', 'Choose how to check')}</h3>
            ${chooseHtml(drive, ui.erase)}
            ${cert ? certHtml(cert) : ''}
          </section>
          <div class="drive-guide-actions rg-nav">
            <button type="button" class="btn-pill-toggle" data-bi-close>${t('dg.close', 'Close')}</button>
            ${
              ui.erase && offer.ok
                ? html`<button type="button" class="btn-pill-toggle is-danger" data-bi-act="erase" data-confirm="${offer.confirm}" disabled>${t('bi.erase_go', 'Check and erase')}</button>`
                : html`<button type="button" class="btn-pill-toggle is-primary" data-bi-act="start">${t('bi.start', 'Check without erasing')}</button>`
            }
          </div>
        </div>
      </div>`;
  }
  const steps = run.steps || [];
  const step = steps[run.step] || steps[steps.length - 1];
  const paused = run.state === 'paused';
  const needsSerial = paused && run.erase && run.step <= steps.indexOf('verify');
  return html`${headHtml(drive, run, name, ctx)}
    <div class="rg-grid">
      <div class="bi-railcol">
        ${railHtml(steps, run.step || 0, (s, i) => railLine(run, s, i))}
        ${run.eta_secs ? html`<p class="rg-card bi-left"><strong>${t('bi.v_left', 'About {time} left in all', { time: formatUptime(run.eta_secs) })}</strong><br /><span class="dh-hint">${t('bi.v_guess', 'Times are a guess from this drive’s speed so far.')}</span></p>` : ''}
      </div>
      <div class="rg-main">
        <div class="rg-main-cols">
          <section class="rg-step" aria-labelledby="bi-h">
            <p class="rg-eyebrow">${t('rg.step_count', 'Step {n} of {all}', { n: (run.step || 0) + 1, all: steps.length })}</p>
            <h3 id="bi-h" tabindex="-1">${stepSaid(step)}</h3>
            <p>${stepWhat(step)}</p>
            ${paused ? html`<p class="bi-paused bi-warn" role="status">${t('bi.paused', 'Paused.')} ${whySaid(run.why, run.why_params || {})}</p>` : ''}
            ${needsSerial ? html`<label class="bi-confirm">${t('bi.resume_type', 'Erasing is still ahead. Type {confirm} again to go on.', { confirm: run.serial || run.model || '' })}<input type="text" id="bi-confirm" autocomplete="off" spellcheck="false" maxlength="128" /></label>` : ''}
            ${progressCard(run, step, ctx)}
          </section>
          ${sideHtml(run, name, ctx)}
        </div>
        ${countersHtml(run)}
        ${endsHtml(drive, run)}
        <div class="drive-guide-actions rg-nav">
          ${paused ? html`<span class="bi-discard"><button type="button" class="btn-pill-toggle" data-bi-act="discard">${t('bi.discard', 'Discard the check')}</button> <span class="dh-hint">${t('bi.v_discard', 'Forgets this check, so {name} can be used again.', { name })}</span></span>` : html`<span></span>`}
          <button type="button" class="btn-pill-toggle is-primary" data-bi-close>${paused ? t('dg.close', 'Close') : t('bi.v_close', 'Close, keep checking')}</button>
        </div>
      </div>
    </div>`;
}

/** Saves a certificate as a text file in the reader's language. */
export function saveCertificate(cert) {
  const blob = new Blob([certificateText(cert) + '\n'], { type: 'text/plain' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = `kiboto-drive-check-${cert.serial || cert.dev || 'drive'}.txt`;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

async function act(dlg, dev, drive, what) {
  const base = `/api/drives/${encodeURIComponent(dev)}/burn-in`;
  const typed = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#bi-confirm'))?.value.trim() || '';
  if (what === 'start') return api.post(base, {});
  if (what === 'erase') return api.post(`${base}/erase`, { confirm: typed });
  if (what === 'resume') return api.post(`${base}/resume`, { confirm: typed });
  if (what === 'stop') return api.post(`${base}/stop`, {});
  return api.post('/api/drives/burn-in/discard', { key: drive?.burn_in?.key || '' });
}

/** The Drive Health window the check fills, when it is open. */
function healthWindow() {
  const win = document.getElementById('drive-health-window');
  return win && !win.hidden && win.style.display !== 'none' && win.querySelector('.dh-body') ? win : null;
}

/**
 * Opens the full new-drive check for a drive: in the Drive Health window when it is open, as the
 * stepper (`opts`: {name, kind, reading(), limits} from Drive Health), else as a dialog. Returns its root.
 */
export async function openDriveCheck(dev, opts = {}) {
  document.getElementById('drive-burn-in-dialog')?.remove();
  const win = healthWindow();
  const dlg = /** @type {HTMLDialogElement} */ (document.createElement(win ? 'section' : 'dialog')); // a section has no showModal/close: checked below
  dlg.id = 'drive-burn-in-dialog';
  dlg.className = win ? 'rg-view bi-view' : 'drive-guide dt-dialog';
  dlg.setAttribute('aria-labelledby', 'bi-title');
  let timer = null;
  /** @type {any} */
  let drive = null;
  let loaded = false; // until the first answer the drive is unknown, not "not connected"
  const ui = { erase: false }; // the choice on step 0
  const close = () => {
    if (timer) clearTimeout(timer);
    if (typeof dlg.close === 'function' && dlg.open) dlg.close();
    dlg.remove();
    win?.classList.remove('dh-guiding');
  };
  const viewBody = () =>
    loaded ? viewHtml(drive, ui, opts) : html`<p class="dh-hint" role="status">${t('common.loading', 'Loading…')}</p>`;
  const draw = (error = '') => {
    const name = drive ? [drive.model, drive.serial].filter(Boolean).join(' · ') || dev : dev;
    const focused = /** @type {HTMLElement | null} */ (
      dlg.contains(document.activeElement) ? document.activeElement : null
    );
    const again = focused?.dataset.biAct
      ? `[data-bi-act="${focused.dataset.biAct}"]`
      : focused?.id
        ? `#${focused.id}`
        : '';
    dlg.innerHTML = win
      ? html`${viewBody()}<p class="fw-error" id="bi-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>`
      : html`<h2 id="bi-title" class="drive-guide-title">${t('bi.title', 'Full new-drive check')}</h2>
      <p class="drive-guide-who" translate="no">${name}</p>
      ${loaded ? bodyHtml(drive) : html`<p class="dh-hint" role="status">${t('common.loading', 'Loading…')}</p>`}
      <p class="fw-error" id="bi-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
      <div class="drive-guide-actions">
        <button type="button" class="btn-pill-toggle" data-bi-close>${t('dg.close', 'Close')}</button>
      </div>`;
    const go = /** @type {HTMLButtonElement | null} */ (dlg.querySelector('[data-bi-act="erase"]'));
    dlg.querySelector('#bi-confirm')?.addEventListener('input', (e) => {
      if (go) go.disabled = /** @type {HTMLInputElement} */ (e.target).value.trim() !== go.dataset.confirm;
    });
    if (again) /** @type {HTMLElement | null} */ (dlg.querySelector(again))?.focus();
    if (timer) clearTimeout(timer);
    timer = drive?.burn_in?.state === 'running' ? setTimeout(refresh, POLL_MS) : null;
  };
  const refresh = async (error = '') => {
    timer = null;
    if (!dlg.isConnected) return;
    try {
      const view = await api.get('/api/drives/check');
      drive = ((view && view.drives) || []).find((d) => d.dev === dev) || null;
      loaded = true;
      draw(error);
    } catch (e) {
      draw(e instanceof Error ? e.message : String(e));
    }
  };
  dlg.addEventListener('change', (e) => {
    const how = /** @type {HTMLInputElement} */ (e.target);
    if (how.name !== 'bi-how') return;
    ui.erase = how.value === 'erase';
    draw();
    /** @type {HTMLElement | null} */ (dlg.querySelector(ui.erase ? '#bi-confirm' : 'input[value="read"]'))?.focus();
  });
  dlg.addEventListener('click', async (e) => {
    const target = /** @type {HTMLElement} */ (e.target);
    if (target.closest('[data-bi-close]')) return close();
    const certId = target.closest('[data-bi-cert]')?.getAttribute('data-bi-cert');
    if (certId) {
      const cert = (drive?.certificates || []).find((c) => c.id === certId);
      if (cert) saveCertificate(cert);
      return undefined;
    }
    const what = target.closest('[data-bi-act]')?.getAttribute('data-bi-act');
    if (!what) return undefined;
    /** @type {HTMLButtonElement} */ (target.closest('button')).disabled = true;
    try {
      await act(dlg, dev, drive, what);
      await refresh();
    } catch (err) {
      if (/** @type {any} */ (err)?.error === 'cancelled') return refresh();
      await refresh(err instanceof Error ? err.message : String(err));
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
    await refresh();
    /** @type {HTMLElement | null} */ (dlg.querySelector('#bi-title'))?.focus();
    return dlg;
  }
  document.body.append(dlg);
  draw();
  if (typeof dlg.showModal === 'function') dlg.showModal();
  else dlg.setAttribute('open', '');
  await refresh();
  return dlg;
}
