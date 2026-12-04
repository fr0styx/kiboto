/**
 * Network diagnostics dialog: per-NIC link & error/drop counters + Ping/TCP & DNS/PTR lookup.
 * Loaded on demand from the Network tab in Management.
 */
import { api } from '../../api.js';
import { formatFixed } from '../../format.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { formatBytes } from '../../utils.js';

const PRESET_TARGETS = ['1.1.1.1', '8.8.8.8', 'cloudflare.com', 'github.com'];

/** Formats a NIC speed in Mbps into a human-friendly link rate string. */
export function formatLinkSpeed(speedMbps, duplex = '') {
  const n = Number(speedMbps);
  const cleanDuplex = duplex === 'full' || duplex === 'half' ? duplex : '';
  if (!Number.isFinite(n) || n <= 0) return t('nd.speed_unknown', 'Link speed unknown');
  const rate = n >= 1000 ? `${n % 1000 === 0 ? n / 1000 : formatFixed(n / 1000, 1)} Gbps` : `${n} Mbps`;
  if (!cleanDuplex) return rate;
  const dupLabel = cleanDuplex === 'full' ? t('nd.duplex_full', 'full duplex') : t('nd.duplex_half', 'half duplex');
  return `${rate} · ${dupLabel}`;
}

/** Filters interface list by 'all' | 'up' | 'warn'. */
export function filterInterfaces(nics, mode) {
  const m = String(mode || 'all');
  return (nics || []).filter((nic) => {
    if (m === 'up') return Boolean(nic.link_up || String(nic.operstate).toLowerCase() === 'up');
    if (m === 'warn') return Boolean(nic.has_errors);
    return true;
  });
}

