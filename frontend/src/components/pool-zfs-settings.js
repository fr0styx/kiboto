/**
 * OpenZFS pool tuning (autotrim, autoexpand, compression, atime, recordsize) and SSD TRIM dialog.
 * Loaded on demand from any unlocked ZFS pool card in Storage.
 */
import { api } from '../api.js';
import { formatFixed } from '../format.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { showToast } from '../toast.js';

/** Localized summary of the pool's current SSD TRIM state. */
export function trimStatusLabel(data) {
  if (!data) return '';
  if (data.trim_running) {
    return typeof data.trim_percent === 'number'
      ? t('zp.trim_running_pct', 'TRIM in progress ({pct}% complete)', { pct: formatFixed(data.trim_percent, 1) })
      : t('zp.trim_running', 'TRIM in progress');
  }
  if (data.trim_state === 'trimmed') return t('zp.trim_done', 'Trimmed');
  if (data.trim_state === 'untrimmed') return t('zp.trim_untrimmed', 'Not trimmed yet');
  if (data.trim_state === 'unsupported') return t('zp.trim_unsupported', 'Not supported by these drives');
  return t('zp.trim_ready', 'Ready');
}

function showDialog(dlg) {
  document.body.appendChild(dlg);
  if (typeof dlg.showModal === 'function') dlg.showModal();
  else dlg.setAttribute('open', '');
}

function closeDialog(dlg) {
  if (typeof dlg.close === 'function' && dlg.open) dlg.close();
  dlg.remove();
}

