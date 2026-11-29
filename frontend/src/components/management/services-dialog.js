/**
 * Core systemd service health, safe restart, and journal log viewer dialog for Kiboto OS.
 * Loaded on demand from the "This machine" card.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { showToast } from '../../toast.js';

/** Localized status label for a systemd service row. */
export function serviceStateLabel(svc) {
  if (!svc) return '';
  if (svc.active_state === 'active') return t('hsvc.state_active', 'Running');
  if (svc.active_state === 'failed') return t('hsvc.state_failed', 'Failed');
  if (svc.active_state === 'activating') return t('hsvc.state_starting', 'Starting');
  return t('hsvc.state_stopped', 'Stopped');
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
 * Opens the System Services & Journal Logs dialog on Kiboto OS.
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openServicesDialog() {
  document.getElementById('machine-services-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'machine-services-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('aria-labelledby', 'hsvc-title');

  const close = () => closeDialog(dlg);
  /** @type {any} */
  let state = null;
  /** @type {any} */
  let activeLogs = null;

  const load = async () => {
    try {
      state = await api.get('/api/system/machine/services');
      draw(state);
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (data, error = '') => {
    const managed = Boolean(data?.managed);
    const services = Array.isArray(data?.services) ? data.services : [];

    const logsHtml = activeLogs
      ? html`<div class="cpool-box" id="hsvc-logs-box">
          <p>
            <strong>${t('hsvc.logs_title', 'Recent logs for {label}', { label: activeLogs.label || activeLogs.unit })}</strong>
            <button type="button" class="btn-pill-toggle is-small" id="hsvc-logs-close">
              ${t('hsvc.hide_logs', 'Hide logs')}
            </button>
          </p>
          ${
            activeLogs.lines?.length
              ? html`<pre><code>${activeLogs.lines.join('\n')}</code></pre>`
              : html`<p class="cpool-xs-bold-muted">${t('hsvc.no_logs', 'No recent log entries found.')}</p>`
          }
        </div>`
      : '';

    const rowsHtml = services.length
      ? services.map((svc) => {
          const detailParts = [serviceStateLabel(svc)];
          if (svc.sub_state) detailParts.push(svc.sub_state);
          if (svc.since) detailParts.push(svc.since);
          return html`<div class="cpool-box">
            <p>
              <strong>${svc.label || svc.unit}</strong>
              <button type="button" class="btn-pill-toggle is-small" data-hsvc-logs="${svc.id}">
                ${t('hsvc.view_logs', 'Logs')}
              </button>
              ${
                svc.restartable
                  ? html` <button
                      type="button"
                      class="btn-pill-toggle is-small"
                      data-hsvc-restart="${svc.id}"
                      data-hsvc-label="${svc.label || svc.unit}"
                    >
                      ${t('hsvc.restart', 'Restart')}
                    </button>`
                  : ''
              }
            </p>
            <p class="cpool-xs-bold-muted">${svc.unit} · ${detailParts.join(' · ')}</p>
          </div>`;
        })
      : html`<p class="dr-intro">${t('hsvc.empty', 'No managed system services were found.')}</p>`;

    const bodyHtml =
      data && managed
        ? html`<div class="cpool-box">
              <p>
                <strong>${t('hsvc.summary_label', 'Service health:')}</strong>
                ${t(
                  'hsvc.summary_values',
                  '{active, plural, one {# running} other {# running}} of {total} · {failed, plural, one {# failed} other {# failed}}',
                  {
                    active: data.active_count || 0,
                    total: data.total_count || 0,
                    failed: data.failed_count || 0,
                  }
                )}
              </p>
            </div>
            ${logsHtml}
            ${rowsHtml}
            <p class="fw-error" id="hsvc-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-small" id="hsvc-refresh">
                ${t('hsvc.refresh', 'Refresh')}
              </button>
              <button type="button" class="btn-pill-toggle is-primary" data-hsvc-close>
                ${t('dg.close', 'Close')}
              </button>
            </div>`
        : html`<p class="fw-error" id="hsvc-error" role="alert" ${error ? '' : 'hidden'}>
              ${error || t('hsvc.not_managed', 'System services belong to the host operating system on this edition.')}
            </p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-primary" data-hsvc-close>
                ${t('dg.close', 'Close')}
              </button>
            </div>`;

    dlg.innerHTML = html`<h2 id="hsvc-title" class="drive-guide-title">
        ${t('hsvc.title', 'System services & logs')}
      </h2>
      <p class="dr-intro">
        ${t('hsvc.intro', 'Check core NAS background services, inspect recent journal logs, and safely restart a service if needed.')}
      </p>
      ${bodyHtml}`;

    dlg.querySelector('[data-hsvc-close]')?.addEventListener('click', close);
    dlg.querySelector('#hsvc-refresh')?.addEventListener('click', () => load());
    dlg.querySelector('#hsvc-logs-close')?.addEventListener('click', () => {
      activeLogs = null;
      draw(state);
    });

    dlg.querySelectorAll('[data-hsvc-logs]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const el = /** @type {HTMLButtonElement} */ (btn);
        const sid = el.dataset.hsvcLogs || '';
        const errEl = /** @type {HTMLElement | null} */ (dlg.querySelector('#hsvc-error'));
        if (!sid) return;
        if (errEl) errEl.hidden = true;
        el.disabled = true;
        try {
          activeLogs = await api.get(`/api/system/machine/services/${encodeURIComponent(sid)}/logs?lines=80`);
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

    dlg.querySelectorAll('[data-hsvc-restart]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const el = /** @type {HTMLButtonElement} */ (btn);
        const sid = el.dataset.hsvcRestart || '';
        const label = el.dataset.hsvcLabel || sid;
        const errEl = /** @type {HTMLElement | null} */ (dlg.querySelector('#hsvc-error'));
        if (!sid) return;
        if (errEl) errEl.hidden = true;
        el.disabled = true;
        try {
          state = await api.post(`/api/system/machine/services/${encodeURIComponent(sid)}/restart`, {});
          showToast(t('hsvc.restarted_toast', 'Restarted {label}.', { label }), 'success');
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

  dlg.addEventListener('cancel', (e) => {
    e.preventDefault();
    close();
  });

  showDialog(dlg);
  await load();
  return dlg;
}
