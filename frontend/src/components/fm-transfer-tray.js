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
import { transferCenter, taskLabel, taskStatus, failedCount, errorWords } from './transfer-center.js';
import { openFmDialog } from './fm-dialog.js';
import { wherePath } from './fm-breadcrumbs.js';

const ACTIVE = new Set(['pending', 'running', 'paused']);
const SHOWN = 2;

/** A transfer that ended in a way the person should see until they hide it: it failed, a restart
 *  stopped it, it finished with items that failed, or a cancel left files already copied. */
function stays(tk) {
  if (tk.status === 'failed' || tk.status === 'interrupted') return true;
  if (tk.status === 'completed') return failedCount(tk) > 0;
  return tk.status === 'cancelled' && Number(tk.processed_files) > 0;
}

/**
 * What the tray shows: running transfers first, then failed or stopped ones not hidden yet.
 * @param {{ tasks: Map<string, any> }} center
 * @param {Set<string>} [hidden] the failures the person hid in this window
 */
export function trayTasks(center, hidden = new Set()) {
  const all = [...center.tasks.values()].filter((tk) => !hidden.has(String(tk.id)));
  const running = all.filter((tk) => ACTIVE.has(tk.status));
  const stopped = all.filter(stays);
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
  const ended = stopped && task.status !== 'interrupted'; // a restart's stop has Resume and Dismiss
  const details =
    ended && (task.result?.errors || []).length
      ? html`<button type="button" class="fm-tray-btn" data-act="details" data-id="${task.id}">${t('fmtray.details', 'Details')}</button>`
      : '';
  const hide = ended
    ? html`<button type="button" class="fm-tray-btn" data-act="hide" data-id="${task.id}">${t('fmtray.hide', 'Hide')}</button>`
    : '';
  return html`<div class="fm-tray-row${stopped ? ' is-stopped' : ''}" data-id="${task.id}">
    <span class="fm-tray-label" title="${label}">${label}</span>
    ${stopped ? '' : bar}
    <span class="fm-tray-status" title="${taskStatus(task)}">${taskStatus(task)}</span>${acts}${details}${hide}
  </div>`;
}

/**
 * The items of a transfer that failed, each with where it is (in place names) and why, in words.
 * @param {any} task
 */
export function openFailedDetails(task) {
  const dlg = openFmDialog({ id: 'fm-tray-details', title: taskLabel(task) });
  const list = document.createElement('ul');
  list.className = 'fm-tray-errors';
  for (const e of task.result?.errors || []) {
    const path = String(e.path || '').replace(/\/+$/, '');
    const li = document.createElement('li');
    const name = document.createElement('strong');
    name.textContent = path.split('/').pop() || path;
    const where = document.createElement('span');
    where.className = 'fm-tray-err-where';
    where.textContent = wherePath(path.slice(0, path.lastIndexOf('/')) || '/');
    const why = document.createElement('span');
    why.textContent = errorWords(e.code, e.error);
    li.append(name, where, why);
    list.append(li);
  }
  const more = failedCount(task) - list.children.length;
  const lead = document.createElement('p');
  lead.textContent = taskStatus(task);
  dlg.body.append(lead, list);
  /** @type {HTMLElement | null} */ (dlg.box.querySelector('.fm-clash-x'))?.focus();
  if (more > 0) {
    const rest = document.createElement('p');
    rest.textContent = t('fmtray.more_failed', 'And {n, plural, one {# more item} other {# more items}}.', { n: more });
    dlg.body.append(rest);
  }
  return dlg;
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
      } else if (btn.dataset.act === 'details') {
        const task = transferCenter.tasks.get(btn.dataset.id) || transferCenter.tasks.get(Number(btn.dataset.id));
        if (task) openFailedDetails(task);
      } else transferCenter.onAction(e);
    },
    signal ? { signal } : undefined
  );
  const off = KibotoEventBus.on('transfers:changed', draw);
  signal?.addEventListener('abort', off);
  draw();
  return { draw, off };
}
