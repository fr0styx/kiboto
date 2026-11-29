/**
 * Read-only Linux kernel sysctl tuning inspector (`/proc/sys`) dialog.
 * Loaded on demand from the "This machine" card in Management.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';

/** Filters sysctl parameter rows by category ('all' | 'attention' | 'memory' | 'network' | 'filesystem' | 'kernel') and query. */
export function filterSysctlParams(params, filter, query) {
  const f = String(filter || 'all').toLowerCase();
  const q = String(query || '')
    .trim()
    .toLowerCase();
  return (params || []).filter((p) => {
    if (f === 'attention' && p.status !== 'attention') return false;
    if (f !== 'all' && f !== 'attention' && String(p.category || '').toLowerCase() !== f) return false;
    if (!q) return true;
    return (
      String(p.key || '')
        .toLowerCase()
        .includes(q) ||
      String(p.label || '')
        .toLowerCase()
        .includes(q) ||
      String(p.value || '')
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

function catLabel(cat) {
  const c = String(cat || 'kernel').toLowerCase();
  if (c === 'memory') return t('hsy.cat_memory', 'Memory');
  if (c === 'network') return t('hsy.cat_network', 'Network');
  if (c === 'filesystem') return t('hsy.cat_fs', 'Filesystem');
  return t('hsy.cat_kernel', 'Kernel');
}

function renderList(params) {
  if (!params.length) {
    return html`<p class="dr-intro">${t('hsy.no_matches', 'No matching kernel sysctl parameters found.')}</p>`;
  }
  return params.map(
    (p) => html`<div class="cpool-box">
      <p>
        <code>${p.key}</code> = <strong>${p.value}</strong>
        ${p.status === 'attention' ? html` · <strong>${t('hsy.tag_attention', 'Review')}</strong>` : ''}
      </p>
      <p class="cpool-xs-bold-muted">${catLabel(p.category)} · ${p.label}</p>
      ${p.hint ? html`<p class="cpool-xs-bold-muted">${p.hint}</p>` : ''}
    </div>`
  );
}

/**
 * Opens the Linux kernel sysctl tuning inspector dialog.
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openSysctlDialog() {
  document.getElementById('machine-sysctl-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'machine-sysctl-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('aria-labelledby', 'hsy-title');

  const close = () => closeDialog(dlg);
  let filter = 'all';
  let query = '';
  /** @type {any} */
  let state = null;

  const load = async () => {
    try {
      state = await api.get('/api/system/machine/sysctl');
      draw(state);
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (data, error = '') => {
    const params = Array.isArray(data?.parameters) ? data.parameters : [];
    const filtered = filterSysctlParams(params, filter, query);

    const bodyHtml = data
      ? html`<div class="cpool-box">
            <p>
              <strong>${t('hsy.summary_label', 'Kernel tuning:')}</strong>
              ${t(
                'hsy.summary_counts',
                '{total, plural, one {# parameter read} other {# parameters read}} · {attn, plural, one {# advisory} other {# advisories}}',
                {
                  total: Number(data.total_count || 0),
                  attn: Number(data.attention_count || 0),
                }
              )}
            </p>
          </div>
          <div class="drive-guide-actions">
            <button
              type="button"
              class="btn-pill-toggle is-small${filter === 'all' ? ' is-primary' : ''}"
              data-hsy-filter="all"
            >
              ${t('hsy.filter_all', 'All')}
            </button>
            <button
              type="button"
              class="btn-pill-toggle is-small${filter === 'attention' ? ' is-primary' : ''}"
              data-hsy-filter="attention"
            >
              ${t('hsy.filter_attention', 'Advisories')}
            </button>
            <button
              type="button"
              class="btn-pill-toggle is-small${filter === 'memory' ? ' is-primary' : ''}"
              data-hsy-filter="memory"
            >
              ${t('hsy.cat_memory', 'Memory')}
            </button>
            <button
              type="button"
              class="btn-pill-toggle is-small${filter === 'network' ? ' is-primary' : ''}"
              data-hsy-filter="network"
            >
              ${t('hsy.cat_network', 'Network')}
            </button>
            <button
              type="button"
              class="btn-pill-toggle is-small${filter === 'filesystem' ? ' is-primary' : ''}"
              data-hsy-filter="filesystem"
            >
              ${t('hsy.cat_fs', 'Filesystem')}
            </button>
          </div>
          <div class="cpool-box">
            <label class="cpool-xs-bold-muted" for="hsy-filter">${t('hsy.filter_label', 'Filter')}</label>
            <input
              id="hsy-filter"
              type="search"
              class="tz-select-input cpool-xs-strong-box"
              value="${query}"
              placeholder="${t('hsy.filter_placeholder', 'Search key, description, or value (e.g. inotify, bbr, swappiness)...')}"
            />
          </div>
          <div id="hsy-list">${renderList(filtered)}</div>
          <p class="fw-error" id="hsy-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-small" id="hsy-refresh">${t('hsy.refresh', 'Refresh')}</button>
            <button type="button" class="btn-pill-toggle is-primary" data-hsy-close>${t('dg.close', 'Close')}</button>
          </div>`
      : html`<p class="fw-error" id="hsy-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-primary" data-hsy-close>${t('dg.close', 'Close')}</button>
          </div>`;

    dlg.innerHTML = html`<h2 id="hsy-title" class="drive-guide-title">
        ${t('hsy.title', 'Kernel sysctl tuning')}
      </h2>
      <p class="dr-intro">
        ${t('hsy.intro', 'Inspect live Linux /proc/sys tuning parameters for memory, networking, and file watches alongside NAS performance advisories.')}
      </p>
      ${bodyHtml}`;

    dlg.querySelector('[data-hsy-close]')?.addEventListener('click', close);
    dlg.querySelector('#hsy-refresh')?.addEventListener('click', () => load());

    dlg.querySelectorAll('[data-hsy-filter]').forEach((btn) => {
      btn.addEventListener('click', () => {
        filter = /** @type {HTMLElement} */ (btn).dataset.hsyFilter || 'all';
        draw(state);
      });
    });

    const filterInput = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#hsy-filter'));
    filterInput?.addEventListener('input', () => {
      query = filterInput.value;
      const listEl = dlg.querySelector('#hsy-list');
      if (!listEl || !state) return;
      listEl.innerHTML = html`${renderList(filterSysctlParams(state.parameters || [], filter, query))}`;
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
