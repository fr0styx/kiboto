/**
 * Scheduled VM snapshot retention controls (Batch 5.3 UI).
 * Backed by GET/PUT /api/vms/{vmId}/snapshot-schedule.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { scheduleFailure } from './snapshot-words.js';

/** Render and bind the automatic VM snapshot schedule panel inside `mount`. */
export async function mountVmSnapshotSchedule(mount, vmId) {
  if (!mount || !vmId) return null;
  let state = { enabled: false, cadence: 'daily', keep: 7, quiesce: true, last_status: 'never' };
  try {
    const res = await api.get(`/api/vms/${encodeURIComponent(vmId)}/snapshot-schedule`);
    if (res && typeof res === 'object') state = { ...state, ...res };
  } catch {
    // U5: not the defaults in its place: Save would have written them over the real schedule
    mount.innerHTML = html`<div class="cpool-box" id="vm-snap-schedule-details">
      <p class="cpool-xs-bold-muted">
        ${t('vsched.read_failed', "Couldn't read this machine's snapshot schedule, so it can't be changed now.")}
      </p>
      <button type="button" class="btn-pill-toggle is-small" id="btn-vm-sched-retry">${t('vsched.retry', 'Try again')}</button>
    </div>`;
    mount.querySelector('#btn-vm-sched-retry')?.addEventListener('click', () => mountVmSnapshotSchedule(mount, vmId));
    return null;
  }

  const render = () => {
    const failed = scheduleFailure(state); // a failed scheduled snapshot was only in last_status (VM rebuild)
    mount.innerHTML = html`${failed ? html`<p class="vmx-note is-warn" role="alert">${failed}</p>` : ''}<details class="cpool-box" id="vm-snap-schedule-details">
      <summary class="cpool-xs-bold-muted">
        ${t('vsched.title', 'Automatic snapshot schedule')} ·
        ${state.enabled ? t('vsched.on', 'On') : t('vsched.off', 'Off')}
      </summary>
      <div class="kb-vsched-grid">
        <label class="pg-choice">
          <input type="checkbox" id="vm-sched-enabled" ${state.enabled ? 'checked' : ''} />
          <span>${t('vsched.enable', 'Take automatic snapshots on a schedule')}</span>
        </label>
        <div class="kb-vsched-row">
          <label class="cpool-xs-bold-muted" for="vm-sched-cadence">${t('vsched.cadence', 'How often')}</label>
          <select id="vm-sched-cadence" class="tz-select-input">
            <option value="hourly" ${state.cadence === 'hourly' ? 'selected' : ''}>
              ${t('vsched.hourly', 'Hourly')}
            </option>
            <option value="daily" ${state.cadence === 'daily' ? 'selected' : ''}>
              ${t('vsched.daily', 'Daily')}
            </option>
            <option value="weekly" ${state.cadence === 'weekly' ? 'selected' : ''}>
              ${t('vsched.weekly', 'Weekly')}
            </option>
          </select>
          <label class="cpool-xs-bold-muted" for="vm-sched-keep">${t('vsched.keep', 'Keep the newest')}</label>
          <input
            type="number"
            id="vm-sched-keep"
            class="tz-select-input"
            min="1"
            max="90"
            value="${String(state.keep || 7)}"
          />
        </div>
        <label class="pg-choice">
          <input type="checkbox" id="vm-sched-quiesce" ${state.quiesce !== false ? 'checked' : ''} />
          <span>${t('vsched.quiesce', "Pause the machine's disk writes while a snapshot is taken (needs the QEMU guest agent in it)")}</span>
        </label>
        <div class="drive-guide-actions">
          <button type="button" class="btn-pill-toggle is-small is-primary" id="btn-vm-sched-save">
            ${t('vsched.save', 'Save schedule')}
          </button>
        </div>
      </div>
    </details>`;

    const saveBtn = /** @type {HTMLButtonElement | null} */ (mount.querySelector('#btn-vm-sched-save'));
    saveBtn?.addEventListener('click', async () => {
      const enabled = Boolean(
        /** @type {HTMLInputElement | null} */ (mount.querySelector('#vm-sched-enabled'))?.checked
      );
      const cadence = String(
        /** @type {HTMLSelectElement | null} */ (mount.querySelector('#vm-sched-cadence'))?.value || 'daily'
      );
      const keepRaw = Number(
        /** @type {HTMLInputElement | null} */ (mount.querySelector('#vm-sched-keep'))?.value || 7
      );
      const keep = Math.max(1, Math.min(90, Number.isFinite(keepRaw) ? keepRaw : 7));
      const quiesce = Boolean(
        /** @type {HTMLInputElement | null} */ (mount.querySelector('#vm-sched-quiesce'))?.checked
      );
      saveBtn.disabled = true;
      try {
        const saved = await api.put(`/api/vms/${encodeURIComponent(vmId)}/snapshot-schedule`, {
          enabled,
          cadence,
          keep,
          quiesce,
        });
        if (saved && typeof saved === 'object') state = { ...state, ...saved };
        showToast(t('vsched.saved', 'VM snapshot schedule saved.'), 'success');
        render();
      } catch (err) {
        showToast(err instanceof Error ? err.message : String(err), 'error');
        saveBtn.disabled = false;
      }
    });
  };

  render();
  return state;
}
