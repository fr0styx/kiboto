import '../styles/27-chassis-twin.css';
import '../styles/29-storage-pools-remote.css';
import { escapeHtml, trapFocus, copyTextToClipboard, reconcileKeyedTable } from '../utils.js';
import { poolName, shareComment, accessWords } from './pool-names.js';
import { isNvmeDrive, tempLevel } from './temp-rule.js';
import { showReadError } from './refresh-say.js';
import { locateSaid } from './locate-text.js';
import { api } from '../api.js';
import { applyTranslations, loadTexts, t } from '../i18n.js';
import { KibotoEventBus } from '../event-bus.js';
import { announceA11y } from '../a11y.js';
import { showToast, showConfirmToast, showDangerConfirm, showPromptToast } from '../toast.js';
import '../state.js';
import { makeDraggable } from './dock.js';

import { formatBytes as formatSize, formatDate, formatFixed } from '../format.js';
import { emptyStateHtml } from './empty-state.js';
import { setIconLabel } from '../ui/primitives.js';
import { installSftpSettings, portLine } from './sftp-settings.js';
import { addLateIcons } from '../icons/late-icons.js';
import { wireLayout } from './pool-layout.js';
import { wireMixedPath } from './pool-mixed.js';
import { savingsHtml } from './pool-savings.js';
import {
  encryptChoice,
  encryptedShareRow,
  noNfsWhy,
  onEncryptedButton,
  openFolderKeyDialog,
  refreshEncryptedRow,
  wireEncryptChoice,
} from './encrypted-share.js';

await loadTexts('chassis');

addLateIcons(); // the NVMe icon is not in the first load (budgetmv)
const _disksChangedUnsubs = new WeakMap();

// An icon next to translated words: screen readers skip it and the words stay plain (UX-35)
const ico = (e) => `<span aria-hidden="true">${e}</span>`;

const NOTE_TONES = {
  info: [
    'var(--role-info-soft, rgba(111, 156, 245, 0.12))',
    'rgba(111, 156, 245, 0.3)',
    'var(--role-info-text, #8db1ff)',
  ],
  busy: [
    'var(--role-primary-soft, rgba(51, 205, 184, 0.15))',
    'rgba(51, 205, 184, 0.3)',
    'var(--role-primary-text, #4fd8c4)',
  ],
  ok: [
    'var(--role-success-soft, rgba(34, 197, 94, 0.18))',
    'rgba(34, 197, 94, 0.4)',
    'var(--role-success-text, #4ade80)',
  ],
  error: [
    'var(--role-danger-soft, rgba(239, 68, 68, 0.15))',
    'rgba(239, 68, 68, 0.3)',
    'var(--role-danger-text, #f87171)',
  ],
};

function hiddenIcon(icon) {
  const s = document.createElement('span');
  s.setAttribute('aria-hidden', 'true');
  s.textContent = icon;
  return s;
}

/** A coloured status line: an icon screen readers skip, a bold lead, then the rest (NUX-20). */
function showNote(el, tone, icon, lead, rest = '') {
  if (!el) return;
  const [background, border, color] = NOTE_TONES[tone];
  Object.assign(el.style, { display: 'block', background, border: `1px solid ${border}`, color });
  const nodes = [hiddenIcon(icon), ' '];
  if (lead) nodes.push(Object.assign(document.createElement('strong'), { textContent: lead }), ' ');
  if (rest) nodes.push(rest);
  el.replaceChildren(...nodes);
}

/** A button's label: the icon hidden from screen readers, then the words. */
function setLabel(btn, icon, text) {
  if (!btn) return;
  const s = document.createElement('span');
  s.append(hiddenIcon(icon), ` ${text}`);
  btn.replaceChildren(s);
}

/** One line of text in a list area, as a node rather than markup. */
function noteIn(el, text, css) {
  const d = document.createElement('div');
  d.style.cssText = css;
  d.textContent = text;
  el.replaceChildren(d);
}
/**
 * Kiboto Physical Chassis Twin & Storage Topology Visualizer
 * - Parametric SVG chassis twin (Compact Dual, Desktop Tower, Enterprise Rackmount)
 * - Multi-zone thermal heatmaps (<35C cool, 35-45C green, 46-52C yellow, >=53C red)
 * - Quad-action Locate Drive / Blink Bay strobe
 * - Platter Standby / Spindown Twin with calm breathe glow
 * - M.2 Motherboard Twin with PCIe lanes & endurance meters
 * - Zero-bloat S.M.A.R.T. Velocity SVG Sparklines (7d & 30d)
 * - Storage Pool / Array Topology Tree with live IOPS & throughput
 * - Persistent User Bay Slot Mapping Modal
 */

/**
 * "Find this drive": asks the server to blink a light that belongs to this drive, and speaks
 * after the answer. It names the light that moves, or says that none could be blinked.
 */
export async function triggerLocateDisk(devName, targetElement = null) {
  if (!devName) return;
  let said;
  try {
    said = locateSaid(await api.post('/api/disk/locate', { dev: devName, duration: 5 }), devName);
  } catch (err) {
    said = locateSaid({ success: false, error: err?.detail || err?.message || '' }, devName);
  }
  if (said.blinking && targetElement) {
    targetElement.classList.add('strobe-active');
    setTimeout(() => {
      targetElement.classList.remove('strobe-active');
    }, 5200);
  }
  announceA11y(said.text);
  showToast(said.text, said.tone);
}

/** The drive a partition is on (sdg1 → sdg, nvme0n1p2 → nvme0n1): Drive health knows drives. */
export function diskOf(dev) {
  const d = String(dev || '');
  return /^nvme\d+n\d+p\d+$/.test(d)
    ? d.replace(/p\d+$/, '')
    : /^[a-z]+d[a-z]+\d+$/.test(d)
      ? d.replace(/\d+$/, '')
      : d;
}

/** Opens Drive health on a drive (D4: where it is looked after, lit up and its live reading and
 *  wear are; Storage keeps the bays, the pools and the tools for experts). Nothing is read here. */
export function openHealthOf(dev) {
  if (dev) KibotoEventBus.emit('modal:smart:open', dev);
}

/** "Open Drive health", a link from a bay or a slot to its drive's page there. */
function healthLinkHtml(dev, place, extra = '') {
  // the name starts with what the button shows, then says which bay (axe: label-content-name-mismatch)
  const label = `${t('setx.t_drives_act', 'Open Drive health')} (${place})`;
  return `<button type="button" class="${extra}bay-locate-btn" data-dev="${escapeHtml(dev)}" aria-label="${escapeHtml(label)}">
              <span>${escapeHtml(t('setx.t_drives_act', 'Open Drive health'))}</span>
            </button>`;
}

/**
 * Computes color and status token for thermal heatmap
 */
/** One word for a drive's health (SET-22 Storage 1): Asleep, Healthy, Failing, Needs a look. */
/** A drive's stored Drive Health verdict as Drive Health words it, with its look; null without one. */
/** A file system's own spelling: Btrfs, ZFS, ext4, XFS (not all caps, not all lower). */
function fsName(fs) {
  const v = String(fs || '').toLowerCase();
  return (
    {
      btrfs: 'Btrfs',
      zfs: 'ZFS',
      xfs: 'XFS',
      ext4: 'ext4',
      ext3: 'ext3',
      mdadm: 'mdadm',
      ntfs: 'NTFS',
      exfat: 'exFAT',
      vfat: 'FAT32',
    }[v] || String(fs || '')
  );
}

export function verdictWord(d) {
  if (!d || !d.verdict || !d.verdict_label_key) return null;
  const fallback =
    { now: 'Needs attention now', soon: 'Needs attention', watch: 'Keep an eye on it', ok: 'Healthy' }[d.verdict] || '';
  const look = { now: 'bad', soon: 'warn', watch: 'warn', ok: 'ok' }[d.verdict] || 'muted';
  return { word: t(`dh.label.${d.verdict_label_key}`, fallback), look };
}

export function healthWord(health, standby = false, readable = true) {
  if (standby) return t('chassis.asleep', 'Asleep');
  // the server marks a drive that didn't answer (drivewords-1): its stored "warn" is not a finding
  if (!readable) return t('chassis.h_unread', "Can't read");
  const h = String(health || '').toLowerCase();
  if (!h || ['ok', 'passed', 'healthy', 'good'].includes(h)) return t('chassis.h_healthy', 'Healthy');
  if (['failed', 'failing', 'critical', 'bad'].includes(h)) return t('chassis.h_failing', 'Failing');
  if (['warning', 'warn', 'attention', 'degraded'].includes(h)) return t('chassis.h_look', 'Needs a look');
  return String(health);
}

/** A pool's state in words. */
export function poolStatusWord(status) {
  const s = String(status || 'HEALTHY').toUpperCase();
  if (s === 'HEALTHY' || s === 'ONLINE' || s === 'OK') return t('chassis.pool_healthy', 'Healthy');
  if (s === 'SYNCING') return t('chassis.pool_syncing', 'Rebuilding protection');
  if (s === 'DEGRADED') return t('chassis.pool_degraded', 'Needs attention');
  if (s === 'MISSING') return t('chassis.pool_missing', 'Not found');
  return String(status);
}

/** What a drive does in a pool. */
export function roleWord(role) {
  const r = String(role || 'data').toLowerCase();
  if (r === 'data') return t('chassis.role_data', 'Data');
  if (r === 'parity') return t('chassis.role_parity', 'Parity');
  if (r === 'cache') return t('chassis.role_cache', 'Cache');
  return String(role).toUpperCase();
}

export function getThermalLevel(tempC, isStandby = false, isNvme = false) {
  if (isStandby || tempC == null) {
    return {
      cls: 'standby',
      color: 'var(--muted, #6c8084)',
      glow: 'rgba(108, 128, 132, 0.3)',
      text: isStandby ? t('chassis.standby', 'Asleep') : t('chassis.unknown', 'Not known'),
      toString() {
        return this.cls;
      },
    };
  }
  // one rule for every place that colours a temperature (temp-rule.js): it was 46 and 53 °C here
  const level = tempLevel(tempC, isNvme);
  if (level === 'hot') {
    return {
      cls: 'crit',
      color: 'var(--crit, #f0553b)',
      glow: 'rgba(240, 85, 59, 0.45)',
      text: `${tempC}°C`,
      toString() {
        return this.cls;
      },
    };
  }
  if (level === 'warm') {
    return {
      cls: 'warn',
      color: 'var(--warn, #f5b731)',
      glow: 'rgba(245, 183, 49, 0.45)',
      text: `${tempC}°C`,
      toString() {
        return this.cls;
      },
    };
  }
  if (tempC >= 35) {
    return {
      cls: 'ok',
      color: 'var(--ok, #3bf58b)',
      glow: 'rgba(59, 245, 139, 0.35)',
      text: `${tempC}°C`,
      toString() {
        return this.cls;
      },
    };
  }
  return {
    cls: 'cool',
    color: 'var(--brand, #4fd8c4)',
    glow: 'rgba(79, 216, 196, 0.35)',
    text: `${tempC}°C`,
    toString() {
      return this.cls;
    },
  };
}

/**
 * Renders parametric SVG / interactive Chassis Twin
 */
export function renderChassisTwin(container, disks = [], options = {}) {
  if (!container) return;

  const cfg = options.chassisConfig || null;
  const isBayConfig = Boolean(cfg && Array.isArray(cfg.bays));

  let profile = 'tower_desktop';
  let totalBays = 4;
  let chassisModel;
  let bays = [];
  let nvmes;
  let availableDrives = [];

  if (isBayConfig) {
    profile = cfg.profile || 'auto';
    totalBays = cfg.total_bays || (cfg.bays ? cfg.bays.length : 4);
    // for a machine it does not know the server sends general words, in English
    chassisModel =
      (cfg.chassis_known !== false && cfg.chassis_model) || t('sysu.chassis_diy', 'Your own PC (no known model)');
    bays = cfg.bays || [];
    nvmes = (cfg.nvme_slots || []).map((s) => s.disk).filter(Boolean);
    availableDrives = cfg.available_drives || [];
  } else {
    // disks is raw array of disks for backward compatibility
    const hdds = disks.filter((d) => !String(d.dev || d.name).startsWith('nvme'));
    nvmes = disks.filter((d) => String(d.dev || d.name).startsWith('nvme'));
    totalBays = Math.max(options.minBays || 4, hdds.length);
    if (totalBays <= 2) profile = 'compact_dual';
    else if (totalBays <= 6) profile = 'tower_desktop';
    else profile = 'rackmount_backplane';

    chassisModel = options.model || t('sysu.chassis_diy', 'Your own PC (no known model)');
    bays = [];
    for (let i = 0; i < totalBays; i++) {
      const d = hdds[i];
      bays.push({
        slot_index: i + 1,
        is_populated: Boolean(d),
        custom_label: null,
        disk: d
          ? {
              dev: d.name || d.dev || `sd${String.fromCharCode(97 + i)}`,
              model: d.model,
              serial: d.serial,
              size_formatted: d.size_formatted || d.size,
              transport: d.transport || 'sata',
              controller_driver: d.controller_driver,
              temp: d.temp,
              health: d.health,
              standby: Boolean(d.standby || d.health === 'standby'),
            }
          : null,
      });
    }
  }

  // Determine grid CSS layout
  let gridClass;
  if (profile === 'compact_dual') {
    gridClass = 'mode-compact-dual dual-cols';
  } else if (profile === 'tower_desktop') {
    gridClass = `mode-tower ${totalBays > 4 ? 'tri-cols' : 'dual-cols'}`;
  } else if (profile === 'rackmount_backplane') {
    gridClass = `mode-rackmount ${totalBays > 12 ? 'octa-cols' : totalBays > 6 ? 'quad-cols' : 'tri-cols'}`;
  } else {
    gridClass = `mode-custom ${totalBays > 6 ? 'quad-cols' : totalBays > 4 ? 'tri-cols' : 'dual-cols'}`;
  }

  let baysHtml = '';
  bays.forEach((bay) => {
    const slotNum = bay.slot_index;
    const isPopulated = bay.is_populated && bay.disk;
    const customLabel = bay.custom_label
      ? `<span class="bay-custom-label" title="${escapeHtml(bay.custom_label)}">${escapeHtml(bay.custom_label)}</span>`
      : '';

    if (!isPopulated) {
      baysHtml += `
        <div class="chassis-bay-slot empty" data-bay="${slotNum}" role="region" aria-label="${t('chassis.bay_empty_aria', 'Bay {n}, empty', { n: slotNum })}">
          <div class="bay-header">
            <div class="cv-row">
              <span class="bay-num">${t('chassis.bay_n', 'Bay {n}', { n: slotNum })}</span>
              ${customLabel}
            </div>
            <span class="bay-status-badge empty">${t('chassis.empty', 'Empty')}</span>
          </div>
          <div class="bay-tray-handle">
            <div class="bay-led-lens off"></div>
            <div class="bay-drive-info">
              <span class="bay-drive-model cv-x">${t('chassis.empty', 'Empty')}</span>
              <span class="bay-drive-dev cv-x-2">${t('chassis.slot_available', 'No drive in bay {n}', { n: slotNum })}</span>
              <span class="bay-sub-badge cv-x-3">${t('chassis.standby_ready', 'Ready for a drive')}</span>
            </div>
          </div>
          <div class="bay-footer">
            <button type="button" class="bay-guide-btn" data-guide="add" data-bay="${slotNum}">${escapeHtml(t('dg.title_add', 'Add a drive here'))}</button>
            <span class="bay-health-tag cv-x-4">${t('chassis.empty', 'Empty')}</span>
          </div>
        </div>
      `;
    } else {
      const d = bay.disk;
      const devName = d.dev || d.name || `sd${String.fromCharCode(96 + slotNum)}`;
      const isStandby = Boolean(d.standby || d.health === 'standby');
      const thermal = getThermalLevel(d.temp, isStandby, isNvmeDrive(d));
      const modelStr = d.model ? d.model.slice(0, 14) : devName;
      const sizeStr = d.size_formatted || d.size || '';
      const transportStr = d.transport ? d.transport.toUpperCase() : 'SATA';
      const driverStr = d.controller_driver ? ` • ${d.controller_driver}` : '';

      baysHtml += `
        <div class="chassis-bay-slot populated ${thermal.cls}" data-bay="${slotNum}" data-dev="${devName}" role="group" aria-label="${escapeHtml(t('chassis.bay_aria', 'Bay {n}: {model}, {state}', { n: slotNum, model: modelStr, state: thermal.text }))}">
          <div class="bay-header">
            <div class="cv-row">
              <span class="bay-num">${t('chassis.bay_n', 'Bay {n}', { n: slotNum })}</span>
              ${customLabel}
              ${bay.mapped === false ? `<span class="bay-guess-note" title="${escapeHtml(t('chassis.guess_hint', 'Kiboto put this drive here by guess. Check it in "Which drive is in which bay".'))}" data-i18n-title="chassis.guess_hint">${escapeHtml(t('chassis.guess', 'Guessed'))}</span>` : ''}
            </div>
            <span class="bay-temp-pill" style="color: ${thermal.color}; border-color: ${thermal.color};">${thermal.text}</span>
          </div>
          <button type="button" class="bay-tray-handle bay-open-btn" title="${escapeHtml(t('chassis.open_health', 'Open Drive Health for this drive'))}" data-i18n-title="chassis.open_health">
            <div class="bay-led-lens ${isStandby ? 'standby-pulse' : 'online'}"></div>
            <div class="bay-drive-info">
              <span class="bay-drive-model" title="${escapeHtml(d.model || devName)}">${escapeHtml(modelStr)}</span>
              <span class="bay-drive-dev">/dev/${devName} ${sizeStr ? '• ' + sizeStr : ''}</span>
              <span class="bay-sub-badge">${transportStr}${driverStr}</span>
            </div>
          </button>
          <div class="bay-footer">
            ${healthLinkHtml(devName, t('chassis.bay_n', 'Bay {n}', { n: slotNum }))}
            ${(() => {
              const v = verdictWord(d); // Drive Health's stored verdict, read from memory (SET-22)
              return v
                ? `<span class="bay-health-tag is-verdict is-${v.look}">${escapeHtml(v.word)}</span>`
                : `<span class="bay-health-tag ${thermal.cls}">${escapeHtml(healthWord(d.health, isStandby, d.readable !== false))}</span>`;
            })()}
            ${d.verdict === 'now' || d.verdict === 'soon' ? `<button type="button" class="bay-guide-btn" data-guide="replace" data-bay="${slotNum}">${escapeHtml(t('dg.title_replace', 'Replace this drive'))}</button>` : ''}
            ${cfg?.managed && d.hot_swap && !d.in_pool && /^sd[a-z]+$/.test(devName) && d.role !== 'os' ? `<button type="button" class="bay-guide-btn bay-detach-btn" data-detach-dev="${escapeHtml(devName)}" data-detach-serial="${escapeHtml(d.serial || '')}">${escapeHtml(t('chassis.safe_remove', 'Safe remove'))}</button>` : ''}
          </div>
        </div>
      `;
    }
  });

  let m2Html = '';
  if (nvmes.length > 0) {
    m2Html = `
      <div class="m2-motherboard-twin">
        <div class="m2-twin-header">
          <svg viewBox="0 0 24 24" width="14" height="14"><use href="#i-nvme"/></svg>
          <span>${escapeHtml(t('storage.m2_on_board', 'M.2 drives on the mainboard'))}</span>
        </div>
        <div class="m2-slots-grid">
    `;
    nvmes.forEach((nv, idx) => {
      const devName = nv.name || nv.dev || `nvme${idx}n1`;
      const isStandby = Boolean(nv.standby);
      const thermal = getThermalLevel(nv.temp, isStandby, true);
      m2Html += `
        <div class="m2-slot-card ${thermal.cls}" data-dev="${devName}" role="group" aria-label="${escapeHtml(t('chassis.m2_slot', 'M.2 slot {n}', { n: idx + 1 }))}">
          <button type="button" class="m2-open-btn bay-open-btn" title="${escapeHtml(t('chassis.open_health', 'Open Drive Health for this drive'))}" data-i18n-title="chassis.open_health">
          <div class="m2-header">
            <span class="m2-name">${t('chassis.m2_slot', 'M.2 slot {n}', { n: idx + 1 })} • /dev/${devName}</span>
            <span class="m2-temp" style="color:${thermal.color};">${thermal.text}</span>
          </div>
          <div class="m2-body">
            <span class="m2-model">${escapeHtml(nv.model || 'PCIe NVMe SSD')}</span>
          </div>
          </button>
          ${healthLinkHtml(devName, t('chassis.m2_slot', 'M.2 slot {n}', { n: idx + 1 }), 'm2-locate-btn ')}
        </div>
      `;
    });
    m2Html += `</div></div>`;
  }

  container.innerHTML = `
    <div class="chassis-twin-view">
      <div class="chassis-enclosure-faceplate">
        <div class="chassis-top-bar">
          <div class="chassis-screw-head"></div>
          <div class="chassis-brand-mark">${escapeHtml(chassisModel)}</div>
          <div class="chassis-top-actions">
            ${
              cfg?.managed
                ? `<button type="button" class="chassis-config-btn" id="chassis-rescan-drives-btn" title="${escapeHtml(t('chassis.rescan_hint', 'Scan SATA and SAS bays for newly inserted drives'))}" data-i18n-title="chassis.rescan_hint">
              <span>${escapeHtml(t('chassis.rescan_drives', 'Scan for drives'))}</span>
            </button>`
                : ''
            }
            <button class="chassis-config-btn" id="chassis-open-slots-btn" title="${t('ui.configure_chassis_bays_profile', 'Configure chassis bays & profile')}" data-i18n-title="ui.configure_chassis_bays_profile">
              <svg viewBox="0 0 24 24" width="12" height="12"><path d="M12 15a3 3 0 100-6 3 3 0 000 6z" fill="currentColor"/><path fill-rule="evenodd" d="M1.323 11.447C2.811 6.976 7.028 3.75 12.001 3.75c4.97 0 9.185 3.223 10.675 7.69.12.362.12.752 0 1.113-1.487 4.471-5.705 7.697-10.677 7.697-4.97 0-9.186-3.223-10.675-7.69a1.762 1.762 0 010-1.113zM17.25 12a5.25 5.25 0 11-10.5 0 5.25 5.25 0 0110.5 0z" clip-rule="evenodd" fill="currentColor"/></svg>
              <span>${t('chassis.slots_mapping', 'Which drive is in which bay')}</span>
            </button>
          </div>
          <div class="chassis-honeycomb-vents"></div>
          <div class="chassis-screw-head"></div>
        </div>
        <div class="chassis-bay-grid ${gridClass}">
          ${baysHtml}
        </div>
        ${m2Html}
      </div>
    </div>
  `;

  // Attach event handlers: "Open Drive health" opens it on that drive (its Light up asks first)
  container.querySelectorAll('.bay-locate-btn').forEach((btn) => {
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      openHealthOf(/** @type {HTMLElement} */ (btn).dataset.dev);
    });
  });

  // the drive replacement guide (audit A11): loaded on demand
  container.querySelectorAll('[data-guide]').forEach((btn) => {
    btn.addEventListener('click', async (e) => {
      e.stopPropagation();
      const slotNum = Number(/** @type {HTMLElement} */ (btn).dataset.bay);
      const bay = bays.find((b) => Number(b.slot_index) === slotNum) || {};
      const platform = await api
        .get('/api/storage/platform')
        .then((r) => r?.platform || '')
        .catch(() => '');
      const { openDriveGuide } = await import('./drive-guide.js');
      openDriveGuide({
        kind: /** @type {HTMLElement} */ (btn).dataset.guide,
        platform,
        drive: bay.disk || {},
        place: t('chassis.bay_n', 'Bay {n}', { n: slotNum }),
      });
    });
  });

  container.querySelectorAll('.bay-detach-btn').forEach((btn) => {
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      const el = /** @type {HTMLButtonElement} */ (btn);
      const dev = el.dataset.detachDev || '';
      const serial = el.dataset.detachSerial || '';
      if (!dev || !serial) return;
      showDangerConfirm(
        t('chassis.safe_remove_title', 'Safe remove drive'),
        t('chassis.safe_remove_msg', 'Spin down and detach /dev/{dev} so it can be pulled safely?', { dev }),
        async () => {
          el.disabled = true;
          try {
            await api.post(`/api/storage/disks/${encodeURIComponent(dev)}/detach`, { serial }, { confirmed: true });
            showToast(t('chassis.safe_remove_done', 'Drive /dev/{dev} detached — safe to pull.', { dev }), 'success');
            fetchAndRenderChassisTwin(container, options);
          } catch (err) {
            el.disabled = false;
            showToast(err instanceof Error ? err.message : String(err), 'error');
          }
        }
      );
    });
  });

  const rescanBtn = /** @type {HTMLButtonElement | null} */ (container.querySelector('#chassis-rescan-drives-btn'));
  if (rescanBtn) {
    rescanBtn.addEventListener('click', async (e) => {
      e.stopPropagation();
      rescanBtn.disabled = true;
      try {
        const res = await api.post('/api/storage/disks/rescan', {});
        const added = Array.isArray(res?.added) ? res.added : [];
        showToast(
          added.length
            ? t('chassis.rescan_found', 'Found new drive(s): {devs}.', { devs: added.join(', ') })
            : t('chassis.rescan_none', 'Scan complete. No new drives found.'),
          'success'
        );
        await fetchAndRenderChassisTwin(container, options);
      } catch (err) {
        showToast(err instanceof Error ? err.message : String(err), 'error');
      } finally {
        rescanBtn.disabled = false;
      }
    });
  }

  const prevUnsub = _disksChangedUnsubs.get(container);
  if (prevUnsub) prevUnsub();
  const unsub = KibotoEventBus.on('disks:changed', () => {
    if (!container.isConnected) {
      unsub?.();
      _disksChangedUnsubs.delete(container);
      return;
    }
    void fetchAndRenderChassisTwin(container, options);
  });
  _disksChangedUnsubs.set(container, unsub);

  container.querySelectorAll('.chassis-bay-slot.populated, .m2-slot-card').forEach((slot) => {
    slot.addEventListener('click', (e) => {
      if (e.target.closest('.bay-locate-btn, [data-guide], .bay-detach-btn')) return;
      const dev = slot.dataset.dev;
      if (!dev) return;
      // Drive Health shows a sleeping drive from its last reading and never wakes it on open
      KibotoEventBus.emit('modal:smart:open', dev);
    });
  });

  const slotsBtn = container.querySelector('#chassis-open-slots-btn');
  if (slotsBtn) {
    slotsBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      const activeCfg = cfg || {
        profile,
        total_bays: totalBays,
        bays,
        available_drives: availableDrives,
      };
      openChassisConfigModal(activeCfg, () => {
        fetchAndRenderChassisTwin(container, options);
      });
    });
  }
}

