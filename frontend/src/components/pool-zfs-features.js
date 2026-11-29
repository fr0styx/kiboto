/**
 * OpenZFS pool feature flags, compatibility profile, and core properties dialog.
 * Loaded on demand from any unlocked ZFS pool card in Storage.
 */
import { api } from '../api.js';
import { html } from '../html.js';
import { t } from '../i18n.js';

/** Filters ZFS feature rows by optional state tab and case-insensitive search query. */
export function filterZfsFeatures(features, stateFilter, query) {
  const sf = String(stateFilter || 'all').toLowerCase();
  const q = String(query || '')
    .trim()
    .toLowerCase();
  return (features || []).filter((f) => {
    const st = String(f.state || '').toLowerCase();
    if (sf !== 'all' && st !== sf) return false;
    if (!q) return true;
    return (
      String(f.name || '')
        .toLowerCase()
        .includes(q) || st.includes(q)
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

function stateLabel(state) {
  const s = String(state || '').toLowerCase();
  if (s === 'active') return t('zf.state_active', 'Active');
  if (s === 'enabled') return t('zf.state_enabled', 'Enabled');
  if (s === 'disabled') return t('zf.state_disabled', 'Disabled');
  return String(state || '-');
}

function renderList(features) {
  if (!features.length) {
    return html`<p class="dr-intro">${t('zf.no_matches', 'No matching OpenZFS feature flags found.')}</p>`;
  }
  return features.map(
    (f) => html`<div class="cpool-box">
      <p>
        <code>${f.name}</code> · <strong>${stateLabel(f.state)}</strong>
      </p>
    </div>`
  );
}

/**
 * Opens the ZFS pool feature flags & core properties dialog.
 * @param {string} poolId
 * @param {string} [poolName]
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openZfsFeaturesDialog(poolId, poolName = '') {
  document.getElementById('pool-zfs-features-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'pool-zfs-features-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('aria-labelledby', 'zf-title');
  const label = poolName || poolId;
  const url = `/api/storage/pools/${encodeURIComponent(poolId)}/zfs-features`;

  const close = () => closeDialog(dlg);
  let stateFilter = 'all';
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
    const props = data?.properties || {};
    const features = Array.isArray(data?.features) ? data.features : [];
    const filtered = filterZfsFeatures(features, stateFilter, query);

    const bodyHtml = data
      ? html`<div class="cpool-box">
            <p>
              <strong>${t('zf.summary_label', 'Feature flags:')}</strong>
              ${t(
                'zf.summary_counts',
                '{active, plural, one {# active} other {# active}} · {enabled, plural, one {# enabled} other {# enabled}} · {disabled, plural, one {# disabled} other {# disabled}}',
                {
                  active: Number(data.active_count || 0),
                  enabled: Number(data.enabled_count || 0),
                  disabled: Number(data.disabled_count || 0),
                }
              )}
            </p>
            <p class="cpool-xs-bold-muted">
              ${t(
                'zf.props_line',
                'ashift {ashift} · compatibility {compat} · autotrim {trim} · failmode {fail} · fragmentation {frag} · dedup {dedup} · block cloning {bclone}',
                {
                  ashift: props.ashift || '-',
                  compat: props.compatibility || 'off',
                  trim: props.autotrim || 'off',
                  fail: props.failmode || '-',
                  frag: props.fragmentation || '-',
                  dedup: props.dedupratio || '1.00x',
                  bclone: props.bcloneratio || '1.00x',
                }
              )}
            </p>
            ${
              data.upgradable
                ? html`<p class="cpool-xs-bold-muted">
                    ${t(
                      'zf.upgradable_hint',
                      'Disabled feature flags are available on this OpenZFS version (enabling new flags may limit importing on older systems).'
                    )}
                  </p>`
                : ''
            }
          </div>
          <div class="drive-guide-actions">
            <button
              type="button"
              class="btn-pill-toggle is-small${stateFilter === 'all' ? ' is-primary' : ''}"
              data-zf-state="all"
            >
              ${t('zf.filter_all', 'All')}
            </button>
            <button
              type="button"
              class="btn-pill-toggle is-small${stateFilter === 'active' ? ' is-primary' : ''}"
              data-zf-state="active"
            >
              ${t('zf.state_active', 'Active')}
            </button>
            <button
              type="button"
              class="btn-pill-toggle is-small${stateFilter === 'enabled' ? ' is-primary' : ''}"
              data-zf-state="enabled"
            >
              ${t('zf.state_enabled', 'Enabled')}
            </button>
            <button
              type="button"
              class="btn-pill-toggle is-small${stateFilter === 'disabled' ? ' is-primary' : ''}"
              data-zf-state="disabled" title="${t('zf.state_disabled', 'Disabled')}" data-i18n-title="zf.state_disabled"
            >
              ${t('zf.state_disabled', 'Disabled')}
            </button>
          </div>
          <div class="cpool-box">
            <label class="cpool-xs-bold-muted" for="zf-filter">${t('zf.filter_label', 'Filter')}</label>
            <input
              id="zf-filter"
              type="search"
              class="tz-select-input cpool-xs-strong-box"
              value="${query}"
              placeholder="${t('zf.filter_placeholder', 'Search feature flags (e.g. zstd, encryption, block_cloning)...')}"
            />
          </div>
          <div id="zf-list">${renderList(filtered)}</div>
          <p class="fw-error" id="zf-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-small" id="zf-refresh">${t('zf.refresh', 'Refresh')}</button>
            <button type="button" class="btn-pill-toggle is-primary" data-zf-close>${t('dg.close', 'Close')}</button>
          </div>`
      : html`<p class="fw-error" id="zf-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-primary" data-zf-close>${t('dg.close', 'Close')}</button>
          </div>`;

    dlg.innerHTML = html`<h2 id="zf-title" class="drive-guide-title">
        ${t('zf.title', 'ZFS features for {pool}', { pool: label })}
      </h2>
      <p class="dr-intro">
        ${t('zf.intro', 'Inspect enabled OpenZFS pool feature flags, compatibility profile, and core pool properties.')}
      </p>
      ${bodyHtml}`;

    dlg.querySelector('[data-zf-close]')?.addEventListener('click', close);
    dlg.querySelector('#zf-refresh')?.addEventListener('click', () => load());

    dlg.querySelectorAll('[data-zf-state]').forEach((btn) => {
      btn.addEventListener('click', () => {
        stateFilter = /** @type {HTMLElement} */ (btn).dataset.zfState || 'all';
        draw(state);
      });
    });

    const filterInput = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#zf-filter'));
    filterInput?.addEventListener('input', () => {
      query = filterInput.value;
      const listEl = dlg.querySelector('#zf-list');
      if (!listEl || !state) return;
      const next = filterZfsFeatures(state.features || [], stateFilter, query);
      listEl.innerHTML = html`${renderList(next)}`;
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
