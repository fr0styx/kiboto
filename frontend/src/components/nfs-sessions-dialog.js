/**
 * Active NFSv4/v3 clients and applied kernel exports monitor dialog.
 * Loaded on demand from the Shared Folders header on managed hosts.
 */
import { api } from '../api.js';
import { html } from '../html.js';
import { t } from '../i18n.js';

/** Formats an export row's access, sync, and squash summary. */
export function exportRuleSummary(exp) {
  if (!exp) return '';
  const rw = exp.access === 'rw' ? t('nfss.rw', 'Read/write') : t('nfss.ro', 'Read-only');
  const sync = exp.sync ? t('nfss.sync', 'sync') : t('nfss.async', 'async');
  return `${exp.client || '*'} · ${rw} · ${sync} · ${exp.squash || 'root_squash'}`;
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

/**
 * Opens the Active NFS Clients & Applied Exports dialog.
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openNfsSessionsDialog() {
  document.getElementById('nfs-sessions-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'nfs-sessions-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('aria-labelledby', 'nfss-title');

  const close = () => closeDialog(dlg);

  const load = async () => {
    try {
      draw(await api.get('/api/storage/nfs/sessions'));
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (data, error = '') => {
    const supported = Boolean(data?.supported);
    const clients = Array.isArray(data?.clients) ? data.clients : [];
    const v3 = Array.isArray(data?.v3_mounts) ? data.v3_mounts : [];
    const exportsList = Array.isArray(data?.exports) ? data.exports : [];

    const clientsHtml =
      clients.length || v3.length
        ? [
            ...clients.map(
              (c) => html`<div class="cpool-box">
                <p><strong>${c.ip || c.address || c.client_id}</strong> (${c.protocol || 'NFSv4'})</p>
                <p class="cpool-xs-bold-muted">
                  ${t('nfss.client_detail', '{states, plural, one {# open state} other {# open states}} · {name}', {
                    states: c.open_states || 0,
                    name: c.name || c.status || 'confirmed',
                  })}
                </p>
              </div>`
            ),
            ...v3.map(
              (m) => html`<div class="cpool-box">
                <p><strong>${m.client}</strong> (${m.protocol || 'NFSv3'})</p>
                <p class="cpool-xs-bold-muted">${m.path}</p>
              </div>`
            ),
          ]
        : html`<p class="dr-intro">${t('nfss.no_clients', 'No NFS clients are currently connected.')}</p>`;

    const exportsHtml = exportsList.length
      ? exportsList.map(
          (exp) => html`<div class="cpool-box">
            <p><strong>${exp.path}</strong></p>
            <p class="cpool-xs-bold-muted">${exportRuleSummary(exp)}</p>
          </div>`
        )
      : html`<p class="dr-intro">${t('nfss.no_exports', 'No kernel NFS exports are active.')}</p>`;

    const bodyHtml =
      data && supported
        ? html`<div class="cpool-box">
              <p>
                <strong>${t('nfss.summary_label', 'Live NFS status:')}</strong>
                ${t(
                  'nfss.summary_values',
                  '{clients, plural, one {# connected client} other {# connected clients}} · {exports, plural, one {# active export} other {# active exports}}',
                  {
                    clients: data.client_count || 0,
                    exports: data.export_count || 0,
                  }
                )}
              </p>
            </div>
            <h3>${t('nfss.clients_heading', 'Connected clients')}</h3>
            ${clientsHtml}
            <h3>${t('nfss.exports_heading', 'Applied kernel exports')}</h3>
            ${exportsHtml}`
        : data
          ? html`<p class="dr-intro">
              ${t('nfss.unsupported', 'Live NFS inspection is available when Kiboto OS runs the NFS server.')}
            </p>`
          : '';

    dlg.innerHTML = html`<h2 id="nfss-title" class="drive-guide-title">
        ${t('nfss.title', 'NFS clients & exports')}
      </h2>
      <p class="dr-intro">
        ${t('nfss.intro', 'Inspect connected NFSv4/v3 clients and verify the exact export rules applied in the kernel.')}
      </p>
      ${bodyHtml}
      <p class="fw-error" id="nfss-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
      <div class="drive-guide-actions">
        <button type="button" class="btn-pill-toggle is-small" id="nfss-refresh">
          ${t('nfss.refresh', 'Refresh')}
        </button>
        <button type="button" class="btn-pill-toggle is-primary" data-nfss-close>
          ${t('dg.close', 'Close')}
        </button>
      </div>`;

    dlg.querySelector('[data-nfss-close]')?.addEventListener('click', close);
    dlg.querySelector('#nfss-refresh')?.addEventListener('click', () => load());
  };

  dlg.addEventListener('cancel', (e) => {
    e.preventDefault();
    close();
  });

  showDialog(dlg);
  await load();
  return dlg;
}