/**
 * Fetches latest chassis configuration and renders the twin
 */
export async function fetchAndRenderChassisTwin(container, options = {}) {
  if (!container) return;
  try {
    const res = await api.request('/api/chassis/config');
    if (res.ok) {
      const config = await res.json();
      renderChassisTwin(container, config.bays || [], { ...options, chassisConfig: config });
      return config;
    }
  } catch (err) {
    console.warn('[ChassisVisualizer] Failed to load chassis config:', err);
  }

  // No picture drawn from guesses: it showed a layout named after the number of drives (SET-09)
  showReadError(container, t('chassis.bays_failed', 'The drive bays could not be read.'), () =>
    fetchAndRenderChassisTwin(container, options)
  );
  return false;
}

/**
 * Modal to configure physical chassis profile, bay counts, and slot assignments
 */
export function openChassisConfigModal(currentConfig = {}, onSaved = null) {
  let modalOverlay = document.getElementById('chassis-config-modal-overlay');
  if (!modalOverlay) {
    modalOverlay = document.createElement('div');
    modalOverlay.id = 'chassis-config-modal-overlay';
    modalOverlay.className = 'smart-modal-backdrop open';
    modalOverlay.setAttribute('role', 'dialog');
    modalOverlay.setAttribute('aria-modal', 'true');
    document.body.appendChild(modalOverlay);
  }

  modalOverlay.style.display = 'flex';
  modalOverlay.classList.remove('window-minimized');
  modalOverlay.classList.add('open');

  const profile = currentConfig.profile || 'auto';
  let totalBays = currentConfig.total_bays || (currentConfig.bays ? currentConfig.bays.length : 4);
  const availableDrives = currentConfig.available_drives || [];
  const currentBays = currentConfig.bays || [];

  modalOverlay.innerHTML = `
    <div class="smart-modal-window chassis-slots-modal cv-col">
      <div class="smart-modal-header cv-row-2">
        <div class="smart-modal-title cv-row-3">
          <svg viewBox="0 0 24 24" width="16" height="16"><path d="M12 15a3 3 0 100-6 3 3 0 000 6z" fill="currentColor"/></svg>
          <span>${t('chassis.config_title', 'Which drive is in which bay')}</span>
        </div>
        <button class="win-btn close-btn" id="chassis-config-close" title="${t('diagnostics.close_btn', 'Close')}" data-i18n-title="diagnostics.close_btn" aria-label="${t('diagnostics.close_btn', 'Close')}" data-i18n-aria-label="diagnostics.close_btn"></button>
      </div>
      <div class="smart-modal-body cv-col-2">
        <div class="cv-grid">
          <div>
            <label class="cv-xs-bold-muted" for="chassis-profile-select">${t('chassis.profile', 'Kind of case')}</label>
            <select id="chassis-profile-select" class="tz-select-input cv-xs-strong-box">
              <option value="auto" ${profile === 'auto' ? 'selected' : ''}>${t('chassis.profile_auto', 'Automatic (detect)')}</option>
              <option value="compact_dual" ${profile === 'compact_dual' ? 'selected' : ''}>${t('chassis.profile_compact', 'Compact (1–2 bays)')}</option>
              <option value="tower_desktop" ${profile === 'tower_desktop' ? 'selected' : ''}>${t('chassis.profile_tower', 'Desktop tower (3–6 bays)')}</option>
              <option value="rackmount_backplane" ${profile === 'rackmount_backplane' ? 'selected' : ''}>${t('chassis.profile_rack', 'Rackmount (8–24 bays)')}</option>
              <option value="custom" ${profile === 'custom' ? 'selected' : ''}>${t('chassis.profile_custom', 'Custom enclosure')}</option>
            </select>
          </div>
          <div>
            <label class="cv-xs-bold-muted" for="chassis-total-bays-input">${t('chassis.total_bays', 'Number of bays')}</label>
            <input class="cv-xs-strong-box" type="number" id="chassis-total-bays-input" min="1" max="48" value="${totalBays}">
          </div>
        </div>

        <div>
          <div class="cv-row-4">
            <label class="cv-xs-bold-muted-2">${t('chassis.allocation', "Each bay's drive and label")}</label>
            <button id="chassis-auto-assign-btn" class="btn-pill-toggle">${ico('⚡')} ${t('chassis.auto_assign', 'Auto-assign in order')}</button>
          </div>
          <div class="cv-box">
            <table class="copy-history-table chassis-slots-table cv-size">
              <thead>
                <tr>
                  <th class="cv-size-2">${t('chassis.col_slot', 'Slot')}</th>
                  <th>${t('chassis.col_drive', 'Assigned physical drive')}</th>
                  <th class="cv-size-3">${t('chassis.col_label', 'Custom label')}</th>
                </tr>
              </thead>
              <tbody id="chassis-slots-tbody">
              </tbody>
            </table>
          </div>
        </div>
      </div>
      <div class="smart-modal-footer cv-row-box">
        <button id="chassis-config-cancel-btn" class="btn-pill-toggle">${t('common.cancel', 'Cancel')}</button>
        <button id="chassis-config-save-btn" class="btn-save-preset cv-x-5">${t('chassis.save_mapping', 'Save bay mapping')}</button>
      </div>
    </div>
  `;

  const tbody = modalOverlay.querySelector('#chassis-slots-tbody');
  const baysInput = /** @type {HTMLInputElement} */ (modalOverlay.querySelector('#chassis-total-bays-input'));
  const profileSelect = /** @type {HTMLSelectElement} */ (modalOverlay.querySelector('#chassis-profile-select'));

  function renderRows(count, mappings = []) {
    let rowsHtml = '';
    for (let slot = 1; slot <= count; slot++) {
      const existing = mappings.find((m) => m.slot_index === slot) || currentBays.find((b) => b.slot_index === slot);
      const currentCid = existing?.canonical_id || existing?.disk?.canonical_id || existing?.disk?.dev || '';
      const currentLabel = existing?.custom_label || '';

      let optionsHtml = `<option value="">${t('chassis.empty_tray', '— Empty tray —')}</option>`;
      availableDrives.forEach((d) => {
        const isSel = d.canonical_id === currentCid || d.dev === currentCid || d.serial === currentCid;
        const text = `${d.dev} • ${d.model || 'Drive'} (${d.size_formatted || ''}) [${d.serial || ''}]`;
        optionsHtml += `<option value="${escapeHtml(d.canonical_id)}" ${isSel ? 'selected' : ''}>${escapeHtml(text)}</option>`;
      });

      rowsHtml += `
        <tr data-slot="${slot}">
          <td style="font-weight:700; color:var(--lt-ink-brand, var(--accent-cyan, #33cdb8));">${t('chassis.bay_n', 'Bay {n}', { n: slot })}</td>
          <td>
            <select class="slot-drive-select tz-select-input cv-xs-strong-box-2">
              ${optionsHtml}
            </select>
          </td>
          <td>
            <input type="text" class="slot-label-input tz-text-input cv-xs-strong-box-2" maxlength="64" value="${escapeHtml(currentLabel)}" placeholder="${t('ui.e_g_parity_1_pool', 'e.g. Parity 1, Pool A')}">
          </td>
        </tr>
      `;
    }
    tbody.innerHTML = rowsHtml;
  }

  renderRows(totalBays);

  baysInput.addEventListener('change', () => {
    const val = parseInt(baysInput.value, 10);
    if (val >= 1 && val <= 48) {
      totalBays = val;
      renderRows(totalBays);
    }
  });

  const autoAssignBtn = modalOverlay.querySelector('#chassis-auto-assign-btn');
  if (autoAssignBtn) {
    autoAssignBtn.addEventListener('click', () => {
      const autoMappings = availableDrives.slice(0, totalBays).map((d, idx) => ({
        slot_index: idx + 1,
        canonical_id: d.canonical_id,
        custom_label: idx === 0 ? 'Parity / Primary' : `Disk ${idx}`,
      }));
      renderRows(totalBays, autoMappings);
      showToast(t('toast.assigned_detected_drives_sequentially', 'Assigned detected drives sequentially.'), 'info');
    });
  }

  function closeModal() {
    modalOverlay.style.display = 'none';
    modalOverlay.classList.remove('open');
  }

  modalOverlay.querySelector('#chassis-config-close').addEventListener('click', closeModal);
  modalOverlay.querySelector('#chassis-config-cancel-btn').addEventListener('click', closeModal);

  modalOverlay.querySelector('#chassis-config-save-btn').addEventListener('click', async () => {
    const mappings = [];
    tbody.querySelectorAll('tr[data-slot]').forEach((tr) => {
      const slotIdx = parseInt(tr.dataset.slot, 10);
      const select = tr.querySelector('.slot-drive-select');
      const labelInp = tr.querySelector('.slot-label-input');
      const cid = select.value;
      if (cid) {
        mappings.push({
          slot_index: slotIdx,
          canonical_id: cid,
          custom_label: labelInp.value.trim() || null,
        });
      }
    });

    const payload = {
      profile: profileSelect.value,
      total_bays: parseInt(baysInput.value, 10),
      mappings,
    };

    try {
      const res = await api.request('/api/chassis/bay_map', {
        method: 'POST',
        body: payload,
      });
      if (res.ok) {
        showToast(
          t('toast.chassis_bay_mapping_updated_successfully', 'Chassis bay mapping updated successfully.'),
          'success'
        );
        closeModal();
        if (typeof onSaved === 'function') onSaved(payload);
      } else {
        showToast(t('toast.failed_to_save_chassis_bay_mapping', 'Failed to save chassis bay mapping.'), 'error');
      }
    } catch (err) {
      showToast(
        t('toast.error_saving_bay_mapping', 'Error saving bay mapping: {error}', { error: err.message }),
        'error'
      );
    }
  });

  const win = modalOverlay.querySelector('.smart-modal-window');
  trapFocus(win, closeModal);
}

export function formatBytes(bytes) {
  // Disk capacity is labelled the way disk makers do: powers of 1000.
  return formatSize(bytes, { si: true, fixed: true });
}

export function formatNumber(num) {
  if (!num) return '0';
  const n = Number(num);
  if (n >= 1e9) return formatFixed(n / 1e9, 1) + 'B';
  if (n >= 1e6) return formatFixed(n / 1e6, 1) + 'M';
  if (n >= 1e3) return formatFixed(n / 1e3, 1) + 'K';
  return String(n);
}

/**
 * Renders Structured Storage Pools Topology from /api/storage/pools
 */
export function renderStructuredPoolsTopology(container, data) {
  if (!container || !data || !Array.isArray(data.pools)) return;

  const pools = data.pools;
  const isObserver = data.is_observer_mode ?? true;
  const platform = data.platform || '';

  let tree = container.querySelector('.storage-topology-tree');
  if (!tree) {
    container.innerHTML = `
      <div class="storage-topology-tree">
        ${
          isObserver
            ? `
          <div class="topo-observer-banner">
            <span class="observer-icon">ℹ️</span>
            <span>${escapeHtml(t('storage.mode_host_desc', '{platform} manages the storage pools, array and parity checks here. Kiboto shows them and never changes them.', { platform: platformName(platform) }))}</span>
          </div>
        `
            : `
          <div class="topo-observer-banner">
            <span class="observer-icon">⚡</span>
            <span>${escapeHtml(t('storage.mode_kiboto_desc', 'Kiboto manages the storage pools, RAID protection against bit rot, and snapshots on this machine.'))}</span>
          </div>
        `
        }
        <div class="topo-pools-container"></div>
      </div>
    `;
    tree = container.querySelector('.storage-topology-tree');
  }

  bindTopologyTreeEvents(tree, container);

  const poolsContainer = tree.querySelector('.topo-pools-container') || tree;
  reconcileKeyedTable(
    poolsContainer,
    pools,
    (p) => p.id || p.name,
    (p) => {
      const block = document.createElement('div');
      block.className = 'topo-pool-block';
      block.dataset.key = p.id || p.name;
      block.innerHTML = buildPoolBlockInner(p, isObserver, { scrub: data.can_trigger_scrub ?? true });
      return block;
    },
    (block, p) => {
      block.innerHTML = buildPoolBlockInner(p, isObserver, { scrub: data.can_trigger_scrub ?? true });
    }
  );
  // how far a running "Check for errors" is, on its pool's card (not in the first load)
  import('./pool-scrub-progress.js').then((m) => m.refresh(poolsContainer)).catch(() => {});
  if (pools.some((p) => p.compress_savings?.measuring)) measureModule((m) => m.watch(poolsContainer));
}

/** Measure savings on a btrfs pool (later-compression), loaded when it is first needed; it is given the
 *  item's drawing so it imports nothing of this page's. */
function measureModule(use) {
  import('./pool-savings-measure.js').then((m) => use(m.withDrawing(savingsHtml))).catch(() => {});
}

function buildPoolBlockInner(pool, isObserver, can = { scrub: true }) {
  const usedStr = formatBytes(pool.used_bytes);
  const totalStr = formatBytes(pool.total_bytes);
  const freeStr = formatBytes(pool.free_bytes);
  const savesHtml = savingsHtml(pool); // later-compression: what compression saves, Measure savings on btrfs
  const pct = pool.used_pct || 0;
  const barColor = pct > 90 ? 'var(--alert, #ef4444)' : pct > 75 ? 'var(--warn, #f59e0b)' : 'var(--accent, #3bf58b)';

  let statusClass = 'status-healthy';
  const statusLabel = poolStatusWord(pool.status);
  if (pool.status === 'SYNCING') statusClass = 'status-syncing';
  else if (pool.status === 'DEGRADED' || pool.status === 'MISSING') statusClass = 'status-degraded';

  const membersHtml = (pool.members || [])
    .map((m) => {
      const isStandby = m.spundown || m.status === 'STANDBY';
      const tempDisplay = isStandby ? t('chassis.asleep', 'Asleep') : m.temp_c != null ? `${m.temp_c}°C` : '--';
      const tempLevel = isStandby
        ? 'standby'
        : m.temp_c != null
          ? getThermalLevel(m.temp_c, false, isNvmeDrive(m)).cls
          : 'cool';

      return `
      <div class="topo-disk-card role-${m.role || 'data'} ${isStandby ? 'disk-standby' : ''}">
        <div class="topo-disk-top">
          <span class="topo-role-badge role-${m.role || 'data'}">${escapeHtml(roleWord(m.role))}</span>
          <span class="topo-dev-name">/dev/${escapeHtml(m.device || m.name)}</span>
          <span class="topo-temp-badge thermal-${tempLevel}">${tempDisplay}</span>
        </div>
        <div class="topo-disk-sub">
          <span class="topo-disk-size">${formatBytes(m.size_bytes)}</span>
        </div>
        <div class="topo-disk-actions">
          <button type="button" class="btn-locate-topo" data-dev="${escapeHtml(diskOf(m.device || m.name))}" aria-label="${escapeHtml(`${t('setx.t_drives_act', 'Open Drive health')} (/dev/${m.device || m.name})`)}">${escapeHtml(t('setx.t_drives_act', 'Open Drive health'))}</button>
        </div>
      </div>
    `;
    })
    .join('');

  return `
    <div class="topo-pool-header">
      <div class="topo-pool-title-wrap">
        <svg viewBox="0 0 24 24" width="18" height="18" class="pool-icon"><use href="#i-storage"/></svg>
        <div>
          <span class="topo-pool-name">${escapeHtml(poolName(pool.name))}</span>
          <span class="topo-pool-fs">${escapeHtml(fsName(pool.fs_type))}${pool.fs_profile ? ` · ${escapeHtml(String(pool.fs_profile).toLowerCase())}` : ''}</span>
        </div>
      </div>
      <div class="topo-pool-badges">
        ${pool.parity_protected ? '<span class="topo-parity-badge" title="' + t('ui.protected_against_disk_failure', 'Protected against disk failure') + '">' + ico('🛡️') + ' ' + t('chassis.parity_protected', 'Parity protected') + '</span>' : ''}
        <span class="topo-status-pill ${statusClass}">${escapeHtml(statusLabel)}</span>
        ${pool.read_only ? `<span class="topo-status-pill status-syncing">${escapeHtml(t('chassis.pool_read_only', 'Read-only'))}</span>` : ''}
        ${encryptionBadgeHtml(pool)}
      </div>
    </div>

    <div class="topo-pool-usage">
      <div class="topo-usage-labels">
        <span>${t('chassis.used_of', '{used} of {total} used', { used: usedStr, total: totalStr })}</span>
        <span class="topo-free-space">${t('chassis.free', '{size} free', { size: freeStr })}</span>
      </div>
      <div class="topo-usage-track">
        <div class="topo-usage-fill" style="width: ${Math.min(100, Math.max(0, pct))}%; background: ${barColor};"></div>
      </div>
      ${savesHtml}
    </div>

    <div class="topo-members-section">
      <div class="topo-members-label">${t('chassis.pool_members', 'Drives in this pool ({count})', { count: (pool.members || []).length })}</div>
      <div class="topo-members-grid">
        ${membersHtml || `<span class="empty-note">${t('chassis.no_members', 'No assigned member drives')}</span>`}
      </div>
    </div>

    <div class="pool-scrub-progress" data-pool-id="${escapeHtml(pool.id)}" hidden></div>
    <div class="topo-pool-actions cv-row-5">
      ${can.scrub ? `<button class="btn-pool-scrub btn-pill-toggle" data-pool-id="${escapeHtml(pool.id)}" data-pool-name="${escapeHtml(poolName(pool.name) || pool.id)}" title="${t('ui.trigger_filesystem_scrub_or_parity', 'Trigger filesystem scrub or parity check')}" data-i18n-title="ui.trigger_filesystem_scrub_or_parity">${ico('⚡')} ${t('chassis.scrub_pool', 'Check for errors')}</button>` : ''}
      ${!isObserver ? `<button class="btn-pool-rename btn-pill-toggle" data-pool-id="${escapeHtml(pool.id)}" data-pool-name="${escapeHtml(pool.name)}" title="${t('ui.rename_storage_pool', 'Rename storage pool')}" data-i18n-title="ui.rename_storage_pool">${ico('✏️')} ${t('chassis.rename', 'Rename')}</button>` : ''}
      ${pool.read_only ? `<button class="btn-pool-writable btn-pill-toggle" data-pool-id="${escapeHtml(pool.id)}">${escapeHtml(t('chassis.allow_changes', 'Allow changes'))}</button>` : ''}
      ${(!isObserver || pool.fs_type === 'zfs') && pool.id !== 'unraid_array' && pool.id !== 'default_pool' ? `<button class="btn-pool-export btn-pill-toggle" data-pool-id="${escapeHtml(pool.id)}" style="background: rgba(245,158,11,0.15); border-color: rgba(245,158,11,0.3); color: var(--kb-text-warn);" title="${t('ui.safely_flush_dirty_cache_and', 'Safely flush dirty cache and detach pool')}" data-i18n-title="ui.safely_flush_dirty_cache_and">${ico('⏏️')} ${t('chassis.eject', 'Safely eject')}</button>` : ''}
      ${encryptionButtonHtml(pool, isObserver)}
      ${auxVdevsButtonHtml(pool, isObserver)}
      ${zfsArcButtonHtml(pool)}
      ${zfsSettingsButtonHtml(pool)}
      ${zfsDatasetsButtonHtml(pool)}
      ${zfsHistoryButtonHtml(pool)}
      ${zfsFeaturesButtonHtml(pool)}
      ${zfsIostatButtonHtml(pool)}
      ${zfsSnapshotsButtonHtml(pool)}
      ${btrfsMaintButtonHtml(pool)}
      ${btrfsSubvolumesButtonHtml(pool)}
      ${growButtonHtml(pool)}
      ${replaceButtonHtml(pool)}
      ${eraseButtonHtml(pool)}
    </div>
  `;
}

function bindTopologyTreeEvents(tree, container) {
  if (tree._eventsBound) return;
  tree._eventsBound = true;

  tree.addEventListener('click', async (e) => {
    const healthBtn = e.target.closest('.btn-locate-topo');
    if (healthBtn) {
      e.stopPropagation();
      openHealthOf(healthBtn.dataset.dev);
      return;
    }

    const measureBtn = e.target.closest('.btn-pool-measure, .btn-pool-measure-cancel');
    if (measureBtn) {
      e.stopPropagation();
      measureModule((m) => m.onClick(measureBtn));
      return;
    }

    const scrubBtn = e.target.closest('.btn-pool-scrub');
    if (scrubBtn) {
      e.stopPropagation();
      const pid = scrubBtn.dataset.poolId;
      const pool = scrubBtn.dataset.poolName || pid;
      // a check spins the pool's drives up and keeps them busy for hours: it is asked first, and
      // what is said afterwards is what the server answered (SET-06)
      showConfirmToast(
        t('chassis.scrub_q_title', 'Check this pool for errors'),
        t(
          'chassis.scrub_q',
          'Check “{pool}” for errors now? Its drives spin up and stay busy until it is done, which can take hours.',
          { pool }
        ),
        async () => {
          try {
            await api.post('/api/storage/scrub', { pool_id: pid, action: 'start' });
            showToast(t('chassis.scrub_started', 'The check of “{pool}” was started.', { pool }), 'info');
            const root = /** @type {HTMLElement} */ (
              scrubBtn.closest('.topo-pool-block')?.parentElement || document.body
            );
            import('./pool-scrub-progress.js').then((m) => m.watch(root)).catch(() => {});
          } catch (err) {
            showToast(
              t('chassis.scrub_failed', 'The check of “{pool}” was not started: {error}', {
                pool,
                error: err.message || '',
              }),
              'error'
            );
          }
        },
        null,
        { okText: t('chassis.scrub_start', 'Start the check'), destructive: false }
      );
      return;
    }

    const renameBtn = e.target.closest('.btn-pool-rename');
    if (renameBtn) {
      e.stopPropagation();
      const pid = renameBtn.dataset.poolId;
      const pname = renameBtn.dataset.poolName || pid;
      openRenameStoragePoolModal(pid, pname, () => fetchAndRenderStorageTopology(container));
      return;
    }

    const replaceBtn = e.target.closest('.btn-pool-replace');
    if (replaceBtn) {
      e.stopPropagation();
      const { openDriveReplace } = await import('./drive-replace.js');
      openDriveReplace(replaceBtn.dataset.poolId, replaceBtn.dataset.poolName, () =>
        fetchAndRenderStorageTopology(container)
      );
      return;
    }

    const unlockBtn = e.target.closest('.btn-pool-unlock');
    if (unlockBtn) {
      e.stopPropagation();
      const { openUnlockPoolDialog } = await import('./pool-encryption.js');
      openUnlockPoolDialog(
        unlockBtn.dataset.poolId,
        unlockBtn.dataset.poolName,
        { autoUnlock: unlockBtn.dataset.autoUnlock === '1', storeMissing: unlockBtn.dataset.storeMissing === '1' },
        () => fetchAndRenderStorageTopology(container)
      );
      return;
    }

    const encBtn = e.target.closest('.btn-pool-encryption');
    if (encBtn) {
      e.stopPropagation();
      const { openPoolEncryptionDialog } = await import('./pool-encryption.js');
      openPoolEncryptionDialog(
        {
          id: encBtn.dataset.poolId,
          name: encBtn.dataset.poolName,
          auto_unlock: encBtn.dataset.autoUnlock === '1',
          key_rotation_until: Number(encBtn.dataset.keyRotationUntil) || 0,
        },
        () => fetchAndRenderStorageTopology(container)
      );
      return;
    }

    const btrfsBtn = e.target.closest('.btn-pool-btrfs-maint');
    if (btrfsBtn) {
      e.stopPropagation();
      const { openBtrfsMaintenanceDialog } = await import('./pool-btrfs-maintenance.js');
      openBtrfsMaintenanceDialog(btrfsBtn.dataset.poolId, btrfsBtn.dataset.poolName, () =>
        fetchAndRenderStorageTopology(container)
      );
      return;
    }

    const btrfsSubBtn = e.target.closest('.btn-pool-btrfs-subvols');
    if (btrfsSubBtn) {
      e.stopPropagation();
      const { openBtrfsSubvolumesDialog } = await import('./pool-btrfs-subvolumes.js');
      openBtrfsSubvolumesDialog(btrfsSubBtn.dataset.poolId, btrfsSubBtn.dataset.poolName);
      return;
    }

    const zfsSetBtn = e.target.closest('.btn-pool-zfs-settings');
    if (zfsSetBtn) {
      e.stopPropagation();
      const { openZfsSettingsDialog } = await import('./pool-zfs-settings.js');
      openZfsSettingsDialog(zfsSetBtn.dataset.poolId, zfsSetBtn.dataset.poolName, () =>
        fetchAndRenderStorageTopology(container)
      );
      return;
    }

    const zfsDsBtn = e.target.closest('.btn-pool-zfs-datasets');
    if (zfsDsBtn) {
      e.stopPropagation();
      const { openZfsDatasetsDialog } = await import('./pool-zfs-datasets.js');
      openZfsDatasetsDialog(zfsDsBtn.dataset.poolId, zfsDsBtn.dataset.poolName, () =>
        fetchAndRenderStorageTopology(container)
      );
      return;
    }

    const zfsHistBtn = e.target.closest('.btn-pool-zfs-history');
    if (zfsHistBtn) {
      e.stopPropagation();
      const { openZfsHistoryDialog } = await import('./pool-zfs-history.js');
      openZfsHistoryDialog(zfsHistBtn.dataset.poolId, zfsHistBtn.dataset.poolName);
      return;
    }

    const zfsFeatBtn = e.target.closest('.btn-pool-zfs-features');
    if (zfsFeatBtn) {
      e.stopPropagation();
      const { openZfsFeaturesDialog } = await import('./pool-zfs-features.js');
      openZfsFeaturesDialog(zfsFeatBtn.dataset.poolId, zfsFeatBtn.dataset.poolName);
      return;
    }

    const zfsIoBtn = e.target.closest('.btn-pool-zfs-iostat');
    if (zfsIoBtn) {
      e.stopPropagation();
      const { openZfsIostatDialog } = await import('./pool-zfs-iostat.js');
      openZfsIostatDialog(zfsIoBtn.dataset.poolId, zfsIoBtn.dataset.poolName);
      return;
    }

    const zfsSnapBtn = e.target.closest('.btn-pool-zfs-snapshots');
    if (zfsSnapBtn) {
      e.stopPropagation();
      const { openZfsSnapshotsDialog } = await import('./pool-zfs-snapshots.js');
      openZfsSnapshotsDialog(zfsSnapBtn.dataset.poolId, zfsSnapBtn.dataset.poolName, () =>
        fetchAndRenderStorageTopology(container)
      );
      return;
    }

    const arcBtn = e.target.closest('.btn-pool-arc');
    if (arcBtn) {
      e.stopPropagation();
      const { openZfsArcDialog } = await import('./pool-zfs-arc.js');
      openZfsArcDialog();
      return;
    }

    const auxBtn = e.target.closest('.btn-pool-aux');
    if (auxBtn) {
      e.stopPropagation();
      const { openPoolAuxVdevsDialog } = await import('./pool-aux-vdevs.js');
      openPoolAuxVdevsDialog(auxBtn.dataset.poolId, auxBtn.dataset.poolName, () =>
        fetchAndRenderStorageTopology(container)
      );
      return;
    }

    const growBtn = e.target.closest('.btn-pool-grow');
    if (growBtn) {
      e.stopPropagation();
      const { openPoolGrow } = await import('./pool-grow.js');
      openPoolGrow(growBtn.dataset.poolId, growBtn.dataset.poolName, () => fetchAndRenderStorageTopology(container));
      return;
    }

    const eraseBtn = e.target.closest('.btn-pool-erase');
    if (eraseBtn) {
      e.stopPropagation();
      erasePool(eraseBtn.dataset.poolId, () => fetchAndRenderStorageTopology(container));
      return;
    }

    const exportBtn = e.target.closest('.btn-pool-export');
    if (exportBtn) {
      e.stopPropagation();
      const pid = exportBtn.dataset.poolId;
      showConfirmToast(
        t('chassis.eject_pool', 'Safely eject pool'),
        t(
          'chassis.eject_pool_msg',
          'Write everything to the disks and detach pool "{pool}"? Make sure no file copies are running.',
          { pool: pid }
        ),
        async () => {
          try {
            exportBtn.disabled = true;
            setIconLabel(exportBtn, '⏳', t('ui.ejecting', 'Ejecting…'));
            await api.post(`/api/storage/pools/${encodeURIComponent(pid)}/export`, { force: false });
            showToast(
              t('chassis.pool_ejected_unplug', 'Pool "{pool}" was ejected. You can unplug it now.', { pool: pid }),
              'success'
            );
            fetchAndRenderStorageTopology(container);
          } catch (err) {
            if (err.error === 'pool_in_use')
              askToForceEject(pid, err.body?.holders, () => fetchAndRenderStorageTopology(container));
            else showToast(err.message || t('chassis.eject_failed', 'Could not eject the pool'), 'error');
          } finally {
            exportBtn.disabled = false;
            setIconLabel(exportBtn, '⏏️', t('ui.safely_eject', 'Safely eject'));
          }
        },
        null,
        { okText: t('ui.safely_eject', 'Safely eject'), cancelText: t('common.cancel', 'Cancel') }
      );
      return;
    }

    const writableBtn = e.target.closest('.btn-pool-writable');
    if (writableBtn) {
      e.stopPropagation();
      const pid = writableBtn.dataset.poolId;
      showConfirmToast(
        t('chassis.allow_changes_title', 'Allow changes to this pool'),
        t(
          'chassis.allow_changes_msg',
          'Kiboto opened “{pool}” without changing anything on it. Allow changes now? Kiboto can then write files, take snapshots and repair it.',
          { pool: pid }
        ),
        async () => {
          try {
            await api.post(`/api/storage/pools/${encodeURIComponent(pid)}/allow-changes`, {});
            showToast(t('toast.pool_changes_allowed', '“{pid}” can now be changed.', { pid }), 'success');
            fetchAndRenderStorageTopology(container);
          } catch (err) {
            if (err.error === 'mountpoints_outside')
              askToMoveMounts(pid, err.body, () => fetchAndRenderStorageTopology(container));
            else showToast(err.message || t('chassis.allow_changes_failed', 'Could not allow changes'), 'error');
          }
        },
        null,
        { okText: t('chassis.allow_changes', 'Allow changes'), cancelText: t('common.cancel', 'Cancel') }
      );
      return;
    }

    const importBtn = e.target.closest('.btn-import-external-pool');
    if (importBtn) {
      e.stopPropagation();
      await importFoundPool(container, /** @type {HTMLButtonElement} */ (importBtn));
      return;
    }
  });
}

