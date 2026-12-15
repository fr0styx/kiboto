/**
 * Drive Health: "Copy to the spare now" (ADR 0018). For a failing drive of a pool that keeps a
 * second copy, with an empty drive in the machine: the button beside the reason, then a dialog with
 * the pool and what its copies mean now, both drives (model, serial, bay, and a light for each bay),
 * the time it takes and the server's confirmation. While the copy runs, and once it has ended, the
 * drive's page says so. Also the setting that lets Kiboto start such a copy by itself (Drive Health
 * settings; an administrator's, off by default). Loaded on demand from drive-health.js and the
 * replacement guide.
 */
import { api } from '../api.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { formatBytes } from '../format.js';
import { showToast } from '../toast.js';
import { reasonText } from './drive-health-summary.js';
import { summaryText } from './drive-health-report.js';
import { placeSaid, redundancySaid } from './drive-replace-guide.js';
import { durationSaid, spareSaid, statusSaid, whyNotSaid } from './drive-spare-words.js';

export const offerUrl = (dev) => `/api/drives/${encodeURIComponent(dev)}/copy-to-spare`;
export const START_URL = '/api/drives/copy-to-spare';
export const SETTINGS_URL = '/api/drives/spare-copy/settings';
const POLL_MS = 15000;

const who = (d) => [d.model, d.serial].filter(Boolean).join(' · ') || d.dev;
const sizeOf = (bytes) => formatBytes(bytes || 0, { si: true });

/** Why the drive should be copied, in one line: the score's first reason (a trend, when Drive Health
 * found one), else the verdict's own summary. */
export function reasonSaid(offer, health) {
  const first = (health?.score_reasons || [])[0];
  return (first && reasonText(first)) || summaryText(offer.reason || {}) || '';
}

/** The part of the drive's page: a copy that runs or ended, the offer, or why it is not offered. */
export function offerHtml(offer, health = null) {
  const status = statusSaid(offer);
  if (status) return html`<p class="dh-note" aria-live="polite">${status}</p>`;
  if (offer.offered)
    return html`<div class="dh-note">
      <p>${[reasonSaid(offer, health), spareSaid(offer.spares[0])].filter(Boolean).join(' ')}</p>
      <button type="button" class="btn-pill-toggle is-primary is-small" data-spc-open>
        ${t('spc.button', 'Copy to the spare now')}
      </button>
    </div>`;
  const why = whyNotSaid(offer);
  return why ? html`<p class="dh-hint">${why}</p>` : '';
}

function driveHtml(d, title, extra = '') {
  const place = placeSaid(d.bay);
  return html`<section class="rg-step">
    <h3>${title}</h3>
    <p><span translate="no">${who(d)}</span>, ${sizeOf(d.size_bytes)}${place ? html`, ${place}` : ''}</p>
    ${extra}
    <div class="drive-guide-actions">
      <button type="button" class="btn-pill-toggle is-small" data-spc-locate="${d.dev}">${t('rg.locate', 'Light its bay')}</button>
    </div>
  </section>`;
}

function spareChoices(offer, chosen) {
  if (offer.spares.length < 2) return html`<p>${spareSaid(offer.spares[0])}</p>`;
  return html`<fieldset class="dr-set">
    <legend>${t('spc.d_choose', 'Which spare')}</legend>
    ${offer.spares.map(
      (s) =>
        html`<label class="dr-choice"
          ><input type="radio" name="spc-spare" value="${s.serial}" ${s.serial === chosen.serial ? 'checked' : ''} />
          <span translate="no">${who(s)}</span> ${sizeOf(s.size_bytes)}
          <span class="dr-who">${s.checked ? t('spc.d_checked', 'checked') : t('spc.d_not_checked', 'not checked')}</span></label
        >`
    )}
  </fieldset>`;
}

