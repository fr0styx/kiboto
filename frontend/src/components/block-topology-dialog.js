/**
 * Read-only Linux disk partition table & block filesystem map (`lsblk`) dialog.
 * Loaded on demand from the Disks Inventory header in Storage.
 */
import { api } from '../api.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { formatBytes } from '../utils.js';

/** Flattens a nested block device tree into rows with depth metadata. */
export function flattenBlockTree(devices, depth = 0, out = []) {
  for (const d of devices || []) {
    out.push({ ...d, depth });
    if (Array.isArray(d.children) && d.children.length) {
      flattenBlockTree(d.children, depth + 1, out);
    }
  }
  return out;
}

/** Filters flattened block rows by case-insensitive search query. */
export function filterBlockRows(rows, query) {
  const q = String(query || '')
    .trim()
    .toLowerCase();
  if (!q) return rows;
  return (rows || []).filter(
    (r) =>
      String(r.name || '')
        .toLowerCase()
        .includes(q) ||
      String(r.fstype || '')
        .toLowerCase()
        .includes(q) ||
      String(r.label || '')
        .toLowerCase()
        .includes(q) ||
      String(r.mountpoint || '')
        .toLowerCase()
        .includes(q) ||
      String(r.model || '')
        .toLowerCase()
        .includes(q) ||
      String(r.serial || '')
        .toLowerCase()
        .includes(q) ||
      String(r.uuid || '')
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

function renderList(rows) {
  if (!rows.length) {
    return html`<p class="dr-intro">${t('btop.no_matches', 'No matching disks or partitions found.')}</p>`;
  }
  return rows.map((r) => {
    const indent = r.depth > 0 ? `${'└ '.repeat(Math.min(r.depth, 4))}` : '';
    const media = r.type === 'disk' ? (r.rotational ? t('btop.hdd', 'HDD') : t('btop.ssd', 'SSD/flash')) : r.type;
    const meta = [
      media,
      formatBytes(Number(r.size_bytes || 0)),
      r.transport ? r.transport.toUpperCase() : '',
      r.fstype ? r.fstype : '',
      r.label ? `"${r.label}"` : '',
      r.mountpoint ? r.mountpoint : '',
    ]
      .filter(Boolean)
      .join(' · ');
    const extra = [r.model, r.serial ? `S/N ${r.serial}` : '', r.uuid ? `UUID ${r.uuid}` : '']
      .filter(Boolean)
      .join(' · ');
    return html`<div class="cpool-box">
      <p>
        <code>${indent}/dev/${r.name}</code> · <strong>${meta}</strong>
      </p>
      ${extra ? html`<p class="cpool-xs-bold-muted">${extra}</p>` : ''}
    </div>`;
  });
}

/**
 * Opens the Linux disk partition & filesystem topology dialog.
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openBlockTopologyDialog() {
  document.getElementById('block-topology-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'block-topology-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('aria-labelledby', 'btop-title');

  const close = () => closeDialog(dlg);
  let includeVirtual = false;
  let query = '';
  /** @type {any} */
  let state = null;

  const load = async () => {
    try {
      const url = `/api/storage/disks/topology?include_virtual=${includeVirtual ? 'true' : 'false'}`;
      state = await api.get(url);
      draw(state);
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (data, error = '') => {
    const flat = flattenBlockTree(data?.devices || []);
    const filtered = filterBlockRows(flat, query);

    const bodyHtml = data
      ? !data.available
        ? html`<p class="dr-intro">
              ${t('btop.unavailable', 'Block topology inspection (lsblk) is not available in this environment.')}
            </p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-primary" data-btop-close>${t('dg.close', 'Close')}</button>
            </div>`
        : html`<div class="cpool-box">
              <p>
                <strong>${t('btop.summary_label', 'Detected layout:')}</strong>
                ${t(
                  'btop.summary_counts',
                  '{disks, plural, one {# disk} other {# disks}} · {parts, plural, one {# partition or volume} other {# partitions or volumes}}',
                  {
                    disks: Number(data.disk_count || 0),
                    parts: Number(data.partition_count || 0),
                  }
                )}
              </p>
              <p class="cpool-xs-bold-muted">
                ${t('btop.sleep_safe', 'Read from Linux sysfs and udev metadata without waking sleeping drives.')}
              </p>
            </div>
            <div class="drive-guide-actions">
              <button
                type="button"
                class="btn-pill-toggle is-small${includeVirtual ? ' is-primary' : ''}"
                id="btop-virtual"
              >
                ${includeVirtual ? t('btop.hide_virtual', 'Hide loop/zram devices') : t('btop.show_virtual', 'Include loop/zram devices')}
              </button>
            </div>
            <div class="cpool-box">
              <label class="cpool-xs-bold-muted" for="btop-filter">${t('btop.filter_label', 'Filter')}</label>
              <input
                id="btop-filter"
                type="search"
                class="tz-select-input cpool-xs-strong-box"
                value="${query}"
                placeholder="${t('btop.filter_placeholder', 'Search device, filesystem, mountpoint, serial, or UUID...')}"
              />
            </div>
            <div id="btop-list">${renderList(filtered)}</div>
            <p class="fw-error" id="btop-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-small" id="btop-refresh">${t('btop.refresh', 'Refresh')}</button>
              <button type="button" class="btn-pill-toggle is-primary" data-btop-close>${t('dg.close', 'Close')}</button>
            </div>`
      : html`<p class="fw-error" id="btop-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-primary" data-btop-close>${t('dg.close', 'Close')}</button>
          </div>`;

    dlg.innerHTML = html`<h2 id="btop-title" class="drive-guide-title">
        ${t('btop.title', 'Disk partitions & filesystem map')}
      </h2>
      <p class="dr-intro">
        ${t('btop.intro', 'Inspect every attached block device, partition table, filesystem signature, UUID, and mountpoint.')}
      </p>
      ${bodyHtml}`;

    dlg.querySelector('[data-btop-close]')?.addEventListener('click', close);
    dlg.querySelector('#btop-refresh')?.addEventListener('click', () => load());
    dlg.querySelector('#btop-virtual')?.addEventListener('click', () => {
      includeVirtual = !includeVirtual;
      load();
    });

    const filterInput = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#btop-filter'));
    filterInput?.addEventListener('input', () => {
      query = filterInput.value;
      const listEl = dlg.querySelector('#btop-list');
      if (!listEl || !state) return;
      listEl.innerHTML = html`${renderList(filterBlockRows(flattenBlockTree(state.devices || []), query))}`;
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