/** One program holding a pool, as the force-eject question names it: "tail (14429)", and why
 * Kiboto can't stop it when it can't. */
export function holderWords(h) {
  const who = `${h.name} (${h.pid})`;
  if (h.why === 'system') return t('chassis.holder_system', '{who}: the system itself', { who });
  if (h.why === 'kernel') return t('chassis.holder_kernel', '{who}: a kernel task', { who });
  if (h.why === 'kiboto') return t('chassis.holder_kiboto', '{who}: Kiboto itself', { who });
  if (h.kind === 'service') return t('chassis.holder_service', '{who}: a Kiboto service, stopped cleanly', { who });
  return who;
}

/**
 * Eject refused while programs hold files on the pool (FORCE-EJECT): the administrator sees each
 * one, name and number, before anything is stopped. Kiboto's own services are stopped cleanly, the
 * others asked to close and ended after 10 seconds, then the pool is ejected. One that may never be
 * stopped (the system, a kernel task, Kiboto itself) means no force is offered.
 */
export function askToForceEject(pid, holders, done = () => {}) {
  const list = (holders || []).map(holderWords);
  if ((holders || []).some((h) => h.kind === 'protected')) {
    showToast(
      t(
        'chassis.eject_cant_force',
        "Kiboto can't stop what holds {pool}, so it stays: {list}. Try again in a moment.",
        {
          pool: pid,
          list: list.join(', '),
        }
      ),
      'error'
    );
    return;
  }
  showDangerConfirm(
    t('chassis.force_eject_title', 'Force eject pool'),
    `${t('chassis.force_eject_list', 'These programs have files open on {pool}:', { pool: pid })}\n${list.join('\n')}\n\n${t(
      'chassis.force_eject_how',
      "Kiboto's own services are stopped cleanly; the other programs are asked to close and ended after 10 seconds. Then the pool is ejected."
    )}`,
    async () => {
      try {
        const pids = (holders || []).map((h) => h.pid);
        await api.post(`/api/storage/pools/${encodeURIComponent(pid)}/export`, { force: true, pids });
        showToast(t('chassis.pool_ejected', 'Pool "{pool}" was ejected.', { pool: pid }), 'success');
        done();
      } catch (e) {
        const still = e.error === 'pool_in_use' ? (e.body?.holders || []).map(holderWords).join(', ') : '';
        showToast(
          still
            ? t('chassis.force_eject_still', 'Still in use, so nothing was ejected: {list}.', { list: still })
            : e.message || t('chassis.force_eject_failed', 'Could not force-eject the pool'),
          'error'
        );
      }
    },
    null,
    { okText: t('chassis.force_eject', 'Force eject'), cancelText: t('common.cancel', 'Cancel'), allowHtml: false }
  );
}

/**
 * A pool from elsewhere whose file systems would mount outside its own folder (/tank, over
 * /var/lib): nothing is rewritten until the administrator agrees, after seeing each one (STORAGE-3).
 * Cancel leaves the pool open for reading only, as it is.
 */
export function askToMoveMounts(pid, body, done = () => {}) {
  const list = (body?.outside || []).map((o) => `${o.dataset} → ${o.mountpoint}`).join('\n');
  showDangerConfirm(
    t('chassis.move_mounts_title', 'Move its folders into the storage folder?'),
    `${t(
      'chassis.move_mounts_msg',
      '“{pool}” would mount these outside its own folder, where they could cover the system’s own folders. Kiboto moves them under {folder} and then allows changes.',
      { pool: pid, folder: body?.folder || '' }
    )}\n\n${list}`,
    async () => {
      try {
        await api.post(`/api/storage/pools/${encodeURIComponent(pid)}/allow-changes`, { rewrite_mountpoints: true });
        showToast(t('toast.pool_changes_allowed', '“{pid}” can now be changed.', { pid }), 'success');
        done();
      } catch (e) {
        showToast(e.message || t('chassis.allow_changes_failed', 'Could not allow changes'), 'error');
      }
    },
    null,
    {
      okText: t('chassis.move_mounts_ok', 'Move and allow changes'),
      cancelText: t('common.cancel', 'Cancel'),
      allowHtml: false,
    }
  );
}

/**
 * Fetches and renders Storage Topology Tree
 */
export async function fetchAndRenderStorageTopology(container) {
  if (!container) return;
  if (!container.firstElementChild || container.querySelector('.loader-spinner')) {
    container.innerHTML = `
      <div class="cv-muted-center">
        <div class="loader-spinner cv-x-6"></div>
        ${t('chassis.reading_pools', 'Reading the storage pools…')}
      </div>
    `;
  }

  try {
    // no look for pools on other drives here: that reads the label of every drive, and ran at
    // each opening and each Refresh. It is a button now, where it can work (SET-09)
    const [data, platformData] = await Promise.all([
      api.get('/api/storage/pools'),
      api.get('/api/storage/platform').catch(() => ({})),
    ]);

    const canCreatePools = platformData?.capabilities?.can_create_pools ?? false;
    const btnCreatePool = document.getElementById('btn-create-storage-pool');
    if (btnCreatePool) {
      btnCreatePool.style.display = canCreatePools ? 'inline-flex' : 'none';
      btnCreatePool.onclick = () => openCreateStoragePoolModal(() => fetchAndRenderStorageTopology(container));
    }

    if (!data || !Array.isArray(data.pools) || data.pools.length === 0) {
      const none = document.createElement('div');
      none.className = 'cv-muted-center';
      none.textContent = t('chassis.no_pools', 'No storage pool was found here.');
      container.replaceChildren(none);
    } else {
      renderStructuredPoolsTopology(container, data);
      if (data.left_on_system_disk && Object.keys(data.left_on_system_disk).length) {
        import('./system-disk-move.js').then((m) => m.renderMoveCard(container, data)).catch(() => {});
      }
    }
    if (platformData?.can_look_for_pools) {
      const row = document.createElement('p');
      row.className = 'cv-look-for-pools';
      const look = document.createElement('button');
      look.type = 'button';
      look.className = 'btn-pill-toggle';
      look.setAttribute('data-look-for-pools', '');
      look.textContent = t('chassis.look_for_pools', 'Look for pools on other drives');
      look.addEventListener('click', () => lookForPools(container, look));
      row.append(look);
      container.append(row);
    }
    return true;
  } catch (err) {
    console.warn('[Kiboto] Failed to load /api/storage/pools:', err);
    // no tree drawn from guesses: it labelled the system drive as parity, under a green "online"
    showReadError(container, t('chassis.pools_failed', 'The storage pools could not be read.'), () =>
      fetchAndRenderStorageTopology(container)
    );
    return false;
  }
}

/** What "Look for pools on other drives" found, as banners with an Import button each. */
export function foundPoolsHtml(found) {
  return (found || [])
    .map(
      (p) => `
    <div class="external-pools-banner">
      <div class="cv-row-6">
        <span class="cv-fs20" aria-hidden="true">🔌</span>
        <div>
          <strong class="cv-accent">${t('chassis.external_pool', 'External storage pool found:')}</strong>
          <span class="cv-semi-strong">${escapeHtml(p.pool_id)}</span>
          <span class="cv-xs-muted-2">(${escapeHtml((p.fs_type || 'zfs').toUpperCase())}${p.status && !p.needs_zfs ? ` · ${escapeHtml(p.status)}` : ''})</span>
          ${p.needs_zfs ? `<div class="cv-xs-muted-2">${escapeHtml(t('zfsadd.found_note', 'ZFS is not on this machine yet. It is added first; it takes a few minutes.'))}</div>` : ''}
        </div>
      </div>
      <button class="btn-import-external-pool btn-pill-toggle" data-pool-id="${escapeHtml(p.pool_id)}" data-fs-type="${escapeHtml(p.fs_type || 'zfs')}" data-guid="${escapeHtml(p.numeric_id || p.uuid || '')}"${p.needs_zfs ? ' data-needs-zfs="1"' : ''}>
        ${p.needs_zfs ? `${ico('📦')} ${t('zfsadd.add_then_import', 'Add ZFS, then import')}` : `${ico('📥')} ${t('chassis.import_pool', 'Import pool')}`}
      </button>
    </div>`
    )
    .join('');
}

/** Imports a pool that the look found, and draws the pools again. */
export async function importFoundPool(container, importBtn) {
  if (importBtn.dataset.needsZfs) return addZfsThenLook(container, importBtn);
  const pid = importBtn.dataset.poolId;
  const body = { pool_id: pid, fs_type: importBtn.dataset.fsType || 'zfs', guid: importBtn.dataset.guid || '' };
  const reset = () => {
    importBtn.disabled = false;
    setIconLabel(importBtn, '📥', t('ui.import_pool', 'Import pool'));
  };
  const run = async (force) => {
    importBtn.disabled = true;
    setIconLabel(importBtn, '⏳', t('ui.importing', 'Importing…'));
    const res = await api.post('/api/storage/pools/import', force ? { ...body, force: true } : body);
    showToast(
      res?.read_only
        ? t(
            'toast.pool_imported_read_only',
            '“{pid}” is open for reading. Nothing on it was changed. Choose “Allow changes” when you want to use it.',
            { pid }
          )
        : t('toast.successfully_imported_storage_pool', "Successfully imported storage pool '{pid}'!", { pid }),
      'success'
    );
    await fetchAndRenderStorageTopology(container);
  };
  const failed = (err) => {
    showToast(err.message || `Failed to import pool '${pid}'`, 'error');
    reset();
  };
  try {
    await run(false);
  } catch (err) {
    if (err.error !== 'pool_used_elsewhere') return failed(err);
    reset();
    // forcing is offered only here, after saying what it risks
    showDangerConfirm(
      t('chassis.pool_elsewhere_title', 'This pool was last used by another system'),
      t(
        'chassis.pool_elsewhere_msg',
        'Import “{pool}” only if that system is switched off, or its drives were moved here for good. Two systems using one pool at the same time destroy it.',
        { pool: pid }
      ),
      () => run(true).catch(failed),
      null,
      { okText: t('chassis.import_anyway', 'Import anyway'), cancelText: t('common.cancel', 'Cancel') }
    );
  }
}

/** A ZFS pool seen on the drives while this machine has no ZFS (ADR 0027): ZFS is added, its steps
 * shown in the banner, then the drives are looked at again, so the pool is offered by its real name
 * and imported as any other. */
async function addZfsThenLook(container, button) {
  const banner = button.closest('.external-pools-banner') || container;
  button.disabled = true;
  button.title = t('zfsadd.adding', 'ZFS is being added now; it takes a few minutes.');
  try {
    const zfs = await import('./zfs-add.js');
    if (await zfs.ensureZfs((st) => zfs.showIn(banner, st))) await lookForPools(container, null);
    else {
      button.disabled = false;
      button.title = '';
    }
  } catch (err) {
    showToast(err?.message || t('zfsadd.failed', 'ZFS could not be added: {error}', { error: '' }), 'error');
    button.disabled = false;
    button.title = '';
  }
}

/** Looks for pools on drives that belong to none yet, on a press of the button. */
export async function lookForPools(container, button) {
  if (button) button.disabled = true;
  try {
    const found = (await api.get('/api/storage/pools/discover'))?.discovered_pools || [];
    container.querySelectorAll('.external-pools-banner').forEach((el) => el.remove()); // they piled up, one per Refresh
    if (found.length === 0) {
      showToast(t('chassis.no_other_pool', 'No other pool was found.'), 'info');
    } else {
      container.insertAdjacentHTML('afterbegin', foundPoolsHtml(found));
      container.querySelectorAll('.external-pools-banner .btn-import-external-pool').forEach((btn) => {
        btn.addEventListener('click', (e) => {
          e.stopPropagation();
          importFoundPool(container, /** @type {HTMLButtonElement} */ (btn));
        });
      });
    }
  } catch (err) {
    showToast(
      t('chassis.look_failed', 'Could not look for pools: {error}', { error: err.message || String(err) }),
      'error'
    );
  } finally {
    if (button) button.disabled = false;
  }
}

/**
 * Builds HTML for Inbound SFTP Subsystem Server Card
 */
export function buildSftpCardHtml(sftpStatus, usersCount = 0, sampleUser = '') {
  const isRunning = Boolean(sftpStatus?.running);
  const port = sftpStatus?.port || 2222;
  // a status that could not be read is not "stopped" (SET-14)
  const known = !sftpStatus?.unknown;
  const sftpPillClass = !known ? 'unknown' : isRunning ? 'running' : 'stopped';
  const sftpPillText = !known
    ? `? ${t('sftp.status_unknown', 'Status not known')}`
    : isRunning
      ? `🟢 ${t('sftp.running_port', 'Running (port {port})', { port })}`
      : `⚪ ${t('sftp.stopped', 'Stopped')}`;
  const hostIp = window.location.hostname || '127.0.0.1';
  // the sample commands used "admin" when no SFTP user existed
  const user = sampleUser || t('sftp.your_name', 'your-name');

  const finderCmd = `sftp://${user}@${hostIp}:${port}/`;
  const terminalCmd = `sftp -P ${port} ${user}@${hostIp}`;
  const filezillaHint = t('sftp.filezilla_hint', 'Host: {host} · Port: {port} · Protocol: SFTP', {
    host: hostIp,
    port,
  });
  const sshfsCmd = `sshfs -p ${port} ${user}@${hostIp}:/ /mnt/sftp`;

  return `
    <div class="webdav-server-card sftp-server-card" id="mgmt-sftp-subsystem-card">
      <div class="webdav-card-header">
        <div class="webdav-header-title">
          <svg class="ic" style="width:18px; height:18px; fill:currentColor; color:var(--lt-ink-brand, var(--brand, #33cdb8));"><use href="#i-storage"/></svg>
          <span>${escapeHtml(t('sftp.title', 'SFTP file access'))}</span>
          <span class="webdav-status-pill ${sftpPillClass}">${sftpPillText}</span>
        </div>
        <div class="cv-row-7">
          <button class="btn-pill-toggle btn-sftp-toggle-action" id="btn-sftp-header-toggle" style="padding:5px 12px; font-size:var(--kb-fs-xs); font-weight:700; ${isRunning ? 'background:rgba(239,68,68,0.15); color:var(--kb-text-crit); border-color:rgba(239,68,68,0.3);' : ''}">
            ${isRunning ? `${ico('⏹')} ${t('chassis.sftp_stop', 'Stop SFTP')}` : `${ico('▶')} ${t('chassis.sftp_start', 'Start SFTP')}`}
          </button>
          <button class="btn-pill-toggle btn-sftp-users-action" id="btn-sftp-header-users" style="background: rgba(51,205,184,0.15); color: var(--kb-text-accent); border-color: rgba(51,205,184,0.3);" title="${t('ui.manage_sftp_users_and_permissions', 'Manage SFTP users and permissions')}" data-i18n-title="ui.manage_sftp_users_and_permissions">
            ${ico('👥')} ${t('chassis.manage_users', 'Manage users ({count})', { count: usersCount })}
          </button>
        </div>
      </div>

      <div class="cv-row-xs-muted">
        <span>${t('chassis.port', 'Port:')} <strong class="cv-strong">${port}</strong></span>
        <span>${t('chassis.host_shell', 'Host shell:')} <strong style="color:var(--ok2, #22c55e); background:rgba(34,197,94,0.12); padding:1px 6px; border-radius:4px; font-size:var(--kb-fs-xs);">${t('chassis.no_shell', 'Not allowed (no PTY)')}</strong></span>
      </div>

      <!-- Quick Connect Grid -->
      <div class="webdav-quickconnect-grid">
        <div class="webdav-qc-item">
          <div class="webdav-qc-label">
            <span>${ico('🍏')} ${t('chassis.qc_finder_sftp', 'macOS Finder / Cyberduck')}</span>
            <button class="btn-qc-copy" data-copy="${escapeHtml(finderCmd)}" title="${t('ui.copy_sftp_url', 'Copy SFTP URL')}" data-i18n-title="ui.copy_sftp_url">${ico('📋')} ${t('chassis.copy', 'Copy')}</button>
          </div>
          <div class="webdav-qc-code">
            <span>${escapeHtml(finderCmd)}</span>
          </div>
        </div>

        <div class="webdav-qc-item">
          <div class="webdav-qc-label">
            <span>${ico('💻')} ${t('chassis.qc_terminal', 'Terminal / OpenSSH')}</span>
            <button class="btn-qc-copy" data-copy="${escapeHtml(terminalCmd)}" title="${t('ui.copy_cli_command', 'Copy CLI command')}" data-i18n-title="ui.copy_cli_command">${ico('📋')} ${t('chassis.copy', 'Copy')}</button>
          </div>
          <div class="webdav-qc-code">
            <span>${escapeHtml(terminalCmd)}</span>
          </div>
        </div>

        <div class="webdav-qc-item">
          <div class="webdav-qc-label">
            <span>${ico('📁')} ${t('chassis.qc_filezilla', 'FileZilla / WinSCP')}</span>
            <button class="btn-qc-copy" data-copy="${escapeHtml(filezillaHint)}" title="${t('ui.copy_connection_info', 'Copy connection info')}" data-i18n-title="ui.copy_connection_info">${ico('📋')} ${t('chassis.copy', 'Copy')}</button>
          </div>
          <div class="webdav-qc-code">
            <span>${escapeHtml(filezillaHint)}</span>
          </div>
        </div>

        <div class="webdav-qc-item">
          <div class="webdav-qc-label">
            <span>${ico('📜')} ${t('chassis.qc_sshfs', 'SSHFS mount (Linux/macOS)')}</span>
            <button class="btn-qc-copy" data-copy="${escapeHtml(sshfsCmd)}" title="${t('ui.copy_sshfs_mount_command', 'Copy SSHFS mount command')}" data-i18n-title="ui.copy_sshfs_mount_command">${ico('📋')} ${t('chassis.copy', 'Copy')}</button>
          </div>
          <div class="webdav-qc-code">
            <span>${escapeHtml(sshfsCmd)}</span>
          </div>
        </div>
      </div>
    </div>
  `;
}

/**
 * Binds interactivity to SFTP Subsystem Server Card
 */
export function bindSftpCardEvents(container, onRefresh) {
  if (!container) return;

  const card = container.querySelector('#mgmt-sftp-subsystem-card');
  if (!card) return;

  const toggleBtn = card.querySelector('.btn-sftp-toggle-action');
  if (toggleBtn) {
    toggleBtn.onclick = async () => {
      toggleBtn.disabled = true;
      try {
        const status = await api.get('/api/sftp/status').catch(() => ({ running: false }));
        const isRunning = Boolean(status.running);
        await api.post('/api/sftp/toggle', { enabled: !isRunning });
        showToast(
          !isRunning
            ? t('toast.sftp_started', 'SFTP service started.')
            : t('toast.sftp_stopped', 'SFTP service stopped.'),
          'success'
        );
        if (onRefresh) onRefresh();
      } catch (err) {
        showToast(t('toast.failed_to_toggle_sftp', 'Failed to toggle SFTP: {error}', { error: err.message }), 'error');
        toggleBtn.disabled = false;
      }
    };
  }

  const usersBtn = card.querySelector('.btn-sftp-users-action');
  if (usersBtn) {
    usersBtn.onclick = () => openSftpUsersModal(onRefresh);
  }

  card.querySelectorAll('.btn-qc-copy').forEach((btn) => {
    btn.onclick = async (e) => {
      e.stopPropagation();
      const text = btn.dataset.copy;
      if (text) {
        const ok = await copyTextToClipboard(text);
        if (ok) {
          showToast(t('toast.copied_to_clipboard_3', 'Copied to clipboard!'), 'info');
        } else {
          showToast(t('toast.failed_to_copy_to_clipboard', 'Failed to copy to clipboard'), 'warn');
        }
      }
    };
  });
}

/**
 * Fetches and renders Network Shares & Protocols
 */
/** The sharing-protocol pills show what each service is doing now, never a fixed "Active" (UX-4). */
/** @param {{ smb?: any, sftp?: any, webdav?: any }} [protocols] */
export function renderProtocolPills({ smb, sftp, webdav } = {}) {
  const set = (id, label, status, port) => {
    const el = document.getElementById(id);
    if (!el) return;
    const state = !status ? 'unknown' : status.running ? 'on' : 'off';
    const word =
      state === 'on' ? t('proto.on', 'on') : state === 'off' ? t('proto.off', 'off') : t('proto.unknown', 'unknown');
    el.dataset.state = state;
    el.textContent = `${label}${state === 'on' && port ? ` :${port}` : ''} · ${word}`;
  };
  set('proto-pill-smb', 'SMB', smb, null);
  set('proto-pill-sftp', 'SFTP', sftp, sftp?.port);
  set('proto-pill-webdav', 'WebDAV', webdav, webdav?.port);
}

