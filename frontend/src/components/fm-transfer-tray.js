/**
 * The transfer tray in Files' status bar (filesui-b): the uploads, copies and moves running now,
 * each with its progress and Pause, Resume or Cancel, and the ones that failed or a restart
 * stopped, until the person hides them. Files had them in the top bar's ⇅ panel only, behind a
 * toolbar button; "All transfers" still opens that panel with every job. One list serves every
 * window (transfer-center.js); each window draws it when it changes.
 */
import { html } from '../html.js';
import { t } from '../i18n.js';
import { KibotoEventBus } from '../event-bus.js';
import { transferCenter, taskLabel, taskStatus } from './transfer-center.js';

const ACTIVE = new Set(['pending', 'running', 'paused']);
const SHOWN = 2;

/**
 * What the tray shows: running transfers first, then failed or stopped ones not hidden yet.
 * @param {{ tasks: Map<string, any> }} center
 * @param {Set<string>} [hidden] the failures the person hid in this window
 */
export function trayTasks(center, hidden = new Set()) {
  const all = [...center.tasks.values()].filter((tk) => !hidden.has(String(tk.id)));
  const running = all.filter((tk) => ACTIVE.has(tk.status));
  const stopped = all.filter((tk) => tk.status === 'failed' || tk.status === 'interrupted');
  return [...running, ...stopped];
}

function rowHtml(task, center) {
  const label = taskLabel(task);
  const stopped = !ACTIVE.has(task.status);
  const pct = center.percentOf(task);
  const bar =
    pct === null
      ? html`<progress class="fm-tray-bar" max="100" aria-label="${label}"></progress>`
      : html`<progress class="fm-tray-bar" max="100" value="${Math.round(pct)}" aria-label="${label}"></progress>`;
  const acts = center
    .actsOf(task)
    .map(
      ([act, name]) =>
        html`<button type="button" class="fm-tray-btn" data-act="${act}" data-id="${task.id}">${name}</button>`
    );
  const hide =
    task.status === 'failed'
      ? html`<button type="button" class="fm-tray-btn" data-act="hide" data-id="${task.id}">${t('fmtray.hide', 'Hide')}</button>`
      : '';
  return html`<div class="fm-tray-row${stopped ? ' is-stopped' : ''}" data-id="${task.id}">
    <span class="fm-tray-label" title="${label}">${label}</span>
    ${stopped ? '' : bar}
    <span class="fm-tray-status">${taskStatus(task)}</span>${acts}${hide}
  </div>`;
}

/**
 * Draws the tray into `el`: the first two transfers, and "All transfers" with how many there are.
 * @param {HTMLElement} el
 * @param {any} [center]
 * @param {Set<string>} [hidden]
 */
export function drawTray(el, center = transferCenter, hidden = new Set()) {
  const tasks = trayTasks(center, hidden);
  el.closest('.fm-statusbar')?.classList.toggle('has-tray', tasks.length > 0);
  if (!tasks.length) {
    el.replaceChildren();
    return 0;
  }
  const all =
    tasks.length > SHOWN
      ? t('fmtray.all_n', 'All transfers ({n})', { n: tasks.length })
      : t('fmtray.all', 'All transfers');
  el.innerHTML = String(
    html`${tasks.slice(0, SHOWN).map((tk) => rowHtml(tk, center))}<button type="button" class="fm-tray-btn fm-tray-all" data-tray="all">${all}</button>`
  );
  return tasks.length;
}

/**
 * The window's tray: drawn now and whenever the transfers change, until the window is built again
 * or closed (`signal`). Its buttons pause, resume or cancel through transfer-center.js.
 * @param {any} fm the window
 * @param {AbortSignal} [signal]
 */
export function installTray(fm, signal) {
  const el = /** @type {HTMLElement | null} */ (fm.statusBar?.querySelector('.fm-status-tray'));
  if (!el) return null;
  /** @type {Set<string>} */
  const hidden = new Set();
  const draw = () => drawTray(el, transferCenter, hidden);
  el.addEventListener(
    'click',
    (e) => {
      const btn = e.target instanceof Element ? /** @type {HTMLElement | null} */ (e.target.closest('button')) : null;
      if (!btn) return;
      if (btn.dataset.tray === 'all') transferCenter.toggle(true);
      else if (btn.dataset.act === 'hide') {
        hidden.add(String(btn.dataset.id));
        draw();
      } else transferCenter.onAction(e);
    },
    signal ? { signal } : undefined
  );
  const off = KibotoEventBus.on('transfers:changed', draw);
  signal?.addEventListener('abort', off);
  draw();
  return { draw, off };
}