function attachLightDismiss(dlg, close) {
  dlg.setAttribute('closedby', 'any');
  if (!('closedBy' in HTMLDialogElement.prototype)) {
    let pressedOutside = false;
    const isOutside = (e) => {
      const r = dlg.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    dlg.addEventListener('pointerdown', (e) => {
      pressedOutside = isOutside(e);
    });
    dlg.addEventListener('pointerup', (e) => {
      if (pressedOutside && isOutside(e)) close();
      pressedOutside = false;
    });
  }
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

function nicStateBadge(operstate) {
  const s = String(operstate || 'unknown').toLowerCase();
  if (s === 'up') return html`<span class="nd-badge is-ok">${t('nd.state_up', 'Up')}</span>`;
  if (s === 'down') return html`<span class="nd-badge">${t('nd.state_down', 'Down')}</span>`;
  return html`<span class="nd-badge is-warn">${t('nd.state_unknown', 'Unknown')}</span>`;
}

function renderPingCard(pingResult) {
  if (!pingResult) return '';
  const ok = Boolean(pingResult.reachable);
  const methodTag =
    pingResult.method === 'tcp'
      ? t('nd.method_tcp', 'TCP :{port}', { port: pingResult.tcp_port || 443 })
      : t('nd.method_icmp', 'ICMP');
  const avgVal = pingResult.avg_ms != null ? `${formatFixed(pingResult.avg_ms, 1)} ms` : '-';
  const minMaxVal =
    pingResult.min_ms != null && pingResult.max_ms != null
      ? `${formatFixed(pingResult.min_ms, 1)} / ${formatFixed(pingResult.max_ms, 1)} ms`
      : '-';
  return html`<section class="nd-result-card ${ok ? 'is-ok' : 'is-fail'}" id="nd-ping-result" role="status" aria-live="polite">
    <div class="nd-result-head">
      <div class="nd-result-title">
        <span>${t('nd.ping_title', 'Ping')}</span>
        <code>${pingResult.target}</code>
      </div>
      <div class="nd-filter-group">
        <span class="nd-badge is-info">${methodTag}</span>
        <span class="nd-badge ${ok ? 'is-ok' : 'is-fail'}">
          ${ok ? t('nd.status_reachable', 'Reachable') : t('nd.status_unreachable', 'Unreachable')}
        </span>
      </div>
    </div>
    <div class="nd-kpi-grid">
      <div class="nd-kpi">
        <span class="nd-kpi-label">${t('nd.kpi_avg', 'Avg RTT')}</span>
        <span class="nd-kpi-val">${avgVal}</span>
      </div>
      <div class="nd-kpi">
        <span class="nd-kpi-label">${t('nd.kpi_minmax', 'Min / max')}</span>
        <span class="nd-kpi-val">${minMaxVal}</span>
      </div>
      <div class="nd-kpi">
        <span class="nd-kpi-label">${t('nd.kpi_packets', 'Packets')}</span>
        <span class="nd-kpi-val">${pingResult.received || 0} / ${pingResult.transmitted || 0}</span>
      </div>
      <div class="nd-kpi">
        <span class="nd-kpi-label">${t('nd.kpi_loss', 'Packet loss')}</span>
        <span class="nd-kpi-val">${formatFixed(Number(pingResult.loss_percent || 0), 0)}%</span>
      </div>
    </div>
  </section>`;
}

function renderDnsCard(dnsResult) {
  if (!dnsResult) return '';
  const ok = Boolean(dnsResult.resolved);
  const recType = dnsResult.record_type || 'A/AAAA';
  const v4 = Array.isArray(dnsResult.ipv4_addresses) ? dnsResult.ipv4_addresses : [];
  const v6 = Array.isArray(dnsResult.ipv6_addresses) ? dnsResult.ipv6_addresses : [];
  const fallbackAddrs = !v4.length && !v6.length && Array.isArray(dnsResult.addresses) ? dnsResult.addresses : [];
  const ns = Array.isArray(dnsResult.nameservers) ? dnsResult.nameservers : [];

  return html`<section class="nd-result-card ${ok ? 'is-ok' : 'is-fail'}" id="nd-dns-result" role="status" aria-live="polite">
    <div class="nd-result-head">
      <div class="nd-result-title">
        <span>${t('nd.dns_title', 'DNS lookup')}</span>
        <code>${dnsResult.target}</code>
      </div>
      <div class="nd-filter-group">
        <span class="nd-badge is-info">${recType}</span>
        <span class="nd-badge">${formatFixed(Number(dnsResult.elapsed_ms || 0), 1)} ms</span>
        <span class="nd-badge ${ok ? 'is-ok' : 'is-fail'}">
          ${ok ? t('nd.status_resolved', 'Resolved') : t('nd.status_failed', 'Failed')}
        </span>
      </div>
    </div>
    ${
      ok
        ? html`<div class="nd-dns-records">
            ${
              dnsResult.ptr_hostname
                ? html`<div class="nd-dns-row">
                    <span class="nd-dns-key">${t('nd.dns_ptr', 'Hostname (PTR)')}</span>
                    <div class="nd-dns-chips"><span class="nd-code-chip">${dnsResult.ptr_hostname}</span></div>
                  </div>`
                : ''
            }
            ${
              dnsResult.canonical_name && dnsResult.canonical_name !== dnsResult.ptr_hostname
                ? html`<div class="nd-dns-row">
                    <span class="nd-dns-key">${t('nd.dns_cname', 'Canonical')}</span>
                    <div class="nd-dns-chips"><span class="nd-code-chip">${dnsResult.canonical_name}</span></div>
                  </div>`
                : ''
            }
            ${
              v4.length
                ? html`<div class="nd-dns-row">
                    <span class="nd-dns-key">${t('nd.dns_ipv4', 'IPv4 (A)')}</span>
                    <div class="nd-dns-chips">${v4.map((a) => html`<span class="nd-code-chip">${a}</span>`)}</div>
                  </div>`
                : ''
            }
            ${
              v6.length
                ? html`<div class="nd-dns-row">
                    <span class="nd-dns-key">${t('nd.dns_ipv6', 'IPv6 (AAAA)')}</span>
                    <div class="nd-dns-chips">${v6.map((a) => html`<span class="nd-code-chip">${a}</span>`)}</div>
                  </div>`
                : ''
            }
            ${
              fallbackAddrs.length
                ? html`<div class="nd-dns-row">
                    <span class="nd-dns-key">${t('nd.dns_addrs', 'Addresses')}</span>
                    <div class="nd-dns-chips">
                      ${fallbackAddrs.map((a) => html`<span class="nd-code-chip">${a}</span>`)}
                    </div>
                  </div>`
                : ''
            }
            ${
              ns.length
                ? html`<div class="nd-dns-row">
                    <span class="nd-dns-key">${t('nd.dns_resolvers', 'Resolvers')}</span>
                    <div class="nd-dns-chips">${ns.map((s) => html`<span class="nd-code-chip">${s}</span>`)}</div>
                  </div>`
                : ''
            }
          </div>`
        : html`<p class="cpool-xs-bold-muted">
            ${t('nd.dns_fail', 'Resolution failed ({err})', { err: dnsResult.error || 'NXDOMAIN' })}
          </p>`
    }
  </section>`;
}

function renderNicCards(nics) {
  if (!nics.length) {
    return html`<p class="dr-intro">${t('nd.no_nics', 'No matching network interfaces found.')}</p>`;
  }
  return html`<div class="nd-nic-list">
    ${nics.map((nic) => {
      const rxIssues = (nic.rx_errors || 0) + (nic.rx_dropped || 0);
      const txIssues = (nic.tx_errors || 0) + (nic.tx_dropped || 0);
      const specParts = [
        formatLinkSpeed(nic.speed_mbps, nic.duplex),
        nic.mtu ? `MTU ${nic.mtu}` : '',
        nic.mac_address || '',
      ].filter(Boolean);
      return html`<article class="nd-nic-card${nic.has_errors ? ' is-warn' : ''}">
        <div class="nd-nic-top">
          <div class="nd-nic-id">
            <span class="nd-nic-name">${nic.name}</span>
            ${nicStateBadge(nic.operstate)}
            ${
              nic.has_errors
                ? html`<span class="nd-badge is-warn">${t('nd.errors_tag', 'Drops / errors')}</span>`
                : html`<span class="nd-badge is-ok">${t('nd.clean_tag', 'Clean')}</span>`
            }
          </div>
          <span class="nd-nic-spec">${specParts.join(' · ')}</span>
        </div>
        <div class="nd-nic-metrics">
          <div class="nd-nic-dir">
            <span class="nd-nic-dir-bytes">RX ${formatBytes(nic.rx_bytes || 0)}</span>
            <span class="nd-nic-dir-errs${rxIssues > 0 ? ' is-nonzero' : ''}">
              ${t('nd.dir_issues', '{err} err · {drop} drop', {
                err: nic.rx_errors || 0,
                drop: nic.rx_dropped || 0,
              })}
            </span>
          </div>
          <div class="nd-nic-dir">
            <span class="nd-nic-dir-bytes">TX ${formatBytes(nic.tx_bytes || 0)}</span>
            <span class="nd-nic-dir-errs${txIssues > 0 ? ' is-nonzero' : ''}">
              ${t('nd.dir_issues', '{err} err · {drop} drop', {
                err: nic.tx_errors || 0,
                drop: nic.tx_dropped || 0,
              })}
            </span>
          </div>
        </div>
      </article>`;
    })}
  </div>`;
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
  attachLightDismiss(dlg, close);

  /** @type {any[]} */
  let interfaces = [];
  /** @type {any} */
  let pingResult = null;
  /** @type {any} */
  let dnsResult = null;
  let lastTarget = '1.1.1.1';
  let nicFilter = 'all';
  let busyKind = '';

  const loadInterfaces = async () => {
    try {
      const data = await api.get('/api/network/diagnostics/interfaces');
      interfaces = Array.isArray(data?.interfaces) ? data.interfaces : [];
      draw();
    } catch (e) {
      draw(e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (error = '') => {
    const upCount = interfaces.filter((n) => n.link_up || String(n.operstate).toLowerCase() === 'up').length;
    const warnCount = interfaces.filter((n) => n.has_errors).length;
    const shownNics = filterInterfaces(interfaces, nicFilter);
    const hasResults = Boolean(pingResult || dnsResult);

    dlg.innerHTML = html`<header class="nd-head">
        <div class="nd-head-text">
          <h2 id="nd-title" class="drive-guide-title">${t('nd.title', 'Network diagnostics')}</h2>
          <p class="dr-intro">
            ${t('nd.intro', 'Check interface link health and error counters, or run ping and DNS lookups directly from this NAS.')}
          </p>
        </div>
        <button type="button" class="nd-close-x" data-nd-close aria-label="${t('dg.close', 'Close')}" data-i18n-aria-label="dg.close">×</button>
      </header>

      <form id="nd-probe-form" class="nd-probe-card">
        <label class="nd-probe-label" for="nd-target">
          ${t('nd.target_label', 'Hostname or IP address')}
        </label>
        <div class="nd-probe-row">
          <input
            id="nd-target"
            name="target"
            type="text"
            class="nd-probe-input"
            value="${lastTarget}"
            autocorrect="off"
            autocapitalize="none"
            spellcheck="false"
            enterkeyhint="go"
            placeholder="${t('nd.target_placeholder', 'e.g. 1.1.1.1 or cloudflare.com')}"
          />
          <div class="nd-probe-btns">
            <button
              type="submit"
              class="btn-pill-toggle is-primary"
              id="nd-run-ping"
              ${busyKind ? 'disabled' : ''}
              title="${t('nd.ping_title', 'Ping')}" data-i18n-title="nd.ping_title"
            >
              ${busyKind === 'ping' ? t('nd.ping_running', 'Pinging...') : t('nd.ping_btn', 'Ping')}
            </button>
            <button
              type="button"
              class="btn-pill-toggle"
              id="nd-run-dns"
              ${busyKind ? 'disabled' : ''}
              title="${t('nd.dns_title', 'DNS lookup')}" data-i18n-title="nd.dns_title"
            >
              ${busyKind === 'dns' ? t('nd.dns_running', 'Looking up...') : t('nd.dns_btn', 'DNS lookup')}
            </button>
          </div>
        </div>
        <div class="nd-presets">
          <span class="nd-presets-label">${t('nd.quick_targets', 'Quick test:')}</span>
          ${PRESET_TARGETS.map(
            (preset) => html`<button type="button" class="nd-preset-chip" data-nd-preset="${preset}">${preset}</button>`
          )}
        </div>
      </form>

      <p class="fw-error" id="nd-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>

      ${
        hasResults
          ? html`<div class="nd-results-stack">
              ${renderPingCard(pingResult)}
              ${renderDnsCard(dnsResult)}
            </div>`
          : ''
      }

      <div class="nd-section-bar">
        <div class="nd-section-title">
          <h3>${t('nd.nics_heading', 'Interfaces')}</h3>
          <span class="nd-badge is-ok">${t('nd.up_badge', '{count} up', { count: upCount })}</span>
          ${
            warnCount > 0
              ? html`<span class="nd-badge is-warn">${t('nd.warn_badge', '{count} with drops', { count: warnCount })}</span>`
              : ''
          }
        </div>
        <div class="nd-filter-group">
          <button
            type="button"
            class="btn-pill-toggle is-small${nicFilter === 'all' ? ' is-primary' : ''}"
            data-nd-nic-filter="all"
          >
            ${t('nd.filter_all', 'All')}
          </button>
          <button
            type="button"
            class="btn-pill-toggle is-small${nicFilter === 'up' ? ' is-primary' : ''}"
            data-nd-nic-filter="up"
          >
            ${t('nd.state_up', 'Up')}
          </button>
          <button
            type="button"
            class="btn-pill-toggle is-small${nicFilter === 'warn' ? ' is-primary' : ''}"
            data-nd-nic-filter="warn"
          >
            ${t('nd.filter_warn', 'Drops / errors')}
          </button>
        </div>
      </div>

      ${renderNicCards(shownNics)}

      <footer class="nd-footer">
        <button type="button" class="btn-pill-toggle is-small" id="nd-refresh">${t('nd.refresh', 'Refresh')}</button>
        <button type="button" class="btn-pill-toggle is-primary" data-nd-close>${t('dg.close', 'Close')}</button>
      </footer>`;

    dlg.querySelectorAll('[data-nd-close]').forEach((el) => el.addEventListener('click', close));
    dlg.querySelector('#nd-refresh')?.addEventListener('click', () => loadInterfaces());

    dlg.querySelectorAll('[data-nd-nic-filter]').forEach((btn) => {
      btn.addEventListener('click', () => {
        nicFilter = /** @type {HTMLElement} */ (btn).dataset.ndNicFilter || 'all';
        draw();
      });
    });

    dlg.querySelectorAll('[data-nd-preset]').forEach((chip) => {
      chip.addEventListener('click', () => {
        const val = /** @type {HTMLElement} */ (chip).dataset.ndPreset || '';
        const input = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#nd-target'));
        if (input && val) {
          input.value = val;
          lastTarget = val;
          input.focus();
        }
      });
    });

    const runProbe = async (kind) => {
      const input = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#nd-target'));
      const target = (input?.value || '').trim();
      lastTarget = target;
      if (!target) return;
      busyKind = kind;
      draw();
      try {
        if (kind === 'ping') {
          pingResult = await api.post('/api/network/diagnostics/ping', { target, count: 3 });
        } else {
          dnsResult = await api.post('/api/network/diagnostics/dns', { target });
        }
        busyKind = '';
        draw();
      } catch (err) {
        busyKind = '';
        draw(err instanceof Error ? err.message : String(err));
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