/** Where a share's figures are its pool's, only the pool's free space is shown, not a bar (SET-14, Shares 12). */
function poolFreeLine(freeStr) {
  return `<div class="share-usage-wrap"><span class="share-free-text">${escapeHtml(t('share.pool_free', '{free} free on its pool', { free: freeStr }))}</span></div>`;
}

/** A share's access in words and with an icon: "Private" is the safe state, "No password" the warning (SET-14, Shares 18). */
export function shareSecurityBadge(security) {
  const open = !security || security === 'public';
  const cls = open ? 'sec-public' : 'sec-private';
  const icon = open ? '⚠' : '🔒';
  const word = open ? t('share.sec_open', 'No password') : t('share.sec_private', 'Private');
  const why = open
    ? t('share.sec_open_desc', 'Anyone on your network can open this folder without a password.')
    : t('share.sec_private_desc', 'Only the people you chose can open this folder.');
  return `<span class="share-sec-badge ${cls}" title="${escapeHtml(why)}"><span aria-hidden="true">${icon}</span> ${escapeHtml(word)}</span>`;
}

export async function fetchAndRenderNetworkShares(container) {
  if (!container) return;
  container.innerHTML = `
    <div class="cv-muted-center">
      <div class="loader-spinner cv-x-6"></div>
      ${t('chassis.reading_shares', 'Reading network shares…')}
    </div>
  `;

  try {
    const [sharesData, platformData, sftpStatus, sftpUsersRes, sambaStatus, webdavStatus] = await Promise.all([
      api.get('/api/storage/shares'),
      api.get('/api/storage/platform').catch(() => ({})),
      api.get('/api/sftp/status').catch(() => ({ running: false, port: 2222, unknown: true })),
      api.get('/api/sftp/users').catch(() => []),
      api.get('/api/samba/status').catch(() => null),
      api.get('/api/webdav/status').catch(() => null),
    ]);
    const nfsServed = platformData?.capabilities?.nfs_served;
    _shareServices = {
      smb: sambaStatus,
      webdav: webdavStatus,
      sftp: sftpStatus,
      nfs: typeof nfsServed === 'boolean' ? { running: nfsServed } : null, // null: the host serves NFS, or unknown
    };
    renderProtocolPills({ smb: sambaStatus, sftp: sftpStatus, webdav: webdavStatus });
    if (sambaStatus?.after_restore_waiting?.length || sambaStatus?.after_restore_me) {
      import('./shares-after-restore.js').then((m) => m.showOnPage(container, sambaStatus)).catch(() => {});
    } else {
      document.getElementById('shares-after-restore')?.remove();
    }

    const shares = sharesData.shares || [];
    const isObserver = sharesData.is_observer_mode ?? true;
    const platform = platformData.platform || sharesData.platform || 'unraid';
    const canManageShares = platformData?.capabilities?.can_manage_shares ?? !isObserver;

    const sftpUsers = Array.isArray(sftpUsersRes) ? sftpUsersRes : sftpUsersRes?.users || [];
    const sampleUser = sftpUsers[0]?.username || '';

    const btnCreateShare = document.getElementById('btn-create-network-share');
    if (btnCreateShare) {
      btnCreateShare.style.display = canManageShares ? 'inline-flex' : 'none';
      btnCreateShare.onclick = () => openCreateNetworkShareModal(() => fetchAndRenderNetworkShares(container));
    }
    const btnSmbSessions = document.getElementById('btn-smb-sessions');
    if (btnSmbSessions) {
      btnSmbSessions.hidden = !canManageShares;
      btnSmbSessions.onclick = async () => {
        const { openSmbSessionsDialog } = await import('./smb-sessions-dialog.js');
        openSmbSessionsDialog();
      };
    }
    const btnNfsSessions = document.getElementById('btn-nfs-sessions');
    if (btnNfsSessions) {
      btnNfsSessions.hidden = !(canManageShares && nfsServed === true);
      btnNfsSessions.onclick = async () => {
        const { openNfsSessionsDialog } = await import('./nfs-sessions-dialog.js');
        openNfsSessionsDialog();
      };
    }

    // Update platform badge in pane header
    const badge = document.getElementById('mgmt-shares-platform-badge');
    if (badge) {
      // said only where another system manages the folders, as a quiet line and not a pill that looks
      // like a greyed-out button (the SettingsFolders board has none where Kiboto manages them)
      badge.hidden = !isObserver;
      if (isObserver) {
        badge.textContent = t('storage.mode_host', 'Managed by {platform}', { platform: platformName(platform) });
        badge.title = t(
          'storage.mode_host_desc',
          '{platform} manages the storage pools, array and parity checks here. Kiboto shows them and never changes them.',
          { platform: platformName(platform) }
        );
      } else {
        badge.textContent = t('storage.mode_kiboto', 'Managed by Kiboto');
        badge.title = t(
          'storage.mode_kiboto_desc',
          'Kiboto manages the storage pools, RAID protection against bit rot, and snapshots on this machine.'
        );
      }
    }

    // the folders first; SFTP folded under "Other ways to connect" when the page has that place (SET-22)
    const sftpHost = document.getElementById('shares-sftp-mount') || container;
    let sftpCard = sftpHost.querySelector('#mgmt-sftp-subsystem-card');
    let grid = container.querySelector('.storage-shares-grid');
    if (!grid || !sftpCard) {
      if (sftpHost === container) {
        container.innerHTML = `
        ${buildSftpCardHtml(sftpStatus, sftpUsers.length, sampleUser)}
        <div class="storage-shares-grid"></div>
      `;
      } else {
        container.innerHTML = '<div class="storage-shares-grid"></div>';
        sftpHost.innerHTML = buildSftpCardHtml(sftpStatus, sftpUsers.length, sampleUser);
      }
      grid = container.querySelector('.storage-shares-grid');
      bindSftpCardEvents(sftpHost, () => fetchAndRenderNetworkShares(container));
    } else {
      const tempWrapper = document.createElement('div');
      tempWrapper.innerHTML = buildSftpCardHtml(sftpStatus, sftpUsers.length, sampleUser);
      const newCard = tempWrapper.firstElementChild;
      if (newCard && sftpCard.parentNode) {
        sftpCard.parentNode.replaceChild(newCard, sftpCard);
        bindSftpCardEvents(sftpHost, () => fetchAndRenderNetworkShares(container));
      }
    }

    renderWebdavCard(document.getElementById('shares-webdav-mount'), webdavStatus, () =>
      fetchAndRenderNetworkShares(container)
    );

    if (shares.length === 0) {
      grid.innerHTML = emptyStateHtml({
        icon: '<svg viewBox="0 0 24 24" width="32" height="32"><use href="#i-storage"/></svg>',
        title: t('mgmt.shares_none_title', 'No shares yet'),
        body: canManageShares
          ? t(
              'mgmt.shares_none_desc',
              'A share is a folder your computers and phones can open over the network (SMB for Windows and Mac, NFS for Linux).'
            )
          : t(
              'mgmt.shares_none_observer',
              'Shares are managed by the host system here; any it creates appear in this list.'
            ),
        action: canManageShares
          ? { id: 'btn-empty-create-share', label: t('mgmt.create_share', 'Create share') }
          : null,
      });
      const emptyCreateBtn = grid.querySelector('#btn-empty-create-share');
      if (emptyCreateBtn) {
        emptyCreateBtn.onclick = () => openCreateNetworkShareModal(() => fetchAndRenderNetworkShares(container));
      }
      return;
    }

    bindSharesGridEvents(grid, container);

    reconcileKeyedTable(
      grid,
      shares,
      (s) => s.name,
      (s) => {
        const card = document.createElement('div');
        card.className = 'storage-share-card';
        card.dataset.key = s.name;
        card.dataset.share = s.name;
        card.innerHTML = buildShareCardInner(s, canManageShares);
        return card;
      },
      (card, s) => {
        updateShareCard(card, s, canManageShares);
      }
    );
    import('./share-who.js').then((m) => m.fillWhoLines(grid, PLATFORM_NAMES)).catch(() => {}); // who can open it (SET-22)
    if (shares.some((s) => s.conversion))
      import('./share-encrypt.js') // encrypting a folder that has files, by copying (fconv-1)
        .then((m) =>
          m.addEncryptButtons(grid, shares, () => fetchAndRenderNetworkShares(container), openFolderKeyDialog)
        )
        .catch(() => {});
    import('./share-connect.js')
      .then((m) => m.addConnectButtons(grid, canManageShares ? '' : platformName(platform)))
      .catch(() => {}); // how to connect (SET-22)
    import('./share-time-machine.js')
      .then((m) =>
        m.renderTimeMachine(container, canManageShares ? '' : platformName(platform), () =>
          openCreateNetworkShareModal(() => fetchAndRenderNetworkShares(container))
        )
      )
      .catch(() => {}); // Shares R3
  } catch (err) {
    console.error('[Kiboto] Failed to fetch network shares:', err);
    container.innerHTML = `
      <div style="text-align:center; padding:30px; color:var(--alert, var(--lt-t-ef4444ff, #ef4444));">
        ${escapeHtml(t('chassis.shares_failed', 'Could not read network shares: {error}', { error: err.message || t('toast.unknown_error', 'Unknown error') }))}
      </div>
    `;
  }
}

let _shareServices = {};

const PLATFORM_NAMES = {
  unraid: 'Unraid',
  truenas: 'TrueNAS',
  truenas_scale: 'TrueNAS SCALE',
  omv: 'OpenMediaVault',
  openmediavault: 'OpenMediaVault',
  synology: 'Synology DSM',
  qnap: 'QNAP',
  proxmox: 'Proxmox',
  generic_linux: 'Linux',
};
/** A platform id as people know it: "unraid" is Unraid. */
export function platformName(id) {
  const k = String(id || '').toLowerCase();
  return PLATFORM_NAMES[k] || (k ? k.charAt(0).toUpperCase() + k.slice(1) : 'the host');
}

/**
 * How a share is reached, in words on one line (UX-11; the SettingsFolders board): "Shared with Windows
 * and Mac (SMB) · not over NFS". Each part says on, off for this share, or turned on but not running,
 * in words and not by colour alone; the reason is its title.
 */
export function shareProtocolTags(s, services = {}) {
  const tag = (state, words, why) =>
    `<span class="proto-tag proto-${state}" title="${escapeHtml(why)}">${escapeHtml(words)}</span>`;
  const svc = (status) => (status ? (status.running ? 'on' : 'down') : 'unknown');
  const out = [];
  const smb = svc(services.smb);
  if (!s.export_smb)
    out.push(
      tag(
        'off',
        t('share.line_smb_off', 'Not shared with Windows and Mac (SMB)'),
        t('share.proto_not_shared', 'Not shared over {proto}', { proto: 'SMB' })
      )
    );
  else if (smb === 'down')
    out.push(
      tag(
        'down',
        t('share.line_smb_down', 'Windows and Mac sharing (SMB) is on but not running'),
        t('share.proto_down', '{proto} is turned on for this share but its service is not running', { proto: 'SMB' })
      )
    );
  else
    out.push(
      tag(
        'on',
        t('share.line_smb_on', 'Shared with Windows and Mac (SMB)'),
        t('share.proto_on', 'Shared over {proto}', { proto: 'SMB' })
      )
    );
  if (!s.export_nfs)
    out.push(
      tag(
        'off',
        t('share.line_nfs_off', 'not over NFS'),
        s.encryption && !s.encryption.nfs
          ? noNfsWhy()
          : t('share.proto_not_shared', 'Not shared over {proto}', { proto: 'NFS' })
      )
    );
  else if (svc(services.nfs) === 'down')
    out.push(
      tag(
        'down',
        t('share.line_nfs_down', 'NFS is on but not running'),
        t('share.proto_down', '{proto} is turned on for this share but its service is not running', { proto: 'NFS' })
      )
    );
  else
    out.push(
      tag(
        'on',
        t('share.line_nfs_on', 'shared with Linux computers (NFS)'),
        t('share.proto_on', 'Shared over {proto}', { proto: 'NFS' })
      )
    );
  // No WebDAV or SFTP part per share: those services reach every share only for administrators
  // without two-step sign-in, everyone else just their own folder (SET-14); their own cards say
  // whether they run.
  return out.join(' · ');
}

/** A share made before FM-25a that opens people's private folders: a warning and, for an administrator, its fixes. */
export function sharePrivateWarning(s, canManageShares) {
  if (!Array.isArray(s.opens_private) || !s.opens_private.length) return '';
  const name = escapeHtml(s.name);
  const fixes = canManageShares
    ? `<div class="cv-row-2">
        <button type="button" class="btn-share-private-narrow btn-pill-toggle is-small" data-share-name="${name}" data-path="${escapeHtml(s.mountpoint || '')}">${escapeHtml(t('shpriv.narrow', 'Point at a folder inside it'))}</button>
        <button type="button" class="btn-share-private-unforce btn-pill-toggle is-small" data-share-name="${name}">${escapeHtml(t('shpriv.unforce', 'Stop opening as one account'))}</button>
      </div>`
    : '';
  return `<div class="share-away share-private" role="alert">${escapeHtml(
    t(
      'shpriv.warning',
      "This share holds people's private folders and opens every file as one account, so everyone who may use it can read them. Kiboto keeps serving it as it is until it is fixed."
    )
  )}${fixes}</div>`;
}

/** A card's More menu (the SettingsFolders board): the folder's other actions, Delete last. */
function shareMoreHtml(s, canManageShares) {
  const name = escapeHtml(s.name);
  const item = (cls, label, title, extra = '') =>
    `<button type="button" role="menuitem" tabindex="-1" class="share-more-item ${cls}" data-share-name="${name}"${extra} title="${escapeHtml(title)}">${escapeHtml(label)}</button>`;
  const items = [
    item(
      'btn-share-activity',
      t('sact.button', 'Activity'),
      t('sact.button_title', 'Record changes made to this share over the network')
    ),
  ];
  if (canManageShares)
    items.push(
      item(
        'btn-share-space',
        t('space.button', 'Space'),
        t('space.button_title', "Where this share's space goes"),
        ` data-path="${escapeHtml(s.mountpoint || '')}"`
      ),
      item(
        'btn-share-compress',
        t('compress.button', 'Compression'),
        t('compress.button_title', 'Compression for this share')
      ),
      item('btn-share-limit', t('slim.button', 'Size limit'), t('slim.button_title', 'Size limit for this share')),
      item(
        'btn-share-delete is-danger',
        t('chassis.delete', 'Delete'),
        t('ui.delete_network_share', 'Delete network share')
      )
    );
  const more = t('share.more', 'More');
  return `<div class="share-more">
      <button type="button" class="btn-pill-toggle is-small share-more-btn" data-share-more aria-haspopup="menu" aria-expanded="false" aria-label="${escapeHtml(t('share.more_for', 'More for {name}', { name: s.name }))}">
        <span class="share-more-word">${escapeHtml(more)}</span><span class="share-more-caret" aria-hidden="true"></span><span class="share-more-dots" aria-hidden="true">···</span>
      </button>
      <div class="share-more-menu" role="menu" hidden>${items.join('')}</div>
    </div>`;
}

function buildShareCardInner(s, canManageShares) {
  const usedStr = formatBytes(s.used_bytes);
  const totalStr = formatBytes(s.total_bytes);
  const freeStr = formatBytes(s.free_bytes);
  const pct = s.used_pct || 0;
  const barColor = pct > 90 ? 'var(--alert, #ef4444)' : pct > 75 ? 'var(--warn, #f59e0b)' : 'var(--accent, #3bf58b)';

  return `
    <div class="share-card-header">
      <div class="share-title-wrap">
        <span class="share-folder-icon">📁</span>
        <div>
          <span class="share-name">${escapeHtml(s.name)}</span>
          ${s.comment ? `<div class="share-comment">${escapeHtml(shareComment(s.comment))}</div>` : ''}
        </div>
      </div>
      ${shareSecurityBadge(s.security)}
    </div>

    <p class="share-protocols-row share-proto-line">
      ${shareProtocolTags(s, _shareServices)}
      ${
        s.cache_mode && s.cache_mode !== 'none'
          ? `
        <span class="share-cache-tag" title="${escapeHtml(t('chassis.cache_title', 'Cache tiering: {mode}', { mode: s.cache_mode }))}">${escapeHtml(t('chassis.cache', 'Cache: {mode}', { mode: s.cache_mode }))}${s.cache_pool ? ` (${escapeHtml(s.cache_pool)})` : ''}</span>
      `
          : ''
      }
    </p>

    ${sharePrivateWarning(s, canManageShares)}
    ${encryptedShareRow(s)}
    ${
      s.on_system_disk && !s.pool_away
        ? `<div class="share-away share-system-disk" role="status">${escapeHtml(t('share.on_system_disk', 'This folder is on the system disk. If that disk fails, its files are lost: move them into a folder on a pool.'))}</div>`
        : ''
    }
    ${
      s.pool_away
        ? `<div class="share-away" role="status">${escapeHtml(t('share.pool_away', 'Its pool {pool} is not here, so the folder is empty until the pool is back. Nothing in it is lost.', { pool: s.pool_away }))}</div>`
        : s.usage_is_own === false
          ? poolFreeLine(freeStr)
          : `<div class="share-usage-wrap">
      <div class="share-progress-track">
        <div class="share-progress-fill" style="width: ${Math.min(100, Math.max(0, pct))}%; background: ${barColor};"></div>
      </div>
      <div class="share-usage-labels">
        <span class="share-usage-text">${usedStr} / ${totalStr}</span>
        <span class="share-free-text">${t('chassis.used_free', '{pct}% used · {free} free', { pct, free: freeStr })}</span>
      </div>
    </div>`
    }

    <div class="share-card-actions">
      <button class="btn-share-reveal btn-pill-toggle is-small" data-path="${escapeHtml(s.mountpoint || '')}" title="${t('ui.open_share_in_file_explorer', 'Open share in Files')}" data-i18n-title="ui.open_share_in_file_explorer">
        ${t('ui.open_in_file_explorer', 'Open in Files')}
      </button>
      ${shareMoreHtml(s, canManageShares)}
    </div>
  `;
}

function updateShareCard(card, s, canManageShares) {
  const usedStr = formatBytes(s.used_bytes);
  const totalStr = formatBytes(s.total_bytes);
  const freeStr = formatBytes(s.free_bytes);
  const pct = s.used_pct || 0;
  const barColor = pct > 90 ? 'var(--alert, #ef4444)' : pct > 75 ? 'var(--warn, #f59e0b)' : 'var(--accent, #3bf58b)';

  const usageText = card.querySelector('.share-usage-text');
  if (usageText) usageText.textContent = `${usedStr} / ${totalStr}`;
  const freeText = card.querySelector('.share-free-text');
  if (freeText) {
    freeText.textContent =
      s.usage_is_own === false
        ? t('share.pool_free', '{free} free on its pool', { free: freeStr })
        : t('chassis.used_free', '{pct}% used · {free} free', { pct, free: freeStr });
  }
  const fill = card.querySelector('.share-progress-fill');
  if (fill) {
    fill.style.width = `${Math.min(100, Math.max(0, pct))}%`;
    fill.style.background = barColor;
  }
  refreshEncryptedRow(card, s); // locked or open now
}

/** Closes the open More menus of the grid; `focus` gives the focus back to the menu's button. */
function closeShareMenus(grid, focus = false) {
  grid.querySelectorAll('[data-share-more][aria-expanded="true"]').forEach((btn) => {
    btn.setAttribute('aria-expanded', 'false');
    const menu = /** @type {HTMLElement | null} */ (btn.parentElement?.querySelector('.share-more-menu'));
    if (menu) menu.hidden = true;
    btn.closest('.storage-share-card')?.classList.remove('has-menu');
    if (focus) /** @type {HTMLElement} */ (btn).focus();
  });
}

/** Opens or closes a card's More menu, the focus on its first item (keys: arrows, Home, End, Escape). */
function toggleShareMore(grid, btn) {
  const open = btn.getAttribute('aria-expanded') === 'true';
  closeShareMenus(grid);
  if (open) return;
  const menu = /** @type {HTMLElement | null} */ (btn.parentElement?.querySelector('.share-more-menu'));
  if (!menu) return;
  btn.setAttribute('aria-expanded', 'true');
  menu.hidden = false;
  btn.closest('.storage-share-card')?.classList.add('has-menu'); // above the cards after it
  /** @type {HTMLElement | null} */ (menu.querySelector('[role="menuitem"]'))?.focus();
}

function shareMenuKeys(grid, e) {
  const menu = /** @type {HTMLElement | null} */ (e.target.closest?.('.share-more-menu'));
  if (!menu) return;
  const items = /** @type {HTMLElement[]} */ ([...menu.querySelectorAll('[role="menuitem"]')]);
  const at = items.indexOf(/** @type {HTMLElement} */ (document.activeElement));
  const go = { ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: items.length - 1 }[e.key];
  if (go !== undefined) {
    e.preventDefault();
    items[(go + items.length) % items.length]?.focus();
  } else if (e.key === 'Escape') {
    e.preventDefault();
    e.stopPropagation(); // the window stays open
    closeShareMenus(grid, true);
  } else if (e.key === 'Tab') closeShareMenus(grid);
}

function bindSharesGridEvents(grid, container) {
  if (grid._sharesEventsBound) return;
  grid._sharesEventsBound = true;
  grid.addEventListener('keydown', (e) => shareMenuKeys(grid, e));
  document.addEventListener('click', (e) => {
    if (!(e.target instanceof Element) || !e.target.closest('.share-more')) closeShareMenus(grid);
  });

  grid.addEventListener('click', async (e) => {
    const moreBtn = e.target.closest('[data-share-more]');
    if (moreBtn) {
      e.stopPropagation();
      toggleShareMore(grid, moreBtn);
      return;
    }
    if (e.target.closest('.share-more-item')) closeShareMenus(grid, true);
    const revealBtn = e.target.closest('.btn-share-reveal');
    if (revealBtn) {
      const path = revealBtn.dataset.path;
      KibotoEventBus.emit('window:open', { id: 'file-manager-window', path });
      showToast(t('toast.opened_in_file_explorer', 'Opened {path} in Files', { path }), 'info');
      return;
    }

    const spaceBtn = e.target.closest('.btn-share-space');
    if (spaceBtn) {
      // the Diagnostics side sheet's Where the space goes, at this folder (setcv-d)
      import('./management/diag-tools.js').then((m) =>
        m.openDiagTool('space', {
          from: spaceBtn,
          share: spaceBtn.dataset.shareName,
          root: spaceBtn.dataset.path || '',
        })
      );
      return;
    }

    const encBtn = e.target.closest('.btn-share-enc');
    if (encBtn) {
      e.stopPropagation();
      onEncryptedButton(encBtn, () => fetchAndRenderNetworkShares(container)); // lock, unlock, password
      return;
    }

    const limitBtn = e.target.closest('.btn-share-limit');
    if (limitBtn) {
      e.stopPropagation();
      import('./share-limit.js').then((m) => m.askShareLimit(limitBtn.dataset.shareName)); // B14
      return;
    }

    const activityBtn = e.target.closest('.btn-share-activity');
    if (activityBtn) {
      e.stopPropagation();
      import('./share-activity.js').then((m) => m.openShareActivity(activityBtn.dataset.shareName)); // Activity, part B
      return;
    }

    const privateBtn = e.target.closest('.btn-share-private-narrow, .btn-share-private-unforce');
    if (privateBtn) {
      e.stopPropagation();
      const sName = privateBtn.dataset.shareName;
      const again = () => fetchAndRenderNetworkShares(container);
      import('./share-private-fix.js').then((m) =>
        privateBtn.classList.contains('btn-share-private-narrow')
          ? m.askNarrow(sName, privateBtn.dataset.path || '', again)
          : m.askUnforce(sName, again)
      );
      return;
    }

    const compressBtn = e.target.closest('.btn-share-compress');
    if (compressBtn) {
      e.stopPropagation();
      import('./share-compression.js').then((m) => m.openShareCompression(compressBtn.dataset.shareName)); // FEAT-15
      return;
    }

    const delBtn = e.target.closest('.btn-share-delete');
    if (delBtn) {
      e.stopPropagation();
      const sName = delBtn.dataset.shareName;
      showConfirmToast(
        t('shares.remove_share', 'Remove share'),
        t(
          'chassis.remove_share_files_stay',
          'Stop sharing "{name}"? The folder and its files stay where they are, in Files; only the network sharing ends.',
          { name: sName }
        ),
        async () => {
          try {
            await api.delete(`/api/storage/shares/${sName}`, { confirmed: true });
            showToast(t('toast.share_removed', "Share '{sName}' removed.", { sName: sName }), 'info');
            fetchAndRenderNetworkShares(container);
          } catch (err) {
            showToast(err.message || t('chassis.remove_share_failed', 'Could not remove the share'), 'error');
          }
        },
        null,
        { okText: t('shares.stop_sharing', 'Stop sharing'), destructive: true }
      );
    }
  });
}

