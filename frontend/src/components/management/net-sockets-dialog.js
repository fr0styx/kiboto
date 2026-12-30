/**
 * Kernel TCP/UDP socket state summary & connection leak monitor dialog (`/proc/net`).
 * Loaded on demand from Network settings.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { openCanvasDialog, closeCanvasDialog } from '../kb-dialog.js';

const STATE_ORDER = [
  ['established', 'nsock.st_established', 'ESTABLISHED'],
  ['listen', 'nsock.st_listen', 'LISTEN'],
  ['time_wait', 'nsock.st_time_wait', 'TIME_WAIT'],
  ['close_wait', 'nsock.st_close_wait', 'CLOSE_WAIT'],
  ['syn_recv', 'nsock.st_syn_recv', 'SYN_RECV'],
  ['syn_sent', 'nsock.st_syn_sent', 'SYN_SENT'],
  ['fin_wait1', 'nsock.st_fin_wait1', 'FIN_WAIT1'],
  ['fin_wait2', 'nsock.st_fin_wait2', 'FIN_WAIT2'],
  ['last_ack', 'nsock.st_last_ack', 'LAST_ACK'],
  ['closing', 'nsock.st_closing', 'CLOSING'],
];

/** Returns ordered TCP state rows with counts. */
export function buildSocketStateRows(states) {
  const s = states && typeof states === 'object' ? states : {};
  return STATE_ORDER.map(([key, i18nKey, fallback]) => ({
    key,
    label: t(i18nKey, fallback),
    count: Number(s[key] || 0),
  }));
}

function showDialog(dlg) {
  document.body.appendChild(dlg);
  openCanvasDialog(dlg, { onClose: () => dlg.remove() });
}

function closeDialog(dlg) {
  closeCanvasDialog(dlg);
  dlg.remove();
}

/**
 * Opens the TCP/UDP socket state summary dialog.
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openNetSocketsDialog() {
  document.getElementById('net-sockets-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'net-sockets-dialog';
  dlg.className = 'kb-sheet kb-sheet--side';
  dlg.dataset.sheet = 'side';
  dlg.setAttribute('closedby', 'any');
  dlg.setAttribute('aria-labelledby', 'nsock-title');

  const close = () => closeDialog(dlg);

  const load = async () => {
    try {
      const data = await api.get('/api/network/diagnostics/sockets');
      draw(data);
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (data, error = '') => {
    const rows = buildSocketStateRows(data?.states);
    const bodyHtml = data
      ? !data.available
        ? html`<p class="dr-intro">
              ${t('nsock.unavailable', 'Kernel socket telemetry (/proc/net) is not available in this environment.')}
            </p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-primary" data-nsock-close>${t('dg.close', 'Close')}</button>
            </div>`
        : html`<div class="cpool-box">
              <p>
                <strong>${t('nsock.summary_label', 'Kernel sockets:')}</strong>
                ${t(
                  'nsock.summary_counts',
                  '{used, plural, one {# total socket} other {# total sockets}} · {tcp, plural, one {# TCP} other {# TCP}} · {udp, plural, one {# UDP} other {# UDP}}',
                  {
                    used: Number(data.sockets_used || 0),
                    tcp: Number(data.tcp_total || 0),
                    udp: Number(data.udp_total || 0),
                  }
                )}
              </p>
              ${data.hint ? html`<p class="cpool-xs-bold-muted">${data.hint}</p>` : ''}
            </div>
            <div id="nsock-list" class="kb-datatable-wrap">
              <table class="kb-datatable">
                <tbody>
                  ${rows.map(
                    (r) => html`<tr>
                      <td><code>${r.label}</code></td>
                      <td class="nsock-cnt"><strong>${r.count}</strong></td>
                    </tr>`
                  )}
                </tbody>
              </table>
            </div>
            <p class="fw-error" id="nsock-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-small" id="nsock-refresh">${t('nsock.refresh', 'Refresh')}</button>
              <button type="button" class="btn-pill-toggle is-primary" data-nsock-close>${t('dg.close', 'Close')}</button>
            </div>`
      : html`<p class="fw-error" id="nsock-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-primary" data-nsock-close>${t('dg.close', 'Close')}</button>
          </div>`;

    dlg.innerHTML = html`<header class="kb-dialog-head kb-sheet-head">
        <span class="kb-dialog-icon" aria-hidden="true"><svg class="ic" aria-hidden="true"><use href="#i-net"/></svg></span>
        <div class="kb-dialog-titles">
          <h2 id="nsock-title" class="kb-dialog-title">${t('nsock.title', 'TCP & UDP socket states')}</h2>
          <p class="kb-dialog-sub">${t('nsock.intro', 'Inspect live kernel TCP connection states (ESTABLISHED, LISTEN, TIME_WAIT, CLOSE_WAIT) and UDP sockets to spot connection leaks.')}</p>
        </div>
        <button type="button" class="kb-dialog-close" data-dialog-close aria-label="${t('common.close', 'Close')}">×</button>
      </header>
      <div class="kb-dialog-body kb-sheet-body">${bodyHtml}</div>`;

    dlg.querySelector('[data-nsock-close]')?.addEventListener('click', close);
    dlg.querySelector('#nsock-refresh')?.addEventListener('click', () => load());
  };

  dlg.addEventListener('click', (e) => {
    if (e.target === dlg) close();
  });
  dlg.addEventListener('cancel', (e) => {
    e.preventDefault();
    close();
  });

  showDialog(dlg);
  await load();
  return dlg;
}
