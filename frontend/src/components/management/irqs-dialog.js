/**
 * Hardware IRQ interrupts & CPU affinity balance inspector (`/proc/interrupts`).
 * A tool of System › Diagnostics, drawn in its side sheet (diag-tools.js).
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
 * Draws the hardware IRQ interrupts & CPU balance into `host`, the Diagnostics side sheet, and reads it.
 * @param {HTMLElement} host
 * @returns {Promise<() => Promise<void>>} reads it again
 */
export async function mountTool(host) {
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
            </p>`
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
            <p class="fw-error" id="hirq-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>`
      : html`<p class="fw-error" id="hirq-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>`;

    host.innerHTML = html`<p class="dr-intro">
        ${t('hirq.intro', 'Inspect top hardware interrupt sources (NVMe, NIC, HBA, USB) and spot single-CPU IRQ hotspots.')}
      </p>
      ${bodyHtml}`;

    const filterInput = /** @type {HTMLInputElement | null} */ (host.querySelector('#hirq-filter'));
    filterInput?.addEventListener('input', () => {
      query = filterInput.value;
      const listEl = host.querySelector('#hirq-list');
      if (!listEl || !state) return;
      listEl.innerHTML = html`${renderIrqs(filterIrqRows(state.irqs || [], query))}`;
    });
  };

  await load();
  return load;
}
