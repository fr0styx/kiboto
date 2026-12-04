/**
 * Drive Health: "Replace this drive", step by step, for a drive whose verdict says it should go (or
 * whenever someone asks). Which bay it is in (and its light), which pool it belongs to and what the
 * pool's copies mean for the files right now, whether an empty drive is there to take its place,
 * then the steps for this kind of storage, and how to tell it worked. The steps are the ones Kiboto
 * already has: the pool's own "Replace a drive" where Kiboto runs the pools (drive-replace.js), the
 * other system's steps beside Unraid or TrueNAS (drive-guide.js). Loaded on demand
 * (window.openDriveReplace, set in direct-loaders.js).
 */
import '../styles/drive-tools-lazy.css';
import { api } from '../api.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { formatBytes } from '../format.js';
import { editionLine } from '../edition-line.js';
import { guideSteps } from './drive-guide.js';
import { progressText } from './drive-replace.js';
import { spareSaid, statusSaid } from './drive-spare-words.js';

const POLL_MS = 5000;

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

function afterHtml(guide) {
  const copied = statusSaid(guide.copy_offer);
  if (copied) return html`<p aria-live="polite">${copied}</p>`;
  const running = progressText(guide.progress);
  if (running) return html`<p aria-live="polite">${running}</p>`;
  return html`<p>
    ${t(
      'rg.after',
      'When the rebuild has finished, the pool shows as healthy again. Run a short self-test on the new drive in Drive Health, and keep the old drive until then.'
    )}
  </p>`;
}

/** The guide's body for an answer of GET /api/drives/{dev}/replace-guide. */
export function bodyHtml(guide) {
  const place = placeSaid(guide.bay);
  const urgent = urgencySaid(guide.verdict);
  return html`${urgent ? html`<p class="bi-warn" role="note">${urgent}</p>` : ''}
    <section class="rg-step">
      <h3>${t('rg.h_which', '1. Which drive')}</h3>
      <p>
        <span translate="no">${[guide.model, guide.serial].filter(Boolean).join(' · ') || guide.dev}</span>,
        ${sizeOf(guide.size_bytes)}${place ? html`, ${place}` : ''}
      </p>
      ${
        place
          ? ''
          : html`<p class="dh-hint">${t('rg.no_bay', 'Kiboto does not know its bay. Set it in “Which drive is in which bay”, or match the serial number on its label.')}</p>`
      }
      ${guide.system ? html`<p class="bi-warn">${t('rg.system', 'This is the system’s own drive. Replacing it means installing Kiboto again; your settings copy brings the rest back.')}</p>` : ''}
      <div class="drive-guide-actions">
        <button type="button" class="btn-pill-toggle" data-rg-locate>${t('rg.locate', 'Light its bay')}</button>
      </div>
    </section>
    <section class="rg-step">
      <h3>${t('rg.h_pool', '2. Your files')}</h3>
      ${guide.pool ? html`<p translate="no">${guide.pool.name}</p>` : ''}
      <p>${redundancySaid(guide)}</p>
    </section>
    <section class="rg-step">
      <h3>${t('rg.h_spare', '3. The new drive')}</h3>
      ${spareHtml(guide)}
      ${
        guide.used_drives
          ? html`<p class="dh-hint">${t('rg.used', '{n, plural, one {# drive holds something that nothing uses: Replace a drive can erase it first.} other {# drives hold something that nothing uses: Replace a drive can erase one first.}}', { n: guide.used_drives })}</p>`
          : ''
      }
    </section>
    <section class="rg-step">
      <h3>${t('rg.h_steps', '4. Replace it')}</h3>
      ${stepsHtml(guide)}
    </section>
    <section class="rg-step">
      <h3>${t('rg.h_after', '5. Check that it worked')}</h3>
      ${afterHtml(guide)}
    </section>`;
}

async function locate(dev, button) {
  const { triggerLocateDisk } = await import('./chassis-visualizer.js');
  await triggerLocateDisk(dev, button);
}

/** Opens the replacement guide for a drive. Returns the dialog. */
export async function openReplaceGuide(dev) {
  document.getElementById('drive-replace-guide-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'drive-replace-guide-dialog';
  dlg.className = 'drive-guide dt-dialog';
  dlg.setAttribute('aria-labelledby', 'rg-title');
  let timer = null;
  /** @type {any} */
  let guide = null;
  const close = () => {
    if (timer) clearTimeout(timer);
    if (typeof dlg.close === 'function' && dlg.open) dlg.close();
    dlg.remove();
  };
  const draw = (error = '') => {
    dlg.innerHTML = html`<h2 id="rg-title" class="drive-guide-title">${t('rg.title', 'Replace this drive')}</h2>
      ${guide ? bodyHtml(guide) : ''}
      <p class="fw-error" id="rg-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
      <div class="drive-guide-actions">
        <button type="button" class="btn-pill-toggle" data-rg-close>${t('dg.close', 'Close')}</button>
      </div>`;
    if (timer) clearTimeout(timer);
    const copying = guide?.copy_offer?.copy?.state === 'running';
    timer = guide && (progressText(guide.progress) || copying) ? setTimeout(refresh, POLL_MS) : null;
  };
  const refresh = async () => {
    timer = null;
    if (!dlg.isConnected) return;
    try {
      guide = await api.get(`/api/drives/${encodeURIComponent(dev)}/replace-guide`);
      draw();
    } catch (e) {
      draw(e instanceof Error ? e.message : String(e));
    }
  };
  dlg.addEventListener('click', async (e) => {
    const target = /** @type {HTMLElement} */ (e.target);
    if (target.closest('[data-rg-close]')) return close();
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
  document.body.append(dlg);
  draw();
  if (typeof dlg.showModal === 'function') dlg.showModal();
  else dlg.setAttribute('open', '');
  await refresh();
  return dlg;
}
