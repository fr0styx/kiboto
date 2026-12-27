/**
 * A machine on a phone (VMPhone board): a tap on its row raises a sheet from the bottom over the
 * dimmed list (a grabber on top, no title bar) with its name and state, a big Open screen, tiles for the usual steps (Shut down, Restart or Start, Snapshots,
 * Settings), Take a snapshot now, All details and Force off. Each button does what the same button
 * on the tile or the page does (vmState.act), or opens the machine's page on its section.
 */
import { html, raw } from '../../html.js';
import { t } from '../../i18n.js';
import { vmState } from './state.js';
import { openVmDialog } from './dialog.js';
import { hasScreen, osHue, osLetter } from './card.js';
import { mayManageVms, mayOpenConsole } from './rights.js';
import { isShuttingDown, shutdownNote } from './power.js';
import { isPaused, isRunning, isWindows, liveStats, shownIp, stateBadge, uptimeWords } from './words.js';

/** True at the phone width, where a tap on a machine raises its sheet instead of its page. */
export const isPhone = () =>
  Boolean(document.body?.classList.contains('phone-shell') || globalThis.matchMedia?.('(max-width: 600px)').matches);

const ICON = {
  stop: 'M12 3v8 M6.3 7.3a8 8 0 1 0 11.4 0',
  restart: 'M20 12a8 8 0 1 1-2.3-5.7 M20 4v5h-5',
  start: 'M7 4l12 8-12 8z',
  resume: 'M7 4l12 8-12 8z',
  snapshots: 'M4 8h3l2-3h6l2 3h3v11H4z M12 10a3 3 0 1 0 0 6 3 3 0 1 0 0-6',
  settings: 'M4 6h10 M18 6h2 M4 12h4 M12 12h8 M4 18h12 M16 4v4 M10 10v4 M18 16v4',
  take: 'M12 5v14 M5 12h14',
  page: 'M9 6l6 6-6 6',
  force_off: 'M18 6L6 18 M6 6l12 12',
  screen: 'M3 5h18v11H3z M8 20h8 M12 16v4',
};
const icon = (k) =>
  raw(
    `<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${ICON[k]}"/></svg>`
  );

/** The line under the name: the state, how long it runs and its address. */
export function sheetLine(vm) {
  const s = liveStats(vm);
  const parts = [stateBadge(vm).text];
  if (isRunning(vm) && s && s.uptime != null) parts.push(t('vmcv.up', 'up {time}', { time: uptimeWords(s.uptime) }));
  if (isRunning(vm) && shownIp(vm)) parts.push(shownIp(vm));
  return parts.join(' · ');
}

/**
 * The buttons of the sheet, by what the account may do and the machine's state.
 * @returns {{ main: string, tiles: {k: string, act?: string, go?: string, label: string}[],
 *   rows: {k: string, act?: string, go?: string, then?: string, label: string, note: string, danger?: boolean}[] }}
 */
export function sheetItems(vm, manage = mayManageVms(), console_ = mayOpenConsole()) {
  const on = isRunning(vm);
  const waiting = isShuttingDown(vm);
  const tiles = [];
  if (manage && on) {
    tiles.push({ k: 'stop', act: 'stop', label: t('vmm.shutdown', 'Shut down') });
    tiles.push({ k: 'restart', act: 'restart', label: t('vmm.restart', 'Restart') });
  } else if (manage && isPaused(vm)) tiles.push({ k: 'resume', act: 'resume', label: t('vm.resume', 'Resume') });
  else if (manage && vm.template)
    tiles.push({ k: 'start', act: 'from-template', label: t('vmtpl.new_short', 'New machine from it') });
  else if (manage && !waiting) tiles.push({ k: 'start', act: 'start', label: t('vm.start', 'Start') });
  tiles.push({ k: 'snapshots', go: 'snapshots', label: t('vm.snapshots', 'Snapshots') });
  tiles.push({ k: 'settings', go: 'settings', label: t('vmx.m_edit', 'Settings') });
  const rows = [];
  if (manage && !waiting && !vm.template)
    rows.push({
      k: 'take',
      go: 'snapshots',
      then: 'take',
      label: t('vmcv.take_now', 'Take a snapshot now'),
      note: t('vmcv.take_now_d', 'Keeps the machine as it is now'),
    });
  rows.push({ k: 'page', go: 'overview', label: t('vmcv.all_details', 'All details'), note: '' });
  if (manage && (on || (waiting && vm.turn_off_offered)))
    rows.push({
      k: 'force_off',
      act: 'force_off',
      danger: true,
      label: t('vmm.force_stop', 'Turn off now'),
      note: t('vmcv.force_off_d', 'Like pulling the plug. Unsaved work is lost.'),
    });
  const main = (on || waiting) && console_ ? (hasScreen(vm) ? 'screen' : isWindows(vm) ? '' : 'serial') : '';
  return { main, tiles, rows };
}

