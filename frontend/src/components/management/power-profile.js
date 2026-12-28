/**
 * Hardware & power › CPU power mode: how the processor's speed is set (`powersave`, `balanced`,
 * `performance`), on the page itself (it was a dialog behind the page's only button).
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { serverSaid } from '../../server-text.js';
import { showToast } from '../../toast.js';
import { stateBlock } from '../state-block.js';

/** Localized label for a CPU power profile identifier. */
export function profileLabel(profile) {
  if (profile === 'powersave') return t('pp.mode_powersave', 'Quiet / Power saver');
  if (profile === 'performance') return t('pp.mode_performance', 'High performance');
  return t('pp.mode_balanced', 'Balanced');
}

/** The three modes in words. */
const modes = () => [
  {
    id: 'powersave',
    title: profileLabel('powersave'),
    desc: t('pp.desc_powersave', 'Lowest idle power draw and fan noise for 24/7 home NAS operation.'),
  },
  {
    id: 'balanced',
    title: profileLabel('balanced'),
    desc: t('pp.desc_balanced', 'Scales CPU frequency up on demand and drops back down when idle.'),
  },
  {
    id: 'performance',
    title: profileLabel('performance'),
    desc: t('pp.desc_performance', 'Keeps CPU clocks high for heavy transcoding, VMs, or local AI workloads.'),
  },
];

/** One mode: the one in use says so, another can be used where Kiboto may change it. */
function modeHtml(m, on, editable) {
  return html`<li class="sth-pool pp-mode" ${on ? html`aria-current="true"` : ''}>
    <span class="sth-pool-text"><strong>${m.title}</strong><span class="sth-muted">${m.desc}</span></span>
    ${
      on
        ? html`<span class="kb-bundle-pill kb-bundle-pill--ok">${t('pp.active_btn', 'Active')}</span>`
        : editable
          ? html`<button type="button" class="btn-pill-toggle" data-pp-set="${m.id}">${t('pp.apply_btn', 'Use')}</button>`
          : ''
    }
  </li>`;
}

/** The page: the modes, then the clock and what sets it, as the processor reports them. */
export function powerModeHtml(data) {
  if (!data) return '';
  if (!data.supported)
    return html`<p class="sth-card sth-muted">
      ${t('pp.unsupported', 'CPU frequency scaling is not exposed by this machine or virtual CPU.')}
    </p>`;
  const clock =
    data.cur_mhz != null
      ? t('pp.freq_stats', 'Current clock: {cur} MHz (range {min}–{max} MHz) · Driver: {driver}', {
          cur: data.cur_mhz,
          min: data.min_mhz ?? '-',
          max: data.max_mhz ?? '-',
          driver: data.driver || '-',
        })
      : t('pp.driver_only', 'Driver: {driver} · Governor: {gov}', {
          driver: data.driver || '-',
          gov: data.governor || '-',
        });
  return html`<ul class="sth-box sth-pools">
      ${modes().map((m) => modeHtml(m, data.profile === m.id, data.editable))}
    </ul>
    ${
      data.editable
        ? ''
        : html`<p class="sth-muted">
            ${t('pp.readonly_note', 'CPU power mode is read-only on this edition; your host OS controls CPU scaling.')}
          </p>`
    }
    <div class="sth-card pp-now">
      <p class="sth-muted">${clock}</p>
      <p class="sth-muted">
        ${t('pp.gov_epp', 'Governor: {gov}{epp}', {
          gov: data.governor || '-',
          epp: data.epp ? ` · EPP: ${data.epp}` : '',
        })}
      </p>
      <button type="button" class="btn-pill-toggle is-small" id="pp-refresh">${t('pp.refresh', 'Refresh')}</button>
    </div>`;
}

/**
 * Reads the mode and draws it into `mount`.
 * @param {HTMLElement | null} [mount]
 */
export async function renderPowerMode(mount = document.getElementById('machine-power-mount')) {
  if (!mount) return null;
  const draw = (data) => {
    mount.innerHTML = String(
      html`${powerModeHtml(data)}
        <p class="fw-error" id="pp-error" role="alert" hidden></p>`
    );
    mount.querySelector('#pp-refresh')?.addEventListener('click', () => renderPowerMode(mount));
    mount
      .querySelectorAll('[data-pp-set]')
      .forEach((btn) => btn.addEventListener('click', () => use(/** @type {HTMLButtonElement} */ (btn))));
  };
  const use = async (btn) => {
    const mode = btn.dataset.ppSet || '';
    btn.disabled = true;
    try {
      const updated = await api.put('/api/system/machine/power-profile', { profile: mode });
      showToast(t('pp.saved_toast', 'CPU power mode set to {mode}.', { mode: profileLabel(mode) }), 'success');
      draw(updated);
    } catch (err) {
      const said = /** @type {HTMLElement} */ (mount.querySelector('#pp-error'));
      said.textContent = serverSaid(err?.body, err instanceof Error ? err.message : String(err));
      said.hidden = false;
      btn.disabled = false;
    }
  };
  try {
    draw(await api.get('/api/system/machine/power-profile'));
  } catch (err) {
    const detail = serverSaid(err?.body, err instanceof Error ? err.message : String(err));
    mount.replaceChildren(stateBlock('failed', { detail, retry: () => renderPowerMode(mount) }));
  }
  return mount;
}

/** Draws CPU power mode when its page is the one open; Power's other pages do not ask the processor. */
export async function drawPowerModePage(root = document) {
  const mount = root.getElementById('machine-power-mount');
  if (!mount || mount.closest('[hidden]')) return null;
  return renderPowerMode(mount);
}
