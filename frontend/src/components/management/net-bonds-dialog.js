/**
 * NIC bonding, Linux bridge & 802.1Q VLAN health inspector dialog.
 * Loaded on demand from Network settings.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { openCanvasDialog, closeCanvasDialog } from '../kb-dialog.js';

/** Formats a summary line for a Linux bond slave list. */
export function formatBondSlaves(slaves) {
  const list = Array.isArray(slaves) ? slaves : [];
  return list
    .map(
      (s) =>
        `${s.name} (${s.mii_status || 'unknown'}${s.speed ? `, ${s.speed}` : ''}, ${Number(s.link_failures || 0)} fail)`
    )
    .join(' · ');
}

function showDialog(dlg) {
  document.body.appendChild(dlg);
  openCanvasDialog(dlg, { onClose: () => dlg.remove() });
}

function closeDialog(dlg) {
  closeCanvasDialog(dlg);
  dlg.remove();
}

/**
 * Opens the NIC bonding, Linux bridge & 802.1Q VLAN health inspector dialog.
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openNetBondsDialog() {
  document.getElementById('net-bonds-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'net-bonds-dialog';
  dlg.className = 'kb-sheet kb-sheet--side';
  dlg.dataset.sheet = 'side';
  dlg.setAttribute('closedby', 'any');
  dlg.setAttribute('aria-labelledby', 'nbnd-title');

  const close = () => closeDialog(dlg);

  const load = async () => {
    try {
      const data = await api.get('/api/network/diagnostics/bonds');
      draw(data);
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (data, error = '') => {
    const bonds = Array.isArray(data?.bonds) ? data.bonds : [];
    const bridges = Array.isArray(data?.bridges) ? data.bridges : [];
    const vlans = Array.isArray(data?.vlans) ? data.vlans : [];

    const bodyHtml = data
      ? !data.available
        ? html`<p class="dr-intro">
              ${t('nbnd.unavailable', 'Bonding, bridge, and VLAN telemetry is not available in this environment.')}
            </p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-primary" data-nbnd-close>${t('dg.close', 'Close')}</button>
            </div>`
        : html`<div class="cpool-box">
              <p>
                <strong>${t('nbnd.summary_label', 'Virtual link layers:')}</strong>
                ${t(
                  'nbnd.summary_counts',
                  '{bonds, plural, one {# bond} other {# bonds}} · {bridges, plural, one {# bridge} other {# bridges}} · {vlans, plural, one {# VLAN} other {# VLANs}}',
                  { bonds: bonds.length, bridges: bridges.length, vlans: vlans.length }
                )}
              </p>
            </div>
            <div id="nbnd-bonds">
              ${
                bonds.length
                  ? bonds.map(
                      (b) => html`<div class="cpool-box">
                      <p>
                        <code>${b.name}</code> · <strong>${b.mode || 'bond'}</strong> ·
                        ${b.degraded ? t('nbnd.st_degraded', 'Degraded') : t('nbnd.st_up', 'Up')}
                        ${b.active_slave ? ` (${t('nbnd.active_slave', 'active {s}', { s: b.active_slave })})` : ''}
                      </p>
                      ${
                        Array.isArray(b.slaves) && b.slaves.length
                          ? html`<p class="cpool-xs-bold-muted">${formatBondSlaves(b.slaves)}</p>`
                          : ''
                      }
                    </div>`
                    )
                  : html`<p class="dr-intro">${t('nbnd.no_bonds', 'No Linux NIC bonds configured.')}</p>`
              }
            </div>
            ${
              bridges.length
                ? html`<div class="cpool-box">
                  <p><strong>${t('nbnd.bridges_title', 'Linux bridges')}</strong></p>
                  ${bridges.map(
                    (br) => html`<p class="cpool-xs-bold-muted">
                      <code>${br.name}</code> · ${br.stp_enabled ? t('nbnd.stp_on', 'STP on') : t('nbnd.stp_off', 'STP off')} ·
                      ${Array.isArray(br.ports) && br.ports.length ? br.ports.join(', ') : t('nbnd.no_ports', 'no member ports')}
                    </p>`
                  )}
                </div>`
                : ''
            }
            ${
              vlans.length
                ? html`<div class="cpool-box">
                  <p><strong>${t('nbnd.vlans_title', '802.1Q VLANs')}</strong></p>
                  ${vlans.map(
                    (v) => html`<p class="cpool-xs-bold-muted">
                      <code>${v.interface}</code> · ${t('nbnd.vlan_tag', 'VLAN {vid}', { vid: v.vid })} · ${v.parent}
                    </p>`
                  )}
                </div>`
                : ''
            }
            <p class="fw-error" id="nbnd-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
            <div class="drive-guide-actions">
              <button type="button" class="btn-pill-toggle is-small" id="nbnd-refresh">${t('nbnd.refresh', 'Refresh')}</button>
              <button type="button" class="btn-pill-toggle is-primary" data-nbnd-close>${t('dg.close', 'Close')}</button>
            </div>`
      : html`<p class="fw-error" id="nbnd-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
          <div class="drive-guide-actions">
            <button type="button" class="btn-pill-toggle is-primary" data-nbnd-close>${t('dg.close', 'Close')}</button>
          </div>`;

    dlg.innerHTML = html`<header class="kb-dialog-head kb-sheet-head">
        <span class="kb-dialog-icon" aria-hidden="true"><svg class="ic" aria-hidden="true"><use href="#i-net"/></svg></span>
        <div class="kb-dialog-titles">
          <h2 id="nbnd-title" class="kb-dialog-title">${t('nbnd.title', 'NIC bonds, bridges & VLANs')}</h2>
          <p class="kb-dialog-sub">${t('nbnd.intro', 'Verify LACP or Active-Backup bond slave health, link failure counts, STP bridge ports, and active 802.1Q VLAN tags.')}</p>
        </div>
        <button type="button" class="kb-dialog-close" data-dialog-close aria-label="${t('common.close', 'Close')}">×</button>
      </header>
      <div class="kb-dialog-body kb-sheet-body">${bodyHtml}</div>`;

    dlg.querySelector('[data-nbnd-close]')?.addEventListener('click', close);
    dlg.querySelector('#nbnd-refresh')?.addEventListener('click', () => load());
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
