/**
 * System › Diagnostics (setcv-d, board SettingsTools): the read-only tools as one plain list in
 * groups, with For experts folded, and ONE side sheet that draws the chosen tool (full screen on a
 * phone). Each tool keeps its own module and reads (`mountTool(host)` in ./*-dialog.js, the space
 * analyzer in ../storage-analyzer.js); the server's checks on each read are unchanged. The Network
 * page's Network check and a shared folder's Space button open the same sheet.
 *
 * Verdict lines: only four tools say one on the list, those whose read is cheap and touches no
 * pool's drive (memory strain, failed services, hardware errors, start-up time), and they are read
 * when the Diagnostics page opens, never while another page is shown.
 */
import '../../styles/diag-tools-lazy.css';
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { canOpen, currentUser } from '../../route-access.js';
import { formatNumber } from '../../format.js';
import { KibotoEventBus } from '../../event-bus.js';

/**
 * The groups in the board's order: [id, name].
 * @type {Array<[string, () => string]>}
 */
const GROUPS = [
  ['files', () => t('dgt.g_files', 'Space and files')],
  ['network', () => t('mgmt.sidebar_network', 'Network')],
  ['speed', () => t('dgt.g_speed', 'Speed and memory')],
  ['hardware', () => t('mgmt.sidebar_hardware', 'Hardware')],
  ['startup', () => t('dgt.g_startup', 'Start-up')],
  ['security', () => t('mgmt.sidebar_security', 'Security')],
];

/**
 * Every tool: id -> [group ('' = For experts), name, the modules that draw it]. Scheduled jobs is two
 * of the old tools (host timers and cron jobs) in one sheet.
 * @type {Record<string, [string, () => string, Array<() => Promise<any>>]>}
 */
export const TOOLS = {
  space: ['files', () => t('dgt.t_space', 'Where the space goes'), [() => import('../storage-analyzer.js')]],
  mounts: ['files', () => t('dgt.t_mounts', 'Disks the system uses'), [() => import('./mounts-dialog.js')]],
  net: ['network', () => t('dgt.t_net', 'Network check'), [() => import('./net-diagnostics-dialog.js')]],
  processes: ['speed', () => t('dgt.t_processes', 'Busiest programs'), [() => import('./processes-dialog.js')]],
  pressure: ['speed', () => t('dgt.t_pressure', 'Memory under strain'), [() => import('./pressure-dialog.js')]],
  vmstat: ['speed', () => t('dgt.t_vmstat', 'Programs stopped, out of memory'), [() => import('./vmstat-dialog.js')]],
  hwi: ['hardware', () => t('dgt.t_hwi', 'Cards and USB devices'), [() => import('./hardware-inventory-dialog.js')]],
  thermal: ['hardware', () => t('dgt.t_thermal', 'Heat and slowing down'), [() => import('./thermal-zones-dialog.js')]],
  boot: ['startup', () => t('dgt.t_boot', 'How long start-up took'), [() => import('./boot-dialog.js')]],
  failed: ['startup', () => t('dgt.t_failed', 'Services that failed'), [() => import('./failed-units-dialog.js')]],
  kernel: [
    'security',
    () => t('dgt.t_kernel', 'Hardware errors since start'),
    [() => import('./kernel-diag-dialog.js')],
  ],
  hwsec: [
    'security',
    () => t('dgt.t_hwsec', 'Security chip and Secure Boot'),
    [() => import('./security-hw-dialog.js')],
  ],
  hugepages: ['', () => t('dgt.t_hugepages', 'Memory pages'), [() => import('./hugepages-dialog.js')]],
  fd: ['', () => t('dgt.t_fd', 'Open files'), [() => import('./fd-limits-dialog.js')]],
  inotify: ['', () => t('dgt.t_inotify', 'File watchers'), [() => import('./inotify-dialog.js')]],
  pcie: ['', () => t('dgt.t_pcie', 'Card connection speeds'), [() => import('./pcie-links-dialog.js')]],
  acpi: ['', () => t('dgt.t_acpi', 'Waking this Kiboto over the network'), [() => import('./acpi-wakeup-dialog.js')]],
  irqs: ['', () => t('dgt.t_irqs', 'Interrupts'), [() => import('./irqs-dialog.js')]],
  sched: [
    '',
    () => t('dgt.t_sched', 'Scheduled jobs'),
    [() => import('./timers-dialog.js'), () => import('./cron-dialog.js')],
  ],
  modules: ['', () => t('dgt.t_modules', 'Drivers'), [() => import('./modules-dialog.js')]],
  sysctl: ['', () => t('dgt.t_sysctl', 'Tuning values'), [() => import('./sysctl-dialog.js')]],
  clock: ['', () => t('dgt.t_clock', 'Clock source'), [() => import('./clocksource-dialog.js')]],
  cpu: ['', () => t('dgt.t_cpu', 'Processor safety fixes'), [() => import('./cpu-mitigations-dialog.js')]],
  logins: ['', () => t('dgt.t_logins', 'Who signed in from a terminal'), [() => import('./logins-dialog.js')]],
};

