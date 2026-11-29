/**
 * ACPI wakeup sources & sleep state auditor dialog (`/proc/acpi/wakeup`).
 * Loaded on demand from the "This machine" card in Management.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';

/** Filters ACPI wakeup devices by mode (`all` or `enabled`) and search query. */
export function filterWakeupDevices(rows, mode, query) {
  const onlyEnabled = mode === 'enabled';
  const q = String(query || '')
    .trim()
    .toLowerCase();
  return (rows || []).filter((d) => {
    if (onlyEnabled && !d.enabled) return false;
    if (!q) return true;
    return (
      String(d.device || '')
        .toLowerCase()
        .includes(q) ||
      String(d.sysfs_node || '')
        .toLowerCase()
        .includes(q) ||
      String(d.sleep_state || '')
        .toLowerCase()
        .includes(q)
    );
  });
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

function renderDevices(rows) {
  if (!rows.length) {
    return html`<p class="dr-intro">${t('hacp.no_matches', 'No matching ACPI wakeup devices found.')}</p>`;
  }
  return rows.map(
    (d) => html`<div class="cpool-box">
      <p>
        <code>${d.device}</code> · <strong>${d.enabled ? t('hacp.st_enabled', 'Armed') : t('hacp.st_disabled', 'Disabled')}</strong> ·
        ${d.sleep_state || 'S?'}
      </p>
      ${d.sysfs_node ? html`<p class="cpool-xs-bold-muted"><code>${d.sysfs_node}</code></p>` : ''}
    </div>`
  );
}

/**
 * Opens the ACPI wakeup sources & sleep states dialog.
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openAcpiWakeupDialog() {
  document.getElementById('machine-acpi-wakeup-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'machine-acpi-wakeup-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('closedby', 'any');
  dlg.setAttribute('aria-labelledby', 'hacp-title');

  const close = () => closeDialog(dlg);
  let mode = 'all';
  let query = '';
  /** @type {any} */
  let state = null;

  const load = async () => {
    try {
      state = await api.get('/api/system/machine/acpi-wakeup');
      draw(state);
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (data, error = '') => {
    const devs = Array.isArray(data?.devices) ? data.devices : [];
    const filtered = filterWakeupDevices(devs, mode, query);
    const states = Array.isArray(data?.sleep_states) ? data.sleep_states : [];
    const sleepInfo = [
      states.length ? `${t('hacp.states', 'Sleep states')}: ${states.join(', ')}` : '',
      data?.mem_sleep_active ? `${t('hacp.mem_sleep', 'Suspend mode')}: ${data.mem_sleep_active}` : '',
    ]
      .filter(Boolean)
      .join(' · ');

    const bodyHtml = data
      ? !data.available
        ? html`<p class="dr-intro">
              ${t('hacp.unavailable', 'ACPI wakeup telemetry is not available in this environment.')}
            </p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-primary" data-hacp-close>${t('dg.close', 'Close')}</button>
            </div>`
        : html`<div class="cpool-box">
              <p>
                <strong>${t('hacp.summary_label', 'Wakeup sources:')}</strong>
                ${t(
                  'hacp.summary_counts',
                  '{armed, plural, one {# armed} other {# armed}} / {total, plural, one {# device} other {# devices}}',
                  { armed: Number(data.enabled_count || 0), total: Number(data.total_count || 0) }
                )}
              </p>
              ${sleepInfo ? html`<p class="cpool-xs-bold-muted">${sleepInfo}</p>` : ''}
            </div>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-small${mode === 'all' ? ' is-primary' : ''}" data-hacp-mode="all">
                ${t('hacp.mode_all', 'All')}
              </button>
              <button type="button" class="btn-pill-toggle is-small${mode === 'enabled' ? ' is-primary' : ''}" data-hacp-mode="enabled">
                ${t('hacp.mode_enabled', 'Armed only')}
              </button>
            </div>
            <div class="cpool-box">
              <label class="cpool-xs-bold-muted" for="hacp-filter">${t('hacp.filter_label', 'Filter')}</label>
              <input
                id="hacp-filter"
                type="search"
                class="tz-select-input cpool-xs-strong-box"
                value="${query}"
                placeholder="${t('hacp.filter_placeholder', 'Search ACPI device, sleep state, or PCI node...')}"
              />
            </div>
            <div id="hacp-list">${renderDevices(filtered)}</div>
            <p class="fw-error" id="hacp-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-small" id="hacp-refresh">${t('hacp.refresh', 'Refresh')}</button>
              <button type="button" class="btn-pill-toggle is-primary" data-hacp-close>${t('dg.close', 'Close')}</button>
            </div>`
      : html`<p class="fw-error" id="hacp-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-primary" data-hacp-close>${t('dg.close', 'Close')}</button>
          </div>`;

    dlg.innerHTML = html`<h2 id="hacp-title" class="drive-guide-title">
        ${t('hacp.title', 'ACPI wakeup & sleep modes')}
      </h2>
      <p class="dr-intro">
        ${t('hacp.intro', 'Verify Wake-on-LAN readiness, supported suspend modes, and which PCIe or USB devices are armed to wake this NAS.')}
      </p>
      ${bodyHtml}`;

    dlg.querySelector('[data-hacp-close]')?.addEventListener('click', close);
    dlg.querySelector('#hacp-refresh')?.addEventListener('click', () => load());
    dlg.querySelectorAll('[data-hacp-mode]').forEach((btn) => {
      btn.addEventListener('click', () => {
        mode = /** @type {HTMLElement} */ (btn).dataset.hacpMode || 'all';
        draw(state);
      });
    });

    const filterInput = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#hacp-filter'));
    filterInput?.addEventListener('input', () => {
      query = filterInput.value;
      const listEl = dlg.querySelector('#hacp-list');
      if (!listEl || !state) return;
      listEl.innerHTML = html`${renderDevices(filterWakeupDevices(state.devices || [], mode, query))}`;
    });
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
