/**
 * Netfilter conntrack & per-CPU SoftIRQ packet drop monitor dialog.
 * Loaded on demand from Network settings.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { openCanvasDialog, closeCanvasDialog } from '../kb-dialog.js';

/** Filters CPU softnet rows to show all or only CPUs with drops/time-squeeze events. */
export function filterSoftnetCpus(rows, onlyIssues) {
  const list = Array.isArray(rows) ? rows : [];
  if (!onlyIssues) return list;
  return list.filter((c) => Number(c.dropped || 0) > 0 || Number(c.time_squeeze || 0) > 0);
}

function showDialog(dlg) {
  document.body.appendChild(dlg);
  openCanvasDialog(dlg, { onClose: () => dlg.remove() });
}

function closeDialog(dlg) {
  closeCanvasDialog(dlg);
  dlg.remove();
}

function renderCpus(rows) {
  if (!rows.length) {
    return html`<p class="dr-intro">${t('nsfn.no_issues', 'No SoftIRQ packet drops or budget squeezes recorded.')}</p>`;
  }
  return rows.map(
    (c) => html`<div class="cpool-box">
      <p>
        <code>CPU ${c.cpu}</code> · <strong>${t('nsfn.dropped', 'Dropped {n}', { n: Number(c.dropped || 0) })}</strong> ·
        ${t('nsfn.squeeze', 'Time squeeze {n}', { n: Number(c.time_squeeze || 0) })}
      </p>
      <p class="cpool-xs-bold-muted">${t('nsfn.processed', 'Processed {n, plural, one {# packet} other {# packets}}', { n: Number(c.processed || 0) })}</p>
    </div>`
  );
}

/**
 * Opens the Netfilter conntrack & SoftIRQ packet drop monitor dialog.
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openNetSoftnetDialog() {
  document.getElementById('net-softnet-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'net-softnet-dialog';
  dlg.className = 'kb-sheet kb-sheet--side';
  dlg.dataset.sheet = 'side';
  dlg.setAttribute('closedby', 'any');
  dlg.setAttribute('aria-labelledby', 'nsfn-title');

  const close = () => closeDialog(dlg);
  let onlyIssues = false;
  /** @type {any} */
  let state = null;

  const load = async () => {
    try {
      state = await api.get('/api/network/diagnostics/softnet');
      draw(state);
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (data, error = '') => {
    const cpus = Array.isArray(data?.cpus) ? data.cpus : [];
    const filtered = filterSoftnetCpus(cpus, onlyIssues);
    const ctLine =
      data && data.conntrack_count != null && data.conntrack_max != null
        ? t('nsfn.conntrack_line', 'Conntrack: {cur} / {max} ({pct}%)', {
            cur: Number(data.conntrack_count),
            max: Number(data.conntrack_max),
            pct: data.conntrack_pct != null ? data.conntrack_pct : 0,
          })
        : t('nsfn.conntrack_na', 'Conntrack table not exposed in this namespace');

    const bodyHtml = data
      ? !data.available
        ? html`<p class="dr-intro">
              ${t('nsfn.unavailable', 'SoftIRQ & conntrack telemetry is not available in this environment.')}
            </p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-primary" data-nsfn-close>${t('dg.close', 'Close')}</button>
            </div>`
        : html`<div class="cpool-box">
              <p>
                <strong>${t('nsfn.summary_label', 'Kernel network queue:')}</strong>
                ${t(
                  'nsfn.summary_counts',
                  '{drops} dropped · {sq} time squeezes across {cpus, plural, one {# CPU} other {# CPUs}}',
                  {
                    drops: Number(data.total_dropped || 0),
                    sq: Number(data.total_time_squeeze || 0),
                    cpus: Number(data.cpu_count || 0),
                  }
                )}
              </p>
              <p class="cpool-xs-bold-muted">${ctLine}</p>
              ${data.hint ? html`<p class="cpool-xs-bold-muted">${data.hint}</p>` : ''}
            </div>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-small${!onlyIssues ? ' is-primary' : ''}" data-nsfn-mode="all">
                ${t('nsfn.mode_all', 'All CPUs')}
              </button>
              <button type="button" class="btn-pill-toggle is-small${onlyIssues ? ' is-primary' : ''}" data-nsfn-mode="issues">
                ${t('nsfn.mode_issues', 'Drops / squeezes only')}
              </button>
            </div>
            <div id="nsfn-list">${renderCpus(filtered)}</div>
            <p class="fw-error" id="nsfn-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-small" id="nsfn-refresh">${t('nsfn.refresh', 'Refresh')}</button>
              <button type="button" class="btn-pill-toggle is-primary" data-nsfn-close>${t('dg.close', 'Close')}</button>
            </div>`
      : html`<p class="fw-error" id="nsfn-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-primary" data-nsfn-close>${t('dg.close', 'Close')}</button>
          </div>`;

    dlg.innerHTML = html`<header class="kb-dialog-head kb-sheet-head">
        <span class="kb-dialog-icon" aria-hidden="true"><svg class="ic" aria-hidden="true"><use href="#i-activity"/></svg></span>
        <div class="kb-dialog-titles">
          <h2 id="nsfn-title" class="kb-dialog-title">${t('nsfn.title', 'Conntrack & SoftIRQ queues')}</h2>
          <p class="kb-dialog-sub">${t('nsfn.intro', 'Inspect Netfilter connection tracking utilization and per-CPU SoftIRQ RX packet drops under Docker, WireGuard, or multi-gigabit loads.')}</p>
        </div>
        <button type="button" class="kb-dialog-close" data-dialog-close aria-label="${t('common.close', 'Close')}">×</button>
      </header>
      <div class="kb-dialog-body kb-sheet-body">${bodyHtml}</div>`;

    dlg.querySelector('[data-nsfn-close]')?.addEventListener('click', close);
    dlg.querySelector('#nsfn-refresh')?.addEventListener('click', () => load());
    dlg.querySelectorAll('[data-nsfn-mode]').forEach((btn) => {
      btn.addEventListener('click', () => {
        onlyIssues = /** @type {HTMLElement} */ (btn).dataset.nsfnMode === 'issues';
        draw(state);
      });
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