/**
 * The verdict a tool's read gives, '' when it says nothing (not available here): id -> [read, say].
 * @type {Record<string, [string, (d: any) => string]>}
 */
export const VERDICTS = {
  pressure: [
    '/api/system/machine/pressure',
    (d) => {
      const some = d?.psi_supported ? d.psi?.memory?.some : null;
      if (!some) return '';
      return Number(some.avg60 || 0) >= 10
        ? t('dgt.v_strain', 'Under strain now')
        : t('dgt.v_no_strain', 'No strain now');
    },
  ],
  failed: [
    '/api/system/machine/failed-units?limit=5',
    (d) => {
      if (!d?.available) return '';
      const n = Number(d.failed_count || 0);
      return n ? t('dgt.v_failed', '{n} failed', { n: formatNumber(n) }) : t('dgt.v_none', 'None');
    },
  ],
  kernel: [
    '/api/system/machine/kernel-diagnostics?include_warnings=false&limit=80',
    (d) => {
      if (!d?.dmesg_available) return '';
      const n = Number(d.entry_count || 0);
      return n ? t('dgt.v_found', '{n} found', { n: formatNumber(n) }) : t('dgt.v_none', 'None');
    },
  ],
  boot: [
    '/api/system/machine/boot-profile?limit=5',
    (d) =>
      d?.available && d.total_ms > 0
        ? t('dgt.v_secs', '{s} s', { s: formatNumber(Math.round(d.total_ms / 1000)) })
        : '',
  ],
};

/** Whether this person may add up a shared folder's space (the server asks storage:admin). */
export function maySeeSpace(user = /** @type {any} */ (globalThis).kibotoUser) {
  const scopes = user?.scopes;
  if (!Array.isArray(scopes)) return true; // not known yet: the server still decides
  return ['*', 'storage:*', 'storage:admin'].some((s) => scopes.includes(s));
}

/** The services have a page of their own, with what helps and the log; a helper has only the list here. */
const hasPage = (id) => id === 'failed' && canOpen('machine', currentUser());

function row(id) {
  const [, name] = TOOLS[id];
  const static_ = id === 'space' ? t('dgt.v_space', 'For one shared folder') : '';
  return html`<li>
    <button type="button" class="dgx-row" data-diag-tool="${id}" aria-haspopup="${hasPage(id) ? 'false' : 'dialog'}">
      <span class="dgx-name">${name()}</span><span class="dgx-verdict" data-dgx-verdict="${id}">${static_}</span>
    </button>
  </li>`;
}

/** The Diagnostics page's list: the groups, then For experts folded. */
export function diagListHtml(user = /** @type {any} */ (globalThis).kibotoUser) {
  // who signed in is for administrators only, like the log (the server refuses a helper)
  const may = { space: () => maySeeSpace(user), logins: () => canOpen('machine', user) };
  const ids = Object.keys(TOOLS).filter((id) => may[id]?.() ?? true);
  const experts = ids.filter((id) => !TOOLS[id][0]);
  const groups = GROUPS.map(([g, name]) => {
    const mine = ids.filter((id) => TOOLS[id][0] === g);
    return mine.length
      ? html`<section class="dgx-group" aria-labelledby="dgx-g-${g}">
          <h3 class="dgx-group-h" id="dgx-g-${g}">${name()}</h3>
          <ul class="dgx-list">${mine.map(row)}</ul>
        </section>`
      : '';
  });
  return html`<div class="dgx" id="machine-diag-details">
    ${groups}
    <details class="dgx-experts">
      <summary class="dgx-experts-sum">
        <span class="dgx-experts-h">${t('dgt.experts', 'For experts')}</span>
        <span class="dgx-verdict">${t('dgt.experts_more', '{n} more: sign-ins, drivers, tuning…', { n: experts.length })}</span>
      </summary>
      <ul class="dgx-list">${experts.map(row)}</ul>
    </details>
  </div>`;
}

/** Reads the four cheap verdicts into the list under `root` (the Diagnostics page is shown). */
export async function readVerdicts(root = document.getElementById('machine-diag-mount')) {
  if (!root) return;
  await Promise.all(
    Object.entries(VERDICTS).map(async ([id, [url, say]]) => {
      const el = root.querySelector(`[data-dgx-verdict="${id}"]`);
      if (!el) return;
      try {
        el.textContent = say(await api.get(url));
      } catch {
        el.textContent = ''; // no verdict is better than a wrong one; the tool itself says why
      }
    })
  );
}

/** The open sheet: its element, the row it came from, and what reads it again. */
let open = null;

/** Closes the sheet; focus goes back to the row that opened it. */
export function closeDiagSheet() {
  if (!open) return;
  const { el, from, off } = open;
  open = null;
  off?.();
  from?.classList?.remove('is-open');
  el.remove();
  if (from?.isConnected) from.focus();
}