export async function openSftpUsersModal(onSuccess) {
  const modal = document.getElementById('modal-sftp-users');
  if (!modal) return;

  const closeBtn = document.getElementById('modal-sftp-close-btn');
  const closeBottomBtn = document.getElementById('modal-sftp-close-bottom-btn');
  const toggleBtn = /** @type {HTMLButtonElement} */ (document.getElementById('btn-sftp-toggle-service'));
  const statusText = document.getElementById('sftp-status-text');
  const usersList = document.getElementById('sftp-users-list');
  const copyBtn = document.getElementById('btn-copy-sftp-cmd');
  const addForm = document.getElementById('sftp-add-user-form');
  const quickHint = document.getElementById('sftp-quick-connect-hint');

  function closeModal() {
    modal.style.display = 'none';
    modal.classList.remove('open');
  }

  if (closeBtn) closeBtn.onclick = closeModal;
  if (closeBottomBtn) closeBottomBtn.onclick = closeModal;
  modal.onclick = (e) => {
    if (e.target === modal) closeModal();
  };

  const modalWin = modal.querySelector('.smart-modal-window');
  const modalHdr = modal.querySelector('.smart-modal-header');
  if (modalWin && modalHdr) makeDraggable(modalWin, modalHdr, 'sftp-users');

  const hostIp = window.location.hostname || '127.0.0.1';

  async function refreshSftpUI() {
    try {
      const [status, usersRes] = await Promise.all([
        api.get('/api/sftp/status'),
        api.get('/api/sftp/users').catch(() => []),
      ]);

      const isRunning = Boolean(status?.running);
      const line = modal.querySelector('#sftp-port-line');
      if (line) line.textContent = portLine(status?.port || 2222);
      if (statusText) {
        statusText.innerHTML = isRunning
          ? `<span style="color:var(--ok2, #22c55e);">● ${t('chassis.running', 'Running')}</span> ${t('chassis.on_port', 'on port {port}', { port: status?.port || 2222 })}`
          : `<span class="cv-muted">○ ${t('chassis.stopped', 'Stopped')}</span> ${t('chassis.port_paren', '(port {port})', { port: status?.port || 2222 })}`;
      }

      if (toggleBtn) {
        toggleBtn.textContent = isRunning ? t('chassis.sftp_stop', 'Stop SFTP') : t('chassis.sftp_start', 'Start SFTP');
        toggleBtn.style.background = isRunning ? 'rgba(239,68,68,0.15)' : 'rgba(34,197,94,0.15)';
        toggleBtn.style.color = isRunning ? 'var(--role-danger-text, #f87171)' : 'var(--role-success-text, #4ade80)';
        toggleBtn.style.borderColor = isRunning ? 'rgba(239,68,68,0.3)' : 'rgba(34,197,94,0.3)';
        toggleBtn.onclick = async () => {
          toggleBtn.disabled = true;
          try {
            await api.post('/api/sftp/toggle', { enabled: !isRunning });
            showToast(
              !isRunning
                ? t('toast.sftp_started', 'SFTP service started.')
                : t('toast.sftp_stopped', 'SFTP service stopped.'),
              'success'
            );
            await refreshSftpUI();
            if (onSuccess) onSuccess();
          } catch (err) {
            showToast(
              t('toast.failed_to_toggle_sftp', 'Failed to toggle SFTP: {error}', { error: err.message }),
              'error'
            );
          } finally {
            toggleBtn.disabled = false;
          }
        };
      }

      const users = Array.isArray(usersRes) ? usersRes : usersRes?.users || [];
      const sampleUser = users[0]?.username || 'username';
      const port = status?.port || 2222;
      const command = `sftp -P ${port} ${sampleUser}@${hostIp}`; // a command, the same in every language

      if (quickHint) {
        quickHint.textContent = command;
      }

      if (copyBtn) {
        copyBtn.onclick = () => {
          copyTextToClipboard(command);
          showToast(t('toast.sftp_command_copied_to_clipboard', 'SFTP command copied to clipboard.'), 'info');
        };
      }

      if (usersList) {
        if (users.length === 0) {
          usersList.innerHTML = `<div class="cv-xs-muted-center">${t('chassis.sftp_no_users', 'No SFTP users yet. Create one below.')}</div>`;
        } else {
          usersList.innerHTML = users
            .map(
              (u) => `
            <div class="cv-row-xs-box">
              <div>
                <span class="cv-bold-strong">${escapeHtml(u.username)}</span>
                <span class="ci-badge cv-xs-muted-box">
                  ${escapeHtml(accessWords(u.read_only))}
                </span>
                <div class="cv-xs-muted-mono">
                  ${escapeHtml(t('chassis.chroot', 'Chroot: {path}', { path: u.home_dir || '/home/' + u.username }))}
                </div>
                ${u.named_like_person ? `<div class="cv-xs-muted-mono sftp-named-like-person" role="note">${escapeHtml(t('sftp.named_like_person', "A person now has this account's name, so it no longer opens their private folder: it uses the folder above. Its earlier files were not moved."))}</div>` : ''}
                ${u.covers_homes ? `<div class="cv-xs-muted-mono sftp-covers-homes" role="note">${escapeHtml(t('sftp.covers_homes', "A folder of this account holds people's private folders, so it is no longer served. Delete the account and add it again with other folders."))}</div>` : ''}
              </div>
              <button class="btn-pill-toggle btn-delete-sftp-user is-danger is-small" data-user="${escapeHtml(u.username)}">
                ${t('chassis.delete', 'Delete')}
              </button>
            </div>
          `
            )
            .join('');

          usersList.querySelectorAll('.btn-delete-sftp-user').forEach((btn) => {
            btn.onclick = () => {
              const username = btn.dataset.user;
              showConfirmToast(
                t('chassis.sftp_delete_title', 'Delete SFTP user'),
                t('chassis.sftp_delete_msg', 'Delete SFTP user "{name}"?', { name: username }),
                async () => {
                  btn.disabled = true;
                  try {
                    await api.delete(`/api/sftp/users/${username}`);
                    showToast(t('toast.user_deleted', "User '{username}' deleted.", { username: username }), 'info');
                    await refreshSftpUI();
                    if (onSuccess) onSuccess();
                  } catch (err) {
                    showToast(
                      t('toast.failed_to_delete_user', 'Failed to delete user: {error}', { error: err.message }),
                      'error'
                    );
                    btn.disabled = false;
                  }
                },
                null,
                { okText: t('chassis.sftp_delete_ok', 'Delete user'), cancelText: t('common.cancel', 'Cancel') }
              );
            };
          });
        }
      }
    } catch (err) {
      console.warn('Failed to load SFTP status/users:', err);
    }
  }

  if (addForm) {
    addForm.onsubmit = async (e) => {
      e.preventDefault();
      const uInput = /** @type {HTMLInputElement} */ (document.getElementById('sftp-new-username'));
      const pInput = /** @type {HTMLInputElement} */ (document.getElementById('sftp-new-password'));
      const roInput = document.getElementById('sftp-new-readonly');
      const username = (uInput?.value || '').trim();
      const password = pInput?.value || ''; // as typed: the SFTP client sends it untrimmed
      const read_only = roInput?.checked || false;
      if (!username || !password.trim()) return;

      try {
        await api.post('/api/sftp/users', { username, password, read_only });
        showToast(t('toast.sftp_user_created', "SFTP user '{username}' created.", { username: username }), 'success');
        uInput.value = '';
        pInput.value = '';
        await refreshSftpUI();
        if (onSuccess) onSuccess();
      } catch (err) {
        showToast(
          t('toast.failed_to_create_sftp_user', 'Failed to create SFTP user: {error}', { error: err.message }),
          'error'
        );
      }
    };
  }

  installSftpSettings(modal, refreshSftpUI);
  modal.style.display = 'flex';
  modal.classList.add('open');
  await refreshSftpUI();
}

const PROVIDER_ICONS = {
  s3: '⚡',
  b2: '💾',
  drive: '🔺',
  onedrive: '☁️',
  sftp: '🖥️',
  webdav: '📁',
  smb: '🔗',
  dropbox: '📦',
  unknown: '☁️',
};

/**
 * Fetches and renders Universal WebDAV and Cloud Remote Storage Subsystem (Sprint 4)
 */
/** The WebDAV server: state, Start/Stop, Restart, Settings and the addresses to copy. On Shared folders
 *  -> Other ways to connect since SET-22 Storage 3 (it was on Cloud drives, beside outbound accounts). */
export function buildWebdavCardHtml(webdavStatus) {
  const isRunning = !!webdavStatus.running;
  const webdavPillClass = isRunning ? 'running' : 'stopped';
  const webdavPillText = isRunning ? t('chassis.running', 'Running') : t('chassis.stopped', 'Stopped');
  const qc = webdavStatus.quick_connect || {};
  const proxyUrl = `${window.location.origin}${webdavStatus.proxy_url || '/webdav/'}`;
  return `
    <div class="webdav-server-card" id="mgmt-webdav-card">
      <div class="webdav-card-header">
        <div class="webdav-header-title">
          <svg class="ic" style="width:18px; height:18px; fill:currentColor; color:var(--lt-ink-brand, var(--brand, #33cdb8));"><use href="#i-globe"/></svg>
          <span>${t('chassis.webdav_title', 'WebDAV file server')}</span>
          <span class="webdav-status-pill ${webdavPillClass}">${webdavPillText}</span>
        </div>
        <div class="cv-row-7">
          <button class="btn-pill-toggle" id="btn-webdav-toggle">
            ${isRunning ? t('chassis.stop', 'Stop') : t('chassis.start', 'Start')}
          </button>
          <button class="btn-pill-toggle" id="btn-webdav-restart" title="${t('ui.restart_webdav_server', 'Restart WebDAV server')}" data-i18n-title="ui.restart_webdav_server">
            ${ico('↺')} ${t('chassis.restart', 'Restart')}
          </button>
          <button class="btn-pill-toggle" id="btn-webdav-config-open" title="${t('ui.configure_webdav_settings', 'Configure WebDAV settings')}" data-i18n-title="ui.configure_webdav_settings">
            ${ico('⚙️')} ${t('chassis.settings', 'Settings')}
          </button>
        </div>
      </div>

      <div class="cv-row-xs-muted">
        <span>${t('chassis.port', 'Port:')} <strong class="cv-strong">${webdavStatus.port}</strong></span>
        <span>${t('chassis.root_path', 'Root folder:')} <code class="cv-accent">${escapeHtml(webdavStatus.root_path)}</code></span>
        <span>${t('chassis.mode', 'Mode:')} <strong class="cv-strong">${escapeHtml(accessWords(webdavStatus.read_only))}</strong></span>
        <span>${t('chassis.auth', 'Sign-in:')} <strong class="cv-strong">${escapeHtml(t('webdav.auth_accounts', 'Kiboto accounts'))}</strong></span>
      </div>

      <!-- Quick Connect Grid -->
      <div class="webdav-quickconnect-grid">
        <div class="webdav-qc-item">
          <div class="webdav-qc-label">
            <span>${ico('🍏')} ${t('chassis.qc_finder', 'macOS Finder (⌘K)')}</span>
            <button class="btn-qc-copy" data-copy="${escapeHtml(qc.macos || '')}" title="${t('ui.copy_command', 'Copy command')}" data-i18n-title="ui.copy_command">${ico('📋')} ${t('chassis.copy', 'Copy')}</button>
          </div>
          <div class="webdav-qc-code">
            <span>${escapeHtml(qc.macos || '')}</span>
          </div>
        </div>

        <div class="webdav-qc-item">
          <div class="webdav-qc-label">
            <span>${ico('🪟')} ${t('chassis.qc_windows', 'Windows: map network drive')}</span>
            <button class="btn-qc-copy" data-copy="${escapeHtml(qc.windows || '')}" title="${t('ui.copy_command', 'Copy command')}" data-i18n-title="ui.copy_command">${ico('📋')} ${t('chassis.copy', 'Copy')}</button>
          </div>
          <div class="webdav-qc-code">
            <span>${escapeHtml(qc.windows || '')}</span>
          </div>
        </div>

        <div class="webdav-qc-item">
          <div class="webdav-qc-label">
            <span>${ico('📱')} ${t('chassis.qc_mobile', 'Files app (iOS & Android)')}</span>
            <button class="btn-qc-copy" data-copy="${escapeHtml(qc.ios || '')}" title="${t('ui.copy_url', 'Copy URL')}" data-i18n-title="ui.copy_url">${ico('📋')} ${t('chassis.copy', 'Copy')}</button>
          </div>
          <div class="webdav-qc-code">
            <span>${escapeHtml(qc.ios || '')}</span>
          </div>
        </div>

        <div class="webdav-qc-item">
          <div class="webdav-qc-label">
            <span>${ico('🌐')} ${t('chassis.qc_proxy', 'Through Kiboto (reverse proxy)')}</span>
            <button class="btn-qc-copy" data-copy="${escapeHtml(proxyUrl)}" title="${t('ui.copy_proxy_url', 'Copy proxy URL')}" data-i18n-title="ui.copy_proxy_url">${ico('📋')} ${t('chassis.copy', 'Copy')}</button>
          </div>
          <div class="webdav-qc-code">
            <span>${escapeHtml(proxyUrl)}</span>
          </div>
        </div>
      </div>
    </div>
  `;
}

export function renderWebdavCard(host, webdavStatus, onRefresh = () => {}) {
  if (!host || !webdavStatus) return false;
  const isRunning = !!webdavStatus.running;
  host.innerHTML = buildWebdavCardHtml(webdavStatus);
  const container = host;

  // Event bindings
  // WebDAV toggle
  container.querySelector('#btn-webdav-toggle')?.addEventListener('click', async () => {
    try {
      await api.post('/api/webdav/toggle', { enabled: !isRunning });
      showToast(
        isRunning
          ? t('webdav.stopped_toast', 'WebDAV server stopped.')
          : t('webdav.started_toast', 'WebDAV server started on port {port}.', { port: webdavStatus.port }),
        'info'
      );
      onRefresh();
    } catch (e) {
      showToast(
        t('toast.failed_toggle_webdav', 'Failed to toggle WebDAV: {error}', {
          error: e.message || t('toast.unknown_error', 'Unknown error'),
        }),
        'error'
      );
    }
  });

  // WebDAV restart
  container.querySelector('#btn-webdav-restart')?.addEventListener('click', async () => {
    try {
      await api.post('/api/webdav/restart');
      showToast(t('toast.webdav_server_restarted', 'WebDAV server restarted.'), 'info');
      onRefresh();
    } catch (e) {
      showToast(
        t('toast.failed_restart_webdav', 'Failed to restart WebDAV: {error}', {
          error: e.message || t('toast.unknown_error', 'Unknown error'),
        }),
        'error'
      );
    }
  });

  // WebDAV settings modal open
  container.querySelector('#btn-webdav-config-open')?.addEventListener('click', () => {
    openWebdavConfigModal(webdavStatus, () => onRefresh());
  });

  // Quick Connect copy buttons
  container
    .querySelector('#mgmt-webdav-card')
    ?.querySelectorAll('.btn-qc-copy')
    .forEach((btn) => {
      btn.addEventListener('click', async () => {
        const text = btn.dataset.copy;
        if (text) {
          const ok = await copyTextToClipboard(text);
          if (ok) {
            showToast(t('toast.copied_to_clipboard_3', 'Copied to clipboard!'), 'info');
          } else {
            showToast(t('toast.failed_to_copy_to_clipboard', 'Failed to copy to clipboard'), 'warn');
          }
        }
      });
    });
  return true;
}

export async function fetchAndRenderRemoteStorage(container) {
  if (!container) return;
  container.innerHTML = `
    <div class="cv-muted-center">
      <div class="loader-spinner cv-x-6"></div>
      ${t('chassis.reading_clouds', 'Reading cloud drives…')}
    </div>
  `;

  try {
    // WebDAV and SFTP are ways into this NAS: they are on Shared folders now (SET-22 Storage 3)
    const remotes = await api.get('/api/remotes');

    // Settings supplies its own Connect button alongside Refresh.
    const showConnect = !container
      .closest('#mgmt-pane-storage-remotes')
      ?.querySelector('#btn-add-cloud-remote:not([hidden])');
    let remotesHtml = '';
    if (!remotes || remotes.length === 0) {
      remotesHtml = `
        <div class="cv-box-center">
          <div class="cv-fs32">☁️</div>
          <div class="cv-fs14-bold-strong">${t('chassis.no_remotes', 'No cloud drives connected')}</div>
          <div class="cv-xs-muted-3">
            ${t('chassis.no_remotes_desc', 'Connect your cloud storage (Amazon S3, Backblaze B2, Google Drive, OneDrive, SFTP) to open it in Files under /mnt/remotes.')}
          </div>
          ${
            showConnect
              ? `<button class="btn-pill-toggle btn-trigger-new-remote is-primary">
            ${ico('☁️')} ${t('chassis.connect_first', 'Connect a cloud drive')}
          </button>`
              : ''
          }
        </div>
      `;
    } else {
      const cards = remotes
        .map((r) => {
          const icon = PROVIDER_ICONS[r.type] || PROVIDER_ICONS.unknown;
          const isMounted = r.is_mounted;
          const statusText = isMounted
            ? escapeHtml(t('chassis.connected_at', 'Connected at {path}', { path: r.mount_path }))
            : t('chassis.not_connected', 'Not connected');
          const statusCls = isMounted ? 'mounted' : '';

          return `
          <div class="remote-card" data-remote-name="${escapeHtml(r.name)}">
            <div class="remote-card-header">
              <div class="remote-title-wrap">
                <span class="remote-icon">${icon}</span>
                <div>
                  <div class="remote-name">${escapeHtml(r.name)}</div>
                  <div class="remote-mount-status ${statusCls}">${statusText}</div>
                </div>
              </div>
              <span class="remote-type-tag">${escapeHtml(r.type)}</span>
            </div>

            <div class="cv-xs-muted-mono-box">
              /mnt/remotes/${escapeHtml(r.name)}
            </div>

            <div class="remote-card-actions">
              <div>
                ${
                  isMounted
                    ? `
                  <button class="btn-remote-reveal btn-pill-toggle" data-path="${escapeHtml(r.mount_path)}" title="${t('ui.open_in_file_explorer', 'Open in Files')}" data-i18n-title="ui.open_in_file_explorer" style="background: rgba(51,205,184,0.15); color: var(--kb-text-accent); border-color: rgba(51,205,184,0.3);">
                    ${ico('📂')} ${t('ui.open_in_file_explorer', 'Open in Files')}
                  </button>
                `
                    : `
                  <button class="btn-remote-mount btn-pill-toggle" data-name="${escapeHtml(r.name)}" title="${t('ui.mount_to_mnt_remotes', 'Mount to /mnt/remotes')}" data-i18n-title="ui.mount_to_mnt_remotes" style="background: var(--lt-b-3bf58b1f, rgba(59,245,139,0.12)); color: var(--lt-t-3bf58bff, #3bf58b); border-color: var(--lt-r-3bf58b40, rgba(59,245,139,0.25));">
                    ${ico('▶')} ${t('chassis.mount', 'Mount')}
                  </button>
                `
                }
              </div>
              <div class="cv-row-8">
                ${
                  isMounted
                    ? `
                  <button class="btn-remote-unmount btn-pill-toggle" data-name="${escapeHtml(r.name)}" title="${t('ui.unmount_from_system', 'Unmount from system')}" data-i18n-title="ui.unmount_from_system">
                    ${ico('⏹')} ${t('chassis.unmount', 'Unmount')}
                  </button>
                `
                    : ''
                }
                <button class="btn-remote-delete btn-pill-toggle is-danger" data-name="${escapeHtml(r.name)}" title="${t('ui.delete_remote', 'Delete remote')}" data-i18n-title="ui.delete_remote">
                  🗑
                </button>
              </div>
            </div>
          </div>
        `;
        })
        .join('');

      remotesHtml = `
        <div class="remotes-grid">
          ${cards}
        </div>
      `;
    }

    container.innerHTML = `
      <div class="remote-storage-container">
        <!-- Section 3: Connected Cloud & Remote Drives -->
        <div class="cv-col-3">
          <div class="cv-row-2">
            <div class="cv-fs13-bold-strong">
              ${t('chassis.remotes_count', 'Connected cloud drives ({count})', { count: remotes ? remotes.length : 0 })}
            </div>
            ${
              showConnect && remotes?.length
                ? `<button class="btn-pill-toggle btn-trigger-new-remote" style="background: rgba(51,205,184,0.15); color: var(--kb-text-accent); border-color: rgba(51,205,184,0.3);" title="${t('ui.connect_new_cloud_remote', 'Connect New Cloud Remote')}" data-i18n-title="ui.connect_new_cloud_remote">
              ${ico('☁️')} ${t('chassis.add_remote', 'Add cloud drive')}
            </button>`
                : ''
            }
          </div>
          ${remotesHtml}
        </div>
      </div>
    `;

    // "+ Connect First Cloud Remote" CTA button(s)
    container.querySelectorAll('.btn-trigger-new-remote').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.preventDefault();
        openNewCloudRemoteModal(() => fetchAndRenderRemoteStorage(container));
      });
    });

    // Open in File Explorer
    container.querySelectorAll('.btn-remote-reveal').forEach((btn) => {
      btn.addEventListener('click', () => {
        const path = btn.dataset.path || `/mnt/remotes/${btn.dataset.name || ''}`;
        KibotoEventBus.emit('window:open', { id: 'file-manager-window', path });
        KibotoEventBus.emit('fm:refresh');
        showToast(t('toast.opened_in_file_explorer', 'Opened {path} in Files', { path: path }), 'info');
      });
    });

    // Mount remote
    container.querySelectorAll('.btn-remote-mount').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const name = btn.dataset.name;
        btn.textContent = t('ui.mounting', 'Mounting…');
        btn.disabled = true;
        try {
          await api.post(`/api/remotes/${name}/mount`, {});
          showToast(
            t('toast.remote_mounted_to_mnt_remotes', "Remote '{name}' mounted to /mnt/remotes/{name}", { name: name }),
            'info'
          );
          fetchAndRenderRemoteStorage(container);
          KibotoEventBus.emit('fm:refresh');
          KibotoEventBus.emit('storage:mount_changed', { name, path: `/mnt/remotes/${name}`, action: 'mount' });
        } catch (e) {
          showToast(
            t('toast.mount_failed', 'Mount failed: {message}', { message: e.message || t('ui.error', 'Error') }),
            'error'
          );
          fetchAndRenderRemoteStorage(container);
        }
      });
    });

    // Unmount remote
    container.querySelectorAll('.btn-remote-unmount').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const name = btn.dataset.name;
        btn.textContent = t('ui.unmounting', 'Unmounting…');
        btn.disabled = true;
        try {
          await api.post(`/api/remotes/${name}/unmount`);
          showToast(t('toast.remote_unmounted', "Remote '{name}' unmounted.", { name: name }), 'info');
          fetchAndRenderRemoteStorage(container);
          KibotoEventBus.emit('fm:refresh');
          KibotoEventBus.emit('storage:mount_changed', { name, path: `/mnt/remotes/${name}`, action: 'unmount' });
        } catch (e) {
          showToast(
            t('toast.unmount_failed', 'Unmount failed: {message}', { message: e.message || t('ui.error', 'Error') }),
            'error'
          );
          fetchAndRenderRemoteStorage(container);
        }
      });
    });

    // Delete remote
    container.querySelectorAll('.btn-remote-delete').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.preventDefault();
        e.stopPropagation();
        const name = btn.dataset.name;
        showConfirmToast(
          t('remotes.delete_confirm_title', 'Delete cloud remote'),
          t(
            'remotes.delete_confirm_msg',
            `Are you sure you want to remove remote '${name}'? This will unmount the filesystem and delete its stored credentials.`
          ).replace('{name}', escapeHtml(name)),
          async () => {
            try {
              await api.delete(`/api/remotes/${name}`);
              showToast(t('remotes.deleted', `Remote '${name}' deleted successfully.`), 'info');
              fetchAndRenderRemoteStorage(container);
              KibotoEventBus.emit('fm:refresh');
              KibotoEventBus.emit('storage:mount_changed', { name, path: `/mnt/remotes/${name}`, action: 'delete' });
            } catch (err) {
              showToast(t('remotes.delete_failed', `Failed to delete remote: ${err.message || 'Error'}`), 'error');
            }
          },
          null,
          {
            okText: t('remotes.delete_btn', 'Delete remote'),
            cancelText: t('common.cancel', 'Cancel'),
            icon: '🗑️',
          }
        );
      });
    });
  } catch (err) {
    console.error('[Kiboto] Failed to fetch remote storage:', err);
    container.innerHTML = `
      <div style="text-align:center; padding:30px; color:var(--alert, var(--lt-t-ef4444ff, #ef4444));">
        ${escapeHtml(t('chassis.remotes_failed', 'Could not load cloud drives: {error}', { error: err.message || t('toast.unknown_error', 'Unknown error') }))}
      </div>
    `;
    return false;
  }
}

export function openWebdavConfigModal(currentConfig, onSuccess) {
  const modal = document.getElementById('modal-webdav-config');
  if (!modal) return;

  const portInput = /** @type {HTMLInputElement} */ (document.getElementById('webdav-cfg-port'));
  const rootInput = /** @type {HTMLInputElement} */ (document.getElementById('webdav-cfg-root'));
  const userInput = /** @type {HTMLInputElement} */ (document.getElementById('webdav-cfg-user'));
  const passInput = /** @type {HTMLInputElement} */ (document.getElementById('webdav-cfg-pass'));
  const roToggle = /** @type {HTMLInputElement} */ (document.getElementById('webdav-cfg-readonly-toggle'));

  if (portInput) portInput.value = currentConfig?.port || 8084;
  if (rootInput) rootInput.value = currentConfig?.root_path || '/mnt/user';
  if (userInput) userInput.value = currentConfig?.username || 'admin';
  if (passInput) passInput.value = '';
  if (roToggle) roToggle.checked = currentConfig?.read_only ?? false;

  modal.classList.add('open');
  modal.style.display = 'flex';

  const close = () => {
    modal.classList.remove('open');
    modal.style.display = 'none';
  };
  const cBtn = document.getElementById('modal-webdav-close-btn');
  const canBtn = document.getElementById('modal-webdav-cancel-btn');
  if (cBtn) cBtn.onclick = close;
  if (canBtn) canBtn.onclick = close;

  const form = document.getElementById('webdav-config-form');
  if (form) {
    form.onsubmit = async (e) => {
      e.preventDefault();
      const payload = {
        port: Number(portInput.value),
        root_path: rootInput.value.trim(),
        username: userInput.value.trim(),
        read_only: roToggle.checked,
      };
      if (passInput.value.trim()) {
        payload.password = passInput.value; // as typed: WebDAV clients send it untrimmed
      }
      try {
        await api.post('/api/webdav/config', payload);
        close();
        showToast(
          t(
            'toast.webdav_configuration_saved_and_server_restarted',
            'WebDAV configuration saved and server restarted!'
          ),
          'info'
        );
        if (onSuccess) onSuccess();
      } catch (err) {
        showToast(
          t('toast.error_saving_webdav', 'Error saving WebDAV config: {error}', {
            error: err.message || t('toast.unknown_error', 'Unknown error'),
          }),
          'error'
        );
      }
    };
  }
}

let _providersCache = null;

