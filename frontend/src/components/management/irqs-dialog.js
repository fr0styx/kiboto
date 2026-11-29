/**
 * Hardware IRQ interrupts & CPU affinity balance inspector dialog (`/proc/interrupts`).
 * Loaded on demand from the "This machine" card in Management.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';

/** Filters IRQ rows by IRQ id or device/driver description. */
export function filterIrqRows(rows, query) {
  const q = String(query || '')
    .trim()
    .toLowerCase();
  if (!q) return rows || [];
  return (rows || []).filter(
    (r) =>
      String(r.irq || '')
        .toLowerCase()
        .includes(q) ||
      String(r.description || '')
        .toLowerCase()
        .includes(q)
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

function renderIrqs(rows) {
  if (!rows.length) {
    return html`<p class="dr-intro">${t('hirq.no_matches', 'No matching hardware interrupts found.')}</p>`;
  }
  return rows.map((r) => {
    const hot = r.imbalanced ? ` · ${t('hirq.imbalanced', 'Single-CPU hotspot')}` : '';
    return html`<div class="cpool-box">
      <p>
        <code>IRQ ${r.irq}</code> · <strong>${Number(r.total || 0)}</strong> · CPU${Number(r.top_cpu || 0)} (${r.top_cpu_pct}%)${hot}
      </p>
      <p class="cpool-xs-bold-muted">${r.description}</p>
    </div>`;
  });
}

/**
 * Opens the hardware IRQ interrupts & CPU balance dialog.
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openIrqsDialog() {
  document.getElementById('machine-irqs-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'machine-irqs-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('closedby', 'any');
  dlg.setAttribute('aria-labelledby', 'hirq-title');

  const close = () => closeDialog(dlg);
  let query = '';
  /** @type {any} */
  let state = null;

  const load = async () => {
    try {
      state = await api.get('/api/system/machine/interrupts?limit=30');
      draw(state);
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (data, error = '') => {
    const rows = Array.isArray(data?.irqs) ? data.irqs : [];
    const filtered = filterIrqRows(rows, query);

    const bodyHtml = data
      ? !data.available
        ? html`<p class="dr-intro">
              ${t('hirq.unavailable', 'Hardware interrupt telemetry (/proc/interrupts) is not available in this environment.')}
            </p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-primary" data-hirq-close>${t('dg.close', 'Close')}</button>
            </div>`
        : html`<div class="cpool-box">
              <p>
                <strong>${t('hirq.summary_label', 'Interrupt balance:')}</strong>
                ${t(
                  'hirq.summary_counts',
                  '{cpus, plural, one {# CPU} other {# CPUs}} · {hot, plural, one {# hotspot} other {# hotspots}}',
                  { cpus: Number(data.cpu_count || 0), hot: Number(data.imbalanced_count || 0) }
                )}
              </p>
            </div>
            <div class="cpool-box">
              <label class="cpool-xs-bold-muted" for="hirq-filter">${t('hirq.filter_label', 'Filter')}</label>
              <input
                id="hirq-filter"
                type="search"
                class="tz-select-input cpool-xs-strong-box"
                value="${query}"
                placeholder="${t('hirq.filter_placeholder', 'Search IRQ or driver (nvme, igc, ahci, xhci)...')}"
              />
            </div>
            <div id="hirq-list">${renderIrqs(filtered)}</div>
            <p class="fw-error" id="hirq-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-small" id="hirq-refresh">${t('hirq.refresh', 'Refresh')}</button>
              <button type="button" class="btn-pill-toggle is-primary" data-hirq-close>${t('dg.close', 'Close')}</button>
            </div>`
      : html`<p class="fw-error" id="hirq-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-primary" data-hirq-close>${t('dg.close', 'Close')}</button>
          </div>`;

    dlg.innerHTML = html`<h2 id="hirq-title" class="drive-guide-title">
        ${t('hirq.title', 'Hardware interrupts & IRQ balance')}
      </h2>
      <p class="dr-intro">
        ${t('hirq.intro', 'Inspect top hardware interrupt sources (NVMe, NIC, HBA, USB) and spot single-CPU IRQ hotspots.')}
      </p>
      ${bodyHtml}`;

    dlg.querySelector('[data-hirq-close]')?.addEventListener('click', close);
    dlg.querySelector('#hirq-refresh')?.addEventListener('click', () => load());

    const filterInput = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#hirq-filter'));
    filterInput?.addEventListener('input', () => {
      query = filterInput.value;
      const listEl = dlg.querySelector('#hirq-list');
      if (!listEl || !state) return;
      listEl.innerHTML = html`${renderIrqs(filterIrqRows(state.irqs || [], query))}`;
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