/** The sheet's markup. */
export function sheetHtml(vm, manage = mayManageVms(), console_ = mayOpenConsole()) {
  const badge = stateBadge(vm);
  const it = sheetItems(vm, manage, console_);
  const attrs = (x) =>
    html`${x.act ? html`data-act="${x.act}"` : ''} ${x.go ? html`data-go="${x.go}"` : ''} ${x.then ? html`data-then="${x.then}"` : ''}`;
  return html`<div class="vmsh">
    <div class="vmsh-head">
      <span class="vmx-os vmsh-os" data-hue="${osHue(vm)}" aria-hidden="true">${osLetter(vm)}</span>
      <div class="vmsh-title"><h2 class="vmsh-name">${vm.name}</h2>
        <p class="vmsh-line" data-tone="${badge.tone}"><i class="vmx-dot" aria-hidden="true"></i>${sheetLine(vm)}</p></div>
    </div>
    ${isShuttingDown(vm) ? html`<p class="vmx-muted" role="status">${shutdownNote(vm)}</p>` : ''}
    ${it.main ? html`<button type="button" class="btn-pill-toggle is-primary vmsh-main" data-act="${it.main}">${icon('screen')}${it.main === 'serial' ? t('vmx.c_serial', 'Text console') : t('vmcv.open_screen', 'Open screen')}</button>` : ''}
    <div class="vmsh-tiles">${it.tiles.map(
      (x) => html`<button type="button" class="vmsh-tile" ${attrs(x)}>${icon(x.k)}<span>${x.label}</span></button>`
    )}</div>
    <div class="vmsh-rows">${it.rows.map(
      (x) =>
        html`<button type="button" class="vmsh-row${x.danger ? ' is-danger' : ''}" ${attrs(x)}>${icon(x.k)}<span><strong>${x.label}</strong>${
          x.note ? html`<span class="vmx-muted">${x.note}</span>` : ''
        }</span></button>`
    )}</div>
  </div>`;
}

/**
 * Raises a machine's sheet. `openPage(id, section)` opens its page (passed in, so this module does
 * not import the page).
 * @param {string} vmId
 * @param {(id: string, section?: string) => Promise<void>} openPage
 */
export function openPhoneSheet(vmId, openPage) {
  const vm = vmState.list.find((v) => v.id === vmId);
  if (!vm) return null;
  const { modal, close } = openVmDialog({ id: 'modal-vm-sheet', title: vm.name, body: sheetHtml(vm), sheet: true });
  modal.addEventListener('click', (e) => {
    const btn = /** @type {HTMLElement | null} */ (
      /** @type {HTMLElement} */ (e.target).closest('.vmsh [data-act], .vmsh [data-go]')
    );
    if (!btn) return;
    close();
    if (btn.dataset.act) return vmState.act?.(vmId, btn.dataset.act);
    openPage(vmId, btn.dataset.go || 'overview').then(() => {
      if (btn.dataset.then === 'take')
        /** @type {HTMLElement | null} */ (document.querySelector('#vm-page [data-snap-take]'))?.click();
    });
  });
  return modal;
}
