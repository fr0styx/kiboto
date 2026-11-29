/**
 * Network diagnostics dialog: per-NIC error/drop counters, ICMP ping, and DNS resolution latency.
 * Loaded on demand from the Network page.
 */
import { api } from '../../api.js';
import { formatBytes, formatFixed } from '../../format.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';

/** Formats a NIC speed/duplex/MTU summary string. */
export function nicLinkSummary(nic) {
  if (!nic) return '';
  const speed = nic.speed_mbps ? `${nic.speed_mbps} Mbps` : t('nd.speed_unknown', 'Link speed unknown');
  const dup = nic.duplex ? ` ${nic.duplex}` : '';
  const mtu = nic.mtu ? ` · MTU ${nic.mtu}` : '';
  return `${nic.operstate || 'unknown'} · ${speed}${dup}${mtu}`;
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
 * Opens the Network Diagnostics dialog.
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openNetDiagnosticsDialog() {
  document.getElementById('net-diagnostics-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'net-diagnostics-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('aria-labelledby', 'nd-title');

  const close = () => closeDialog(dlg);
  /** @type {any[]} */
  let interfaces = [];
  /** @type {any} */
  let pingResult = null;
  /** @type {any} */
  let dnsResult = null;
  let lastTarget = '1.1.1.1';

  const loadInterfaces = async () => {
    try {
      const res = await api.get('/api/network/diagnostics/interfaces');
      interfaces = Array.isArray(res?.interfaces) ? res.interfaces : [];
      draw();
    } catch (e) {
      draw(e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (error = '') => {
    const nicsHtml = interfaces.length
      ? interfaces.map(
          (nic) => html`<div class="cpool-box">
            <p>
              <strong>${nic.name}</strong>
              ${nic.has_errors ? ` · ${t('nd.errors_badge', 'Errors/drops detected')}` : ''}
            </p>
            <p class="cpool-xs-bold-muted">${nicLinkSummary(nic)}</p>
            <p class="cpool-xs-bold-muted">
              ${t('nd.traffic_line', 'RX: {rx} ({rxErr} err, {rxDrop} drop) · TX: {tx} ({txErr} err, {txDrop} drop)', {
                rx: formatBytes(nic.rx_bytes || 0),
                rxErr: nic.rx_errors || 0,
                rxDrop: nic.rx_dropped || 0,
                tx: formatBytes(nic.tx_bytes || 0),
                txErr: nic.tx_errors || 0,
                txDrop: nic.tx_dropped || 0,
              })}
            </p>
          </div>`
        )
      : html`<p class="dr-intro">${t('nd.no_nics', 'No physical network interfaces found.')}</p>`;

    const pingHtml = pingResult
      ? html`<div class="cpool-box" id="nd-ping-result">
          <p>
            <strong>${t('nd.ping_heading', 'Ping {target}:', { target: pingResult.target })}</strong>
            ${
              pingResult.reachable
                ? t('nd.ping_ok', 'Reachable ({rx}/{tx} packets, avg {avg} ms, {loss}% loss)', {
                    rx: pingResult.received,
                    tx: pingResult.transmitted,
                    avg: pingResult.avg_ms != null ? formatFixed(pingResult.avg_ms, 1) : '-',
                    loss: pingResult.loss_percent,
                  })
                : t('nd.ping_fail', 'Unreachable ({loss}% packet loss)', { loss: pingResult.loss_percent })
            }
          </p>
        </div>`
      : '';

    const dnsHtml = dnsResult
      ? html`<div class="cpool-box" id="nd-dns-result">
          <p>
            <strong>${t('nd.dns_heading', 'DNS {target}:', { target: dnsResult.target })}</strong>
            ${
              dnsResult.resolved
                ? t('nd.dns_ok', '{addrs} ({ms} ms)', {
                    addrs: dnsResult.addresses.join(', '),
                    ms: formatFixed(dnsResult.elapsed_ms, 1),
                  })
                : t('nd.dns_fail', 'Resolution failed ({err})', { err: dnsResult.error || 'NXDOMAIN' })
            }
          </p>
        </div>`
      : '';

    dlg.innerHTML = html`<h2 id="nd-title" class="drive-guide-title">
        ${t('nd.title', 'Network diagnostics')}
      </h2>
      <p class="dr-intro">
        ${t('nd.intro', 'Check interface link health and error counters, or run ping and DNS lookups directly from this NAS.')}
      </p>
      <form id="nd-probe-form" class="cpool-box">
        <label class="cpool-xs-bold-muted" for="nd-target">
          ${t('nd.target_label', 'Hostname or IP address')}
        </label>
        <input
          id="nd-target"
          type="text"
          class="tz-select-input cpool-xs-strong-box"
          value="${lastTarget}"
          placeholder="${t('nd.target_placeholder', 'e.g. 192.168.1.1 or cloudflare.com')}"
        />
        <div class="drive-guide-actions">
          <button type="submit" class="btn-pill-toggle is-primary" id="nd-run-ping">
            ${t('nd.ping_btn', 'Ping')}
          </button>
          <button type="button" class="btn-pill-toggle is-small" id="nd-run-dns">
            ${t('nd.dns_btn', 'DNS lookup')}
          </button>
        </div>
      </form>
      ${pingHtml}
      ${dnsHtml}
      <h3>${t('nd.nics_heading', 'Interface counters')}</h3>
      ${nicsHtml}
      <p class="fw-error" id="nd-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
      <div class="drive-guide-actions">
        <button type="button" class="btn-pill-toggle is-small" id="nd-refresh">${t('nd.refresh', 'Refresh')}</button>
        <button type="button" class="btn-pill-toggle is-primary" data-nd-close>${t('dg.close', 'Close')}</button>
      </div>`;

    dlg.querySelector('[data-nd-close]')?.addEventListener('click', close);
    dlg.querySelector('#nd-refresh')?.addEventListener('click', () => loadInterfaces());

    const runProbe = async (kind) => {
      const input = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#nd-target'));
      const errEl = /** @type {HTMLElement | null} */ (dlg.querySelector('#nd-error'));
      const target = (input?.value || '').trim();
      lastTarget = target;
      if (!target) return;
      if (errEl) errEl.hidden = true;
      const btn = /** @type {HTMLButtonElement | null} */ (
        dlg.querySelector(kind === 'ping' ? '#nd-run-ping' : '#nd-run-dns')
      );
      if (btn) btn.disabled = true;
      try {
        if (kind === 'ping') {
          pingResult = await api.post('/api/network/diagnostics/ping', { target, count: 3 });
        } else {
          dnsResult = await api.post('/api/network/diagnostics/dns', { target });
        }
        draw();
      } catch (err) {
        if (errEl) {
          errEl.textContent = err instanceof Error ? err.message : String(err);
          errEl.hidden = false;
        }
        if (btn) btn.disabled = false;
      }
    };

    dlg.querySelector('#nd-probe-form')?.addEventListener('submit', async (e) => {
      e.preventDefault();
      await runProbe('ping');
    });
    dlg.querySelector('#nd-run-dns')?.addEventListener('click', async () => {
      await runProbe('dns');
    });
  };

  dlg.addEventListener('cancel', (e) => {
    e.preventDefault();
    close();
  });

  showDialog(dlg);
  await loadInterfaces();
  return dlg;
}
