/**
 * Selective Docker Hygiene Inspector UI (Wave 2).
 * Mounted inside the Docker Cleanup dialog ("Inspect & select" tab). Inspects reclaimable
 * unused images, orphaned Docker volumes (with explicit safety warnings), and build cache via
 * GET /api/docker/hygiene, and selectively prunes chosen items via POST /api/docker/hygiene/prune.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { formatFixed } from '../../format.js';
import { showConfirmToast, showToast } from '../../toast.js';

/** Formats bytes cleanly for live selection totals. */
function formatBytes(bytes) {
  const n = Number(bytes) || 0;
  if (n <= 0) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let idx = 0;
  let val = n;
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024;
    idx += 1;
  }
  return `${val >= 100 || idx === 0 ? Math.round(val) : formatFixed(val, 1)} ${units[idx]}`;
}

/** Formats an epoch timestamp or ISO date compactly. */
function shortDate(val) {
  if (!val) return '';
  const d = typeof val === 'number' ? new Date(val * 1000) : new Date(String(val));
  if (Number.isNaN(d.getTime())) return '';
  return d.toISOString().slice(0, 10);
}

/** Renders the Selective Hygiene Inspector body from a GET /api/docker/hygiene payload. */
export function renderHygieneHtml(report) {
  const images = Array.isArray(report?.images) ? report.images : [];
  const volumes = Array.isArray(report?.volumes) ? report.volumes : [];
  const bc = report?.build_cache || { reclaimable_count: 0, reclaimable_bytes: 0, reclaimable_human: '0 B' };
  const volLocked = Boolean(report?.volumes_protected);
  const volLockTitle = report?.volumes_protected_reason || t('dkh.vol_locked', 'Orphaned volumes are protected.');

  return html`
    <div class="dkh-wrap">
      <div class="dkh-safety-banner" role="note">
        <strong>${t('dkh.safety_title', 'Active apps and host folders are safe')}</strong>
        <p>${report?.safety_warning || t('dkh.safety_default', 'Active containers and host bind-mounted folders are never listed or touched. Deleting an orphaned Docker volume permanently removes data inside that volume.')}</p>
      </div>

      <section class="dkh-sec" aria-labelledby="dkh-img-h">
        <div class="dkh-sec-head">
          <h4 id="dkh-img-h">${t('dkh.unused_images', 'Unused images')} (${images.length})</h4>
          <span class="dkh-muted">${report?.totals?.images_human || '0 B'}</span>
        </div>
        ${
          images.length
            ? html`<ul class="dkh-list">
                ${images.map((img) => {
                  const label = img.tags?.length ? img.tags.join(', ') : t('dkh.dangling_tag', 'Untagged layer');
                  return html`<li class="dkh-item">
                    <label class="dkh-row">
                      <input type="checkbox" role="switch" class="sth-switch" data-dkh-image="${img.id}" data-dkh-bytes="${img.size_bytes || 0}" />
                      <span class="dkh-main">
                        <strong class="dkh-name">${label}</strong>
                        <span class="dkh-meta">${img.short_id}${img.dangling ? ` · ${t('dkh.dangling', 'dangling')}` : ''}${img.created ? ` · ${shortDate(img.created)}` : ''}</span>
                      </span>
                      <span class="dkh-size">${img.size_human || formatBytes(img.size_bytes)}</span>
                    </label>
                  </li>`;
                })}
              </ul>`
            : html`<p class="dkh-empty">${t('dkh.no_images', 'No unused images found.')}</p>`
        }
      </section>

      <section class="dkh-sec" aria-labelledby="dkh-vol-h">
        <div class="dkh-sec-head">
          <h4 id="dkh-vol-h">${t('dkh.orphan_volumes', 'Orphaned volumes')} (${volumes.length})</h4>
          <span class="dkh-muted">${report?.totals?.volumes_human || '0 B'}</span>
        </div>
        ${volLocked ? html`<p class="dkh-warn-note" role="status">${volLockTitle}</p>` : ''}
        ${
          volumes.length
            ? html`<ul class="dkh-list">
                ${volumes.map(
                  (vol) => html`<li class="dkh-item">
                    <label class="dkh-row">
                      <input type="checkbox" role="switch" class="sth-switch" data-dkh-volume="${vol.name}" data-dkh-bytes="${vol.size_bytes || 0}" ${volLocked ? html`disabled title="${volLockTitle}"` : ''} />
                      <span class="dkh-main">
                        <strong class="dkh-name">${vol.name}</strong>
                        <span class="dkh-meta">${vol.driver || 'local'}${vol.anonymous ? ` · ${t('dkh.anonymous', 'anonymous')}` : ''}${vol.created_at ? ` · ${shortDate(vol.created_at)}` : ''}</span>
                      </span>
                      <span class="dkh-size">${vol.size_human || formatBytes(vol.size_bytes)}</span>
                    </label>
                  </li>`
                )}
              </ul>`
            : html`<p class="dkh-empty">${t('dkh.no_volumes', 'No orphaned volumes found.')}</p>`
        }
      </section>

      <section class="dkh-sec" aria-labelledby="dkh-bc-h">
        <div class="dkh-sec-head">
          <h4 id="dkh-bc-h">${t('prune.step_build_cache', 'Build cache')}</h4>
          <span class="dkh-muted">${bc.reclaimable_human || '0 B'}</span>
        </div>
        ${
          bc.reclaimable_count > 0 || bc.reclaimable_bytes > 0
            ? html`<label class="dkh-row dkh-bc-row">
                <input type="checkbox" role="switch" class="sth-switch" data-dkh-build-cache="1" data-dkh-bytes="${bc.reclaimable_bytes || 0}" />
                <span class="dkh-main">
                  <strong class="dkh-name">${t('dkh.prune_bc', 'Clear unused build cache')}</strong>
                  <span class="dkh-meta">${t('dkh.bc_entries', '{count} reclaimable entries', { count: bc.reclaimable_count || 0 })}</span>
                </span>
                <span class="dkh-size">${bc.reclaimable_human || formatBytes(bc.reclaimable_bytes)}</span>
              </label>`
            : html`<p class="dkh-empty">${t('dkh.no_bc', 'Build cache is already clean.')}</p>`
        }
      </section>

      <div class="dkh-foot">
        <span class="dkh-total" data-dkh-selected-summary>${t('dkh.selected_none', 'Select items to remove')}</span>
        <button type="button" class="btn-pill-toggle is-small is-primary" data-dkh-run disabled title="${t('dkh.select_first', 'Select at least one image, volume, or build cache entry first.')}">
          ${t('dkh.remove_selected', 'Remove selected')}
        </button>
      </div>
    </div>
  `;
}

