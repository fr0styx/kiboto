/**
 * Mounted filesystems, read-only health, and inode capacity inspector dialog.
 * Loaded on demand from the "This machine" card in Management.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { formatBytes } from '../../utils.js';

/** Filters mount rows by status ('all' | 'attention') and search query. */
export function filterMounts(rows, filterMode, query) {
  const mode = String(filterMode || 'all').toLowerCase();
  const q = String(query || '')
    .trim()
    .toLowerCase();
  return (rows || []).filter((item) => {
    if (mode === 'attention' && item.status === 'ok') return false;
    if (!q) return true;
    return (
      String(item.mountpoint || '')
        .toLowerCase()
        .includes(q) ||
      String(item.device || '')
        .toLowerCase()
        .includes(q) ||
      String(item.fstype || '')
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

function statusLabel(status) {
  if (status === 'critical') return t('hmnt.status_critical', 'Critical');
  if (status === 'attention') return t('hmnt.status_attention', 'Attention');
  return t('hmnt.status_ok', 'Healthy');
}

function renderList(rows) {
  if (!rows.length) {
    return html`<p class="dr-intro">${t('hmnt.no_matches', 'No matching mounted filesystems found.')}</p>`;
  }
  return rows.map((m) => {
    const roTag = m.read_only ? ` · ${t('hmnt.ro_badge', 'Read-only')}` : '';
    const inodeText =
      m.inode_pct != null
        ? ` · ${t('hmnt.inodes_line', 'Inodes: {pct}% ({used} / {total})', {
            pct: m.inode_pct,
            used: Number(m.inodes_used || 0),
            total: Number(m.inodes_total || 0),
          })}`
        : '';
    return html`<div class="cpool-box">
      <p>
        <code>${m.mountpoint}</code> · <strong>${m.fstype}</strong> · ${statusLabel(m.status)}${roTag}
      </p>
      <p class="cpool-xs-bold-muted">
        ${t('hmnt.space_line', 'Space: {pct}% ({used} / {total} · {avail} free)', {
          pct: m.space_pct,
          used: formatBytes(Number(m.used_bytes || 0)),
          total: formatBytes(Number(m.total_bytes || 0)),
          avail: formatBytes(Number(m.avail_bytes || 0)),
        })}${inodeText}
      </p>
      <p class="cpool-xs-bold-muted"><code>${m.device}</code></p>
      ${m.hint ? html`<p class="cpool-xs-bold-muted">${m.hint}</p>` : ''}
    </div>`;
  });
}

/**
 * Opens the mounted filesystems & inode capacity inspector dialog.
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openMountsDialog() {
  document.getElementById('machine-mounts-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'machine-mounts-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('closedby', 'any');
  dlg.setAttribute('aria-labelledby', 'hmnt-title');

  const close = () => closeDialog(dlg);
  let filterMode = 'all';
  let query = '';
  /** @type {any} */
  let state = null;

  const load = async () => {
    try {
      state = await api.get('/api/system/machine/mounts');
      draw(state);
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (data, error = '') => {
    const mounts = Array.isArray(data?.mounts) ? data.mounts : [];
    const filtered = filterMounts(mounts, filterMode, query);

    const bodyHtml = data
      ? !data.available
        ? html`<p class="dr-intro">
              ${t('hmnt.unavailable', 'Mounted filesystem telemetry is not available in this environment.')}
            </p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-primary" data-hmnt-close>${t('dg.close', 'Close')}</button>
            </div>`
        : html`<div class="cpool-box">
              <p>
                <strong>${t('hmnt.summary_label', 'Mounted filesystems:')}</strong>
                ${t(
                  'hmnt.summary_counts',
                  '{total, plural, one {# filesystem} other {# filesystems}} · {warn, plural, one {# needs attention} other {# need attention}}',
                  {
                    total: Number(data.mount_count || 0),
                    warn: Number(data.attention_count || 0),
                  }
                )}
              </p>
            </div>
            <div class="drive-guide-actions">
              <button
                type="button"
                class="btn-pill-toggle is-small${filterMode === 'all' ? ' is-primary' : ''}"
                data-hmnt-filter="all"
              >
                ${t('hmnt.filter_all', 'All')}
              </button>
              <button
                type="button"
                class="btn-pill-toggle is-small${filterMode === 'attention' ? ' is-primary' : ''}"
                data-hmnt-filter="attention"
              >
                ${t('hmnt.filter_attention', 'Needs attention')}
              </button>
            </div>
            <div class="cpool-box">
              <label class="cpool-xs-bold-muted" for="hmnt-filter">${t('hmnt.filter_label', 'Filter')}</label>
              <input
                id="hmnt-filter"
                type="search"
                class="tz-select-input cpool-xs-strong-box"
                value="${query}"
                placeholder="${t('hmnt.filter_placeholder', 'Search mountpoints, devices, or filesystem types...')}"
              />
            </div>
            <div id="hmnt-list">${renderList(filtered)}</div>
            <p class="fw-error" id="hmnt-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-small" id="hmnt-refresh">${t('hmnt.refresh', 'Refresh')}</button>
              <button type="button" class="btn-pill-toggle is-primary" data-hmnt-close>${t('dg.close', 'Close')}</button>
            </div>`
      : html`<p class="fw-error" id="hmnt-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-primary" data-hmnt-close>${t('dg.close', 'Close')}</button>
          </div>`;

    dlg.innerHTML = html`<h2 id="hmnt-title" class="drive-guide-title">
        ${t('hmnt.title', 'Mounted filesystems & inodes')}
      </h2>
      <p class="dr-intro">
        ${t('hmnt.intro', 'Inspect local filesystem space, inode utilization, and unexpected read-only mounts without probing remote network shares.')}
      </p>
      ${bodyHtml}`;

    dlg.querySelector('[data-hmnt-close]')?.addEventListener('click', close);
    dlg.querySelector('#hmnt-refresh')?.addEventListener('click', () => load());

    dlg.querySelectorAll('[data-hmnt-filter]').forEach((btn) => {
      btn.addEventListener('click', () => {
        filterMode = /** @type {HTMLElement} */ (btn).dataset.hmntFilter || 'all';
        draw(state);
      });
    });

    const filterInput = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#hmnt-filter'));
    filterInput?.addEventListener('input', () => {
      query = filterInput.value;
      const listEl = dlg.querySelector('#hmnt-list');
      if (!listEl || !state) return;
      listEl.innerHTML = html`${renderList(filterMounts(state.mounts || [], filterMode, query))}`;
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