/** The dialog's body: the pool, both drives, the time, and what to keep in mind. */
export function dialogHtml(offer, chosen, anyway = false, error = '') {
  const unchecked = chosen && !chosen.checked;
  const waiting = unchecked && !anyway;
  return html`<h2 id="spc-title" class="drive-guide-title">${t('spc.d_title', 'Copy to the spare')}</h2>
    <section class="rg-step">
      <h3 translate="no">${offer.pool?.name || ''}</h3>
      <p>${redundancySaid(offer)}</p>
      <p>${t('spc.d_how', 'The pool copies the failing drive onto the spare while it still reads, and keeps every copy the whole time.')}</p>
    </section>
    ${driveHtml(offer, t('spc.d_failing', 'The failing drive'))}
    ${driveHtml(chosen, t('spc.d_spare', 'The spare'), spareChoices(offer, chosen))}
    ${
      unchecked
        ? html`<p class="bi-warn" role="note">
              ${t('spc.d_unchecked', 'This drive has not passed the full new-drive check. A drive that fails early usually fails in its first days: if you can, check it first (it takes a day or more).')}
            </p>
            <label class="dr-choice"><input type="checkbox" data-spc-anyway ${anyway ? 'checked' : ''} /> ${t('spc.d_anyway', 'Use it anyway')}</label>`
        : ''
    }
    <p>${t('spc.d_time', 'It takes {time}. The pool stays in use meanwhile, a little slower.', { time: durationSaid(offer.estimate_secs) })}</p>
    <p>${t('spc.d_keep_on', 'Keep the server on until it has finished. The failing drive stays in until then; Kiboto tells you when to take it out.')}</p>
    <p class="dh-hint">${t('spc.d_backup', 'The copy reads every used part of the failing drive. Make sure your backup is up to date first.')}</p>
    <p class="fw-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
    <div class="drive-guide-actions">
      <button type="button" class="btn-pill-toggle is-primary" data-spc-go title="${waiting ? t('spc.d_go_wait', 'Tick “Use it anyway” first') : ''}" ${waiting ? 'disabled' : ''}>
        ${t('spc.d_go', 'Copy now')}
      </button>
      <button type="button" class="btn-pill-toggle" data-spc-close>${t('dg.close', 'Close')}</button>
    </div>`;
}

async function locate(dev, button) {
  const { triggerLocateDisk } = await import('./chassis-visualizer.js');
  await triggerLocateDisk(dev, button);
}