/** Tests give different provider lists; the list is otherwise read once per page. */
export function resetRemoteProvidersForTesting() {
  _providersCache = null;
}

let _cloudRemoteDom = null;
const _cloudRemoteEscCleanups = new WeakMap();
function ensureCloudRemoteDom() {
  if (document.getElementById('modal-new-cloud-remote')) return Promise.resolve();
  _cloudRemoteDom ||= Promise.all([
    import('../windows/cloud-remote.html?raw'),
    import('../styles/sheet-lazy.css'),
  ]).then(
    ([{ default: markup }]) => markup,
    (err) => {
      _cloudRemoteDom = null;
      throw err;
    }
  );
  return _cloudRemoteDom.then((markup) => {
    if (!document.getElementById('modal-new-cloud-remote')) {
      const slot = document.getElementById('cloud-remote-slot');
      if (slot) slot.insertAdjacentHTML('beforebegin', markup);
      else document.body.insertAdjacentHTML('beforeend', markup);
      slot?.remove();
      applyTranslations(document.getElementById('modal-new-cloud-remote') || document);
    }
  });
}

export async function openNewCloudRemoteModal(onSuccess) {
  if (!document.getElementById('modal-new-cloud-remote')) {
    await ensureCloudRemoteDom().catch(() => {});
  }
  const modal = document.getElementById('modal-new-cloud-remote');
  if (!modal) return;

  const winEl = document.getElementById('cloud-remote-window') || modal.querySelector('.smart-modal-window');
  const providerSelect = /** @type {HTMLSelectElement} */ (document.getElementById('new-remote-provider-select'));
  const descEl = document.getElementById('new-remote-provider-desc');
  const dynamicFields = document.getElementById('new-remote-dynamic-fields');
  const nameInput = /** @type {HTMLInputElement} */ (document.getElementById('new-remote-name'));
  const autoMountToggle = /** @type {HTMLInputElement} */ (document.getElementById('new-remote-auto-mount'));
  const errorBox = document.getElementById('new-remote-error-box');
  const testResult = document.getElementById('new-remote-test-result');
  const testBtn = /** @type {HTMLButtonElement} */ (document.getElementById('new-remote-test-btn'));

  if (errorBox) errorBox.style.display = 'none';
  if (testResult) testResult.style.display = 'none';
  if (nameInput) nameInput.value = '';
  if (testBtn) {
    testBtn.classList.remove('tested-green');
    testBtn.disabled = false;
    testBtn.textContent = t('chassis.test_connection', 'Test connection');
  }

  modal.classList.remove('window-minimized');
  modal.classList.add('open');
  modal.style.removeProperty('display');
  modal.style.setProperty('display', 'flex', 'important');

  if (winEl) {
    winEl.classList.remove('window-minimized');
    winEl.style.removeProperty('display');
  }

  let _currentOAuthSession = null;
  let _oauthPollTimer = null;
  let _focusListener = null;

  // Clean up any prior Escape listener if opened twice without closing
  const prevEscCleanup = _cloudRemoteEscCleanups.get(modal);
  if (prevEscCleanup) {
    _cloudRemoteEscCleanups.delete(modal);
    prevEscCleanup();
  }

  const onEsc = (e) => {
    if (e.key === 'Escape' && modal.classList.contains('open')) {
      e.preventDefault();
      close();
    }
  };

  const close = () => {
    if (_oauthPollTimer) {
      clearInterval(_oauthPollTimer);
      _oauthPollTimer = null;
    }
    if (_focusListener && typeof window !== 'undefined' && window.removeEventListener) {
      window.removeEventListener('focus', _focusListener);
      _focusListener = null;
    }
    if (typeof document !== 'undefined') {
      document.removeEventListener('keydown', onEsc);
    }
    _cloudRemoteEscCleanups.delete(modal);
    if (_currentOAuthSession && _currentOAuthSession.session_id) {
      api.delete(`/api/remotes/oauth/${_currentOAuthSession.session_id}`).catch(() => {});
      _currentOAuthSession = null;
    }
    modal.classList.remove('open');
    modal.style.setProperty('display', 'none', 'important');
  };

  if (typeof document !== 'undefined') {
    document.addEventListener('keydown', onEsc);
    _cloudRemoteEscCleanups.set(modal, () => document.removeEventListener('keydown', onEsc));
  }

  const cBtn = document.getElementById('modal-remote-close-btn');
  const canBtn = document.getElementById('modal-remote-cancel-btn');
  if (cBtn) cBtn.onclick = close;
  if (canBtn) canBtn.onclick = close;
  modal.onclick = (e) => {
    if (e.target === modal) close();
  };
  (providerSelect || cBtn)?.focus();

  try {
    if (!_providersCache) {
      _providersCache = await api.get('/api/remotes/providers');
    }
    const providers = _providersCache || [];

    if (providerSelect) {
      providerSelect.innerHTML = providers
        .map(
          (p) => `
        <option value="${p.type}">${p.name} (${p.category})</option>
      `
        )
        .join('');

      const renderFields = () => {
        if (_oauthPollTimer) {
          clearInterval(_oauthPollTimer);
          _oauthPollTimer = null;
        }
        if (_focusListener && typeof window !== 'undefined' && window.removeEventListener) {
          window.removeEventListener('focus', _focusListener);
          _focusListener = null;
        }
        if (_currentOAuthSession && _currentOAuthSession.session_id) {
          api.delete(`/api/remotes/oauth/${_currentOAuthSession.session_id}`).catch(() => {});
          _currentOAuthSession = null;
        }

        const selectedType = providerSelect.value;
        const prov = providers.find((p) => p.type === selectedType) || providers[0];
        if (descEl) descEl.textContent = prov ? prov.description || '' : '';
        if (testResult) testResult.style.display = 'none';
        if (errorBox) errorBox.style.display = 'none';

        if (dynamicFields && prov) {
          const isOAuthProv =
            prov.type === 'onedrive' ||
            prov.type === 'drive' ||
            prov.type === 'dropbox' ||
            prov.type === 'box' ||
            Boolean(prov.authorize_cmd);
          const provTitle =
            prov.type === 'onedrive'
              ? 'Microsoft OneDrive'
              : prov.type === 'drive'
                ? 'Google Drive'
                : prov.type === 'dropbox'
                  ? 'Dropbox'
                  : prov.type === 'box'
                    ? 'Box.com'
                    : prov.name;
          const brandBtnLabel =
            prov.type === 'onedrive'
              ? '1-Click Authorize with Microsoft'
              : prov.type === 'drive'
                ? '1-Click Authorize with Google'
                : prov.type === 'dropbox'
                  ? '1-Click Authorize with Dropbox'
                  : prov.type === 'box'
                    ? '1-Click Authorize with Box'
                    : `1-Click Authorize with ${prov.name}`;

          const oauthAssistantHtml = isOAuthProv
            ? `
            <div class="oauth-assistant-card" style="margin-bottom: 16px; padding: 14px 16px; background: rgba(51, 205, 184, 0.08); border: 1px solid rgba(51, 205, 184, 0.28); border-radius: 10px; box-shadow: var(--kb-elev-2, 0 4px 20px rgba(0,0,0,0.25));">
              <div class="cv-row-box-2">
                <div class="cv-row-3">
                  <span class="cv-fs18">🔑</span>
                  <span class="cv-fs13-bold-strong-2">${escapeHtml(t('chassis.oauth_connect', 'Connect {name}', { name: provTitle }))}</span>
                </div>
                <span style="font-size: var(--kb-fs-xs); padding: 2px 8px; background: rgba(34, 197, 94, 0.15); color: var(--lt-t-4ade80ff, #4ade80); border: 1px solid rgba(34, 197, 94, 0.3); border-radius: 12px; font-weight: 600;">
                  ${t('chassis.oauth_badge', 'Sign in here, no terminal needed')}
                </span>
              </div>

              <!-- Auth Mode Switcher (Tabs) -->
              <div class="cv-row-box-3">
                <button type="button" class="cv-oauth-tab" id="tab-oauth-desktop" style="flex: 1; padding: 6px 10px; font-size: var(--kb-fs-xs); font-weight: 700; border-radius: 4px; border: none; cursor: pointer; background: var(--role-primary, #0a7a70); color: var(--role-on-primary, #fff); display: flex; align-items: center; justify-content: center; gap: 6px; transition: 0.15s; transition-property: background-color, border-color, color, box-shadow, opacity, transform;">
                  <span>${ico('💻')} ${t('chassis.oauth_tab_desktop', 'On this computer')}</span>
                </button>
                <button type="button" id="tab-oauth-qr" class="btn-pill-toggle is-ghost is-small cv-grow" style="display: flex;">
                  <span>${ico('📱')} ${t('chassis.oauth_tab_qr', 'With a phone (QR code)')}</span>
                </button>
              </div>

              <!-- Step 1: Desktop Panel -->
              <div id="oauth-desktop-panel">
                <button type="button" class="cv-oauth-btn" id="btn-oauth-browser" style="width: 100%; display: flex; align-items: center; justify-content: center; gap: 8px; padding: 11px 16px; background: linear-gradient(135deg, var(--role-primary, #0a7a70) 0%, var(--role-primary-pressed, #08695f) 100%); border: 1px solid var(--kb-line-20); color: var(--role-on-primary, #fff); border-radius: 7px; font-size: var(--kb-fs-xs); font-weight: 700; cursor: pointer; box-shadow: var(--kb-elev-1, 0 4px 14px rgba(10, 122, 112, 0.35)); transition: 0.2s; transition-property: background-color, border-color, color, box-shadow, opacity, transform;">
                  <span>🌐 ${escapeHtml(brandBtnLabel)}</span>
                </button>

                <div style="margin-top: 8px; margin-bottom: 12px; padding: 8px 10px; background: rgba(51, 205, 184, 0.07); border: 1px dashed rgba(51, 205, 184, 0.28); border-radius: 6px; font-size: var(--kb-fs-xs); color: var(--kb-text-soft); line-height: 1.45;">
                  <strong class="cv-accent">${ico('📌')} ${t('chassis.oauth_expect', 'What to expect:')}</strong> ${t('chassis.oauth_expect_1', 'After you approve the sign-in, the new tab shows')} <code style="color:var(--kb-text-crit); background:rgba(239,68,68,0.15); padding:1px 4px; border-radius:3px;">This site can't be reached (localhost:53682)</code>. <strong>${t('chassis.oauth_expect_2', 'That is normal.')}</strong> ${t('chassis.oauth_expect_3', 'Copy the address from that tab and paste it in step 2 below.')}
                </div>
              </div>

              <!-- Step 1: Mobile QR Code Panel -->
              <div class="cv-x-7" id="oauth-qr-panel" style="display: none;">
                <div id="oauth-qr-box" style="display: flex; flex-direction: column; align-items: center; justify-content: center; padding: 12px; background: var(--kb-shade-35); border: 1px dashed rgba(51, 205, 184, 0.35); border-radius: 8px;">
                  <div id="oauth-qr-target" style="display: inline-flex; align-items: center; justify-content: center; padding: 8px; background: #ffffff; border-radius: 8px; min-width: 140px; min-height: 140px; box-shadow: var(--kb-elev-2, 0 4px 14px rgba(0,0,0,0.6));">
                    <div style="font-size: var(--kb-fs-xs); color: var(--lt-t-0a7a70ff, #0a7a70); font-weight: 600;">${ico('⏳')} ${t('chassis.qr_loading', 'Making the QR code…')}</div>
                  </div>
                  <div class="cv-row-xs-semi">
                    <span>${ico('📱')} ${t('chassis.qr_scan', 'Scan with your phone or tablet camera to sign in')}</span>
                    <button type="button" id="btn-oauth-qr" class="btn-pill-toggle is-small" title="${t('ui.refresh_qr_code', 'Refresh QR code')}" data-i18n-title="ui.refresh_qr_code">${ico('🔄')} ${t('common.refresh', 'Refresh')}</button>
                  </div>
                </div>
              </div>

              <!-- Status feedback pill -->
              <div class="cv-xs-box" id="oauth-assistant-status" style="display: none;"></div>

              <!-- Step 2: Code Relay Input & Complete button -->
              <div class="cv-box-2" id="oauth-step2-box">
                <div class="cv-row-xs-bold">
                  <span class="cv-accent">${t('chassis.step2', 'Step 2:')}</span>
                  <span>${t('chassis.step2_title', 'If the browser says “This site can’t be reached”, paste the address from its address bar here:')}</span>
                </div>
                <div class="cv-xs-muted-4">
                  ${t('chassis.step2_desc', 'When the sign-in finishes, copy the full address from the browser’s address bar and paste it below:')}
                </div>
                <div class="cv-row-8">
                  <input type="text" id="oauth-redirect-url" class="tz-select-input cv-xs-mono-grow" placeholder="http://localhost:53682/?code=M.R3_… or full redirect URL" />
                  <button type="button" id="btn-oauth-paste" class="btn-pill-toggle is-small cv-x-8">
                    ${ico('📋')} ${t('chassis.paste', 'Paste')}
                  </button>
                </div>
                <button type="button" class="cv-oauth-exchange" id="btn-oauth-exchange" style="margin-top: 10px; width: 100%; padding: 10px 14px; background: var(--ok2, #22c55e); color: var(--accent-contrast-fg); font-size: var(--kb-fs-xs); font-weight: 700; border: none; border-radius: 6px; cursor: pointer; display: flex; align-items: center; justify-content: center; gap: 6px; box-shadow: 0 4px 14px rgba(34, 197, 94, 0.3);">
                  <span>${ico('✓')} ${t('chassis.oauth_finish', 'Finish sign-in')}</span>
                </button>
              </div>
            </div>
          `
            : '';

          const isFullWidthField = (f) =>
            f.type === 'textarea' ||
            /(endpoint|url|token|json|key_file|config|root_folder)/i.test(String(f.name || ''));
          const fieldsHtml = (prov.fields || [])
            .map((f) => {
              const cls = isFullWidthField(f) ? 'ncr-field ncr-field--full' : 'ncr-field';
              if (f.type === 'select') {
                const opts = (f.options || [])
                  .map((o) => `<option value="${o}" ${o === f.default ? 'selected' : ''}>${o}</option>`)
                  .join('');
                return `
                <div class="${cls}">
                  <label class="cv-xs-bold-muted-3" for="ncr-f-${escapeHtml(f.name)}">${escapeHtml(f.label)}</label>
                  <select name="${escapeHtml(f.name)}" id="ncr-f-${escapeHtml(f.name)}" class="tz-select-input cv-size">
                    ${opts}
                  </select>
                </div>
              `;
              } else if (f.type === 'textarea') {
                return `
                <div class="${cls}">
                  <div class="cv-row-9">
                    <label class="cv-xs-bold-muted-4" for="ncr-f-${escapeHtml(f.name)}">
                      ${escapeHtml(f.label)} ${f.required ? '<span style="color:var(--crit,#ef4444);">*</span>' : ''}
                    </label>
                    ${
                      prov.authorize_cmd
                        ? `
                      <button type="button" class="remote-copy-cmd-btn" data-cmd="${escapeHtml(prov.authorize_cmd)}" style="background:rgba(51,205,184,0.15); border:1px solid rgba(51,205,184,0.3); color:var(--kb-text-accent); font-size:var(--kb-fs-xs); font-weight:600; padding:2px 8px; border-radius:4px; cursor:pointer;">
                        ${ico('📋')} ${escapeHtml(t('chassis.copy_cmd', 'Copy: {cmd}', { cmd: prov.authorize_cmd }))}
                      </button>
                    `
                        : ''
                    }
                  </div>
                  <textarea
                    name="${escapeHtml(f.name)}"
                    id="ncr-f-${escapeHtml(f.name)}"
                    placeholder="${escapeHtml(f.placeholder || '')}"
                    class="tz-select-input cv-mono"
                    rows="4"
                   
                    ${f.required ? 'required' : ''}>${escapeHtml(f.default != null ? String(f.default) : '')}</textarea>
                  ${f.help ? `<div class="cv-xs-muted-5">${escapeHtml(f.help)}</div>` : ''}
                </div>
              `;
              } else {
                return `
                <div class="${cls}">
                  <label class="cv-xs-bold-muted-3" for="ncr-f-${escapeHtml(f.name)}">
                    ${escapeHtml(f.label)} ${f.required ? '<span style="color:var(--crit,#ef4444);">*</span>' : ''}
                  </label>
                  <input type="${f.type === 'password' ? 'password' : 'text'}"
                    name="${escapeHtml(f.name)}"
                    id="ncr-f-${escapeHtml(f.name)}"
                    placeholder="${escapeHtml(f.placeholder || '')}"
                    value="${escapeHtml(f.default != null ? String(f.default) : '')}"
                    class="tz-select-input cv-size"
                   
                    ${f.required ? 'required' : ''} />
                </div>
              `;
              }
            })
            .join('');

          dynamicFields.innerHTML = oauthAssistantHtml + fieldsHtml;

          // Bind OAuth Assistant if present
          if (isOAuthProv) {
            const browserBtn = /** @type {HTMLButtonElement} */ (dynamicFields.querySelector('#btn-oauth-browser'));
            const qrBtn = /** @type {HTMLButtonElement} */ (dynamicFields.querySelector('#btn-oauth-qr'));
            const pasteBtn = dynamicFields.querySelector('#btn-oauth-paste');
            const exchangeBtn = /** @type {HTMLButtonElement} */ (dynamicFields.querySelector('#btn-oauth-exchange'));
            const urlInput = /** @type {HTMLInputElement} */ (dynamicFields.querySelector('#oauth-redirect-url'));
            const statusEl = dynamicFields.querySelector('#oauth-assistant-status');
            const qrBox = dynamicFields.querySelector('#oauth-qr-box');
            const qrTarget = dynamicFields.querySelector('#oauth-qr-target');
            const step2Box = dynamicFields.querySelector('#oauth-step2-box');
            const tabDesktop = dynamicFields.querySelector('#tab-oauth-desktop');
            const tabQr = dynamicFields.querySelector('#tab-oauth-qr');
            const desktopPanel = dynamicFields.querySelector('#oauth-desktop-panel');
            const qrPanel = dynamicFields.querySelector('#oauth-qr-panel');

            if (tabDesktop && tabQr) {
              tabDesktop.onclick = () => {
                tabDesktop.style.background = 'var(--role-primary, #0a7a70)';
                tabDesktop.style.color = 'var(--role-on-primary, #fff)';
                tabQr.style.background = 'transparent';
                tabQr.style.color = 'var(--role-n10, #95a8ab)';
                if (desktopPanel) desktopPanel.style.display = 'block';
                if (qrPanel) qrPanel.style.display = 'none';
              };
              tabQr.onclick = () => {
                tabQr.style.background = 'var(--role-primary, #0a7a70)';
                tabQr.style.color = 'var(--role-on-primary, #fff)';
                tabDesktop.style.background = 'transparent';
                tabDesktop.style.color = 'var(--role-n10, #95a8ab)';
                if (desktopPanel) desktopPanel.style.display = 'none';
                if (qrPanel) qrPanel.style.display = 'block';
                if (qrBox) qrBox.style.display = 'block';
                startOAuth(true);
              };
            }

            const applyAcquiredToken = (token, drive_id = '', drive_type = 'personal') => {
              const tokenArea = dynamicFields.querySelector('textarea[name="token"]');
              if (tokenArea) {
                tokenArea.value = token;
                tokenArea.dispatchEvent(new Event('input', { bubbles: true }));
              }
              const driveType = dynamicFields.querySelector('select[name="drive_type"]');
              if (driveType) {
                driveType.value = drive_type || 'personal';
                driveType.dispatchEvent(new Event('change', { bubbles: true }));
              }
              const driveIdInput = dynamicFields.querySelector('input[name="drive_id"]');
              if (driveIdInput && drive_id) {
                driveIdInput.value = drive_id;
                driveIdInput.dispatchEvent(new Event('input', { bubbles: true }));
              }
              if (nameInput && !nameInput.value.trim()) {
                nameInput.value = prov.type === 'onedrive' ? 'onedrive-personal' : `${prov.type}-cloud`;
              }
              if (statusEl) {
                showNote(
                  statusEl,
                  'ok',
                  '✅',
                  t('chassis.oauth_ok', 'Signed in.'),
                  t(
                    'chassis.oauth_ok_desc',
                    'The sign-in is filled in below. Test the connection or save the cloud drive.'
                  )
                );
              }
              const desktopP = dynamicFields.querySelector('#oauth-desktop-panel');
              const qrP = dynamicFields.querySelector('#oauth-qr-panel');
              if (desktopP) desktopP.style.display = 'none';
              if (qrP) qrP.style.display = 'none';
              if (tabDesktop && tabDesktop.parentElement) tabDesktop.parentElement.style.display = 'none';
              if (qrBox) qrBox.style.display = 'none';
              if (step2Box) step2Box.style.display = 'none';
              showToast(
                t(
                  'toast.cloud_credentials_verified_token_auto_populated',
                  'Cloud credentials verified & token auto-populated!'
                ),
                'info'
              );
            };

            const renderQrCode = async (session) => {
              if (!qrTarget || !session) return;
              try {
                const origin =
                  typeof window !== 'undefined' && window.location && window.location.origin
                    ? window.location.origin
                    : 'http://127.0.0.1:8082';
                const mobileUrl = `${origin}/api/remotes/oauth/mobile-page?sid=${encodeURIComponent(session.session_id)}`;
                const { default: QRCode } = await import('qrcode');
                const svgStr = await QRCode.toString(mobileUrl, {
                  type: 'svg',
                  margin: 1,
                  width: 170,
                  color: { dark: '#000000', light: '#ffffff' },
                });
                qrTarget.innerHTML = svgStr;

                let directLink = qrBox ? qrBox.querySelector('.oauth-direct-links') : null;
                if (qrBox && !directLink) {
                  directLink = document.createElement('div');
                  directLink.className = 'oauth-direct-links';
                  directLink.style.cssText =
                    'margin-top: 8px; font-size: var(--kb-fs-xs); text-align: center; line-height: 1.5;';
                  qrBox.appendChild(directLink);
                }
                if (directLink) {
                  directLink.innerHTML = `
                    <div class="cv-xs-muted-6">${t('chassis.qr_cant', 'Can’t scan the QR code?')}</div>
                    <a class="cv-semi-accent" href="${escapeHtml(session.auth_url)}" target="_blank" rel="noopener noreferrer">
                      ${ico('🔗')} ${t('chassis.qr_direct', 'Open the sign-in page')}
                    </a>
                  `;
                }
              } catch (qErr) {
                qrTarget.innerHTML = `
                  <div class="cv-center">
                    <div class="cv-xs-crit">${t('chassis.qr_failed', 'Could not show the QR code')}</div>
                    <a class="cv-xs-semi-accent" href="${escapeHtml(session.auth_url)}" target="_blank" rel="noopener noreferrer">${t('chassis.qr_direct_link', 'Sign in directly instead')}</a>
                  </div>
                `;
              }
            };

            const qrReadyNote = () =>
              showNote(
                statusEl,
                'info',
                '📱',
                t('chassis.qr_ready', 'QR code ready:'),
                t('chassis.qr_ready_desc', 'Scan it with your phone camera to sign in there, or follow step 2 below.')
              );
            const signInOpenedNote = () =>
              showNote(
                statusEl,
                'info',
                '🌐',
                t('chassis.signin_opened', 'Sign-in window opened:'),
                t(
                  'chassis.signin_opened_desc',
                  'Sign in to your account. When the page says “This site can’t be reached”, copy the full address from the address bar and paste it in step 2 below.'
                )
              );

            const startOAuth = async (isQr = false, forceNew = false) => {
              // Reuse existing active session if available
              if (!forceNew && _currentOAuthSession && _currentOAuthSession.auth_url) {
                if (isQr) {
                  if (qrBox) qrBox.style.display = 'block';
                  await renderQrCode(_currentOAuthSession);
                  qrReadyNote();
                } else {
                  if (typeof window !== 'undefined' && window.open) {
                    window.open(_currentOAuthSession.auth_url, '_blank');
                  }
                  signInOpenedNote();
                  if (urlInput) {
                    setTimeout(() => urlInput.focus(), 200);
                  }
                }
                if (step2Box) step2Box.style.display = 'block';
                return;
              }

              // If forcing new and there was an existing session, delete it cleanly
              if (_currentOAuthSession && _currentOAuthSession.session_id) {
                api.delete(`/api/remotes/oauth/${_currentOAuthSession.session_id}`).catch(() => {});
                _currentOAuthSession = null;
              }

              if (browserBtn) {
                browserBtn.disabled = true;
                setLabel(browserBtn, '⏳', t('chassis.oauth_starting', 'Starting the sign-in…'));
              }
              if (qrBtn) qrBtn.disabled = true;
              if (qrTarget && isQr) {
                noteIn(
                  qrTarget,
                  t('chassis.qr_loading', 'Making the QR code…'),
                  'font-size: var(--kb-fs-xs); color: var(--lt-t-0a7a70ff, #0a7a70); font-weight: 600;'
                );
              }

              showNote(statusEl, 'busy', '⏳', '', t('chassis.oauth_starting', 'Starting the sign-in…'));

              try {
                const res = await api.post('/api/remotes/oauth/start', {
                  provider_type: prov.type,
                });

                if (res && res.auth_url) {
                  _currentOAuthSession = res;
                  if (step2Box) step2Box.style.display = 'block';

                  if (isQr) {
                    if (qrBox) qrBox.style.display = 'block';
                    await renderQrCode(res);
                    qrReadyNote();
                  } else {
                    if (typeof window !== 'undefined' && window.open) {
                      window.open(res.auth_url, '_blank');
                    }
                    signInOpenedNote();
                    if (urlInput) {
                      setTimeout(() => urlInput.focus(), 300);
                    }
                  }

                  if (_oauthPollTimer) clearInterval(_oauthPollTimer);
                  _oauthPollTimer = setInterval(async () => {
                    try {
                      if (!_currentOAuthSession?.session_id) return;
                      const st = await api.get(`/api/remotes/oauth/status/${_currentOAuthSession.session_id}`);
                      if (st && st.completed && st.token) {
                        clearInterval(_oauthPollTimer);
                        _oauthPollTimer = null;
                        applyAcquiredToken(st.token, st.drive_id, st.drive_type);
                      }
                    } catch (_) {}
                  }, 2500);
                }
              } catch (err) {
                showNote(
                  statusEl,
                  'error',
                  '❌',
                  '',
                  t('chassis.oauth_start_failed', 'Could not start the sign-in: {error}', {
                    error: err.message || t('toast.unknown_error', 'Unknown error'),
                  })
                );
                if (isQr && qrTarget) {
                  qrTarget.innerHTML = `
                    <div style="padding: 12px; text-align: center; color: var(--lt-t-ef4444ff, #ef4444); font-size: var(--kb-fs-xs);">
                      <div>${ico('❌')} ${escapeHtml(err.message || t('chassis.oauth_start_failed_short', 'Could not start the sign-in'))}</div>
                      <button type="button" class="btn-retry-qr" style="margin-top: 8px; padding: 4px 10px; font-size: var(--kb-fs-xs); background: rgba(239,68,68,0.2); border: 1px solid rgba(239,68,68,0.4); color: var(--kb-text-strong); border-radius: 4px; cursor: pointer;">${ico('🔄')} ${t('chassis.retry', 'Retry')}</button>
                    </div>
                  `;
                  const retryBtn = qrTarget.querySelector('.btn-retry-qr');
                  if (retryBtn) {
                    retryBtn.onclick = () => startOAuth(true, true);
                  }
                }
              } finally {
                if (browserBtn) {
                  browserBtn.disabled = false;
                  setLabel(browserBtn, '🌐', brandBtnLabel);
                }
                if (qrBtn) qrBtn.disabled = false;
              }
            };

            if (browserBtn) {
              browserBtn.onclick = () => {
                startOAuth(false, false);
              };
            }

            if (qrBtn) {
              qrBtn.onclick = () => {
                if (qrPanel) qrPanel.style.display = 'block';
                if (desktopPanel) desktopPanel.style.display = 'none';
                if (tabQr) {
                  tabQr.style.background = 'var(--role-primary, #0a7a70)';
                  tabQr.style.color = 'var(--role-on-primary, #fff)';
                }
                if (tabDesktop) {
                  tabDesktop.style.background = 'transparent';
                  tabDesktop.style.color = 'var(--role-n10, #95a8ab)';
                }
                startOAuth(true, true);
              };
            }

            if (pasteBtn && urlInput) {
              pasteBtn.onclick = async () => {
                try {
                  if (navigator.clipboard && navigator.clipboard.readText) {
                    const text = await navigator.clipboard.readText();
                    if (text && text.trim()) {
                      urlInput.value = text.trim();
                      showToast(t('toast.pasted_url_from_clipboard', 'Pasted URL from clipboard'), 'info');
                      if (exchangeBtn) {
                        exchangeBtn.focus();
                      }
                      return;
                    }
                  }
                } catch (_) {}
                showPromptToast(
                  t('chassis.paste_redirect_title', 'Paste the redirect address'),
                  t('chassis.paste_redirect_msg', 'Paste the address your browser went to after signing in:'),
                  '',
                  (manual) => {
                    if (manual && manual.trim()) {
                      urlInput.value = manual.trim();
                    }
                  },
                  null,
                  { placeholder: 'http://localhost:53682/...' }
                );
              };
            }

            // Smart clipboard watcher: detect when returning from authorization tab
            _focusListener = async () => {
              try {
                if (navigator.clipboard && navigator.clipboard.readText) {
                  const clip = await navigator.clipboard.readText();
                  if (
                    clip &&
                    (clip.includes('localhost:53682') || clip.includes('127.0.0.1:53682') || clip.includes('code='))
                  ) {
                    if (urlInput && !urlInput.value.trim()) {
                      urlInput.value = clip.trim();
                      showToast(
                        t(
                          'toast.detected_oauth_redirect_url_from_clipboard',
                          'Detected OAuth redirect URL from clipboard!'
                        ),
                        'info'
                      );
                      showNote(
                        statusEl,
                        'ok',
                        '📋',
                        t('chassis.clip_found', 'Sign-in address found on the clipboard.'),
                        t('chassis.clip_found_desc', 'It is filled in at step 2. Click “Finish sign-in” to finish.')
                      );
                      if (exchangeBtn) {
                        exchangeBtn.focus();
                      }
                    }
                  }
                }
              } catch (_) {}
            };
            if (typeof window !== 'undefined' && window.addEventListener) {
              window.addEventListener('focus', _focusListener);
            }

            if (exchangeBtn && urlInput) {
              exchangeBtn.onclick = async () => {
                const rawUrl = urlInput.value.trim();
                if (!rawUrl) {
                  showToast(
                    t('toast.please_paste_the_redirect_url_first', 'Please paste the redirect URL first'),
                    'warning'
                  );
                  return;
                }
                if (!_currentOAuthSession?.session_id) {
                  showToast(
                    t(
                      'toast.no_active_authorization_session_please_click',
                      'No active authorization session. Please click 1-Click Authorize first.'
                    ),
                    'warning'
                  );
                  return;
                }
                exchangeBtn.disabled = true;
                setLabel(exchangeBtn, '⏳', t('chassis.oauth_finishing', 'Finishing the sign-in…'));
                showNote(statusEl, 'busy', '⏳', '', t('chassis.oauth_finishing', 'Finishing the sign-in…'));

                try {
                  const exRes = await api.post('/api/remotes/oauth/exchange', {
                    session_id: _currentOAuthSession.session_id,
                    redirect_url: rawUrl,
                  });

                  if (exRes && exRes.token) {
                    if (_oauthPollTimer) {
                      clearInterval(_oauthPollTimer);
                      _oauthPollTimer = null;
                    }
                    applyAcquiredToken(exRes.token, exRes.drive_id, exRes.drive_type);
                  } else {
                    throw new Error(exRes?.error || 'Token exchange failed');
                  }
                } catch (err) {
                  showNote(
                    statusEl,
                    'error',
                    '❌',
                    '',
                    t('chassis.oauth_finish_failed', 'Could not finish the sign-in: {error}', {
                      error: err.message || t('toast.unknown_error', 'Unknown error'),
                    })
                  );
                } finally {
                  exchangeBtn.disabled = false;
                  setLabel(exchangeBtn, '✓', t('chassis.oauth_finish', 'Finish sign-in'));
                }
              };
            }
          }

          // Bind copy buttons inside dynamic fields
          dynamicFields.querySelectorAll('.remote-copy-cmd-btn').forEach((btn) => {
            btn.onclick = async (ev) => {
              ev.preventDefault();
              const cmd = btn.getAttribute('data-cmd');
              if (cmd) {
                const ok = await copyTextToClipboard(cmd);
                if (ok) {
                  setIconLabel(btn, '✅', t('ui.copied', 'Copied!'));
                  showToast(t('toast.copied_command', 'Copied command: {cmd}', { cmd: cmd }), 'info');
                  setTimeout(() => {
                    setLabel(btn, '📋', t('chassis.copy_cmd', 'Copy: {cmd}', { cmd }));
                  }, 2000);
                }
              }
            };
          });
        }
      };

      providerSelect.onchange = renderFields;
      renderFields();
    }

    // Bind Test Connection button
    if (testBtn) {
      testBtn.onclick = async (e) => {
        e.preventDefault();
        const formEl = document.getElementById('new-remote-form');
        if (!formEl) return;
        const provType = providerSelect.value;
        const formData = new FormData(/** @type {HTMLFormElement} */ (formEl));
        const parameters = {};

        formData.forEach((val, key) => {
          if (key !== 'name' && val !== '') {
            parameters[key] = val;
          }
        });

        testBtn.disabled = true;
        testBtn.classList.remove('tested-green');
        testBtn.innerHTML = `<span><span aria-hidden="true">⏳</span> ${t('remotes.test_btn_testing', 'Testing connection…')}</span>`;
        showNote(testResult, 'info', '🔄', '', t('chassis.testing', 'Checking the sign-in details and connecting…'));

        try {
          const res = await api.post('/api/remotes/test', {
            type: provType,
            parameters,
          });

          if (res && res.success) {
            testBtn.classList.add('tested-green');
            testBtn.innerHTML = `<span><span aria-hidden="true">✅</span> ${t('remotes.test_btn_success', 'Connection successful')}</span>`;
            showToast(
              t('remotes.test_success', 'Connection test successful! Valid credentials and remote accessible.'),
              'ok'
            );
            if (res.drive_id) {
              const driveIdInput = dynamicFields?.querySelector('input[name="drive_id"]');
              if (driveIdInput && !driveIdInput.value) {
                driveIdInput.value = res.drive_id;
                driveIdInput.dispatchEvent(new Event('input', { bubbles: true }));
              }
            }
            if (res.drive_type) {
              const driveTypeSelect = dynamicFields?.querySelector('select[name="drive_type"]');
              if (driveTypeSelect && !driveTypeSelect.value) {
                driveTypeSelect.value = res.drive_type;
                driveTypeSelect.dispatchEvent(new Event('change', { bubbles: true }));
              }
            }
            const found = (res.items_sample || []).slice(0, 3).join(', ');
            showNote(
              testResult,
              'ok',
              '✅',
              t('chassis.test_ok', 'Connection works.'),
              found
                ? t(
                    'chassis.test_ok_files',
                    'The sign-in details are valid and the cloud drive answers. Files found: {files}.',
                    { files: found }
                  )
                : t('chassis.test_ok_desc', 'The sign-in details are valid and the cloud drive answers.')
            );
          } else {
            testBtn.classList.remove('tested-green');
            testBtn.textContent = t('chassis.test_connection', 'Test connection');
            showNote(
              testResult,
              'error',
              '❌',
              t('chassis.test_failed', 'Connection failed:'),
              res?.error || t('chassis.test_refused', 'The sign-in was refused')
            );
            showToast(res?.error || 'Connection test failed', 'error');
          }
        } catch (err) {
          testBtn.classList.remove('tested-green');
          testBtn.textContent = t('chassis.test_connection', 'Test connection');
          showNote(
            testResult,
            'error',
            '❌',
            t('chassis.test_failed', 'Connection failed:'),
            err.message || t('chassis.test_no_answer', 'No answer from this Kiboto')
          );
          showToast(err.message || 'Error testing connection', 'error');
        } finally {
          testBtn.disabled = false;
          if (!testBtn.classList.contains('tested-green')) {
            testBtn.textContent = t('chassis.test_connection', 'Test connection');
          }
        }
      };
    }

    const resetTestGreen = () => {
      if (testBtn && testBtn.classList.contains('tested-green')) {
        testBtn.classList.remove('tested-green');
        testBtn.textContent = t('chassis.test_connection', 'Test connection');
      }
      if (testResult) {
        testResult.style.display = 'none';
      }
    };

    const form = document.getElementById('new-remote-form');
    if (form) {
      form.addEventListener('input', resetTestGreen);
      form.addEventListener('change', resetTestGreen);
      form.onsubmit = async (e) => {
        e.preventDefault();
        const name = nameInput.value.trim();
        const provType = providerSelect.value;
        const formData = new FormData(/** @type {HTMLFormElement} */ (form));
        const parameters = {};

        formData.forEach((val, key) => {
          if (key !== 'name' && val !== '') {
            parameters[key] = val;
          }
        });

        const submitBtn = /** @type {HTMLButtonElement} */ (document.getElementById('new-remote-submit-btn'));
        if (submitBtn) {
          submitBtn.disabled = true;
          submitBtn.textContent = t('ui.connecting', 'Connecting…');
        }

        try {
          await api.post('/api/remotes', {
            name,
            type: provType,
            parameters,
          });

          if (autoMountToggle && autoMountToggle.checked) {
            try {
              await api.post(`/api/remotes/${name}/mount`, {});
            } catch (mErr) {
              console.warn('[Remote] Auto-mount warning:', mErr);
            }
          }

          close();
          showToast(
            t('toast.cloud_remote_connected_successfully', "Cloud remote '{name}' connected successfully!", {
              name: name,
            }),
            'info'
          );
          KibotoEventBus.emit('fm:refresh');
          KibotoEventBus.emit('storage:mount_changed', { name, path: `/mnt/remotes/${name}`, action: 'create' });
          if (onSuccess) onSuccess();
        } catch (err) {
          if (errorBox) {
            errorBox.textContent = err.message || t('chassis.remote_failed', 'Could not connect the cloud drive');
            errorBox.style.display = 'block';
          }
        } finally {
          if (submitBtn) {
            submitBtn.disabled = false;
            submitBtn.textContent = t('ui.save_connect_remote', 'Save & connect remote');
          }
        }
      };
    }
  } catch (err) {
    showToast(
      t('toast.failed_load_storage_providers', 'Failed to load storage providers: {error}', {
        error: err.message || t('toast.unknown_error', 'Unknown error'),
      }),
      'error'
    );
  }
}

