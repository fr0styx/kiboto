/**
 * NTP clock synchronization telemetry and custom time server configuration dialog.
 * Loaded on demand from the "This machine" card on Kiboto OS.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { showToast } from '../../toast.js';

/** Splits comma-, space-, or newline-separated NTP server input into a clean list. */
export function parseNtpInput(raw) {
  return String(raw || '')
    .split(/[\s,]+/)
    .map((s) => s.trim())
    .filter(Boolean);
}

/** Summarizes live NTP synchronization state. */
export function ntpSyncSummary(data) {
  if (!data || !data.can) return t('ntp.cannot', 'Clock synchronization is unavailable on this machine.');
  if (!data.automatic) return t('ntp.off', 'Automatic clock sync is turned off.');
  return data.in_step
    ? t('ntp.synced', 'Clock is synchronized.')
    : t('ntp.waiting', 'Waiting for first response from time server.');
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
 * Opens the NTP status & custom time servers dialog.
 * @param {() => void} [done]
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openNtpDialog(done = () => {}) {
  document.getElementById('machine-ntp-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'machine-ntp-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('aria-labelledby', 'ntp-title');

  const close = () => closeDialog(dlg);

  const load = async () => {
    try {
      draw(await api.get('/api/system/machine/ntp'));
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (data, error = '') => {
    const managed = Boolean(data?.managed);
    const servers = Array.isArray(data?.servers) ? data.servers : [];
    const activeServer = data?.server
      ? data.stratum != null
        ? t('ntp.server_stratum', '{server} (stratum {stratum})', { server: data.server, stratum: data.stratum })
        : data.server
      : t('ntp.server_none', 'Not connected yet');

    const bodyHtml =
      data && managed
        ? html`<div class="cpool-box">
              <p><strong>${ntpSyncSummary(data)}</strong></p>
              <p class="cpool-xs-bold-muted">
                ${t('ntp.active_server', 'Active server: {server}', { server: activeServer })}
              </p>
              ${
                data.offset || data.jitter
                  ? html`<p class="cpool-xs-bold-muted">
                      ${t('ntp.offset_jitter', 'Offset: {offset} · Jitter: {jitter}', {
                        offset: data.offset || '-',
                        jitter: data.jitter || '-',
                      })}
                    </p>`
                  : ''
              }
              ${
                data.poll_interval
                  ? html`<p class="cpool-xs-bold-muted">
                      ${t('ntp.poll_interval', 'Poll interval: {interval}', { interval: data.poll_interval })}
                    </p>`
                  : ''
              }
            </div>
            <form id="ntp-form" class="cpool-box">
              <label class="cpool-xs-bold-muted" for="ntp-servers-input">
                ${t('ntp.servers_label', 'Custom NTP servers (space or comma separated, leave blank for system defaults)')}
              </label>
              <input
                id="ntp-servers-input"
                type="text"
                class="tz-select-input cpool-xs-strong-box"
                value="${servers.join(', ')}"
                placeholder="${t('ntp.servers_placeholder', 'e.g. 192.168.1.1, time.cloudflare.com')}"
              />
              <div class="drive-guide-actions">
                <button type="submit" class="btn-pill-toggle is-primary" id="ntp-save">
                  ${t('ntp.save', 'Save servers')}
                </button>
                <button type="button" class="btn-pill-toggle is-small" id="ntp-reset">
                  ${t('ntp.use_defaults', 'Use system defaults')}
                </button>
              </div>
            </form>
            <p class="fw-error" id="ntp-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-small" id="ntp-refresh">
                ${t('ntp.refresh', 'Refresh')}
              </button>
              <button type="button" class="btn-pill-toggle" data-ntp-close>${t('dg.close', 'Close')}</button>
            </div>`
        : html`<p class="fw-error" id="ntp-error" role="alert" ${error ? '' : 'hidden'}>
              ${error || t('ntp.not_managed', 'Clock settings belong to the host system on this edition.')}
            </p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-primary" data-ntp-close>
                ${t('dg.close', 'Close')}
              </button>
            </div>`;

    dlg.innerHTML = html`<h2 id="ntp-title" class="drive-guide-title">
        ${t('ntp.title', 'Clock sync & NTP servers')}
      </h2>
      <p class="dr-intro">
        ${t('ntp.intro', 'View live network time sync accuracy and optionally point this machine at local or custom NTP servers.')}
      </p>
      ${bodyHtml}`;

    dlg.querySelector('[data-ntp-close]')?.addEventListener('click', close);
    dlg.querySelector('#ntp-refresh')?.addEventListener('click', () => load());

    const submitServers = async (list) => {
      const errEl = /** @type {HTMLElement | null} */ (dlg.querySelector('#ntp-error'));
      const saveBtn = /** @type {HTMLButtonElement | null} */ (dlg.querySelector('#ntp-save'));
      const resetBtn = /** @type {HTMLButtonElement | null} */ (dlg.querySelector('#ntp-reset'));
      if (errEl) errEl.hidden = true;
      if (saveBtn) saveBtn.disabled = true;
      if (resetBtn) resetBtn.disabled = true;
      try {
        const updated = await api.put('/api/system/machine/ntp', { servers: list });
        showToast(
          list.length
            ? t('ntp.saved_toast', 'Custom NTP servers saved.')
            : t('ntp.reset_toast', 'Restored system default NTP servers.'),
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
        if (resetBtn) resetBtn.disabled = false;
      }
    };

    dlg.querySelector('#ntp-form')?.addEventListener('submit', async (e) => {
      e.preventDefault();
      const input = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#ntp-servers-input'));
      await submitServers(parseNtpInput(input?.value || ''));
    });

    dlg.querySelector('#ntp-reset')?.addEventListener('click', async () => {
      await submitServers([]);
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