/** Opens the dialog for an offer; `done` runs after the copy started. Returns the dialog. */
export function openSpareDialog(offer, done = () => {}) {
  document.getElementById('drive-spare-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'drive-spare-dialog';
  dlg.className = 'drive-guide dt-dialog';
  dlg.setAttribute('aria-labelledby', 'spc-title');
  let chosen = offer.spares[0];
  let anyway = false;
  const draw = (error = '') => {
    dlg.innerHTML = dialogHtml(offer, chosen, anyway, error);
  };
  const close = () => {
    if (typeof dlg.close === 'function' && dlg.open) dlg.close();
    dlg.remove();
  };
  async function go(button) {
    button.disabled = true;
    try {
      await api.post(START_URL, {
        pool_id: offer.pool.id,
        failing: offer.serial,
        spare: chosen.serial,
        unchecked: !chosen.checked && anyway,
      });
      close();
      done();
    } catch (e) {
      if (/** @type {any} */ (e)?.error === 'cancelled') return void (button.disabled = false);
      draw(e instanceof Error ? e.message : String(e));
    }
  }
  dlg.addEventListener('click', (e) => {
    const target = /** @type {HTMLElement} */ (e.target);
    const button = /** @type {HTMLButtonElement | null} */ (target.closest('button'));
    if (target.closest('[data-spc-close]')) return close();
    const dev = target.closest('[data-spc-locate]')?.getAttribute('data-spc-locate');
    if (dev) return void locate(dev, button);
    if (button && target.closest('[data-spc-go]')) return void go(button);
    return undefined;
  });
  dlg.addEventListener('change', (e) => {
    const input = /** @type {HTMLInputElement} */ (e.target);
    if (input.name === 'spc-spare') {
      chosen = offer.spares.find((s) => s.serial === input.value) || chosen;
      anyway = false;
    } else if (input.hasAttribute('data-spc-anyway')) anyway = input.checked;
    draw();
  });
  dlg.addEventListener('cancel', (e) => {
    e.preventDefault();
    close();
  });
  document.body.append(dlg);
  draw();
  if (typeof dlg.showModal === 'function') dlg.showModal();
  else dlg.setAttribute('open', '');
  return dlg;
}

/** Reads the offer for a drive into `host` (hidden when there is nothing to say); follows a copy
 * that runs. `health` is the drive's reading (for its first reason). */
export async function mountSpare(host, dev, health = null) {
  if (!host) return null;
  const offer = await api.get(offerUrl(dev)).catch(() => null);
  if (!host.isConnected) return offer;
  const body = offer ? String(offerHtml(offer, health)) : '';
  host.hidden = !body;
  host.innerHTML = body;
  host
    .querySelector('[data-spc-open]')
    ?.addEventListener('click', () => openSpareDialog(offer, () => mountSpare(host, dev, health)));
  if (offer?.copy?.state === 'running') setTimeout(() => host.isConnected && mountSpare(host, dev, health), POLL_MS);
  return offer;
}

/** The spare from GET /api/drives/check: {ready} a drive in no pool that passed the full new-drive
 *  check, else {free} an empty one to check (its dev, or ''); null when the server does not say. */
export function spareOf(view) {
  if (!view || !Array.isArray(view.drives)) return null;
  const free = view.drives.filter((d) => d.free);
  const ready = free.find((d) => (d.certificates || []).some((c) => c && c.result === 'ready'));
  return ready ? { ready } : { free: (free[0] && free[0].dev) || '' };
}

/** "No spare yet" and "Check a new drive…" (for those who may start the check), or the spare that is ready. */
export function spareStatusHtml(spare, canCheck) {
  if (!spare) return '';
  if (spare.ready) {
    const d = spare.ready;
    const name = [d.model, d.serial ? `…${String(d.serial).slice(-4)}` : '', d.size_bytes ? sizeOf(d.size_bytes) : '']
      .filter(Boolean)
      .join(' · ');
    return html`<p class="dh-spare-state">${t('spc.st_ready', 'Spare ready: {drive}', { drive: name || d.dev })}</p>`;
  }
  const why = spare.free ? '' : t('spc.st_none_in', 'Put a new drive in first.');
  return html`<p class="dh-spare-state"><span>${t('spc.st_none', 'No spare yet')}</span>
    ${
      canCheck
        ? html`<button type="button" class="btn-pill-toggle" data-spc-check="${spare.free}" title="${why}" ${spare.free ? '' : 'disabled'}>${t('spc.st_check', 'Check a new drive…')}</button>`
        : ''
    }</p>`;
}

/** The setting, as Drive Health settings show it, with the spare it would use. */
export function autoHtml(cfg, spare = null, canCheck = false) {
  return html`<label class="dr-choice"
      ><input type="checkbox" data-spc-auto ${cfg.auto ? 'checked' : ''} ${cfg.may_change ? '' : 'disabled'} />
      ${t('spc.auto_label', 'Copy to a checked spare by itself when a drive needs attention now')}</label
    >
    <p class="dh-hint">
      ${t('spc.auto_hint', 'Off unless you turn it on. Only a spare that passed the full new-drive check is used, and you get a notification when a copy starts.')}
      ${cfg.may_change ? '' : t('spc.auto_admin', 'Only an administrator can change this.')}
    </p>
    ${spareStatusHtml(spare, canCheck)}`;
}

/** Reads the setting into `host`, with the spare it would use (records only: no drive is read);
 *  `canCheck`: whether "Check a new drive…" may start the new-drive check. A server without the
 *  setting leaves `host` hidden. */
export async function mountAutoSetting(host, canCheck = false) {
  if (!host) return;
  const cfg = await api.get(SETTINGS_URL).catch(() => null);
  if (!cfg || typeof cfg.auto !== 'boolean') return void (host.hidden = true);
  const spare = spareOf(await api.get('/api/drives/check').catch(() => null));
  host.hidden = false;
  host.innerHTML = autoHtml(cfg, spare, canCheck);
  host.querySelector('[data-spc-check]')?.addEventListener('click', (e) => {
    const dev = /** @type {HTMLElement} */ (e.currentTarget).dataset.spcCheck;
    if (dev) import('./drive-burn-in.js').then((m) => m.openDriveCheck(dev));
  });
  const box = /** @type {HTMLInputElement | null} */ (host.querySelector('[data-spc-auto]'));
  box?.addEventListener('change', async () => {
    const want = box.checked;
    try {
      const saved = await api.put(SETTINGS_URL, { auto: want });
      box.checked = Boolean(saved.auto);
    } catch (e) {
      box.checked = !want;
      if (/** @type {any} */ (e)?.error !== 'cancelled')
        showToast(t('dh.ack_failed', 'Could not change that: {error}', { error: e?.message || '' }), 'error');
    }
  });
}
