/**
 * Open listening TCP/UDP ports & process auditor dialog.
 * Loaded on demand from the Network page.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';

/** Localized label for a socket exposure classification. */
export function exposureLabel(exp) {
  if (exp === 'all_interfaces') return t('lp.exp_all', 'All interfaces');
  if (exp === 'loopback') return t('lp.exp_local', 'Localhost only');
  return t('lp.exp_specific', 'Specific IP');
}

/** Filters listening port rows by port number, protocol, address, or process name. */
export function filterListeningPorts(ports, query) {
  const q = String(query || '')
    .trim()
    .toLowerCase();
  if (!q) return ports;
  return ports.filter((p) =>
    [p.port, p.protocol, p.address, p.process, p.exposure].some((v) =>
      String(v || '')
        .toLowerCase()
        .includes(q)
    )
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
 * Opens the Open Listening Ports audit dialog.
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openListeningPortsDialog() {
  document.getElementById('net-listening-ports-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'net-listening-ports-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('aria-labelledby', 'lp-title');

  const close = () => closeDialog(dlg);
  let query = '';
  /** @type {any} */
  let state = null;

  const load = async () => {
    try {
      state = await api.get('/api/network/diagnostics/listening-ports');
      draw(state);
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const renderRows = (data) => {
    const items = filterListeningPorts(Array.isArray(data?.ports) ? data.ports : [], query);
    if (!items.length) return html`<p class="dr-intro">${t('lp.empty', 'No matching listening ports found.')}</p>`;
    return items.map(
      (p) => html`<div class="cpool-box">
        <p>
          <strong>${String(p.protocol || '').toUpperCase()} :${p.port}</strong>
          ${p.process ? ` · ${p.process}` : ''}
        </p>
        <p class="cpool-xs-bold-muted">
          ${p.address} · ${exposureLabel(p.exposure)}${p.pid ? ` · PID ${p.pid}` : ''}
        </p>
      </div>`
    );
  };

  const draw = (data, error = '') => {
    const bodyHtml = !data
      ? ''
      : !data.supported
        ? html`<p class="dr-intro">${t('lp.unsupported', 'The ss socket utility is not available on this host.')}</p>`
        : html`<div class="cpool-box">
              <p>
                <strong>${t('lp.summary_label', 'Listening sockets:')}</strong>
                ${t(
                  'lp.summary_values',
                  '{total, plural, one {# open port} other {# open ports}} · {exposed, plural, one {# bound to all interfaces} other {# bound to all interfaces}}',
                  { total: data.total_count || 0, exposed: data.exposed_count || 0 }
                )}
              </p>
            </div>
            <div class="cpool-box">
              <label class="cpool-xs-bold-muted" for="lp-filter">${t('lp.filter_label', 'Filter ports')}</label>
              <input
                id="lp-filter"
                type="search"
                class="tz-select-input cpool-xs-strong-box"
                value="${query}"
                placeholder="${t('lp.filter_placeholder', 'Search by port, process, or address…')}"
              />
            </div>
            <div id="lp-list">${renderRows(data)}</div>`;

    dlg.innerHTML = html`<h2 id="lp-title" class="drive-guide-title">
        ${t('lp.title', 'Open listening ports')}
      </h2>
      <p class="dr-intro">
        ${t('lp.intro', 'Audit every TCP and UDP port open on this Kiboto, its bind address, and the process listening on it.')}
      </p>
      ${bodyHtml}
      <p class="fw-error" id="lp-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
      <div class="drive-guide-actions">
        <button type="button" class="btn-pill-toggle is-small" id="lp-refresh">${t('lp.refresh', 'Refresh')}</button>
        <button type="button" class="btn-pill-toggle is-primary" data-lp-close>${t('dg.close', 'Close')}</button>
      </div>`;

    dlg.querySelector('[data-lp-close]')?.addEventListener('click', close);
    dlg.querySelector('#lp-refresh')?.addEventListener('click', () => load());
    const filterInput = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#lp-filter'));
    filterInput?.addEventListener('input', () => {
      query = filterInput.value;
      const listEl = dlg.querySelector('#lp-list');
      if (listEl && state) listEl.innerHTML = html`${renderRows(state)}`;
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
