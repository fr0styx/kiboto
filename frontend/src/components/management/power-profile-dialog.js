/**
 * CPU power mode & frequency scaling governor dialog (`powersave`, `balanced`, `performance`).
 * Loaded on demand from the "This machine" card.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { showToast } from '../../toast.js';

/** Localized label for a CPU power profile identifier. */
export function profileLabel(profile) {
  if (profile === 'powersave') return t('pp.mode_powersave', 'Quiet / Power saver');
  if (profile === 'performance') return t('pp.mode_performance', 'High performance');
  return t('pp.mode_balanced', 'Balanced');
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
 * Opens the CPU Power Mode dialog.
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openPowerProfileDialog() {
  document.getElementById('machine-power-profile-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'machine-power-profile-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('aria-labelledby', 'pp-title');

  const close = () => closeDialog(dlg);

  const load = async () => {
    try {
      draw(await api.get('/api/system/machine/power-profile'));
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (data, error = '') => {
    const supported = Boolean(data?.supported);
    const editable = Boolean(data?.editable);
    const cur = data?.profile || 'balanced';
    const freqLine =
      data?.cur_mhz != null
        ? t('pp.freq_stats', 'Current clock: {cur} MHz (range {min}–{max} MHz) · Driver: {driver}', {
            cur: data.cur_mhz,
            min: data.min_mhz ?? '-',
            max: data.max_mhz ?? '-',
            driver: data.driver || '-',
          })
        : t('pp.driver_only', 'Driver: {driver} · Governor: {gov}', {
            driver: data?.driver || '-',
            gov: data?.governor || '-',
          });

    const modes = [
      {
        id: 'powersave',
        title: t('pp.mode_powersave', 'Quiet / Power saver'),
        desc: t('pp.desc_powersave', 'Lowest idle power draw and fan noise for 24/7 home NAS operation.'),
      },
      {
        id: 'balanced',
        title: t('pp.mode_balanced', 'Balanced'),
        desc: t('pp.desc_balanced', 'Scales CPU frequency up on demand and drops back down when idle.'),
      },
      {
        id: 'performance',
        title: t('pp.mode_performance', 'High performance'),
        desc: t('pp.desc_performance', 'Keeps CPU clocks high for heavy transcoding, VMs, or local AI workloads.'),
      },
    ];

    const bodyHtml =
      data && supported
        ? html`<div class="cpool-box">
              <p>
                <strong>${t('pp.active_label', 'Active mode:')}</strong> ${profileLabel(cur)}
              </p>
              <p class="cpool-xs-bold-muted">${freqLine}</p>
              <p class="cpool-xs-bold-muted">
                ${t('pp.gov_epp', 'Governor: {gov}{epp}', {
                  gov: data.governor || '-',
                  epp: data.epp ? ` · EPP: ${data.epp}` : '',
                })}
              </p>
            </div>
            ${
              editable
                ? html`<div class="cpool-box">
                    ${modes.map(
                      (m) => html`<div class="pg-choice">
                        <p>
                          <strong>${m.title}</strong>
                          <button
                            type="button"
                            class="btn-pill-toggle is-small${cur === m.id ? ' is-primary' : ''}"
                            data-pp-set="${m.id}"
                            title="${cur === m.id ? t('pp.active_btn', 'Active') : t('pp.apply_btn', 'Use')}"
                            ${cur === m.id ? 'disabled' : ''}
                          >
                            ${cur === m.id ? t('pp.active_btn', 'Active') : t('pp.apply_btn', 'Use')}
                          </button>
                        </p>
                        <p class="cpool-xs-bold-muted">${m.desc}</p>
                      </div>`
                    )}
                  </div>`
                : html`<p class="dr-intro">
                    ${t('pp.readonly_note', 'CPU power mode is read-only on this edition; your host OS controls CPU scaling.')}
                  </p>`
            }`
        : data
          ? html`<p class="dr-intro">
              ${t('pp.unsupported', 'CPU frequency scaling is not exposed by this machine or virtual CPU.')}
            </p>`
          : '';

    dlg.innerHTML = html`<h2 id="pp-title" class="drive-guide-title">
        ${t('pp.title', 'CPU power mode')}
      </h2>
      <p class="dr-intro">
        ${t('pp.intro', 'Tune CPU frequency scaling between quiet low-power operation and peak throughput.')}
      </p>
      ${bodyHtml}
      <p class="fw-error" id="pp-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
      <div class="drive-guide-actions">
        <button type="button" class="btn-pill-toggle is-small" id="pp-refresh">${t('pp.refresh', 'Refresh')}</button>
        <button type="button" class="btn-pill-toggle is-primary" data-pp-close>${t('dg.close', 'Close')}</button>
      </div>`;

    dlg.querySelector('[data-pp-close]')?.addEventListener('click', close);
    dlg.querySelector('#pp-refresh')?.addEventListener('click', () => load());

    dlg.querySelectorAll('[data-pp-set]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const el = /** @type {HTMLButtonElement} */ (btn);
        const target = el.dataset.ppSet || '';
        const errEl = /** @type {HTMLElement | null} */ (dlg.querySelector('#pp-error'));
        if (!target) return;
        if (errEl) errEl.hidden = true;
        el.disabled = true;
        try {
          const updated = await api.put('/api/system/machine/power-profile', { profile: target });
          showToast(t('pp.saved_toast', 'CPU power mode set to {mode}.', { mode: profileLabel(target) }), 'success');
          draw(updated);
        } catch (err) {
          if (errEl) {
            errEl.textContent = err instanceof Error ? err.message : String(err);
            errEl.hidden = false;
          }
          el.disabled = false;
        }
      });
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
