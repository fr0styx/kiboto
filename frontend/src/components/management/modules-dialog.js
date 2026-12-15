/**
 * Loaded Linux kernel modules & hardware drivers inspector (`/proc/modules`).
 * A tool of System › Diagnostics, drawn in its side sheet (diag-tools.js).
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { formatBytes } from '../../utils.js';

/** Filters kernel module rows by category and search query. */
export function filterKernelModules(rows, category, query) {
  const cat = String(category || 'all').toLowerCase();
  const q = String(query || '')
    .trim()
    .toLowerCase();
  return (rows || []).filter((m) => {
    if (cat !== 'all' && String(m.category || '').toLowerCase() !== cat) return false;
    if (!q) return true;
    const deps = Array.isArray(m.used_by) ? m.used_by.join(' ') : '';
    return (
      String(m.name || '')
        .toLowerCase()
        .includes(q) ||
      deps.toLowerCase().includes(q) ||
      String(m.category || '')
        .toLowerCase()
        .includes(q)
    );
  });
}

function categoryLabel(cat) {
  const c = String(cat || 'kernel').toLowerCase();
  if (c === 'filesystem') return t('hmod.cat_filesystem', 'Filesystem');
  if (c === 'storage') return t('hmod.cat_storage', 'Storage');
  if (c === 'network') return t('hmod.cat_network', 'Network');
  if (c === 'gpu') return t('hmod.cat_gpu', 'GPU & media');
  if (c === 'virtualization') return t('hmod.cat_virt', 'Virtualization');
  if (c === 'usb') return t('hmod.cat_usb', 'USB');
  return t('hmod.cat_kernel', 'Kernel');
}

function renderList(rows) {
  if (!rows.length) {
    return html`<p class="dr-intro">${t('hmod.no_matches', 'No matching kernel modules found.')}</p>`;
  }
  return rows.map((m) => {
    const deps =
      Array.isArray(m.used_by) && m.used_by.length
        ? ` · ${t('hmod.used_by', 'Used by: {deps}', { deps: m.used_by.join(', ') })}`
        : '';
    return html`<div class="cpool-box">
      <p>
        <code>${m.name}</code> · <strong>${categoryLabel(m.category)}</strong> · ${formatBytes(Number(m.size_bytes || 0))}
      </p>
      <p class="cpool-xs-bold-muted">
        ${m.state} · ${t('hmod.refs', 'Refs {n}', { n: Number(m.ref_count || 0) })}${deps}
      </p>
    </div>`;
  });
}

/**
 * Draws the loaded kernel modules & drivers inspector into `host`, the Diagnostics side sheet, and reads it.
 * @param {HTMLElement} host
 * @returns {Promise<() => Promise<void>>} reads it again
 */
export async function mountTool(host) {
  let category = 'all';
  let query = '';
  /** @type {any} */
  let state = null;

  const load = async () => {
    try {
      state = await api.get('/api/system/machine/modules');
      draw(state);
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (data, error = '') => {
    const mods = Array.isArray(data?.modules) ? data.modules : [];
    const filtered = filterKernelModules(mods, category, query);

    const bodyHtml = data
      ? !data.available
        ? html`<p class="dr-intro">
              ${t('hmod.unavailable', 'Kernel module telemetry is not available in this environment.')}
            </p>`
        : html`<div class="cpool-box">
              <p>
                <strong>${t('hmod.summary_label', 'Loaded modules:')}</strong>
                ${t(
                  'hmod.summary_counts',
                  '{total, plural, one {# module} other {# modules}} · {mem} in kernel memory',
                  {
                    total: Number(data.total_count || 0),
                    mem: formatBytes(Number(data.total_bytes || 0)),
                  }
                )}
              </p>
            </div>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-small${category === 'all' ? ' is-primary' : ''}" data-hmod-cat="all">
                ${t('hmod.cat_all', 'All')}
              </button>
              <button type="button" class="btn-pill-toggle is-small${category === 'filesystem' ? ' is-primary' : ''}" data-hmod-cat="filesystem">
                ${t('hmod.cat_filesystem', 'Filesystem')}
              </button>
              <button type="button" class="btn-pill-toggle is-small${category === 'storage' ? ' is-primary' : ''}" data-hmod-cat="storage">
                ${t('hmod.cat_storage', 'Storage')}
              </button>
              <button type="button" class="btn-pill-toggle is-small${category === 'network' ? ' is-primary' : ''}" data-hmod-cat="network">
                ${t('hmod.cat_network', 'Network')}
              </button>
              <button type="button" class="btn-pill-toggle is-small${category === 'gpu' ? ' is-primary' : ''}" data-hmod-cat="gpu">
                ${t('hmod.cat_gpu', 'GPU & media')}
              </button>
            </div>
            <div class="cpool-box">
              <label class="cpool-xs-bold-muted" for="hmod-filter">${t('hmod.filter_label', 'Filter')}</label>
              <input
                id="hmod-filter"
                type="search"
                class="tz-select-input cpool-xs-strong-box"
                value="${query}"
                placeholder="${t('hmod.filter_placeholder', 'Search driver name (e.g. zfs, btrfs, i915, igc, wireguard)...')}"
              />
            </div>
            <div id="hmod-list">${renderList(filtered)}</div>
            <p class="fw-error" id="hmod-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>`
      : html`<p class="fw-error" id="hmod-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>`;

    host.innerHTML = html`<p class="dr-intro">
        ${t('hmod.intro', 'Verify loaded Linux storage, filesystem, network, GPU, and virtualization kernel drivers and their memory footprint.')}
      </p>
      ${bodyHtml}`;

    host.querySelectorAll('[data-hmod-cat]').forEach((btn) => {
      btn.addEventListener('click', () => {
        category = /** @type {HTMLElement} */ (btn).dataset.hmodCat || 'all';
        draw(state);
      });
    });

    const filterInput = /** @type {HTMLInputElement | null} */ (host.querySelector('#hmod-filter'));
    filterInput?.addEventListener('input', () => {
      query = filterInput.value;
      const listEl = host.querySelector('#hmod-list');
      if (!listEl || !state) return;
      listEl.innerHTML = html`${renderList(filterKernelModules(state.modules || [], category, query))}`;
    });
  };

  await load();
  return load;
}