/**
 * Opens the ZFS pool tuning & SSD TRIM dialog.
 * @param {string} poolId
 * @param {string} [poolName]
 * @param {() => void} [done]
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openZfsSettingsDialog(poolId, poolName = '', done = () => {}) {
  document.getElementById('pool-zfs-settings-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'pool-zfs-settings-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('aria-labelledby', 'zp-title');
  const label = poolName || poolId;
  const propsUrl = `/api/storage/pools/${encodeURIComponent(poolId)}/zfs-properties`;
  const trimUrl = `/api/storage/pools/${encodeURIComponent(poolId)}/trim`;

  const close = () => closeDialog(dlg);

  const draw = (data, error = '') => {
    const editable = Boolean(data?.editable);
    const dis = editable ? '' : 'disabled';
    const sel = (cur, val) => (cur === val ? 'selected' : '');

    const bodyHtml = data
      ? html`<form id="zp-form">
            <div class="cpool-box">
              <label class="cpool-xs-bold-muted" for="zp-autotrim">${t('zp.autotrim', 'Automatic SSD TRIM')}</label>
              <select id="zp-autotrim" class="tz-select-input cpool-xs-strong-box" ${dis}>
                <option value="on" ${sel(data.autotrim, 'on')}>${t('zp.on', 'On')}</option>
                <option value="off" ${sel(data.autotrim, 'off')}>${t('zp.off', 'Off')}</option>
              </select>
            </div>
            <div class="cpool-box">
              <label class="cpool-xs-bold-muted" for="zp-autoexpand">${t('zp.autoexpand', 'Auto-expand when drives are upgraded')}</label>
              <select id="zp-autoexpand" class="tz-select-input cpool-xs-strong-box" ${dis}>
                <option value="on" ${sel(data.autoexpand, 'on')}>${t('zp.on', 'On')}</option>
                <option value="off" ${sel(data.autoexpand, 'off')}>${t('zp.off', 'Off')}</option>
              </select>
            </div>
            <div class="cpool-box">
              <label class="cpool-xs-bold-muted" for="zp-compression">${t('zp.compression', 'Default compression (new writes)')}</label>
              <select id="zp-compression" class="tz-select-input cpool-xs-strong-box" ${dis}>
                <option value="zstd" ${sel(data.compression, 'zstd')}>${t('zp.comp_zstd', 'Zstandard (zstd, balanced)')}</option>
                <option value="lz4" ${sel(data.compression, 'lz4')}>${t('zp.comp_lz4', 'LZ4 (fastest)')}</option>
                <option value="off" ${sel(data.compression, 'off')}>${t('zp.off', 'Off')}</option>
              </select>
            </div>
            <div class="cpool-box">
              <label class="cpool-xs-bold-muted" for="zp-atime">${t('zp.atime', 'Record file access time (atime)')}</label>
              <select id="zp-atime" class="tz-select-input cpool-xs-strong-box" ${dis}>
                <option value="off" ${sel(data.atime, 'off')}>${t('zp.off_rec', 'Off (recommended)')}</option>
                <option value="on" ${sel(data.atime, 'on')}>${t('zp.on', 'On')}</option>
              </select>
            </div>
            <div class="cpool-box">
              <label class="cpool-xs-bold-muted" for="zp-recordsize">${t('zp.recordsize', 'Record size (block size for new files)')}</label>
              <select id="zp-recordsize" class="tz-select-input cpool-xs-strong-box" ${dis}>
                <option value="16K" ${sel(data.recordsize, '16K')}>16K</option>
                <option value="32K" ${sel(data.recordsize, '32K')}>32K</option>
                <option value="64K" ${sel(data.recordsize, '64K')}>64K</option>
                <option value="128K" ${sel(data.recordsize, '128K')}>${t('zp.rs_default', '128K (default)')}</option>
                <option value="1M" ${sel(data.recordsize, '1M')}>${t('zp.rs_media', '1M (large media files)')}</option>
              </select>
            </div>
            <div class="cpool-box">
              <p>
                <strong>${t('zp.trim_label', 'SSD TRIM status:')}</strong>
                <span id="zp-trim-status">${trimStatusLabel(data)}</span>
              </p>
              ${
                editable && data.trim_supported
                  ? html`<button type="button" class="btn-pill-toggle is-small" id="zp-trim-btn">
                      ${data.trim_running ? t('zp.trim_stop', 'Stop TRIM') : t('zp.trim_start', 'Trim SSDs now')}
                    </button>`
                  : ''
              }
            </div>
            ${
              !editable
                ? html`<p class="dr-intro">${t('zp.readonly_note', 'ZFS pool properties are read-only on this pool or edition.')}</p>`
                : ''
            }
            <p class="fw-error" id="zp-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
            <div class="drive-guide-actions">
              ${
                editable
                  ? html`<button type="submit" class="btn-pill-toggle is-primary" id="zp-save">
                      ${t('zp.save', 'Save settings')}
                    </button>`
                  : ''
              }
              <button type="button" class="btn-pill-toggle" data-zp-close>${t('dg.close', 'Close')}</button>
            </div>
          </form>`
      : html`<p class="fw-error" id="zp-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-primary" data-zp-close>${t('dg.close', 'Close')}</button>
          </div>`;

    dlg.innerHTML = html`<h2 id="zp-title" class="drive-guide-title">
        ${t('zp.title', 'ZFS tuning for {pool}', { pool: label })}
      </h2>
      <p class="dr-intro">
        ${t('zp.intro', 'Adjust OpenZFS pool defaults for new data and run on-demand SSD TRIM.')}
      </p>
      ${bodyHtml}`;

    dlg.querySelector('[data-zp-close]')?.addEventListener('click', close);

    dlg.querySelector('#zp-form')?.addEventListener('submit', async (e) => {
      e.preventDefault();
      const errEl = /** @type {HTMLElement | null} */ (dlg.querySelector('#zp-error'));
      const saveBtn = /** @type {HTMLButtonElement | null} */ (dlg.querySelector('#zp-save'));
      if (errEl) errEl.hidden = true;
      if (saveBtn) saveBtn.disabled = true;
      const body = {
        autotrim: /** @type {HTMLSelectElement | null} */ (dlg.querySelector('#zp-autotrim'))?.value || '',
        autoexpand: /** @type {HTMLSelectElement | null} */ (dlg.querySelector('#zp-autoexpand'))?.value || '',
        compression: /** @type {HTMLSelectElement | null} */ (dlg.querySelector('#zp-compression'))?.value || '',
        atime: /** @type {HTMLSelectElement | null} */ (dlg.querySelector('#zp-atime'))?.value || '',
        recordsize: /** @type {HTMLSelectElement | null} */ (dlg.querySelector('#zp-recordsize'))?.value || '',
      };
      try {
        const updated = await api.put(propsUrl, body);
        showToast(t('zp.saved_toast', 'ZFS settings updated for “{pool}”.', { pool: label }), 'success');
        done();
        draw(updated);
      } catch (err) {
        if (errEl) {
          errEl.textContent = err instanceof Error ? err.message : String(err);
          errEl.hidden = false;
        }
        if (saveBtn) saveBtn.disabled = false;
      }
    });

    dlg.querySelector('#zp-trim-btn')?.addEventListener('click', async () => {
      const action = data?.trim_running ? 'cancel' : 'start';
      const errEl = /** @type {HTMLElement | null} */ (dlg.querySelector('#zp-error'));
      const trimBtn = /** @type {HTMLButtonElement | null} */ (dlg.querySelector('#zp-trim-btn'));
      if (errEl) errEl.hidden = true;
      if (trimBtn) trimBtn.disabled = true;
      try {
        const updated = await api.post(trimUrl, { action });
        showToast(
          action === 'start'
            ? t('zp.trim_started_toast', 'SSD TRIM started on “{pool}”.', { pool: label })
            : t('zp.trim_stopped_toast', 'SSD TRIM stopped on “{pool}”.', { pool: label }),
          'info'
        );
        draw(updated);
      } catch (err) {
        if (errEl) {
          errEl.textContent = err instanceof Error ? err.message : String(err);
          errEl.hidden = false;
        }
        if (trimBtn) trimBtn.disabled = false;
      }
    });
  };

  dlg.addEventListener('cancel', (e) => {
    e.preventDefault();
    close();
  });

  showDialog(dlg);
  try {
    draw(await api.get(propsUrl));
  } catch (e) {
    draw(null, e instanceof Error ? e.message : String(e));
  }
  return dlg;
}