/**
 * Loads and mounts the Selective Docker Hygiene Inspector inside `container`.
 * @param {HTMLElement} container
 * @param {{ onPruned?: (result: any) => void }} [opts]
 */
/** @type {WeakMap<HTMLElement, { ac: AbortController, seq: number }>} */
const _hygieneState = new WeakMap();

export async function mountDockerHygiene(container, opts = {}) {
  if (!container) return;
  const prev = _hygieneState.get(container);
  prev?.ac.abort();
  const ac = new AbortController();
  const seq = (prev?.seq || 0) + 1;
  _hygieneState.set(container, { ac, seq });

  container.innerHTML = String(html`<p class="dkh-empty" role="status">${t('common.loading', 'Loading…')}</p>`);
  let report;
  try {
    report = await api.get('/api/docker/hygiene');
  } catch (err) {
    if (_hygieneState.get(container)?.seq !== seq) return;
    container.innerHTML = String(
      html`<p class="dkh-warn-note" role="alert">${t('dkh.load_failed', 'Could not inspect Docker storage: {error}', { error: /** @type {any} */ (err)?.message || '' })}</p>`
    );
    return;
  }
  if (_hygieneState.get(container)?.seq !== seq) return;

  container.innerHTML = String(renderHygieneHtml(report));

  const collect = () => {
    const imageIds = [...container.querySelectorAll('input[data-dkh-image]:checked')].map(
      (el) => /** @type {HTMLInputElement} */ (el).dataset.dkhImage || ''
    );
    const volumeNames = [...container.querySelectorAll('input[data-dkh-volume]:checked')].map(
      (el) => /** @type {HTMLInputElement} */ (el).dataset.dkhVolume || ''
    );
    const bcBox = /** @type {HTMLInputElement | null} */ (container.querySelector('input[data-dkh-build-cache]'));
    const pruneBuildCache = Boolean(bcBox?.checked);
    let bytes = 0;
    container.querySelectorAll('input[type="checkbox"]:checked').forEach((el) => {
      bytes += Number(/** @type {HTMLInputElement} */ (el).dataset.dkhBytes || 0);
    });
    const count = imageIds.length + volumeNames.length + (pruneBuildCache ? 1 : 0);
    return { imageIds, volumeNames, pruneBuildCache, bytes, count };
  };

  const syncSummary = () => {
    const sel = collect();
    const sumEl = container.querySelector('[data-dkh-selected-summary]');
    const runBtn = /** @type {HTMLButtonElement | null} */ (container.querySelector('[data-dkh-run]'));
    if (sumEl) {
      sumEl.textContent = sel.count
        ? t('dkh.selected_total', '{count} selected · est. {size}', {
            count: sel.count,
            size: formatBytes(sel.bytes),
          })
        : t('dkh.selected_none', 'Select items to remove');
    }
    if (runBtn) {
      runBtn.disabled = sel.count === 0;
      runBtn.title = sel.count
        ? ''
        : t('dkh.select_first', 'Select at least one image, volume, or build cache entry first.');
    }
  };

  container.addEventListener('change', syncSummary, { signal: ac.signal });

  container.querySelector('[data-dkh-run]')?.addEventListener(
    'click',
    () => {
      const sel = collect();
      if (!sel.count) return;
      const msg = sel.volumeNames.length
        ? t(
            'dkh.confirm_with_volumes',
            'Remove {images} unused images, {volumes} orphaned volumes (data inside those volumes cannot be recovered){bc}?',
            {
              images: sel.imageIds.length,
              volumes: sel.volumeNames.length,
              bc: sel.pruneBuildCache ? t('dkh.and_bc', ', and build cache') : '',
            }
          )
        : t('dkh.confirm_safe', 'Remove the {count} selected unused Docker items?', { count: sel.count });

      showConfirmToast(msg, async () => {
        const runBtn = /** @type {HTMLButtonElement | null} */ (container.querySelector('[data-dkh-run]'));
        if (runBtn) {
          runBtn.disabled = true;
          runBtn.title = t('dkh.removing', 'Removing selected items…');
        }
        try {
          const res = await api.post(
            '/api/docker/hygiene/prune',
            {
              image_ids: sel.imageIds,
              volume_names: sel.volumeNames,
              prune_build_cache: sel.pruneBuildCache,
            },
            sel.volumeNames.length ? { confirmed: true } : undefined
          );
          showToast(
            t('dkh.pruned_ok', 'Cleanup finished — freed {size}.', { size: res?.reclaimed_human || '0 B' }),
            'success'
          );
          opts.onPruned?.(res);
          await mountDockerHygiene(container, opts);
        } catch (err) {
          showToast(
            t('toast.prune_failed', 'Prune failed: {error}', { error: /** @type {any} */ (err)?.message || '' }),
            'error'
          );
          syncSummary();
        }
      });
    },
    { signal: ac.signal }
  );
}
