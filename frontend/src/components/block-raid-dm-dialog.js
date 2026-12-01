/**
 * Linux MDADM software RAID (`/proc/mdstat`) & Device-Mapper/LUKS volume inspector dialog.
 * Loaded on demand from Storage Disks Inventory.
 */
import { api } from '../api.js';
import { html } from '../html.js';
import { t } from '../i18n.js';

/** Filters Device-Mapper volumes by device, mapper name, or volume kind (`luks`, `lvm`, `multipath`). */
export function filterDmVolumes(rows, query) {
  const q = String(query || '')
    .trim()
    .toLowerCase();
  if (!q) return rows || [];
  return (rows || []).filter(
    (v) =>
      String(v.device || '')
        .toLowerCase()
        .includes(q) ||
      String(v.name || '')
        .toLowerCase()
        .includes(q) ||
      String(v.kind || '')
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

function renderMdArrays(rows) {
  if (!rows.length) {
    return html`<p class="dr-intro">${t('brdm.no_md', 'No Linux MDADM software RAID arrays detected.')}</p>`;
  }
  return rows.map((a) => {
    const status = a.degraded ? t('brdm.st_degraded', 'Degraded') : t('brdm.st_healthy', 'Healthy');
    const sync = a.sync_action ? ` · ${a.sync_action} ${a.sync_pct || ''}` : '';
    const members = Array.isArray(a.members) && a.members.length ? a.members.join(', ') : '';
    return html`<div class="cpool-box">
      <p>
        <code>/dev/${a.array}</code> · <strong>${a.level}</strong> · ${status} (${a.active_devices}/${a.raid_devices} ${a.health_map || ''})
      </p>
      <p class="cpool-xs-bold-muted">${a.state}${sync}${members ? ` · ${members}` : ''}</p>
    </div>`;
  });
}

function renderDmVolumes(rows) {
  if (!rows.length) {
    return html`<p class="dr-intro">${t('brdm.no_dm', 'No matching Device-Mapper / LUKS / LVM volumes found.')}</p>`;
  }
  return rows.map(
    (v) => html`<div class="cpool-box">
      <p>
        <code>/dev/${v.device}</code> · <strong>${v.name || v.device}</strong> · <code>${String(v.kind || 'dm').toUpperCase()}</code>
      </p>
    </div>`
  );
}

/**
 * Opens the MDADM software RAID & Device-Mapper/LUKS volume inspector dialog.
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openBlockRaidDmDialog() {
  document.getElementById('block-raid-dm-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'block-raid-dm-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('closedby', 'any');
  dlg.setAttribute('aria-labelledby', 'brdm-title');

  const close = () => closeDialog(dlg);
  let query = '';
  /** @type {any} */
  let state = null;

  const load = async () => {
    try {
      state = await api.get('/api/storage/disks/raid-dm');
      draw(state);
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (data, error = '') => {
    const mdArrays = Array.isArray(data?.md_arrays) ? data.md_arrays : [];
    const dmVols = Array.isArray(data?.dm_volumes) ? data.dm_volumes : [];
    const filteredDm = filterDmVolumes(dmVols, query);

    const bodyHtml = data
      ? !data.available
        ? html`<p class="dr-intro">
              ${t('brdm.unavailable', 'Software RAID & Device-Mapper telemetry is not available in this environment.')}
            </p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-primary" data-brdm-close>${t('dg.close', 'Close')}</button>
            </div>`
        : html`<div class="cpool-box">
              <p>
                <strong>${t('brdm.summary_label', 'Mapped storage layers:')}</strong>
                ${t(
                  'brdm.summary_counts',
                  '{md, plural, one {# MD array} other {# MD arrays}} · {dm, plural, one {# DM/LUKS volume} other {# DM/LUKS volumes}}',
                  { md: mdArrays.length, dm: dmVols.length }
                )}
              </p>
            </div>
            <div id="brdm-md-list">${renderMdArrays(mdArrays)}</div>
            <div class="cpool-box">
              <label class="cpool-xs-bold-muted" for="brdm-filter">${t('brdm.filter_label', 'Filter mapper volumes')}</label>
              <input
                id="brdm-filter"
                type="search"
                class="tz-select-input cpool-xs-strong-box"
                value="${query}"
                placeholder="${t('brdm.filter_placeholder', 'Search mapper name or type (luks, lvm, multipath)...')}"
              />
            </div>
            <div id="brdm-dm-list">${renderDmVolumes(filteredDm)}</div>
            <p class="fw-error" id="brdm-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-small" id="brdm-refresh">${t('brdm.refresh', 'Refresh')}</button>
              <button type="button" class="btn-pill-toggle is-primary" data-brdm-close>${t('dg.close', 'Close')}</button>
            </div>`
      : html`<p class="fw-error" id="brdm-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-primary" data-brdm-close>${t('dg.close', 'Close')}</button>
          </div>`;

    dlg.innerHTML = html`<h2 id="brdm-title" class="drive-guide-title">
        ${t('brdm.title', 'Software RAID & device-mapper')}
      </h2>
      <p class="dr-intro">
        ${t('brdm.intro', 'Inspect Linux MDADM software RAID arrays, rebuild progress, and active LUKS, LVM, or multipath Device-Mapper layers without waking drives.')}
      </p>
      ${bodyHtml}`;

    dlg.querySelector('[data-brdm-close]')?.addEventListener('click', close);
    dlg.querySelector('#brdm-refresh')?.addEventListener('click', () => load());

    const filterInput = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#brdm-filter'));
    filterInput?.addEventListener('input', () => {
      query = filterInput.value;
      const listEl = dlg.querySelector('#brdm-dm-list');
      if (!listEl || !state) return;
      listEl.innerHTML = html`${renderDmVolumes(filterDmVolumes(state.dm_volumes || [], query))}`;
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
