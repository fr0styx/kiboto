/**
 * ZFS auxiliary VDEVs dialog (Cache / L2ARC, Sync Write Log / SLOG, Hot Spares).
 * Loaded on demand from a managed ZFS pool's action bar.
 */
import { api } from '../api.js';
import { formatFixed, formatNumber } from '../format.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { showToast } from '../toast.js';

/** Readable label for an auxiliary vdev role. */
export function roleLabel(role) {
  if (role === 'cache') return t('za.role_cache', 'Read cache (L2ARC)');
  if (role === 'log') return t('za.role_log', 'Write log (SLOG)');
  if (role === 'spare') return t('za.role_spare', 'Hot spare');
  return String(role || '');
}

/** Human-readable device label from a /dev/disk/by-id/... or /dev/... path. */
export function driveDisplayName(path) {
  const s = String(path || '');
  if (!s.startsWith('/dev/disk/by-id/')) return s;
  return s
    .slice('/dev/disk/by-id/'.length)
    .replace(/-part\d+$/, '')
    .replace(/^(ata|nvme|scsi|usb|wwn|virtio)-/, '')
    .replace(/-\d+:\d+$/, '')
    .replace(/_/g, ' ');
}

function formatDriveSize(bytes) {
  const gb = (Number(bytes) || 0) / 1e9;
  return gb >= 1000 ? `${formatFixed(gb / 1000, 1)} TB` : `${formatNumber(Math.round(gb))} GB`;
}