if (typeof window !== 'undefined') {
  window.openNewCloudRemoteModal = openNewCloudRemoteModal;
}

/**
 * Opens Create Storage Pool Modal (Generic Linux Active Provisioner)
 */
function askPoolPrompt(title, msg, inputType) {
  return new Promise((resolve) => {
    showPromptToast(
      title,
      msg,
      '',
      (v) => resolve(v ? v.trim() : null),
      () => resolve(null),
      { inputType, okText: t('common.continue', 'Continue') }
    );
  });
}

/** The note under the file system choice that says ZFS is added first (made once, hidden). */
function zfsNoteUnder(fsSelect) {
  if (!fsSelect) return null;
  let note = document.getElementById('create-pool-zfs-note');
  if (!note) {
    note = document.createElement('p');
    note.id = 'create-pool-zfs-note';
    note.className = 'cpool-zfs-note';
    note.setAttribute('role', 'status');
    note.hidden = true;
    fsSelect.insertAdjacentElement('afterend', note);
    fsSelect.setAttribute('aria-describedby', note.id);
  }
  return note;
}

/** A new ZFS pool on a machine without ZFS: ZFS is added first, its steps shown in the form, then
 * the pool is made. False when it ended without ZFS (a Secure Boot restart, or it failed: said). */
async function zfsFirst(form, submitBtn, errorBox) {
  if (submitBtn) {
    submitBtn.disabled = true;
    submitBtn.textContent = t('zfsadd.adding_short', 'Adding ZFS…');
  }
  let host = form.querySelector('.cpool-zfs-steps');
  if (!host) {
    // above the buttons, where the person looks while it runs
    host = document.createElement('div');
    host.className = 'cpool-zfs-steps cpool-say';
    const row = submitBtn?.parentElement;
    if (row && row !== form && form.contains(row)) row.before(host);
    else form.appendChild(host);
  }
  const reset = () => {
    if (!submitBtn) return;
    submitBtn.disabled = false;
    setIconLabel(submitBtn, '🚀', t('ui.provision_storage_pool', 'Make the pool'));
  };
  try {
    const zfs = await import('./zfs-add.js');
    const ready = await zfs.ensureZfs((st) => zfs.showIn(host, st));
    if (!ready) reset();
    return ready;
  } catch (err) {
    if (errorBox) {
      errorBox.textContent = err?.message || t('chassis.pool_create_failed', 'Could not create the storage pool');
      errorBox.style.display = 'block';
    }
    reset();
    return false;
  }
}

/** The end of a drive's serial number, as on its label: two drives of one model differ only there. */
function serialEnd(serial) {
  const s = String(serial || '').trim();
  if (!s || /^(unknown|n\/a)$/i.test(s)) return '';
  const end = s.length > 8 ? `…\u2060${s.slice(-6)}` : s; // the joiner keeps both on one line
  return ` · ${escapeHtml(t('chassis.drive_serial', 'Serial {serial}', { serial: end }))}`;
}

let _poolKeysOff = null;
export async function openCreateStoragePoolModal(onSuccess) {
  const modal = document.getElementById('modal-create-storage-pool');
  if (!modal) return;

  const closeBtn = document.getElementById('modal-create-pool-close-btn');
  const cancelBtn = document.getElementById('modal-create-pool-cancel-btn');
  const form = document.getElementById('create-pool-form');
  const errorBox = document.getElementById('create-pool-error-box');
  const disksContainer = document.getElementById('create-pool-disks-container');
  const submitBtn = /** @type {HTMLButtonElement} */ (document.getElementById('create-pool-submit-btn'));

  const onKey = (e) => {
    if (e.key !== 'Escape') return;
    const ask = document.getElementById('confirm-toast-modal');
    if (ask && ask.style.display !== 'none' && ask.style.opacity !== '0') return; // the question on top closes itself
    e.preventDefault();
    e.stopImmediatePropagation(); // not what is under it too: Settings, or the first setup
    close();
  };
  const close = () => {
    modal.classList.remove('open');
    modal.style.display = 'none';
    document.removeEventListener('keydown', onKey, true);
  };
  _poolKeysOff?.();
  document.addEventListener('keydown', onKey, true);
  _poolKeysOff = () => document.removeEventListener('keydown', onKey, true);

  if (closeBtn) closeBtn.onclick = close;
  if (cancelBtn) cancelBtn.onclick = close;

  const modalWin = modal.querySelector('.smart-modal-window');
  const modalHdr = modal.querySelector('.smart-modal-header');
  if (modalWin && modalHdr) makeDraggable(modalWin, modalHdr);

  modal.classList.add('open');
  modal.style.display = 'flex';
  if (errorBox) errorBox.style.display = 'none';

  const fsSelect = document.getElementById('create-pool-fs');
  const profileSelect = document.getElementById('create-pool-profile');
  const encBox = document.getElementById('create-pool-encryption-box');
  const encCheck = /** @type {HTMLInputElement | null} */ (document.getElementById('create-pool-encrypt'));
  const autoCheck = /** @type {HTMLInputElement | null} */ (document.getElementById('create-pool-auto-unlock'));
  const luksWarn = document.getElementById('create-pool-enc-luks-warn');
  // Reset modal state on reopen so previous encryption/FS choices never leak into a fresh pool
  if (fsSelect) fsSelect.value = 'btrfs';
  if (encCheck) encCheck.checked = false;
  if (autoCheck) autoCheck.checked = true;
  if (luksWarn) luksWarn.hidden = true;
  // ZFS encrypts itself; btrfs and ext4 go on encrypted (LUKS) drives (B16)
  const encryptable = () => ['zfs', 'btrfs', 'ext4'].includes(fsSelect?.value || 'btrfs');
  const syncEncControls = () => {
    const can = encryptable();
    const fs = fsSelect?.value || 'btrfs';
    if (encBox) encBox.hidden = !can;
    if (!can && encCheck) encCheck.checked = false;
    if (autoCheck) autoCheck.disabled = !(can && encCheck?.checked);
    if (luksWarn) luksWarn.hidden = !(can && encCheck?.checked && (fs === 'btrfs' || fs === 'ext4'));
  };
  const layout = wireLayout(fsSelect, profileSelect);
  const updateProfiles = () => {
    syncEncControls();
    if (!profileSelect) return;
    const fs = fsSelect?.value || 'btrfs';
    if (fs === 'zfs') {
      profileSelect.innerHTML = `
        <option value="raidz2" selected>${t('chassis.p_raidz2', 'RAIDZ2 (two parity drives, 4+ drives, recommended)')}</option>
        <option value="raidz1">${t('chassis.p_raidz1', 'RAIDZ1 (one parity drive, 3+ drives)')}</option>
        <option value="raidz3">${t('chassis.p_raidz3', 'RAIDZ3 (three parity drives, 5+ drives)')}</option>
        <option value="mirror">${t('chassis.p_zmirror', 'ZFS mirror (2+ drives)')}</option>
        <option value="single">${t('chassis.p_stripe', 'Single / stripe (no parity)')}</option>
      `;
    } else if (fs === 'btrfs') {
      profileSelect.innerHTML = `
        <option value="raid1" selected>${t('chassis.p_raid1', 'RAID 1 (mirror, 2+ drives)')}</option>
        <option value="raid10">${t('chassis.p_raid10', 'RAID 10 (striped mirrors, 4+ drives)')}</option>
        <option value="raid0">${t('chassis.p_raid0', 'RAID 0 (striping: fast, no redundancy)')}</option>
        <option value="single">${t('chassis.p_jbod', 'Single (JBOD drive)')}</option>
      `;
    } else {
      profileSelect.innerHTML = `
        <option value="single" selected>${t('chassis.p_single', 'Single volume (one drive)')}</option>
      `;
    }
    layout.choose();
  };
  // ZFS is added when first needed (ADR 0027): picking it says so, its part loaded only then
  const zfsNote = zfsNoteUnder(fsSelect);
  const noteZfs = () => {
    if (zfsNote && fsSelect?.value !== 'zfs') zfsNote.hidden = true;
    else import('./zfs-add.js').then((m) => m.noteForChoice(fsSelect, zfsNote)).catch(() => {});
  };
  const followFs = () => {
    updateProfiles();
    noteZfs();
  };
  if (encCheck) {
    encCheck.onchange = () => {
      const zfsOpt = /** @type {HTMLOptionElement | null} */ (fsSelect?.querySelector('option[value="zfs"]'));
      if (
        encCheck.checked &&
        fsSelect &&
        zfsOpt &&
        !zfsOpt.disabled &&
        fsSelect.value !== 'zfs' &&
        !form?.classList.contains('is-mixed')
      ) {
        fsSelect.value = 'zfs';
        followFs();
        return;
      }
      syncEncControls();
    };
  }
  if (fsSelect) {
    fsSelect.onchange = followFs;
    followFs();
  }
  // drives of different sizes: btrfs with two copies of every file, its space said first (mkt-t)
  const mixedPath = wireMixedPath(modal, { fsSelect, profileSelect, updateProfiles: followFs });
  // a media pool: drives of any size, one keeps a SnapRAID safety copy (mkt-v2), its part loaded on demand
  const mediaPath = import('./media-pools.js').then((m) => m.wireMediaPath(modal, mixedPath)).catch(() => null);

  // Populate available physical disks
  if (disksContainer) {
    noteIn(
      disksContainer,
      t('chassis.scanning_disks', 'Looking for free drives…'),
      'color:var(--muted); font-size:var(--kb-fs-xs);'
    );
    try {
      const overview = await api.get('/api/storage/overview').catch(() => null);
      let disksList = overview?.unassigned_disks;
      // "none are free" is an answer: only without one are all drives listed, less the system's own
      if (!Array.isArray(disksList)) {
        const disksRes = await api.get('/api/storage/disks').catch(() => null);
        disksList = Array.isArray(disksRes) ? disksRes : disksRes?.disks || null;
      }
      if (!disksList || disksList.length === 0) {
        const legacyRes = await api.get('/api/system/disks').catch(() => []);
        disksList = Array.isArray(legacyRes) ? legacyRes : legacyRes?.disks || [];
      }
      const filtered = (disksList || []).filter((d) => {
        const n = String(d.dev || d.name || '').toLowerCase();
        return !n.includes('loop') && !n.includes('zram') && !n.includes('boot') && !d.assigned && d.role !== 'os';
      });

      if (filtered.length === 0) {
        noteIn(
          disksContainer,
          t('chassis.no_free_disks', 'No free drives.'),
          'color:var(--muted); font-size:var(--kb-fs-xs);'
        );
      } else {
        disksContainer.innerHTML = filtered
          .map(
            (d) => `
          <label class="cv-row-xs-strong">
            <input class="cv-x-9" type="checkbox" name="pool-disk" value="${escapeHtml(d.dev || d.name)}" data-size="${Number(d.size_bytes) || 0}" />
            <span><strong>/dev/${escapeHtml(d.dev || d.name)}</strong> (${d.size || formatBytes(d.size_bytes)}) · ${escapeHtml(d.model || '')}${serialEnd(d.serial)}</span>
          </label>
        `
          )
          .join('');
        layout.drives(filtered.length);
      }
    } catch (dErr) {
      noteIn(
        disksContainer,
        t('chassis.scan_failed', 'Could not look for drives.'),
        'color:var(--muted); font-size:var(--kb-fs-xs);'
      );
    }
  }

  if (form) {
    form.onsubmit = async (e) => {
      e.preventDefault();
      if (errorBox) errorBox.style.display = 'none';
      if (mixedPath.media()) {
        const media = await mediaPath;
        await media?.submit({ ask: askPoolPrompt, errorBox, submitBtn, close, onSuccess });
        return;
      }

      const name = /** @type {HTMLInputElement} */ (document.getElementById('create-pool-name'))?.value.trim();
      const mixed = mixedPath.mixed();
      const fsType = mixed
        ? 'btrfs'
        : /** @type {HTMLSelectElement} */ (document.getElementById('create-pool-fs'))?.value || 'btrfs';
      const profile = mixed
        ? 'raid1'
        : /** @type {HTMLSelectElement} */ (document.getElementById('create-pool-profile'))?.value || 'raid1';
      const mountpoint =
        /** @type {HTMLInputElement} */ (document.getElementById('create-pool-mountpoint'))?.value.trim() || '';

      const checkedBoxes = Array.from(modal.querySelectorAll('input[name="pool-disk"]:checked'));
      const disks = checkedBoxes.map((cb) => cb.value);

      if (disks.length === 0 || (mixed && disks.length < 2)) {
        if (errorBox) {
          errorBox.textContent = mixed
            ? t('pmx.pick_two', 'Choose at least two drives: every file is kept on two of them.')
            : t('ui.please_select_at_least_one', 'Please select at least one member disk.');
          errorBox.style.display = 'block';
        }
        return;
      }

      // Formatting erases the disks (SEC-08): typed pool name + password, then an explicit
      // second yes if the server finds existing data on them.
      const typed = await askPoolPrompt(
        t('chassis.erase_title', 'Erase and format disks'),
        t(
          'chassis.erase_msg',
          'Every selected disk ({disks}) will be erased. Type the pool name "{name}" to confirm.',
          { disks: disks.join(', '), name }
        ),
        'text'
      );
      if (typed === null) return;
      const password = await askPoolPrompt(
        t('chassis.confirm_pwd_title', 'Confirm with your password'),
        t('chassis.confirm_pwd_msg', 'Enter your Kiboto password to create the pool.'),
        'password'
      );
      if (password === null) return;

      if (fsType === 'zfs' && !(await zfsFirst(form, submitBtn, errorBox))) return;
      if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.textContent = t('ui.provisioning', 'Provisioning…');
      }

      const encrypt = ['zfs', 'btrfs', 'ext4'].includes(fsType) && Boolean(encCheck?.checked);
      const body = {
        name,
        fs_type: fsType,
        profile,
        disks,
        mountpoint,
        confirm_name: typed,
        current_password: password,
        ...(encrypt ? { encrypt: true, auto_unlock: Boolean(autoCheck ? autoCheck.checked : true) } : {}),
      };
      try {
        let created;
        try {
          created = await api.post('/api/storage/pools', body, { confirmed: true });
        } catch (err) {
          if (err && err.error === 'disks_not_safe' && err.body && err.body.erasable) {
            const erase = await new Promise((resolve) => {
              showDangerConfirm(
                t('chassis.disks_have_data', 'Disks contain data'),
                `${escapeHtml(err.message)}<br><br>${escapeHtml(t('chassis.erase_continue', 'Erase everything on them and continue?'))}`,
                () => resolve(true),
                () => resolve(false)
              );
            });
            if (!erase) throw err;
            created = await api.post('/api/storage/pools', { ...body, erase_existing_data: true }, { confirmed: true });
          } else {
            throw err;
          }
        }

        close();
        showToast(
          t('toast.storage_pool_provisioned_successfully', "Storage pool '{name}' provisioned successfully!", {
            name: name,
          }),
          'info'
        );
        if (created?.recovery_key) {
          const { openRecoveryKeyDialog } = await import('./pool-encryption.js');
          openRecoveryKeyDialog(name, created.recovery_key, {
            autoUnlock: Boolean(created.auto_unlock),
            autoFailed: Boolean(created.auto_unlock_failed),
            sealedTo: created.sealed_to || '',
          });
        }
        if (onSuccess) onSuccess();
      } catch (err) {
        if (errorBox) {
          errorBox.textContent = err.message || t('chassis.pool_create_failed', 'Could not create the storage pool');
          errorBox.style.display = 'block';
        }
      } finally {
        if (submitBtn) {
          submitBtn.disabled = false;
          setIconLabel(submitBtn, '🚀', t('ui.provision_storage_pool', 'Make the pool'));
        }
      }
    };
  }
}

