/**
 * CPU microcode, SMT state & kernel vulnerability mitigations dialog.
 * Loaded on demand from the "This machine" card in Management.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';

/** Filters vulnerability rows by state (`all`, `vulnerable`, `mitigated`, `not_affected`) and query. */
export function filterVulnerabilities(rows, stateFilter, query) {
  const sf = String(stateFilter || 'all').toLowerCase();
  const q = String(query || '')
    .trim()
    .toLowerCase();
  return (rows || []).filter((v) => {
    if (sf !== 'all' && String(v.state || '').toLowerCase() !== sf) return false;
    if (!q) return true;
    return (
      String(v.name || '')
        .toLowerCase()
        .includes(q) ||
      String(v.detail || '')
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

function stateLabel(st) {
  if (st === 'vulnerable') return t('hcm.st_vulnerable', 'Vulnerable');
  if (st === 'mitigated') return t('hcm.st_mitigated', 'Mitigated');
  if (st === 'not_affected') return t('hcm.st_not_affected', 'Not affected');
  return t('hcm.st_unknown', 'Unknown');
}

function renderList(rows) {
  if (!rows.length) {
    return html`<p class="dr-intro">${t('hcm.no_matches', 'No matching CPU vulnerability entries found.')}</p>`;
  }
  return rows.map(
    (v) => html`<div class="cpool-box">
      <p>
        <code>${v.name}</code> · <strong>${stateLabel(v.state)}</strong>
      </p>
      <p class="cpool-xs-bold-muted">${v.detail}</p>
    </div>`
  );
}

/**
 * Opens the CPU microcode & kernel vulnerability mitigations dialog.
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openCpuMitigationsDialog() {
  document.getElementById('machine-cpu-mitigations-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'machine-cpu-mitigations-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('closedby', 'any');
  dlg.setAttribute('aria-labelledby', 'hcm-title');

  const close = () => closeDialog(dlg);
  let stateFilter = 'all';
  let query = '';
  /** @type {any} */
  let state = null;

  const load = async () => {
    try {
      state = await api.get('/api/system/machine/cpu-mitigations');
      draw(state);
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (data, error = '') => {
    const items = Array.isArray(data?.vulnerabilities) ? data.vulnerabilities : [];
    const filtered = filterVulnerabilities(items, stateFilter, query);
    const metaParts = data
      ? [
          data.model ? data.model : '',
          data.microcode ? `${t('hcm.microcode', 'Microcode')} ${data.microcode}` : '',
          data.smt ? `SMT: ${data.smt}` : '',
        ].filter(Boolean)
      : [];

    const bodyHtml = data
      ? !data.available
        ? html`<p class="dr-intro">
              ${t('hcm.unavailable', 'CPU vulnerability mitigation telemetry is not available in this environment.')}
            </p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-primary" data-hcm-close>${t('dg.close', 'Close')}</button>
            </div>`
        : html`<div class="cpool-box">
              <p>
                <strong>${t('hcm.summary_label', 'Mitigation posture:')}</strong>
                ${t('hcm.summary_counts', '{vuln} vulnerable · {mit} mitigated · {na} not affected', {
                  vuln: Number(data.vulnerable_count || 0),
                  mit: Number(data.mitigated_count || 0),
                  na: Number(data.not_affected_count || 0),
                })}
              </p>
              ${metaParts.length ? html`<p class="cpool-xs-bold-muted">${metaParts.join(' · ')}</p>` : ''}
            </div>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-small${stateFilter === 'all' ? ' is-primary' : ''}" data-hcm-st="all">
                ${t('hcm.st_all', 'All')}
              </button>
              <button type="button" class="btn-pill-toggle is-small${stateFilter === 'vulnerable' ? ' is-primary' : ''}" data-hcm-st="vulnerable">
                ${t('hcm.st_vulnerable', 'Vulnerable')}
              </button>
              <button type="button" class="btn-pill-toggle is-small${stateFilter === 'mitigated' ? ' is-primary' : ''}" data-hcm-st="mitigated">
                ${t('hcm.st_mitigated', 'Mitigated')}
              </button>
              <button type="button" class="btn-pill-toggle is-small${stateFilter === 'not_affected' ? ' is-primary' : ''}" data-hcm-st="not_affected">
                ${t('hcm.st_not_affected', 'Not affected')}
              </button>
            </div>
            <div class="cpool-box">
              <label class="cpool-xs-bold-muted" for="hcm-filter">${t('hcm.filter_label', 'Filter')}</label>
              <input
                id="hcm-filter"
                type="search"
                class="tz-select-input cpool-xs-strong-box"
                value="${query}"
                placeholder="${t('hcm.filter_placeholder', 'Search vulnerability or mitigation (e.g. spectre, meltdown, mds)...')}"
              />
            </div>
            <div id="hcm-list">${renderList(filtered)}</div>
            <p class="fw-error" id="hcm-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-small" id="hcm-refresh">${t('hcm.refresh', 'Refresh')}</button>
              <button type="button" class="btn-pill-toggle is-primary" data-hcm-close>${t('dg.close', 'Close')}</button>
            </div>`
      : html`<p class="fw-error" id="hcm-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-primary" data-hcm-close>${t('dg.close', 'Close')}</button>
          </div>`;

    dlg.innerHTML = html`<h2 id="hcm-title" class="drive-guide-title">
        ${t('hcm.title', 'CPU microcode & mitigations')}
      </h2>
      <p class="dr-intro">
        ${t('hcm.intro', 'Audit CPU microcode revision, SMT status, and Linux kernel hardware vulnerability mitigations (Spectre, Meltdown, MDS, Downfall).')}
      </p>
      ${bodyHtml}`;

    dlg.querySelector('[data-hcm-close]')?.addEventListener('click', close);
    dlg.querySelector('#hcm-refresh')?.addEventListener('click', () => load());
    dlg.querySelectorAll('[data-hcm-st]').forEach((btn) => {
      btn.addEventListener('click', () => {
        stateFilter = /** @type {HTMLElement} */ (btn).dataset.hcmSt || 'all';
        draw(state);
      });
    });

    const filterInput = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#hcm-filter'));
    filterInput?.addEventListener('input', () => {
      query = filterInput.value;
      const listEl = dlg.querySelector('#hcm-list');
      if (!listEl || !state) return;
      listEl.innerHTML = html`${renderList(filterVulnerabilities(state.vulnerabilities || [], stateFilter, query))}`;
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
