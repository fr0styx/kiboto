/**
 * OpenZFS pool-wide snapshot explorer, hold/release protection, and space reclaim dialog.
 * Loaded on demand from any unlocked ZFS pool card in Storage.
 */
import { api } from '../api.js';
import { formatBytes, formatDateTime } from '../format.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { showToast } from '../toast.js';

/** Filters snapshots by dataset/snapshot name substring. */
export function filterSnapshots(snaps, query) {
  const q = String(query || '')
    .trim()
    .toLowerCase();
  if (!q) return snaps;
  return snaps.filter((s) =>
    String(s.name || '')
      .toLowerCase()
      .includes(q)
  );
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
 * Opens the ZFS pool-wide snapshot explorer & hold manager dialog.
 * @param {string} poolId
 * @param {string} [poolName]
 * @param {() => void} [done]
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openZfsSnapshotsDialog(poolId, poolName = '', done = () => {}) {
  document.getElementById('pool-zfs-snapshots-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'pool-zfs-snapshots-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('aria-labelledby', 'zsn-title');
  const label = poolName || poolId;
  const listUrl = `/api/storage/pools/${encodeURIComponent(poolId)}/zfs-snapshots`;
  const holdUrl = `/api/storage/pools/${encodeURIComponent(poolId)}/zfs-snapshots/hold`;
  const delUrl = `/api/storage/pools/${encodeURIComponent(poolId)}/zfs-snapshots/delete`;

  const close = () => closeDialog(dlg);
  let query = '';
  /** @type {any} */
  let state = null;

  const load = async () => {
    try {
      state = await api.get(listUrl);
      draw(state);
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const renderList = (data) => {
    const editable = Boolean(data?.editable);
    const items = filterSnapshots(Array.isArray(data?.snapshots) ? data.snapshots : [], query);
    if (!items.length) {
      return html`<p class="dr-intro">${t('zsn.empty', 'No matching ZFS snapshots found on this pool.')}</p>`;
    }
    return items.map((s) => {
      const created = s.created_epoch ? formatDateTime(s.created_epoch * 1000) : '-';
      return html`<div class="cpool-box">
        <p>
          <strong>${s.name}</strong>
          ${s.held ? ` · ${t('zsn.held_badge', 'Locked (held)')}` : ''}
          ${
            editable
              ? html` <button
                    type="button"
                    class="btn-pill-toggle is-small"
                    data-zsn-hold="${s.name}"
                    data-zsn-held="${s.held ? '1' : '0'}"
                  >
                    ${s.held ? t('zsn.release_btn', 'Unlock') : t('zsn.hold_btn', 'Lock')}
                  </button>
                  ${
                    !s.held
                      ? html` <button
                          type="button"
                          class="btn-pill-toggle is-small is-danger"
                          data-zsn-del="${s.name}"
                        >
                          ${t('zsn.delete_btn', 'Delete')}
                        </button>`
                      : ''
                  }`
              : ''
          }
        </p>
        <p class="cpool-xs-bold-muted">
          ${t('zsn.row_stats', 'Reclaimable: {used} · Total size: {ref} · Created: {created}', {
            used: formatBytes(s.used_bytes || 0),
            ref: formatBytes(s.referenced_bytes || 0),
            created,
          })}
        </p>
      </div>`;
    });
  };

  const bindRowButtons = () => {
    const errEl = /** @type {HTMLElement | null} */ (dlg.querySelector('#zsn-error'));
    dlg.querySelectorAll('[data-zsn-hold]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const el = /** @type {HTMLButtonElement} */ (btn);
        const snap = el.dataset.zsnHold || '';
        const nextHold = el.dataset.zsnHeld !== '1';
        if (!snap) return;
        if (errEl) errEl.hidden = true;
        el.disabled = true;
        try {
          state = await api.post(holdUrl, { snapshot: snap, hold: nextHold });
          showToast(
            nextHold
              ? t('zsn.held_toast', 'Locked snapshot “{snap}” against pruning.', { snap })
              : t('zsn.released_toast', 'Unlocked snapshot “{snap}”.', { snap }),
            'success'
          );
          done();
          draw(state);
        } catch (err) {
          if (errEl) {
            errEl.textContent = err instanceof Error ? err.message : String(err);
            errEl.hidden = false;
          }
          el.disabled = false;
        }
      });
    });

    dlg.querySelectorAll('[data-zsn-del]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const el = /** @type {HTMLButtonElement} */ (btn);
        const snap = el.dataset.zsnDel || '';
        if (!snap) return;
        if (errEl) errEl.hidden = true;
        el.disabled = true;
        try {
          state = await api.post(delUrl, { snapshot: snap });
          showToast(t('zsn.deleted_toast', 'Deleted snapshot “{snap}”.', { snap }), 'info');
          done();
          draw(state);
        } catch (err) {
          if (errEl) {
            errEl.textContent = err instanceof Error ? err.message : String(err);
            errEl.hidden = false;
          }
          el.disabled = false;
        }
      });
    });
  };

  const draw = (data, error = '') => {
    const editable = Boolean(data?.editable);
    const bodyHtml = data
      ? html`<div class="cpool-box">
            <p>
              <strong>${t('zsn.summary_label', 'Pool snapshots:')}</strong>
              ${t(
                'zsn.summary_values',
                '{count, plural, one {# snapshot} other {# snapshots}} · {held, plural, one {# locked} other {# locked}} · {used} unique snapshot space',
                {
                  count: data.snapshot_count || 0,
                  held: data.held_count || 0,
                  used: formatBytes(data.total_used_bytes || 0),
                }
              )}
            </p>
          </div>
          <div class="cpool-box">
            <label class="cpool-xs-bold-muted" for="zsn-filter">${t('zsn.filter_label', 'Filter snapshots')}</label>
            <input
              id="zsn-filter"
              type="search"
              class="tz-select-input cpool-xs-strong-box"
              value="${query}"
              placeholder="${t('zsn.filter_placeholder', 'Filter by dataset or snapshot name…')}"
            />
          </div>
          <div id="zsn-list">${renderList(data)}</div>
          ${
            !editable
              ? html`<p class="dr-intro">
                  ${t('zsn.readonly_note', 'ZFS snapshot holds and deletion are read-only on this pool or edition.')}
                </p>`
              : ''
          }
          <p class="fw-error" id="zsn-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-small" id="zsn-refresh">${t('zsn.refresh', 'Refresh')}</button>
            <button type="button" class="btn-pill-toggle is-primary" data-zsn-close>${t('dg.close', 'Close')}</button>
          </div>`
      : html`<p class="fw-error" id="zsn-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-primary" data-zsn-close>${t('dg.close', 'Close')}</button>
          </div>`;

    dlg.innerHTML = html`<h2 id="zsn-title" class="drive-guide-title">
        ${t('zsn.title', 'ZFS snapshots on {pool}', { pool: label })}
      </h2>
      <p class="dr-intro">
        ${t('zsn.intro', 'See how much space each snapshot holds, lock important snapshots against automatic pruning, or delete old ones.')}
      </p>
      ${bodyHtml}`;

    dlg.querySelector('[data-zsn-close]')?.addEventListener('click', close);
    dlg.querySelector('#zsn-refresh')?.addEventListener('click', () => load());
    bindRowButtons();

    const filterInput = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#zsn-filter'));
    filterInput?.addEventListener('input', () => {
      query = filterInput.value;
      const listEl = dlg.querySelector('#zsn-list');
      if (listEl && state) {
        listEl.innerHTML = html`${renderList(state)}`;
        bindRowButtons();
      }
    });
  };

  dlg.addEventListener('cancel', (e) => {
    e.preventDefault();
    close();
  });

  showDialog(dlg);
  await load();
  return dlg;
}
