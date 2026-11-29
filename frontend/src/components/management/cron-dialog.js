/**
 * System cron & periodic jobs auditor dialog (`/etc/crontab`, `/etc/cron.*`).
 * Loaded on demand from the "This machine" card in Management.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';

/** Filters cron jobs by kind ('all' | 'crontab' | 'periodic') and search query. */
export function filterCronJobs(rows, kind, query) {
  const k = String(kind || 'all').toLowerCase();
  const q = String(query || '')
    .trim()
    .toLowerCase();
  return (rows || []).filter((j) => {
    if (k === 'crontab' && j.kind !== 'crontab') return false;
    if (k === 'periodic' && j.kind === 'crontab') return false;
    if (!q) return true;
    return (
      String(j.command || '')
        .toLowerCase()
        .includes(q) ||
      String(j.source || '')
        .toLowerCase()
        .includes(q) ||
      String(j.schedule || '')
        .toLowerCase()
        .includes(q) ||
      String(j.user || '')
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

function renderList(rows) {
  if (!rows.length) {
    return html`<p class="dr-intro">${t('hcr.no_matches', 'No matching cron jobs found.')}</p>`;
  }
  return rows.map(
    (j) => html`<div class="cpool-box">
      <p>
        <code>${j.schedule}</code> · <strong>${j.user}</strong> · <span class="cpool-xs-bold-muted">${j.source}</span>
      </p>
      <p class="cpool-xs-bold-muted"><code>${j.command}</code></p>
    </div>`
  );
}

/**
 * Opens the system cron & periodic jobs auditor dialog.
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openCronDialog() {
  document.getElementById('machine-cron-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'machine-cron-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('closedby', 'any');
  dlg.setAttribute('aria-labelledby', 'hcr-title');

  const close = () => closeDialog(dlg);
  let kindFilter = 'all';
  let query = '';
  /** @type {any} */
  let state = null;

  const load = async () => {
    try {
      state = await api.get('/api/system/machine/cron');
      draw(state);
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (data, error = '') => {
    const jobs = Array.isArray(data?.jobs) ? data.jobs : [];
    const filtered = filterCronJobs(jobs, kindFilter, query);

    const bodyHtml = data
      ? !data.available
        ? html`<p class="dr-intro">
              ${t('hcr.unavailable', 'System cron audit is not available in this environment.')}
            </p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-primary" data-hcr-close>${t('dg.close', 'Close')}</button>
            </div>`
        : html`<div class="cpool-box">
              <p>
                <strong>${t('hcr.summary_label', 'Cron jobs:')}</strong>
                ${t(
                  'hcr.summary_counts',
                  '{total, plural, one {# total job} other {# total jobs}} · {cron, plural, one {# crontab} other {# crontabs}} · {per, plural, one {# periodic script} other {# periodic scripts}}',
                  {
                    total: Number(data.total_count || 0),
                    cron: Number(data.crontab_count || 0),
                    per: Number(data.periodic_count || 0),
                  }
                )}
              </p>
            </div>
            <div class="drive-guide-actions">
              <button
                type="button"
                class="btn-pill-toggle is-small${kindFilter === 'all' ? ' is-primary' : ''}"
                data-hcr-kind="all"
              >
                ${t('hcr.filter_all', 'All')}
              </button>
              <button
                type="button"
                class="btn-pill-toggle is-small${kindFilter === 'crontab' ? ' is-primary' : ''}"
                data-hcr-kind="crontab"
              >
                ${t('hcr.filter_crontab', 'Crontab')}
              </button>
              <button
                type="button"
                class="btn-pill-toggle is-small${kindFilter === 'periodic' ? ' is-primary' : ''}"
                data-hcr-kind="periodic"
              >
                ${t('hcr.filter_periodic', 'Periodic scripts')}
              </button>
            </div>
            <div class="cpool-box">
              <label class="cpool-xs-bold-muted" for="hcr-filter">${t('hcr.filter_label', 'Filter')}</label>
              <input
                id="hcr-filter"
                type="search"
                class="tz-select-input cpool-xs-strong-box"
                value="${query}"
                placeholder="${t('hcr.filter_placeholder', 'Search schedules, commands, users, or /etc/cron paths...')}"
              />
            </div>
            <div id="hcr-list">${renderList(filtered)}</div>
            <p class="fw-error" id="hcr-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-small" id="hcr-refresh">${t('hcr.refresh', 'Refresh')}</button>
              <button type="button" class="btn-pill-toggle is-primary" data-hcr-close>${t('dg.close', 'Close')}</button>
            </div>`
      : html`<p class="fw-error" id="hcr-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-primary" data-hcr-close>${t('dg.close', 'Close')}</button>
          </div>`;

    dlg.innerHTML = html`<h2 id="hcr-title" class="drive-guide-title">
        ${t('hcr.title', 'System cron & periodic jobs')}
      </h2>
      <p class="dr-intro">
        ${t('hcr.intro', 'Audit scheduled tasks configured in /etc/crontab, /etc/cron.d, and periodic cron directories.')}
      </p>
      ${bodyHtml}`;

    dlg.querySelector('[data-hcr-close]')?.addEventListener('click', close);
    dlg.querySelector('#hcr-refresh')?.addEventListener('click', () => load());

    dlg.querySelectorAll('[data-hcr-kind]').forEach((btn) => {
      btn.addEventListener('click', () => {
        kindFilter = /** @type {HTMLElement} */ (btn).dataset.hcrKind || 'all';
        draw(state);
      });
    });

    const filterInput = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#hcr-filter'));
    filterInput?.addEventListener('input', () => {
      query = filterInput.value;
      const listEl = dlg.querySelector('#hcr-list');
      if (!listEl || !state) return;
      listEl.innerHTML = html`${renderList(filterCronJobs(state.jobs || [], kindFilter, query))}`;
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
