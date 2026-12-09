// Small helpers the VM window and its dialogs share.
// Part of vm-manager.js, split out by ARC-5.

import { escapeHtml } from '../../utils.js';
import { t } from '../../i18n.js';
import { vmState } from './state.js';

export // vTPM needs the swtpm emulator on the host; warn instead of promising Windows 11 support.
function vtpmBadgeHtml() {
  if (vmState.telemetry?.kvm?.vtpm_available === false) {
    return `<span class="vm-tpm-badge unavailable" title="${escapeHtml(t('vm.tpm_unavailable_hint', 'Install the swtpm package on the host (or update the container image) to use vTPM.'))}" data-i18n-title="vm.tpm_unavailable_hint" style="font-size: var(--kb-fs-xs); padding: 2px 6px; border-radius: 4px; background: color-mix(in srgb, var(--kb-text-warn) 15%, transparent); color: var(--kb-text-warn); border: 1px solid color-mix(in srgb, var(--kb-text-warn) 30%, transparent);">⚠️ ${escapeHtml(t('vm.tpm_unavailable', 'swtpm not installed'))}</span>`;
  }
  return `<span class="vm-tpm-badge" style="font-size: var(--kb-fs-xs); padding: 2px 6px; border-radius: 4px; background: color-mix(in srgb, var(--kb-text-accent) 15%, transparent); color: var(--kb-text-accent); border: 1px solid color-mix(in srgb, var(--kb-text-accent) 30%, transparent);">🛡️ ${escapeHtml(t('vm.tpm_available', 'Security chip (vTPM) available'))}</span>`;
}
