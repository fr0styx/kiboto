/**
 * Drive Health: the full new-drive check (burn-in) for a drive that is in no pool. The drive's own
 * counters, its long self-test, a read of every part, on Kiboto OS and only when chosen a write
 * pass that erases it, a second long self-test, the counters again; then "Ready to use" or
 * "Return it" and a certificate kept in the drive's history. Runs on the server: the window can
 * close. Loaded on demand (window.openDriveCheck, set in direct-loaders.js).
 */
import '../styles/drive-tools-lazy.css';
import { api } from '../api.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { formatBytes, formatDateTime, formatUptime } from '../format.js';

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

/** Opens the full new-drive check for a drive. Returns the dialog. */
export async function openDriveCheck(dev) {
  document.getElementById('drive-burn-in-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'drive-burn-in-dialog';
  dlg.className = 'drive-guide dt-dialog';
  dlg.setAttribute('aria-labelledby', 'bi-title');
  let timer = null;
  /** @type {any} */
  let drive = null;
  let loaded = false; // until the first answer the drive is unknown, not "not connected"
  const close = () => {
    if (timer) clearTimeout(timer);
    if (typeof dlg.close === 'function' && dlg.open) dlg.close();
    dlg.remove();
  };
  const draw = (error = '') => {
    const name = drive ? [drive.model, drive.serial].filter(Boolean).join(' · ') || dev : dev;
    dlg.innerHTML = html`<h2 id="bi-title" class="drive-guide-title">${t('bi.title', 'Full new-drive check')}</h2>
      <p class="drive-guide-who" translate="no">${name}</p>
      ${loaded ? bodyHtml(drive) : html`<p class="dh-hint" role="status">${t('common.loading', 'Loading…')}</p>`}
      <p class="fw-error" id="bi-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
      <div class="drive-guide-actions">
        <button type="button" class="btn-pill-toggle" data-bi-close>${t('dg.close', 'Close')}</button>
      </div>`;
    dlg.querySelector('[data-bi-close]')?.addEventListener('click', close);
    const go = /** @type {HTMLButtonElement | null} */ (dlg.querySelector('[data-bi-act="erase"]'));
    dlg.querySelector('#bi-confirm')?.addEventListener('input', (e) => {
      if (go) go.disabled = /** @type {HTMLInputElement} */ (e.target).value.trim() !== go.dataset.confirm;
    });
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
  dlg.addEventListener('click', async (e) => {
    const target = /** @type {HTMLElement} */ (e.target);
    const certId = target.closest('[data-bi-cert]')?.getAttribute('data-bi-cert');
    if (certId) {
      const cert = (drive?.certificates || []).find((c) => c.id === certId);
      if (cert) saveCertificate(cert);
      return;
    }
    const what = target.closest('[data-bi-act]')?.getAttribute('data-bi-act');
    if (!what) return;
    /** @type {HTMLButtonElement} */ (target.closest('button')).disabled = true;
    try {
      await act(dlg, dev, drive, what);
      await refresh();
    } catch (err) {
      if (/** @type {any} */ (err)?.error === 'cancelled') return refresh();
      await refresh(err instanceof Error ? err.message : String(err));
    }
  });
  dlg.addEventListener('cancel', (e) => {
    e.preventDefault();
    close();
  });
  document.body.append(dlg);
  draw();
  if (typeof dlg.showModal === 'function') dlg.showModal();
  else dlg.setAttribute('open', '');
  await refresh();
  return dlg;
}