/** Checks whether the chosen role and drive count are valid to submit. */
export function selectionReady(role, drives) {
  if (!drives.length) return false;
  if (role === 'spare') return drives.length === 1;
  if (role === 'log') return drives.length === 1 || drives.length === 2;
  return role === 'cache';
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
 * Opens the ZFS Cache, Write Log & Hot Spares dialog for a managed ZFS pool.
 * @param {string} poolId
 * @param {string} [poolName]
 * @param {() => void} [done]
 */
export async function openPoolAuxVdevsDialog(poolId, poolName = '', done = () => {}) {
  document.getElementById('pool-aux-vdevs-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'pool-aux-vdevs-dialog';
  dlg.className = 'drive-guide kb-dialog';
  dlg.setAttribute('aria-labelledby', 'za-title');
  const label = poolName || poolId;
  const baseUrl = `/api/storage/pools/${encodeURIComponent(poolId)}/aux-vdevs`;
  let plan = null;

  const close = () => closeDialog(dlg);

  const syncSelection = () => {
    const roleEl = /** @type {HTMLInputElement | null} */ (dlg.querySelector('input[name="za-role"]:checked'));
    const role = roleEl?.value || 'cache';
    const minBytes = role === 'spare' ? Number(plan?.min_spare_bytes || 0) : 0;
    for (const el of dlg.querySelectorAll('input[name="za-drive"]')) {
      const box = /** @type {HTMLInputElement} */ (el);
      box.disabled = minBytes > 0 && Number(box.dataset.size || 0) < minBytes;
      if (box.disabled) box.checked = false;
    }
    const chosen = [...dlg.querySelectorAll('input[name="za-drive"]:checked')].map(
      (el) => /** @type {HTMLInputElement} */ (el).value
    );
    const addBtn = /** @type {HTMLButtonElement | null} */ (dlg.querySelector('#za-add-btn'));
    if (addBtn) addBtn.disabled = !selectionReady(role, chosen);
  };

  const draw = (next, error = '') => {
    plan = next;
    const auxRows = (plan?.aux_vdevs || []).map(
      (a) =>
        html`<div class="cpool-box">
          <strong>${roleLabel(a.role)}</strong>
          <span translate="no">${driveDisplayName(a.device)}</span>
          <span>(${a.state})</span>
          <button
            type="button"
            class="btn-pill-toggle is-danger is-small"
            data-za-remove="${a.remove_target}"
          >
            ${t('za.remove', 'Remove')}
          </button>
        </div>`
    );

    const driveRows = (plan?.drives || []).map(
      (d) =>
        html`<label class="pg-choice">
          <input type="checkbox" name="za-drive" value="${d.path}" data-size="${String(d.size_bytes || 0)}" />
          <span translate="no">${[d.model, d.serial].filter(Boolean).join(' ') || d.dev || d.path}</span>
          ${formatDriveSize(d.size_bytes)}
        </label>`
    );

    const canSpare = Boolean(plan?.can_add_spare);
    const hasDrives = Boolean(plan && !plan.read_only && driveRows.length);

    dlg.innerHTML = html`<header class="kb-dialog-head">
        <div class="kb-dialog-titles">
          <h2 id="za-title" class="drive-guide-title kb-dialog-title">
            ${t('za.title', 'Cache, write log & spares for {pool}', { pool: label })}
          </h2>
        </div>
        <button type="button" class="kb-dialog-close" data-za-close aria-label="${t('common.close', 'Close')}">×</button>
      </header>
      <div class="kb-dialog-body">
        <p class="dr-intro">
          ${t(
            'za.intro',
            'Add fast SSDs as a read cache (L2ARC) or sync write log (SLOG), or assign an empty drive as a hot spare. Auxiliary drives can be removed without affecting pool data.'
          )}
        </p>
        <section class="dr-set">
          <h3 class="dr-set-title">${t('za.current', 'Current auxiliary drives')}</h3>
          ${
            auxRows.length
              ? auxRows
              : html`<p class="dr-none">${t('za.none_attached', 'No cache, write log, or hot spare drives attached.')}</p>`
          }
        </section>
        ${
          plan && !plan.read_only
            ? html`<section class="dr-set">
                  <h3 class="dr-set-title">${t('za.role_legend', 'Role to add')}</h3>
                  <label class="pg-choice">
                    <input type="radio" name="za-role" value="cache" checked />
                    <span>${t('za.opt_cache', 'Read cache (L2ARC): speeds up repeated reads using one or more empty SSDs.')}</span>
                  </label>
                  <label class="pg-choice">
                    <input type="radio" name="za-role" value="log" />
                    <span>${t('za.opt_log', 'Write log (SLOG): speeds up sync writes (choose one SSD, or two for a mirrored log).')}</span>
                  </label>
                  <label class="pg-choice">
                    <input type="radio" name="za-role" value="spare" ${canSpare ? '' : 'disabled'} />
                    <span>
                      ${
                        canSpare
                          ? t('za.opt_spare', 'Hot spare: stands by to replace a failed data drive automatically.')
                          : t('za.opt_spare_disabled', 'Hot spare (requires a mirror or RAIDZ pool).')
                      }
                    </span>
                  </label>
                </section>
                <section class="dr-set">
                  <h3 class="dr-set-title">${t('za.drives_legend', 'Empty drives')}</h3>
                  ${
                    driveRows.length
                      ? driveRows
                      : html`<p class="dr-none">${t('za.no_free', 'No empty unused drives are connected right now.')}</p>`
                  }
                </section>`
            : ''
        }
        <p class="fw-error" id="za-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
      </div>
      <footer class="kb-dialog-foot drive-guide-actions">
        <button type="button" class="btn-pill-toggle is-small" data-za-close>${t('dg.close', 'Close')}</button>
        ${
          hasDrives
            ? html`<button type="button" class="btn-pill-toggle is-primary is-small" id="za-add-btn" disabled>
                ${t('za.add_btn', 'Add drive')}
              </button>`
            : ''
        }
      </footer>`;

    dlg.querySelectorAll('[data-za-close]').forEach((b) => b.addEventListener('click', close));
    dlg
      .querySelectorAll('input[name="za-role"], input[name="za-drive"]')
      .forEach((el) => el.addEventListener('change', syncSelection));

    dlg.querySelector('#za-add-btn')?.addEventListener('click', async () => {
      const role =
        /** @type {HTMLInputElement | null} */ (dlg.querySelector('input[name="za-role"]:checked'))?.value || 'cache';
      const drives = [...dlg.querySelectorAll('input[name="za-drive"]:checked')].map(
        (el) => /** @type {HTMLInputElement} */ (el).value
      );
      if (!selectionReady(role, drives)) return;
      const btn = /** @type {HTMLButtonElement | null} */ (dlg.querySelector('#za-add-btn'));
      if (btn) btn.disabled = true;
      try {
        await api.post(baseUrl, { role, drives }, { confirmed: true });
        showToast(t('za.added_toast', 'Auxiliary drive added to “{pool}”.', { pool: label }), 'success');
        done();
        await refresh();
      } catch (e) {
        if (/** @type {any} */ (e)?.error === 'cancelled') {
          syncSelection();
          return;
        }
        const errEl = /** @type {HTMLElement | null} */ (dlg.querySelector('#za-error'));
        if (errEl) {
          errEl.textContent = e instanceof Error ? e.message : String(e);
          errEl.hidden = false;
        }
        syncSelection();
      }
    });

    dlg.querySelectorAll('[data-za-remove]').forEach((btn) =>
      btn.addEventListener('click', async () => {
        const device = /** @type {HTMLElement} */ (btn).dataset.zaRemove || '';
        if (!device) return;
        /** @type {HTMLButtonElement} */ (btn).disabled = true;
        try {
          await api.post(`${baseUrl}/remove`, { device }, { confirmed: true });
          showToast(t('za.removed_toast', 'Auxiliary drive removed from “{pool}”.', { pool: label }), 'info');
          done();
          await refresh();
        } catch (e) {
          if (/** @type {any} */ (e)?.error === 'cancelled') {
            /** @type {HTMLButtonElement} */ (btn).disabled = false;
            return;
          }
          const errEl = /** @type {HTMLElement | null} */ (dlg.querySelector('#za-error'));
          if (errEl) {
            errEl.textContent = e instanceof Error ? e.message : String(e);
            errEl.hidden = false;
          }
          /** @type {HTMLButtonElement} */ (btn).disabled = false;
        }
      })
    );

    if (plan) syncSelection();
  };

  const refresh = async () => {
    if (!dlg.isConnected) return;
    try {
      draw(await api.get(baseUrl));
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
