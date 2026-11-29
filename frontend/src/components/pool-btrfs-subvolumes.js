/**
 * Btrfs subvolumes, snapshots, and optional qgroup space explorer dialog.
 * Loaded on demand from any Btrfs pool card in Storage.
 */
import { api } from '../api.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { formatBytes } from '../utils.js';

/** Filters Btrfs subvolume rows by kind tab ('all' | 'subvolumes' | 'snapshots') and query string. */
export function filterBtrfsSubvolumes(rows, kind, query) {
  const k = String(kind || 'all').toLowerCase();
  const q = String(query || '')
    .trim()
    .toLowerCase();
  return (rows || []).filter((item) => {
    if (k === 'subvolumes' && item.is_snapshot) return false;
    if (k === 'snapshots' && !item.is_snapshot) return false;
    if (!q) return true;
    return (
      String(item.path || '')
        .toLowerCase()
        .includes(q) ||
      String(item.id || '').includes(q) ||
      String(item.uuid || '')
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

function renderList(rows, quotasEnabled) {
  if (!rows.length) {
    return html`<p class="dr-intro">${t('bsv.no_matches', 'No matching Btrfs subvolumes or snapshots found.')}</p>`;
  }
  return rows.map((item) => {
    const kindTag = item.is_snapshot ? t('bsv.tag_snapshot', 'Snapshot') : t('bsv.tag_subvolume', 'Subvolume');
    const roTag = item.read_only ? ` · ${t('bsv.tag_ro', 'Read-only')}` : '';
    const spaceText =
      quotasEnabled && item.referenced_bytes != null
        ? ` · ${t('bsv.space_line', 'Referenced {ref} · Exclusive {excl}', {
            ref: formatBytes(item.referenced_bytes),
            excl: formatBytes(item.exclusive_bytes ?? 0),
          })}`
        : '';
    return html`<div class="cpool-box">
      <p>
        <code>${item.path}</code>
      </p>
      <p class="cpool-xs-bold-muted">
        ${kindTag}${roTag} · ID ${item.id} · ${t('bsv.gen_label', 'Gen {gen}', { gen: item.gen })}${spaceText}
      </p>
    </div>`;
  });
}

/**
 * Opens the Btrfs subvolumes & snapshot tree dialog.
 * @param {string} poolId
 * @param {string} [poolName]
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openBtrfsSubvolumesDialog(poolId, poolName = '') {
  document.getElementById('pool-btrfs-subvolumes-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'pool-btrfs-subvolumes-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('aria-labelledby', 'bsv-title');
  const label = poolName || poolId;
  const url = `/api/storage/pools/${encodeURIComponent(poolId)}/btrfs-subvolumes`;

  const close = () => closeDialog(dlg);
  let kindFilter = 'all';
  let query = '';
  /** @type {any} */
  let state = null;

  const load = async () => {
    try {
      state = await api.get(url);
      draw(state);
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (data, error = '') => {
    const items = Array.isArray(data?.subvolumes) ? data.subvolumes : [];
    const filtered = filterBtrfsSubvolumes(items, kindFilter, query);
    const quotas = Boolean(data?.quotas_enabled);

    const bodyHtml = data
      ? html`<div class="cpool-box">
            <p>
              <strong>${t('bsv.summary_label', 'Tree summary:')}</strong>
              ${t(
                'bsv.summary_counts',
                '{subs, plural, one {# subvolume} other {# subvolumes}} · {snaps, plural, one {# snapshot} other {# snapshots}} · {ro, plural, one {# read-only} other {# read-only}}',
                {
                  subs: Number(data.subvolume_count || 0),
                  snaps: Number(data.snapshot_count || 0),
                  ro: Number(data.readonly_count || 0),
                }
              )}
            </p>
            <p class="cpool-xs-bold-muted">
              ${data.mountpoint} · ${quotas ? t('bsv.quotas_on', 'Btrfs qgroup accounting active') : t('bsv.quotas_off', 'Btrfs qgroup accounting not enabled')}
            </p>
          </div>
          <div class="drive-guide-actions">
            <button
              type="button"
              class="btn-pill-toggle is-small${kindFilter === 'all' ? ' is-primary' : ''}"
              data-bsv-kind="all"
            >
              ${t('bsv.filter_all', 'All')}
            </button>
            <button
              type="button"
              class="btn-pill-toggle is-small${kindFilter === 'subvolumes' ? ' is-primary' : ''}"
              data-bsv-kind="subvolumes"
            >
              ${t('bsv.filter_subvolumes', 'Subvolumes')}
            </button>
            <button
              type="button"
              class="btn-pill-toggle is-small${kindFilter === 'snapshots' ? ' is-primary' : ''}"
              data-bsv-kind="snapshots"
            >
              ${t('bsv.filter_snapshots', 'Snapshots')}
            </button>
          </div>
          <div class="cpool-box">
            <label class="cpool-xs-bold-muted" for="bsv-filter">${t('bsv.filter_label', 'Filter')}</label>
            <input
              id="bsv-filter"
              type="search"
              class="tz-select-input cpool-xs-strong-box"
              value="${query}"
              placeholder="${t('bsv.filter_placeholder', 'Search paths, subvolume IDs, or UUIDs...')}"
            />
          </div>
          <div id="bsv-list">${renderList(filtered, quotas)}</div>
          <p class="fw-error" id="bsv-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-small" id="bsv-refresh">${t('bsv.refresh', 'Refresh')}</button>
            <button type="button" class="btn-pill-toggle is-primary" data-bsv-close>${t('dg.close', 'Close')}</button>
          </div>`
      : html`<p class="fw-error" id="bsv-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-primary" data-bsv-close>${t('dg.close', 'Close')}</button>
          </div>`;

    dlg.innerHTML = html`<h2 id="bsv-title" class="drive-guide-title">
        ${t('bsv.title', 'Btrfs subvolumes for {pool}', { pool: label })}
      </h2>
      <p class="dr-intro">
        ${t('bsv.intro', 'Inspect every subvolume and snapshot stored inside this Btrfs pool, including read-only flags and generation IDs.')}
      </p>
      ${bodyHtml}`;

    dlg.querySelector('[data-bsv-close]')?.addEventListener('click', close);
    dlg.querySelector('#bsv-refresh')?.addEventListener('click', () => load());

    dlg.querySelectorAll('[data-bsv-kind]').forEach((btn) => {
      btn.addEventListener('click', () => {
        kindFilter = /** @type {HTMLElement} */ (btn).dataset.bsvKind || 'all';
        draw(state);
      });
    });

    const filterInput = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#bsv-filter'));
    filterInput?.addEventListener('input', () => {
      query = filterInput.value;
      const listEl = dlg.querySelector('#bsv-list');
      if (!listEl || !state) return;
      const next = filterBtrfsSubvolumes(state.subvolumes || [], kindFilter, query);
      listEl.innerHTML = html`${renderList(next, Boolean(state.quotas_enabled))}`;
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
