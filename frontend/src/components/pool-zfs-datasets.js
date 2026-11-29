/**
 * OpenZFS dataset space breakdown (data vs. snapshots, compression ratio) and per-dataset quota editor.
 * Loaded on demand from any unlocked ZFS pool card in Storage.
 */
import { api } from '../api.js';
import { formatBytes, formatFixed } from '../format.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { showToast } from '../toast.js';

const GIB = 1024 ** 3;
const MIN_QUOTA_GIB = 0.1;

/** Formats a byte quota into a GiB input string ('' when unlimited). */
export function quotaGibInput(quotaBytes) {
  if (!quotaBytes || quotaBytes <= 0) return '';
  const gib = quotaBytes / GIB;
  return Number.isInteger(gib) ? String(gib) : String(Math.round(gib * 10) / 10);
}

/** Parses a GiB input string into integer bytes (0 = unlimited, null = invalid). */
export function parseQuotaGib(raw) {
  const text = String(raw ?? '').trim();
  if (!text || text === '0') return 0;
  const n = Number(text);
  if (!Number.isFinite(n) || n < 0) return null;
  if (n > 0 && n < MIN_QUOTA_GIB) return null;
  return Math.round(n * GIB);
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
 * Opens the ZFS dataset space & quota explorer dialog.
 * @param {string} poolId
 * @param {string} [poolName]
 * @param {() => void} [done]
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openZfsDatasetsDialog(poolId, poolName = '', done = () => {}) {
  document.getElementById('pool-zfs-datasets-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'pool-zfs-datasets-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('aria-labelledby', 'zds-title');
  const label = poolName || poolId;
  const listUrl = `/api/storage/pools/${encodeURIComponent(poolId)}/datasets`;
  const quotaUrl = `/api/storage/pools/${encodeURIComponent(poolId)}/datasets/quota`;

  const close = () => closeDialog(dlg);
  let selectedDs = '';

  const draw = (data, error = '') => {
    const editable = Boolean(data?.editable);
    const datasets = Array.isArray(data?.datasets) ? data.datasets : [];
    if (datasets.length && !datasets.some((d) => d.name === selectedDs)) {
      selectedDs = datasets[0].name;
    }
    const activeDs = datasets.find((d) => d.name === selectedDs) || datasets[0] || null;

    const rowsHtml = datasets.length
      ? datasets.map((ds) => {
          const nameLabel = ds.is_root
            ? t('zds.root_name', '{name} (pool root)', { name: ds.short_name })
            : ds.short_name;
          const quotaLabel = ds.quota_bytes > 0 ? formatBytes(ds.quota_bytes) : t('zds.unlimited', 'Unlimited');
          const ratioLabel = `${formatFixed(ds.compress_ratio ?? 1, 2)}x (${ds.compression || 'off'})`;
          return html`<div class="cpool-box">
              <p>
                <strong>${nameLabel}</strong>
                ${
                  editable
                    ? html` <button
                        type="button"
                        class="btn-pill-toggle is-small"
                        data-zds-pick="${ds.name}"
                      >
                        ${t('zds.edit_quota', 'Edit quota')}
                      </button>`
                    : ''
                }
              </p>
              <p class="cpool-xs-bold-muted">
                ${t('zds.row_stats', 'Data: {data} · Snapshots: {snaps} · Compression: {comp} · Quota: {quota}', {
                  data: formatBytes(ds.data_bytes || 0),
                  snaps: formatBytes(ds.snapshot_bytes || 0),
                  comp: ratioLabel,
                  quota: quotaLabel,
                })}
              </p>
            </div>`;
        })
      : html`<p class="dr-intro">${t('zds.empty', 'No ZFS datasets were found on this pool.')}</p>`;

    const editorHtml =
      editable && datasets.length
        ? html`<form id="zds-quota-form" class="cpool-box">
            <label class="cpool-xs-bold-muted" for="zds-dataset">${t('zds.dataset_label', 'Dataset')}</label>
            <select id="zds-dataset" class="tz-select-input cpool-xs-strong-box">
              ${datasets.map(
                (ds) =>
                  html`<option value="${ds.name}" ${ds.name === selectedDs ? 'selected' : ''}>
                      ${ds.name}
                    </option>`
              )}
            </select>
            <label class="cpool-xs-bold-muted" for="zds-quota-gib">
              ${t('zds.quota_gib_label', 'Quota in GiB (leave blank or 0 for unlimited)')}
            </label>
            <input
              id="zds-quota-gib"
              type="number"
              min="0"
              step="0.1"
              class="tz-select-input cpool-xs-strong-box"
              value="${quotaGibInput(activeDs?.quota_bytes || 0)}"
              placeholder="${t('zds.quota_placeholder', 'Unlimited')}"
            />
            <div class="drive-guide-actions">
              <button type="submit" class="btn-pill-toggle is-primary" id="zds-save">
                ${t('zds.save_quota', 'Save quota')}
              </button>
              <button type="button" class="btn-pill-toggle is-small" id="zds-clear">
                ${t('zds.clear_quota', 'Remove quota')}
              </button>
            </div>
          </form>`
        : '';

    const bodyHtml = data
      ? html`<div class="cpool-box">
            <p>
              <strong>${t('zds.summary_label', 'Pool space breakdown:')}</strong>
              ${t('zds.summary_values', '{data} live data · {snaps} snapshots · {avail} free', {
                data: formatBytes(data.total_data_bytes || 0),
                snaps: formatBytes(data.total_snapshot_bytes || 0),
                avail: formatBytes(data.total_avail_bytes || 0),
              })}
            </p>
          </div>
          ${rowsHtml}
          ${editorHtml}
          ${
            !editable
              ? html`<p class="dr-intro">
                  ${t('zds.readonly_note', 'ZFS dataset quotas are read-only on this pool or edition.')}
                </p>`
              : ''
          }
          <p class="fw-error" id="zds-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle" data-zds-close>${t('dg.close', 'Close')}</button>
          </div>`
      : html`<p class="fw-error" id="zds-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-primary" data-zds-close>${t('dg.close', 'Close')}</button>
          </div>`;

    dlg.innerHTML = html`<h2 id="zds-title" class="drive-guide-title">
        ${t('zds.title', 'Datasets on {pool}', { pool: label })}
      </h2>
      <p class="dr-intro">
        ${t('zds.intro', 'See how space is split between live files and snapshots on each ZFS dataset, and set optional quotas.')}
      </p>
      ${bodyHtml}`;

    dlg.querySelector('[data-zds-close]')?.addEventListener('click', close);

    const dsSelect = /** @type {HTMLSelectElement | null} */ (dlg.querySelector('#zds-dataset'));
    const gibInput = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#zds-quota-gib'));
    const errEl = /** @type {HTMLElement | null} */ (dlg.querySelector('#zds-error'));

    const syncInputFor = (dsName) => {
      selectedDs = dsName;
      const found = datasets.find((d) => d.name === dsName);
      if (dsSelect) dsSelect.value = dsName;
      if (gibInput) gibInput.value = quotaGibInput(found?.quota_bytes || 0);
    };

    dsSelect?.addEventListener('change', () => syncInputFor(dsSelect.value));
    dlg.querySelectorAll('[data-zds-pick]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const name = /** @type {HTMLElement} */ (btn).dataset.zdsPick || '';
        syncInputFor(name);
        gibInput?.focus();
      });
    });

    const submitQuota = async (quotaBytes) => {
      const targetDs = dsSelect?.value || selectedDs;
      if (!targetDs) return;
      const saveBtn = /** @type {HTMLButtonElement | null} */ (dlg.querySelector('#zds-save'));
      const clearBtn = /** @type {HTMLButtonElement | null} */ (dlg.querySelector('#zds-clear'));
      if (errEl) errEl.hidden = true;
      if (saveBtn) saveBtn.disabled = true;
      if (clearBtn) clearBtn.disabled = true;
      try {
        const updated = await api.put(quotaUrl, { dataset: targetDs, quota_bytes: quotaBytes });
        showToast(
          quotaBytes === 0
            ? t('zds.cleared_toast', 'Quota removed from “{ds}”.', { ds: targetDs })
            : t('zds.saved_toast', 'Quota updated for “{ds}”.', { ds: targetDs }),
          'success'
        );
        done();
        draw(updated);
      } catch (err) {
        if (errEl) {
          errEl.textContent = err instanceof Error ? err.message : String(err);
          errEl.hidden = false;
        }
        if (saveBtn) saveBtn.disabled = false;
        if (clearBtn) clearBtn.disabled = false;
      }
    };

    dlg.querySelector('#zds-quota-form')?.addEventListener('submit', async (e) => {
      e.preventDefault();
      const parsed = parseQuotaGib(gibInput?.value ?? '');
      if (parsed === null) {
        if (errEl) {
          errEl.textContent = t('zds.invalid_quota', 'Enter 0 for unlimited, or at least 0.1 GiB.');
          errEl.hidden = false;
        }
        return;
      }
      await submitQuota(parsed);
    });

    dlg.querySelector('#zds-clear')?.addEventListener('click', async () => {
      await submitQuota(0);
    });
  };

  dlg.addEventListener('cancel', (e) => {
    e.preventDefault();
    close();
  });

  showDialog(dlg);
  try {
    draw(await api.get(listUrl));
  } catch (e) {
    draw(null, e instanceof Error ? e.message : String(e));
  }
  return dlg;
}
