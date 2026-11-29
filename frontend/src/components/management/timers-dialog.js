/**
 * Scheduled systemd maintenance timers dialog for Kiboto OS / systemd hosts.
 * Loaded on demand from the "This machine" card in Management.
 */
import { api } from '../../api.js';
import { formatDateTime } from '../../format.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';

/** Filters timer rows by category ('all' | 'storage' | 'updates' | 'kiboto' | 'system') and query. */
export function filterTimers(rows, category, query) {
  const cat = String(category || 'all').toLowerCase();
  const q = String(query || '')
    .trim()
    .toLowerCase();
  return (rows || []).filter((item) => {
    if (cat !== 'all' && String(item.category || '').toLowerCase() !== cat) return false;
    if (!q) return true;
    return (
      String(item.unit || '')
        .toLowerCase()
        .includes(q) ||
      String(item.activates || '')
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

function fmtIso(iso) {
  if (!iso) return t('htm.never', 'Not scheduled');
  try {
    const d = new Date(iso);
    if (!Number.isNaN(d.getTime())) return formatDateTime(d);
  } catch {
    // fallback to raw iso
  }
  return iso;
}

function categoryLabel(cat) {
  const c = String(cat || 'system').toLowerCase();
  if (c === 'storage') return t('htm.cat_storage', 'Storage');
  if (c === 'updates') return t('htm.cat_updates', 'Updates');
  if (c === 'kiboto') return t('htm.cat_kiboto', 'Kiboto');
  return t('htm.cat_system', 'System');
}

function renderList(rows) {
  if (!rows.length) {
    return html`<p class="dr-intro">${t('htm.no_matches', 'No matching systemd timers found.')}</p>`;
  }
  return rows.map(
    (item) => html`<div class="cpool-box">
      <p>
        <code>${item.unit}</code>
        ${item.activates ? html` · <span class="cpool-xs-bold-muted">${item.activates}</span>` : ''}
      </p>
      <p class="cpool-xs-bold-muted">
        ${categoryLabel(item.category)} · ${t('htm.next_label', 'Next: {when}', { when: fmtIso(item.next_iso) })} ·
        ${t('htm.last_label', 'Last: {when}', { when: item.last_iso ? fmtIso(item.last_iso) : t('htm.last_none', 'Never') })}
      </p>
    </div>`
  );
}

/**
 * Opens the scheduled systemd timers inspector dialog.
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openTimersDialog() {
  document.getElementById('machine-timers-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'machine-timers-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('aria-labelledby', 'htm-title');

  const close = () => closeDialog(dlg);
  let category = 'all';
  let query = '';
  /** @type {any} */
  let state = null;

  const load = async () => {
    try {
      state = await api.get('/api/system/machine/timers');
      draw(state);
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (data, error = '') => {
    const timers = Array.isArray(data?.timers) ? data.timers : [];
    const filtered = filterTimers(timers, category, query);

    const bodyHtml = data
      ? !data.available
        ? html`<p class="dr-intro">
              ${t('htm.unavailable', 'Systemd timers are not available on this host environment.')}
            </p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-primary" data-htm-close>${t('dg.close', 'Close')}</button>
            </div>`
        : html`<div class="cpool-box">
              <p>
                <strong>${t('htm.summary_label', 'Scheduled tasks:')}</strong>
                ${t(
                  'htm.summary_counts',
                  '{scheduled, plural, one {# upcoming} other {# upcoming}} · {total, plural, one {# total timer} other {# total timers}}',
                  {
                    scheduled: Number(data.scheduled_count || 0),
                    total: Number(data.total_count || 0),
                  }
                )}
              </p>
            </div>
            <div class="drive-guide-actions">
              <button
                type="button"
                class="btn-pill-toggle is-small${category === 'all' ? ' is-primary' : ''}"
                data-htm-cat="all"
              >
                ${t('htm.cat_all', 'All')}
              </button>
              <button
                type="button"
                class="btn-pill-toggle is-small${category === 'storage' ? ' is-primary' : ''}"
                data-htm-cat="storage"
              >
                ${t('htm.cat_storage', 'Storage')}
              </button>
              <button
                type="button"
                class="btn-pill-toggle is-small${category === 'updates' ? ' is-primary' : ''}"
                data-htm-cat="updates"
              >
                ${t('htm.cat_updates', 'Updates')}
              </button>
              <button
                type="button"
                class="btn-pill-toggle is-small${category === 'system' ? ' is-primary' : ''}"
                data-htm-cat="system"
              >
                ${t('htm.cat_system', 'System')}
              </button>
            </div>
            <div class="cpool-box">
              <label class="cpool-xs-bold-muted" for="htm-filter">${t('htm.filter_label', 'Filter')}</label>
              <input
                id="htm-filter"
                type="search"
                class="tz-select-input cpool-xs-strong-box"
                value="${query}"
                placeholder="${t('htm.filter_placeholder', 'Search timer or service names (e.g. fstrim, scrub, apt)...')}"
              />
            </div>
            <div id="htm-list">${renderList(filtered)}</div>
            <p class="fw-error" id="htm-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-small" id="htm-refresh">${t('htm.refresh', 'Refresh')}</button>
              <button type="button" class="btn-pill-toggle is-primary" data-htm-close>${t('dg.close', 'Close')}</button>
            </div>`
      : html`<p class="fw-error" id="htm-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-primary" data-htm-close>${t('dg.close', 'Close')}</button>
          </div>`;

    dlg.innerHTML = html`<h2 id="htm-title" class="drive-guide-title">
        ${t('htm.title', 'Scheduled host timers')}
      </h2>
      <p class="dr-intro">
        ${t('htm.intro', 'Inspect upcoming and past systemd maintenance timers including filesystem scrubs, SSD TRIM, updates, and log rotation.')}
      </p>
      ${bodyHtml}`;

    dlg.querySelector('[data-htm-close]')?.addEventListener('click', close);
    dlg.querySelector('#htm-refresh')?.addEventListener('click', () => load());

    dlg.querySelectorAll('[data-htm-cat]').forEach((btn) => {
      btn.addEventListener('click', () => {
        category = /** @type {HTMLElement} */ (btn).dataset.htmCat || 'all';
        draw(state);
      });
    });

    const filterInput = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#htm-filter'));
    filterInput?.addEventListener('input', () => {
      query = filterInput.value;
      const listEl = dlg.querySelector('#htm-list');
      if (!listEl || !state) return;
      listEl.innerHTML = html`${renderList(filterTimers(state.timers || [], category, query))}`;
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
