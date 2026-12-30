/**
 * OpenZFS ARC & L2ARC cache telemetry and live memory cap dialog.
 * Loaded on demand from any ZFS pool card in Storage: shows live hit rate and cache usage on
 * every host, and lets Kiboto OS / managed Linux hosts set a live + persistent ARC RAM limit.
 */
import { api } from '../api.js';
import { formatBytes, formatFixed } from '../format.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { showToast } from '../toast.js';

const GIB = 1024 * 1024 * 1024;

/** Converts a GiB string from the input into clamped byte count, or null if invalid. */
export function parseGibToBytes(raw, minBytes, maxBytes) {
  const num = Number(String(raw ?? '').trim());
  if (!Number.isFinite(num) || num <= 0) return null;
  const bytes = Math.round(num * GIB);
  if (bytes < minBytes || (maxBytes > 0 && bytes > maxBytes)) return null;
  return bytes;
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
 * Opens the ZFS ARC / L2ARC telemetry & tuning dialog.
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openZfsArcDialog() {
  document.getElementById('pool-zfs-arc-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'pool-zfs-arc-dialog';
  dlg.className = 'drive-guide kb-dialog';
  dlg.setAttribute('aria-labelledby', 'zarc-title');
  const url = '/api/storage/zfs/arc';

  const close = () => closeDialog(dlg);

  const draw = (data, error = '') => {
    const avail = Boolean(data?.available);
    const editable = Boolean(data?.editable && avail);
    const configured = Number(data?.configured_max_bytes || 0);
    const minBytes = Number(data?.min_limit_bytes || 512 * 1024 * 1024);
    const maxBytes = Number(data?.max_limit_bytes || 0);
    const minGib = formatFixed(minBytes / GIB, 1);
    const maxGib = maxBytes > 0 ? formatFixed(maxBytes / GIB, 1) : '';
    const customGib =
      configured > 0 ? formatFixed(configured / GIB, 1) : formatFixed(Math.max(minBytes, maxBytes / 2) / GIB, 1);

    const statsHtml = avail
      ? html`<div class="cpool-box">
            <p>
              <strong>${t('zarc.arc_usage', 'ARC memory used:')}</strong>
              ${formatBytes(data.size_bytes)} / ${formatBytes(data.max_bytes)}
            </p>
            <p>
              <strong>${t('zarc.hit_rate', 'Cache hit rate:')}</strong>
              ${formatFixed(data.hit_rate_pct, 1)}%
            </p>
            <p>
              <strong>${t('zarc.current_limit', 'Configured limit:')}</strong>
              ${configured > 0 ? formatBytes(configured) : t('zarc.limit_auto_label', 'Automatic (OpenZFS default)')}
            </p>
            ${
              data.l2_present
                ? html`<p>
                    <strong>${t('zarc.l2arc', 'L2ARC SSD cache:')}</strong>
                    ${formatBytes(data.l2_size_bytes)} · ${formatFixed(data.l2_hit_rate_pct, 1)}%
                  </p>`
                : ''
            }
          </div>`
      : html`<p class="dr-intro">${t('zarc.unavailable', 'OpenZFS cache statistics are not available on this host.')}</p>`;

    const introHtml = html`<p class="dr-intro">
      ${t(
        'zarc.intro',
        'OpenZFS caches recently read data in RAM (ARC) and optional SSDs (L2ARC) to speed up file access.'
      )}
    </p>`;

    const contentHtml = editable
      ? html`<form id="zarc-form" class="kb-dialog-form">
            <div class="kb-dialog-body">
              ${introHtml}
              ${statsHtml}
              <section class="dr-set">
                <h3 class="dr-set-title">${t('zarc.limit_legend', 'ARC memory limit')}</h3>
                <label class="pg-choice">
                  <input type="radio" name="zarc-mode" value="auto" ${configured === 0 ? 'checked' : ''} />
                  <span>${t('zarc.mode_auto', 'Automatic (OpenZFS default, up to 50% of RAM)')}</span>
                </label>
                <label class="pg-choice">
                  <input type="radio" name="zarc-mode" value="custom" ${configured > 0 ? 'checked' : ''} />
                  <span>${t('zarc.mode_custom', 'Custom cap (keeps predictable RAM headroom for apps and VMs)')}</span>
                </label>
                <div class="cpool-box">
                  <label class="cpool-xs-bold-muted" for="zarc-gib">
                    ${t('zarc.gib_label', 'Maximum ARC size in GiB ({min} – {max} GiB)', { min: minGib, max: maxGib })}
                  </label>
                  <input
                    type="number"
                    id="zarc-gib"
                    class="tz-select-input cpool-xs-strong-box"
                    step="0.5"
                    min="${minGib}"
                    max="${maxGib}"
                    value="${customGib}"
                    ${configured === 0 ? 'disabled' : ''}
                  />
                </div>
              </section>
              <p class="fw-error" id="zarc-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
            </div>
            <footer class="kb-dialog-foot drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-small" data-zarc-close>${t('dg.close', 'Close')}</button>
              <button type="submit" class="btn-pill-toggle is-primary is-small" id="zarc-save">
                ${t('zarc.save', 'Save limit')}
              </button>
            </footer>
          </form>`
      : html`<div class="kb-dialog-body">
            ${introHtml}
            ${statsHtml}
            ${
              avail
                ? html`<p class="dr-intro">
                      ${t('zarc.readonly_note', 'ZFS ARC memory limits are managed by your host OS on this edition.')}
                    </p>`
                : ''
            }
            <p class="fw-error" id="zarc-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          </div>
          <footer class="kb-dialog-foot drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-primary is-small" data-zarc-close>${t('dg.close', 'Close')}</button>
          </footer>`;

    dlg.innerHTML = html`<header class="kb-dialog-head">
        <div class="kb-dialog-titles">
          <h2 id="zarc-title" class="drive-guide-title kb-dialog-title">
            ${t('zarc.title', 'ZFS ARC & L2ARC cache')}
          </h2>
        </div>
        <button type="button" class="kb-dialog-close" data-zarc-close aria-label="${t('common.close', 'Close')}">×</button>
      </header>
      ${contentHtml}`;

    dlg.querySelectorAll('[data-zarc-close]').forEach((b) => b.addEventListener('click', close));

    const gibInput = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#zarc-gib'));
    dlg.querySelectorAll('input[name="zarc-mode"]').forEach((el) =>
      el.addEventListener('change', () => {
        const mode = /** @type {HTMLInputElement | null} */ (dlg.querySelector('input[name="zarc-mode"]:checked'))
          ?.value;
        if (gibInput) gibInput.disabled = mode !== 'custom';
      })
    );

    dlg.querySelector('#zarc-form')?.addEventListener('submit', async (e) => {
      e.preventDefault();
      const mode = /** @type {HTMLInputElement | null} */ (dlg.querySelector('input[name="zarc-mode"]:checked'))?.value;
      const errEl = /** @type {HTMLElement | null} */ (dlg.querySelector('#zarc-error'));
      const saveBtn = /** @type {HTMLButtonElement | null} */ (dlg.querySelector('#zarc-save'));

      let nextBytes = 0;
      if (mode === 'custom') {
        const parsed = parseGibToBytes(gibInput?.value, minBytes, maxBytes);
        if (parsed === null) {
          if (errEl) {
            errEl.textContent = t('zarc.invalid_range', 'Enter a limit between {min} GiB and {max} GiB.', {
              min: minGib,
              max: maxGib,
            });
            errEl.hidden = false;
          }
          return;
        }
        nextBytes = parsed;
      }

      if (errEl) errEl.hidden = true;
      if (saveBtn) saveBtn.disabled = true;
      try {
        const updated = await api.put(url, { max_bytes: nextBytes });
        showToast(
          nextBytes === 0
            ? t('zarc.saved_auto', 'ZFS ARC limit set to automatic.')
            : t('zarc.saved_custom', 'ZFS ARC limit updated to {size}.', { size: formatBytes(nextBytes) }),
          'success'
        );
        draw(updated);
      } catch (err) {
        if (errEl) {
          errEl.textContent = err instanceof Error ? err.message : String(err);
          errEl.hidden = false;
        }
        if (saveBtn) saveBtn.disabled = false;
      }
    });
  };

  dlg.addEventListener('cancel', (e) => {
    e.preventDefault();
    close();
  });

  showDialog(dlg);
  try {
    draw(await api.get(url));
  } catch (e) {
    draw(null, e instanceof Error ? e.message : String(e));
  }
  return dlg;
}
