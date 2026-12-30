/**
 * Btrfs pool maintenance dialog (space allocation breakdown, per-device I/O & corruption error
 * counters, and safe filtered or full background balance with live progress and cancel).
 * Loaded on demand from any Btrfs pool card in Storage.
 */
import { api } from '../api.js';
import { formatBytes, formatFixed } from '../format.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { showToast } from '../toast.js';

const POLL_MS = 5000;

/** Returns the payload for a balance mode radio choice ('50', '25', or 'full'). */
export function balancePayloadForMode(mode) {
  if (mode === 'full') return { dusage: 100, musage: 100, full: true };
  if (mode === '25') return { dusage: 25, musage: 25, full: false };
  return { dusage: 50, musage: 50, full: false };
}

/** Localized balance progress sentence, or '' when no balance is running. */
export function balanceProgressText(bal) {
  if (!bal || !bal.running) return '';
  return typeof bal.percent === 'number'
    ? t('bm.running_pct', 'Balance in progress: {pct}% complete. The pool stays in use.', {
        pct: formatFixed(bal.percent, 1),
      })
    : t('bm.running', 'Balance in progress. The pool stays in use.');
}

function showDialog(dlg) {
  document.body.appendChild(dlg);
  if (typeof dlg.showModal === 'function') dlg.showModal();
  else dlg.setAttribute('open', '');
}