/**
 * Opens Create Network Share Modal (Samba / WebDAV)
 */
/** Guest access and NFS for every host are explicit, warned choices (B11, SEC-22/23). */
export function confirmOpenShare(guest, nfsEveryone) {
  if (!guest && !nfsEveryone) return Promise.resolve(true);
  const parts = [];
  if (guest) parts.push(t('share.confirm_guest', 'Anyone on your network can open this folder without a password.'));
  if (nfsEveryone)
    parts.push(t('share.confirm_nfs_all', 'Any computer that can reach this Kiboto can mount it over NFS.'));
  return new Promise((resolve) => {
    showConfirmToast(
      t('share.confirm_open_title', 'Open this folder to everyone?'),
      parts.join(' '),
      () => resolve(true),
      () => resolve(false)
    );
  });
}

export function openCreateNetworkShareModal(onSuccess) {
  const modal = document.getElementById('modal-create-network-share');
  if (!modal) return;

  const closeBtn = document.getElementById('modal-create-share-close-btn');
  const cancelBtn = document.getElementById('modal-create-share-cancel-btn');
  const form = document.getElementById('create-share-form');
  const errorBox = document.getElementById('create-share-error-box');
  const submitBtn = /** @type {HTMLButtonElement} */ (document.getElementById('create-share-submit-btn'));

  let _unbindTrap = null;
  const close = () => {
    if (_unbindTrap) {
      try {
        _unbindTrap();
      } catch (_) {}
      _unbindTrap = null;
    }
    modal.classList.remove('open');
    modal.style.display = 'none';
  };

  if (closeBtn) closeBtn.onclick = close;
  if (cancelBtn) cancelBtn.onclick = close;

  const modalWin = modal.querySelector('.smart-modal-window') || modal;
  const modalHdr = modal.querySelector('.smart-modal-header');
  if (modalWin && modalHdr) makeDraggable(modalWin, modalHdr);

  modal.classList.add('open');
  modal.style.display = 'flex';
  _unbindTrap = trapFocus(modalWin, close);
  const firstInput = modal.querySelector('input:not([disabled]), select:not([disabled]), button:not([disabled])');
  if (firstInput) setTimeout(() => firstInput.focus(), 60);
  if (errorBox) errorBox.style.display = 'none';

  const exportNfsCb = /** @type {HTMLInputElement} */ (document.getElementById('create-share-export-nfs'));
  const nfsOpts = document.getElementById('create-share-nfs-opts');
  if (exportNfsCb && nfsOpts) {
    const toggleNfs = () => {
      nfsOpts.style.display = exportNfsCb.checked ? 'flex' : 'none';
    };
    exportNfsCb.onchange = toggleNfs;
    const noNfs = _shareServices?.nfs?.running === false; // this install has no NFS server
    exportNfsCb.disabled = noNfs;
    if (noNfs) exportNfsCb.checked = false;
    const nfsOff = document.getElementById('create-share-nfs-off');
    if (nfsOff) nfsOff.hidden = !noNfs;
    toggleNfs();
  }

  wireEncryptChoice(); // "Encrypt this folder", off each time the form opens

  const usersMatrix = null; // the people list called an address that does not exist and never loaded (SET-14)

  // Shares R1, step 1: pick the folder instead of typing its path; the browser asks before it wakes
  // a sleeping drive (folder.wake)
  const pickBtn = document.getElementById('create-share-pick');
  if (pickBtn) pickBtn.onclick = () => pickShareFolder();

  if (form) {
    form.onsubmit = async (e) => {
      e.preventDefault();
      if (errorBox) errorBox.style.display = 'none';

      const name = /** @type {HTMLInputElement} */ (document.getElementById('create-share-name'))?.value.trim();
      const path = /** @type {HTMLInputElement} */ (document.getElementById('create-share-path'))?.value.trim() || '';
      const comment =
        /** @type {HTMLInputElement} */ (document.getElementById('create-share-comment'))?.value.trim() || '';
      const quotaVal = parseInt(
        /** @type {HTMLInputElement} */ (document.getElementById('create-share-quota-gb'))?.value,
        10
      );
      const quotaGb = isNaN(quotaVal) ? 0 : Math.max(0, quotaVal);
      const security =
        /** @type {HTMLSelectElement} */ (document.getElementById('create-share-security'))?.value || 'private';
      const readOnly =
        /** @type {HTMLInputElement} */ (document.getElementById('create-share-readonly'))?.checked ?? false;
      const isTm =
        /** @type {HTMLInputElement} */ (document.getElementById('create-share-timemachine'))?.checked ?? false;
      const exportSmb =
        /** @type {HTMLInputElement} */ (document.getElementById('create-share-export-smb'))?.checked ?? true;
      const exportNfs =
        /** @type {HTMLInputElement} */ (document.getElementById('create-share-export-nfs'))?.checked ?? false;
      const nfsSquash =
        /** @type {HTMLSelectElement} */ (document.getElementById('create-share-nfs-squash'))?.value || 'all_squash';
      const nfsAnonuid =
        parseInt(/** @type {HTMLInputElement} */ (document.getElementById('create-share-nfs-anonuid'))?.value, 10) ||
        65534;
      const nfsAnongid =
        parseInt(/** @type {HTMLInputElement} */ (document.getElementById('create-share-nfs-anongid'))?.value, 10) ||
        100;
      const nfsSync =
        (/** @type {HTMLSelectElement} */ (document.getElementById('create-share-nfs-sync'))?.value || 'sync') ===
        'sync';
      const nfsClients =
        /** @type {HTMLInputElement} */ (document.getElementById('create-share-nfs-clients'))?.value.trim() || '';

      const userPermissions = {};
      if (usersMatrix) {
        usersMatrix.querySelectorAll('.user-perm-row').forEach((row) => {
          const u = row.dataset.username;
          const perm = row.querySelector(`input[name="perm-${u}"]:checked`)?.value || 'rw';
          if (u) userPermissions[u] = perm;
        });
      }

      if (!name) return;
      if (isTm && !quotaGb) {
        if (errorBox) {
          errorBox.textContent = t(
            'chassis.tm_needs_limit',
            'Give a Time Machine folder a size limit, so the backups cannot fill the storage.'
          );
          errorBox.style.display = 'block';
        }
        return;
      }
      const enc = encryptChoice(exportNfs, isTm);
      if (enc.error) {
        if (errorBox) {
          errorBox.textContent = enc.error;
          errorBox.style.display = 'block';
        }
        return;
      }
      if (!(await confirmOpenShare(security === 'public', exportNfs && nfsClients === '*'))) return;

      if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.textContent = t('shr1.making', 'Making the folder…');
      }

      try {
        const created = await api.post('/api/storage/shares', {
          ...(enc.body || {}),
          name,
          path,
          comment,
          security,
          read_only: readOnly,
          export_smb: exportSmb,
          export_nfs: exportNfs,
          quota_gb: quotaGb,
          user_permissions: userPermissions,
          nfs_squash: nfsSquash,
          nfs_anonuid: nfsAnonuid,
          nfs_anongid: nfsAnongid,
          nfs_sync: nfsSync,
          nfs_clients: nfsClients,
          nfs_allow_everyone: nfsClients === '*',
          timemachine: isTm, // one request: the server keeps the people lists and applies the size limit
        });

        close();
        showToast(
          t('toast.share_created_successfully', "Share '{name}' created successfully!", { name: name }),
          'info'
        );
        if (onSuccess) onSuccess();
        if (created?.recovery_key) await openFolderKeyDialog(name, created.recovery_key, created.unlocked !== false);
        // Shares R1, step 2: who may open it, in the same window the card's "Change" opens
        import('./share-who.js').then((m) => m.openWhoWindow(name, onSuccess)).catch(() => {});
      } catch (err) {
        if (errorBox) {
          errorBox.textContent = err.message || t('chassis.share_create_failed', 'Could not create the share');
          errorBox.style.display = 'block';
        }
      } finally {
        if (submitBtn) {
          submitBtn.disabled = false;
          submitBtn.textContent = t('ui.provision_share', 'Make the folder');
        }
      }
    };
  }
}

/** Shares R1: the folder browser fills the path, and the name when it is still empty. */
export function pickShareFolder() {
  const pathIn = /** @type {HTMLInputElement | null} */ (document.getElementById('create-share-path'));
  const nameIn = /** @type {HTMLInputElement | null} */ (document.getElementById('create-share-name'));
  const browse = /** @type {any} */ (window).openFolderBrowser;
  if (!pathIn || typeof browse !== 'function') return false;
  browse(pathIn.value.trim() || '/mnt/user/', (picked) => {
    const clean = String(picked || '').replace(/\/+$/, '');
    if (!clean) return;
    pathIn.value = clean;
    if (nameIn && !nameIn.value.trim()) {
      nameIn.value = (clean.split('/').pop() || '')
        .toLowerCase()
        .replace(/[^a-z0-9_-]+/g, '-')
        .replace(/^-+|-+$/g, '');
    }
  });
  return true;
}

/**
 * Opens Rename Storage Pool Modal (OpenZFS / Btrfs)
 */
export function openRenameStoragePoolModal(poolId, currentName, onSuccess) {
  const modal = document.getElementById('modal-rename-storage-pool');
  if (!modal) return;

  const closeBtn = document.getElementById('modal-rename-pool-close-btn');
  const cancelBtn = document.getElementById('modal-rename-pool-cancel-btn');
  const form = document.getElementById('rename-pool-form');
  const currentNameInput = /** @type {HTMLInputElement} */ (document.getElementById('rename-pool-current-name'));
  const newNameInput = /** @type {HTMLInputElement} */ (document.getElementById('rename-pool-new-name'));
  const errorBox = document.getElementById('rename-pool-error-box');
  const submitBtn = /** @type {HTMLButtonElement} */ (document.getElementById('rename-pool-submit-btn'));

  const close = () => {
    modal.classList.remove('open');
    modal.style.display = 'none';
  };

  if (closeBtn) closeBtn.onclick = close;
  if (cancelBtn) cancelBtn.onclick = close;

  const modalWin = modal.querySelector('.smart-modal-window');
  const modalHdr = modal.querySelector('.smart-modal-header');
  if (modalWin && modalHdr) makeDraggable(modalWin, modalHdr);

  if (currentNameInput) currentNameInput.value = currentName || poolId;
  if (newNameInput) newNameInput.value = '';
  if (errorBox) errorBox.style.display = 'none';

  modal.classList.add('open');
  modal.style.display = 'flex';
  if (newNameInput) newNameInput.focus();

  if (form) {
    form.onsubmit = async (e) => {
      e.preventDefault();
      if (errorBox) errorBox.style.display = 'none';

      const newName = newNameInput?.value.trim();
      if (!newName) {
        if (errorBox) {
          errorBox.textContent = t('ui.please_enter_a_valid_new', 'Please enter a valid new pool name.');
          errorBox.style.display = 'block';
        }
        return;
      }

      if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.textContent = t('ui.renaming', 'Renaming…');
      }

      try {
        await api.post(`/api/storage/pools/${encodeURIComponent(poolId)}/rename`, {
          new_name: newName,
        });

        close();
        showToast(
          t(
            'toast.storage_pool_renamed_to_successfully',
            "Storage pool '{currentName}' renamed to '{newName}' successfully!",
            { currentName: currentName, newName: newName }
          ),
          'info'
        );
        if (onSuccess) onSuccess();
      } catch (err) {
        if (errorBox) {
          errorBox.textContent = err.message || t('chassis.rename_failed', 'Could not rename the storage pool');
          errorBox.style.display = 'block';
        }
      } finally {
        if (submitBtn) {
          submitBtn.disabled = false;
          setIconLabel(submitBtn, '✏️', t('ui.apply_rename', 'Apply rename'));
        }
      }
    };
  }
}

/** Encryption status pill for an encrypted pool card (ZFS, or btrfs/ext4 on LUKS drives). */
export function encryptionBadgeHtml(pool) {
  if (!pool || !pool.encrypted) return '';
  if (pool.locked) {
    // the stored keys' place did not mount at this start: why auto-unlock left it locked
    const unseen = pool.keys_unseen
      ? ` <span class="topo-status-pill status-degraded" title="${escapeHtml(storeMissingNote())}">${escapeHtml(t('pe.keys_unseen_badge', 'Stored keys not found'))}</span>`
      : '';
    return `<span class="topo-status-pill status-degraded">${escapeHtml(t('pe.badge_locked', 'Locked'))}</span>${unseen}`;
  }
  const waiting =
    Number(pool.key_rotation_until) * 1000 > Date.now()
      ? ` <span class="topo-status-pill status-degraded">${escapeHtml(t('pe.newkey_badge', 'New key not confirmed'))}</span>`
      : '';
  return `<span class="topo-parity-badge">${escapeHtml(t('pe.badge_encrypted', 'Encrypted'))}</span>${waiting}`;
}

/** Why a locked pool did not open by itself when the stored keys' place did not mount. */
export function storeMissingNote() {
  return t(
    'pe.keys_unseen_note',
    'Auto-unlock could not open this pool: the place on the system disk that holds this machine’s stored drive keys did not mount at this start. Unlock it with its recovery key, then restart the machine to bring the stored keys back.'
  );
}

/** Unlock or Encryption management button for an encrypted pool card. */
export function encryptionButtonHtml(pool, isObserver = false) {
  if (!pool || !pool.encrypted || isObserver) return '';
  const name = escapeHtml(poolName(pool.name) || pool.id);
  const auto = pool.auto_unlock ? '1' : '0';
  if (pool.locked) {
    const unseen = pool.keys_unseen ? ' data-store-missing="1"' : '';
    return `<button class="btn-pool-unlock btn-pill-toggle is-primary" data-pool-id="${escapeHtml(pool.id)}" data-pool-name="${name}" data-auto-unlock="${auto}"${unseen}>${escapeHtml(t('pe.unlock', 'Unlock'))}</button>`;
  }
  const until = Number(pool.key_rotation_until) || 0;
  return `<button class="btn-pool-encryption btn-pill-toggle" data-pool-id="${escapeHtml(pool.id)}" data-pool-name="${name}" data-auto-unlock="${auto}" data-key-rotation-until="${until}">${escapeHtml(t('pe.encryption_btn', 'Encryption'))}</button>`;
}

/** "Cache & spares": ZFS L2ARC, SLOG, and hot spare management on writable unlocked ZFS pools. */
/** "ARC cache": live ZFS ARC/L2ARC telemetry (and RAM cap tuning on managed hosts). */
/** "ZFS tuning": OpenZFS pool defaults & SSD TRIM dialog on unlocked ZFS pools. */
/** "Btrfs health": chunk allocation, device error stats, and filtered balance dialog on Btrfs pools. */
export function btrfsMaintButtonHtml(pool) {
  if (!pool || pool.fs_type !== 'btrfs') return '';
  const name = escapeHtml(poolName(pool.name) || pool.id);
  return `<button class="btn-pool-btrfs-maint btn-pill-toggle" data-pool-id="${escapeHtml(pool.id)}" data-pool-name="${name}">${escapeHtml(t('bm.btn_label', 'Btrfs health'))}</button>`;
}

/** "Subvolumes": Btrfs subvolume and snapshot tree explorer dialog on Btrfs pools. */
export function btrfsSubvolumesButtonHtml(pool) {
  if (!pool || pool.fs_type !== 'btrfs') return '';
  const name = escapeHtml(poolName(pool.name) || pool.id);
  return `<button class="btn-pool-btrfs-subvols btn-pill-toggle" data-pool-id="${escapeHtml(pool.id)}" data-pool-name="${name}">${escapeHtml(t('bsv.btn_label', 'Subvolumes'))}</button>`;
}

export function zfsSettingsButtonHtml(pool) {
  if (!pool || pool.fs_type !== 'zfs' || pool.locked) return '';
  const name = escapeHtml(poolName(pool.name) || pool.id);
  return `<button class="btn-pool-zfs-settings btn-pill-toggle" data-pool-id="${escapeHtml(pool.id)}" data-pool-name="${name}">${escapeHtml(t('zp.btn_label', 'ZFS tuning'))}</button>`;
}

/** "Datasets": ZFS dataset space breakdown (data vs. snapshots) and quota editor. */
export function zfsDatasetsButtonHtml(pool) {
  if (!pool || pool.fs_type !== 'zfs' || pool.locked) return '';
  const name = escapeHtml(poolName(pool.name) || pool.id);
  return `<button class="btn-pool-zfs-datasets btn-pill-toggle" data-pool-id="${escapeHtml(pool.id)}" data-pool-name="${name}">${escapeHtml(t('zds.btn_label', 'Datasets'))}</button>`;
}

/** "History": OpenZFS pool command audit trail and kernel event log. */
export function zfsHistoryButtonHtml(pool) {
  if (!pool || pool.fs_type !== 'zfs' || pool.locked) return '';
  const name = escapeHtml(poolName(pool.name) || pool.id);
  return `<button class="btn-pool-zfs-history btn-pill-toggle" data-pool-id="${escapeHtml(pool.id)}" data-pool-name="${name}">${escapeHtml(t('zh.btn_label', 'History'))}</button>`;
}

/** "Features": OpenZFS pool feature flags, compatibility profile, and core properties. */
export function zfsFeaturesButtonHtml(pool) {
  if (!pool || pool.fs_type !== 'zfs' || pool.locked) return '';
  const name = escapeHtml(poolName(pool.name) || pool.id);
  return `<button class="btn-pool-zfs-features btn-pill-toggle" data-pool-id="${escapeHtml(pool.id)}" data-pool-name="${name}">${escapeHtml(t('zf.btn_label', 'Features'))}</button>`;
}

/** "ZFS I/O": per-vdev and per-drive live OpenZFS IOPS and throughput dialog. */
export function zfsIostatButtonHtml(pool) {
  if (!pool || pool.fs_type !== 'zfs' || pool.locked) return '';
  const name = escapeHtml(poolName(pool.name) || pool.id);
  return `<button class="btn-pool-zfs-iostat btn-pill-toggle" data-pool-id="${escapeHtml(pool.id)}" data-pool-name="${name}">${escapeHtml(t('zio.btn_label', 'ZFS I/O'))}</button>`;
}

/** "Snapshots": OpenZFS pool-wide snapshot explorer, hold protection, and space reclaim. */
export function zfsSnapshotsButtonHtml(pool) {
  if (!pool || pool.fs_type !== 'zfs' || pool.locked) return '';
  const name = escapeHtml(poolName(pool.name) || pool.id);
  return `<button class="btn-pool-zfs-snapshots btn-pill-toggle" data-pool-id="${escapeHtml(pool.id)}" data-pool-name="${name}">${escapeHtml(t('zsn.btn_label', 'Snapshots'))}</button>`;
}

export function zfsArcButtonHtml(pool) {
  if (!pool || pool.fs_type !== 'zfs') return '';
  return `<button class="btn-pool-arc btn-pill-toggle" data-pool-id="${escapeHtml(pool.id)}">${escapeHtml(t('zarc.btn_label', 'ARC cache'))}</button>`;
}

export function auxVdevsButtonHtml(pool, isObserver = false) {
  if (!pool || pool.fs_type !== 'zfs' || isObserver || pool.read_only || pool.locked) return '';
  const name = escapeHtml(poolName(pool.name) || pool.id);
  return `<button class="btn-pool-aux btn-pill-toggle" data-pool-id="${escapeHtml(pool.id)}" data-pool-name="${name}">${escapeHtml(t('za.btn_label', 'Cache & spares'))}</button>`;
}

/** "Add a drive": a ZFS or btrfs pool Kiboto manages (the dialog says when it cannot take one). */
export function growButtonHtml(pool) {
  if (!pool || !pool.growable) return '';
  return `<button class="btn-pool-grow btn-pill-toggle" data-pool-id="${escapeHtml(pool.id)}" data-pool-name="${escapeHtml(poolName(pool.name) || pool.id)}">${escapeHtml(t('chassis.add_drive', 'Add a drive'))}</button>`;
}

/** "Replace a drive": a ZFS or btrfs pool Kiboto manages (the dialog says when it cannot rebuild). */
export function replaceButtonHtml(pool) {
  if (!pool || !pool.replaceable) return '';
  return `<button class="btn-pool-replace btn-pill-toggle" data-pool-id="${escapeHtml(pool.id)}" data-pool-name="${escapeHtml(poolName(pool.name) || pool.id)}">${escapeHtml(t('chassis.replace_drive', 'Replace a drive'))}</button>`;
}

/** "Delete pool and erase its drives" (S29): only where the server can confirm the pool's drives. */
export function eraseButtonHtml(pool) {
  if (!pool || !pool.erasable) return '';
  return `<button class="btn-pool-erase btn-pill-toggle is-danger" data-pool-id="${escapeHtml(pool.id)}">${escapeHtml(t('chassis.erase_pool', 'Delete and erase drives'))}</button>`;
}

/** Locked snapshots as the erase dialog names them: "daily-1 (until 7 Mar 2027), weekly-2 (…)". */
export function lockedWords(locks) {
  return (locks || [])
    .map((x) => t('chassis.locked_until', '{name} (until {date})', { name: x.name, date: formatDate(x.until) }))
    .join(', ');
}

/**
 * Shows exactly which drives would be erased and which shared folders stop working, asks for the
 * pool's name and the password, then erases. Returns true when it did.
 */
export async function erasePool(pid, done = () => {}) {
  let plan;
  try {
    plan = await api.get(`/api/storage/pools/${encodeURIComponent(pid)}/erase-plan`);
  } catch (err) {
    const msg =
      err.error === 'pool_locked'
        ? t('chassis.erase_locked', "{pool} can't be erased while snapshots on it hold a compliance lock: {snaps}.", {
            pool: pid,
            snaps: lockedWords(err.body?.locks),
          })
        : err.message || t('chassis.erase_refused', 'This pool cannot be erased with certainty.');
    showToast(msg, 'error');
    return false;
  }
  const shares = (plan.shares || []).length
    ? t('chassis.erase_shares', 'These shared folders stop working: {shares}.', { shares: plan.shares.join(', ') })
    : '';
  const governed = (plan.locks || []).filter((x) => x.mode === 'governance');
  const locks = governed.length
    ? t('chassis.erase_governance', 'These snapshots have a governance lock and are deleted with the pool: {snaps}.', {
        snaps: lockedWords(governed),
      })
    : '';
  const msg =
    `${t('chassis.erase_pool_msg', 'Everything on these drives is lost: {drives}.', { drives: (plan.drives || []).join(', ') })} ${shares} ${locks}`
      .replace(/\s+/g, ' ')
      .trim();
  const ok = await new Promise((resolve) =>
    showDangerConfirm(
      t('chassis.erase_pool_title', 'Delete {pool} and erase its drives', { pool: pid }),
      msg,
      () => resolve(true),
      () => resolve(false),
      {
        okText: t('chassis.erase_ok', 'Delete and erase'),
        typeToConfirm: pid,
        allowHtml: false,
      }
    )
  );
  if (!ok) return false;
  const password = await askPoolPrompt(
    t('chassis.confirm_pwd_title', 'Confirm with your password'),
    t('chassis.erase_pwd_msg', 'Enter your Kiboto password to erase the drives.'),
    'password'
  );
  if (password === null) return false;
  try {
    const res = await api.post(
      `/api/storage/pools/${encodeURIComponent(pid)}/erase`,
      { confirm_name: pid, current_password: password },
      { confirmed: true }
    );
    showToast(
      t('chassis.erased', '{pool} deleted; {n, plural, one {# drive} other {# drives}} erased.', {
        pool: pid,
        n: (res.drives || []).length,
      }),
      'success'
    );
    done();
    return true;
  } catch (err) {
    showToast(err.message || t('chassis.erase_refused', 'This pool cannot be erased with certainty.'), 'error');
    return false;
  }
}