/** Where the sheet goes: beside the Settings page that opened it (full screen on a phone). */
function sheetHome(from) {
  return (
    from?.closest?.('.management-window-body') ||
    document.querySelector('#management-window .management-window-body') ||
    document.body
  );
}

/**
 * Opens a tool in the side sheet.
 * @param {string} id a key of TOOLS
 * @param {{from?: HTMLElement | null, share?: string, root?: string}} [opts] the button it opens
 *   from; for the space analyzer, the shared folder to show first and where it lives
 * @returns {Promise<HTMLElement | null>} the sheet
 */
export async function openDiagTool(id, { from = null, share = '', root = '' } = {}) {
  const tool = TOOLS[id];
  if (!tool) return null;
  closeDiagSheet();
  const [, name, loaders] = tool;
  const verdict = /** @type {HTMLElement | null} */ (from?.querySelector?.('[data-dgx-verdict]'));
  const el = document.createElement('aside');
  el.className = 'dgs';
  el.dataset.diagSheet = id;
  el.setAttribute('role', 'dialog');
  el.setAttribute('aria-labelledby', 'dgs-title');
  // a phone (and up to 768 px) draws the sheet over the whole page: it is modal there, so the
  // phone's own Back closes it before it leaves the page (A11-UX-6)
  if (window.matchMedia?.('(max-width: 768px)').matches) el.setAttribute('aria-modal', 'true');
  el.innerHTML = html`<header class="dgs-head">
      <div class="dgs-words">
        <h2 class="dgs-title" id="dgs-title" tabindex="-1">${name()}</h2>
        <p class="dgs-sub" data-dgs-sub>${id === 'space' ? '' : verdict?.textContent || ''}</p>
      </div>
      <div class="dgs-tools" data-dgs-tools></div>
      <button type="button" class="btn-pill-toggle is-small dgs-again" data-dgs-refresh hidden>
        ${t('common.refresh', 'Refresh')}
      </button>
      <button type="button" class="dgs-x" data-dgs-close data-i18n-aria-label="common.close" aria-label="${t('common.close', 'Close')}">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18" /></svg>
      </button>
    </header>
    <div class="dgs-body drive-guide" data-dgs-body></div>`;
  sheetHome(from).appendChild(el);
  const body = /** @type {HTMLElement} */ (el.querySelector('[data-dgs-body]'));
  const again = /** @type {HTMLButtonElement} */ (el.querySelector('[data-dgs-refresh]'));
  const leave = () => closeDiagSheet();
  const offPage = KibotoEventBus.once('mgmt:page-shown', leave); // another page: the sheet goes
  open = { el, from, off: offPage };
  if (from?.matches?.('.dgx-row')) from.classList.add('is-open'); // the board marks the row it came from
  el.querySelector('[data-dgs-close]')?.addEventListener('click', leave);
  el.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape') return;
    e.stopPropagation();
    leave();
  });
  /** @type {HTMLElement} */ (el.querySelector('#dgs-title')).focus();
  const sheet = {
    tools: /** @type {HTMLElement} */ (el.querySelector('[data-dgs-tools]')),
    sub: /** @type {HTMLElement} */ (el.querySelector('[data-dgs-sub]')),
  };
  const parts = loaders.map(() => {
    const part = document.createElement('section');
    part.className = 'dgs-part';
    body.appendChild(part);
    return part;
  });
  try {
    const mods = await Promise.all(loaders.map((load) => load()));
    const reads = await Promise.all(mods.map((m, i) => m.mountTool(parts[i], sheet, { share, root })));
    const refresh = reads.filter((r) => typeof r === 'function');
    if (refresh.length && open?.el === el) {
      again.hidden = false;
      again.addEventListener('click', () => Promise.all(refresh.map((r) => r())));
    }
  } catch (e) {
    body.insertAdjacentHTML(
      'beforeend',
      html`<p class="fw-error" role="alert">${e instanceof Error ? e.message : ''}</p>`
    );
  }
  return el;
}

/** Wires the list under `mount`: each row opens its tool, and Make a file for support. */
export function wireDiagList(mount) {
  if (!mount || mount.dataset.dgxWired) return;
  mount.dataset.dgxWired = '1';
  mount.addEventListener('click', (e) => {
    const btn = /** @type {HTMLElement | null} */ (/** @type {Element} */ (e.target).closest('[data-diag-tool]'));
    if (!btn) return;
    if (hasPage(btn.dataset.diagTool)) /** @type {any} */ (window).openManagementSection?.('settings/system/services');
    else openDiagTool(btn.dataset.diagTool || '', { from: btn });
  });
  const support = document.getElementById('dgx-support-file');
  if (support && !support.dataset.dgxWired) {
    support.dataset.dgxWired = '1';
    support.addEventListener('click', () =>
      import('./system.js').then((m) => m.downloadDiagnosticsBundle()).catch(() => {})
    );
  }
}