/**
 * Opens the Btrfs maintenance dialog for a Btrfs pool.
 * @param {string} poolId
 * @param {string} [poolName]
 * @param {() => void} [done]
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openBtrfsMaintenanceDialog(poolId, poolName = '', done = () => {}) {
  document.getElementById('pool-btrfs-maint-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'pool-btrfs-maint-dialog';
  dlg.className = 'drive-guide kb-dialog';
  dlg.setAttribute('aria-labelledby', 'bm-title');
  const label = poolName || poolId;
  const statusUrl = `/api/storage/pools/${encodeURIComponent(poolId)}/btrfs-maintenance`;
  const startUrl = `/api/storage/pools/${encodeURIComponent(poolId)}/btrfs-balance`;
  const cancelUrl = `/api/storage/pools/${encodeURIComponent(poolId)}/btrfs-balance/cancel`;
  let timer = null;

  const close = () => {
    if (timer) clearTimeout(timer);
    if (typeof dlg.close === 'function' && dlg.open) dlg.close();
    dlg.remove();
  };

  const draw = (data, error = '') => {
    if (timer) {
      clearTimeout(timer);
      timer = null;
    }
    const editable = Boolean(data?.editable);
    const runningText = balanceProgressText(data?.balance);

    const chunkRows = (data?.chunks || []).map(
      (c) =>
        html`<p>
          <strong>${c.kind} (${c.profile}):</strong>
          ${formatBytes(c.used_bytes)} / ${formatBytes(c.size_bytes)} (${formatFixed(c.used_pct, 1)}%)
        </p>`
    );

    const devRows = (data?.devices || []).map(
      (d) =>
        html`<p>
          <span translate="no">${d.device}</span>:
          ${
            d.total_errs > 0
              ? t('bm.dev_errs', '{count} I/O or corruption errors', { count: d.total_errs })
              : t('bm.dev_ok', '0 errors')
          }
        </p>`
    );

    const bodyHtml = data
      ? html`<div class="cpool-box">
            <p>
              <strong>${t('bm.unallocated', 'Unallocated space:')}</strong>
              ${formatBytes(data.unallocated_bytes)} (${formatFixed(data.unallocated_pct, 1)}%)
            </p>
            ${
              data.balance_recommended
                ? html`<p class="dr-why">
                    ${t(
                      'bm.balance_rec',
                      'Unallocated space is getting low while allocated chunks have free room. Running a filtered balance is recommended to prevent out-of-space errors.'
                    )}
                  </p>`
                : ''
            }
            ${chunkRows}
          </div>
          <section class="dr-set">
            <h3 class="dr-set-title">${t('bm.device_errors', 'Device I/O & corruption counters')}</h3>
            ${
              devRows.length
                ? devRows
                : html`<p class="dr-none">${t('bm.no_devices', 'No Btrfs device counters reported.')}</p>`
            }
          </section>
          ${
            runningText
              ? html`<p class="dr-progress" id="bm-progress" aria-live="polite">${runningText}</p>`
              : editable
                ? html`<section class="dr-set">
                    <h3 class="dr-set-title">${t('bm.balance_legend', 'Background balance')}</h3>
                    <label class="pg-choice">
                      <input type="radio" name="bm-mode" value="50" checked />
                      <span>${t('bm.mode_50', 'Quick filtered balance (chunks under 50% full, recommended)')}</span>
                    </label>
                    <label class="pg-choice">
                      <input type="radio" name="bm-mode" value="25" />
                      <span>${t('bm.mode_25', 'Light filtered balance (chunks under 25% full)')}</span>
                    </label>
                    <label class="pg-choice">
                      <input type="radio" name="bm-mode" value="full" />
                      <span>${t('bm.mode_full', 'Full balance (rewrites every chunk, slowest)')}</span>
                    </label>
                  </section>`
                : html`<p class="dr-intro">${t('bm.readonly_note', 'Btrfs balance controls are available on Kiboto OS and managed Linux hosts.')}</p>`
          }`
      : '';

    dlg.innerHTML = html`<header class="kb-dialog-head">
        <div class="kb-dialog-titles">
          <h2 id="bm-title" class="drive-guide-title kb-dialog-title">
            ${t('bm.title', 'Btrfs maintenance for {pool}', { pool: label })}
          </h2>
        </div>
        <button type="button" class="kb-dialog-close" data-bm-close aria-label="${t('common.close', 'Close')}">×</button>
      </header>
      <div class="kb-dialog-body">
        <p class="dr-intro">
          ${t(
            'bm.intro',
            'Inspect Btrfs chunk allocation and per-drive I/O error counters, or run a filtered balance to reclaim unallocated space.'
          )}
        </p>
        ${bodyHtml}
        <p class="fw-error" id="bm-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
      </div>
      <footer class="kb-dialog-foot drive-guide-actions">
        <button type="button" class="btn-pill-toggle is-small" data-bm-close>${t('dg.close', 'Close')}</button>
        ${
          editable && runningText
            ? html`<button type="button" class="btn-pill-toggle is-danger is-small" id="bm-cancel-btn">
                ${t('bm.cancel_btn', 'Cancel balance')}
              </button>`
            : editable && data
              ? html`<button type="button" class="btn-pill-toggle is-primary is-small" id="bm-start-btn">
                  ${t('bm.start_btn', 'Start balance')}
                </button>`
              : ''
        }
      </footer>`;

    dlg.querySelectorAll('[data-bm-close]').forEach((b) => b.addEventListener('click', close));

    dlg.querySelector('#bm-start-btn')?.addEventListener('click', async () => {
      const mode =
        /** @type {HTMLInputElement | null} */ (dlg.querySelector('input[name="bm-mode"]:checked'))?.value || '50';
      const btn = /** @type {HTMLButtonElement | null} */ (dlg.querySelector('#bm-start-btn'));
      const errEl = /** @type {HTMLElement | null} */ (dlg.querySelector('#bm-error'));
      if (errEl) errEl.hidden = true;
      if (btn) btn.disabled = true;
      try {
        const updated = await api.post(startUrl, balancePayloadForMode(mode), { confirmed: true });
        showToast(t('bm.started_toast', 'Btrfs balance started on “{pool}”.', { pool: label }), 'info');
        done();
        draw(updated);
      } catch (e) {
        if (/** @type {any} */ (e)?.error === 'cancelled') {
          if (btn) btn.disabled = false;
          return;
        }
        if (errEl) {
          errEl.textContent = e instanceof Error ? e.message : String(e);
          errEl.hidden = false;
        }
        if (btn) btn.disabled = false;
      }
    });

    dlg.querySelector('#bm-cancel-btn')?.addEventListener('click', async () => {
      const btn = /** @type {HTMLButtonElement | null} */ (dlg.querySelector('#bm-cancel-btn'));
      const errEl = /** @type {HTMLElement | null} */ (dlg.querySelector('#bm-error'));
      if (errEl) errEl.hidden = true;
      if (btn) btn.disabled = true;
      try {
        const updated = await api.post(cancelUrl, {});
        showToast(t('bm.cancelled_toast', 'Btrfs balance cancelled on “{pool}”.', { pool: label }), 'info');
        done();
        draw(updated);
      } catch (e) {
        if (errEl) {
          errEl.textContent = e instanceof Error ? e.message : String(e);
          errEl.hidden = false;
        }
        if (btn) btn.disabled = false;
      }
    });

    if (runningText) timer = setTimeout(refresh, POLL_MS);
  };

  const refresh = async () => {
    timer = null;
    if (!dlg.isConnected) return;
    try {
      draw(await api.get(statusUrl));
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  dlg.addEventListener('cancel', (e) => {
    e.preventDefault();
    close();
  });

  showDialog(dlg);
  await refresh();
  return dlg;
}
