/**
 * The desktop widget "Virtual machines" (smallgap): the machines that run, each with how busy its
 * processor and memory were (the newest reading of the hour the server keeps, vm_stats, and the
 * hour's processor as a line), and how many are stopped. A click opens the Virtual Machines window.
 *
 * Off until the person turns it on in Settings › Desktop and Start › Widgets (like Calendar and Host
 * info), and only for people who may see the machines (vms:read, or system:config, the list's own
 * rule): for anyone else the choice is not shown and the card is never drawn. It reads the saved list
 * of machines (GET /api/vms?launcher=1: no disk, no guest agent) and each running machine's last hour
 * from the system disk, so it never wakes a drive. Its own module and stylesheet, loaded only for
 * someone who turned it on (the first page load stays as it was).
 */
import { api } from '../api.js';
import { KibotoEventBus } from '../event-bus.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { formatPercent } from '../format.js';
import '../styles/vm-widget-lazy.css'; // tokens only

const ID = 'widget-vms';
export const SHOWN_MAX = 4; // machines listed with their numbers; more are counted
export const EVERY_MS = 60_000; // the server keeps one reading a minute
const RUNNING = new Set(['running', 'paused']);
let _timer = 0;
let _turn = 0;

/** Whether this person may see the machines (vms:read or system:config). An account not known yet
 *  sees nothing: the widget appears once it is. */
export function maySeeVms(user = /** @type {any} */ (globalThis).kibotoUser) {
  const scopes = (user && (user.scopes || user.user?.scopes)) || [];
  return ['*', 'vms:*', 'vms:read', 'system:config', 'system:*'].some((s) => scopes.includes(s));
}

/** The newest reading in a range of readings ({cpu: [...], ram: [...]}), or null. */
export function newest(list) {
  const arr = Array.isArray(list) ? list : [];
  for (let i = arr.length - 1; i >= 0; i -= 1)
    if (arr[i] != null && Number.isFinite(Number(arr[i]))) return Number(arr[i]);
  return null;
}

/** The hour's processor as a line's points in a 100 × 24 box (gaps where the machine was off). */
export function sparkPath(cpu) {
  const arr = Array.isArray(cpu) ? cpu : [];
  if (arr.length < 2) return '';
  const step = 100 / (arr.length - 1);
  let d = '';
  let pen = false;
  arr.forEach((v, i) => {
    if (v == null || !Number.isFinite(Number(v))) {
      pen = false;
      return;
    }
    const y = 24 - (Math.max(0, Math.min(100, Number(v))) / 100) * 22 - 1;
    d += `${pen ? 'L' : 'M'}${(i * step).toFixed(1)} ${y.toFixed(1)} `;
    pen = true;
  });
  return d.trim();
}

const pct = (v) => (v == null ? '—' : formatPercent(v, 0));

/** The card's inside: the running machines with their numbers, then the stopped ones counted. */
export function vmWidgetHtml(machines, usage = new Map(), failed = false) {
  const running = machines.filter((m) => RUNNING.has(String(m.state)));
  const stopped = machines.length - running.length;
  const rows = running.slice(0, SHOWN_MAX).map((m) => {
    const u = usage.get(m.id) || {};
    const path = sparkPath(u.cpu);
    return html`<li class="vmw-row">
      <span class="vmw-name" translate="no" title="${m.name || m.id}">${m.name || m.id}</span>
      <span class="vmw-nums">${t('vmwid.load', 'CPU {cpu} · Memory {ram}', { cpu: pct(newest(u.cpu)), ram: pct(newest(u.ram)) })}</span>
      ${path ? html`<svg class="vmw-spark" viewBox="0 0 100 24" preserveAspectRatio="none" aria-hidden="true" focusable="false"><path d="${path}" /></svg>` : ''}
    </li>`;
  });
  return html`<div class="widget-header">
      <span class="widget-title"><svg class="ic dsk-size" aria-hidden="true"><use href="#i-vm" /></svg> <span>${t('vmwid.title', 'Virtual machines')}</span></span>
      <span class="widget-badge">${t('vmwid.running', 'Running: {n}', { n: running.length })}</span>
    </div>
    ${
      failed
        ? html`<p class="vmw-note">${t('vmwid.unread', 'The machines could not be read just now.')}</p>`
        : running.length
          ? html`<ul class="vmw-list">${rows}</ul>`
          : html`<p class="vmw-note">${t('vmwid.none', 'No machine is running.')}</p>`
    }
    ${running.length > SHOWN_MAX ? html`<p class="vmw-note">${t('vmwid.more', 'More running: {n}', { n: running.length - SHOWN_MAX })}</p>` : ''}
    ${stopped && !failed ? html`<p class="vmw-note">${t('vmwid.stopped', 'Stopped: {n}', { n: stopped })}</p>` : ''}`;
}

/** Opens the Virtual Machines window. */
export const openVms = () => KibotoEventBus.emit('app:open', { id: 'vm' });

function card(doc, box) {
  let el = /** @type {HTMLElement | null} */ (doc.getElementById(ID));
  if (el) return el;
  el = doc.createElement('div');
  el.id = ID;
  el.className = 'desktop-widget vmw';
  el.setAttribute('role', 'button');
  el.tabIndex = 0;
  el.title = t('vmwid.open', 'Open Virtual Machines');
  el.addEventListener('click', (e) => {
    if (/** @type {HTMLElement} */ (e.target).closest('.widget-handle, .widget-close')) return;
    openVms();
  });
  el.addEventListener('keydown', (e) => {
    if ((e.key === 'Enter' || e.key === ' ') && e.target === el) {
      e.preventDefault();
      openVms();
    }
  });
  box.insertBefore(el, box.querySelector('.app-widget')); // before the apps' widgets, which come last
  return el;
}

/** Reads the machines and the running ones' last hour; draws the card. */
async function fill(el, turn) {
  let machines = [];
  let failed = false;
  try {
    const list = await api.get('/api/vms?launcher=1');
    machines = Array.isArray(list) ? list : [];
  } catch {
    failed = true;
  }
  const usage = new Map();
  const running = machines.filter((m) => RUNNING.has(String(m.state))).slice(0, SHOWN_MAX);
  await Promise.all(
    running.map((m) =>
      api
        .get(`/api/vms/${encodeURIComponent(m.id)}/usage?range=1h`)
        .then((u) => usage.set(m.id, u || {}))
        .catch(() => {})
    )
  );
  if (turn !== _turn || !el.isConnected) return;
  el.innerHTML = String(vmWidgetHtml(machines, usage, failed));
}

/** Stops the refresh. */
export function stopVmWidget() {
  clearTimeout(_timer);
  _timer = 0;
}

/**
 * Draws the card when the person turned it on and may see the machines, else takes it away; then
 * reads it again every minute while it is there and the page is seen.
 * @returns {Promise<boolean>} whether the card is shown
 */
export async function drawVmWidget(config, doc = document) {
  const turn = ++_turn;
  stopVmWidget();
  const box = doc.getElementById('desktop-widgets-container');
  const on = Boolean(config?.widgets?.vms) && maySeeVms();
  if (!box || !on) {
    doc.getElementById(ID)?.remove();
    return false;
  }
  const el = card(doc, box);
  await fill(el, turn);
  if (turn === _turn) {
    const again = () => {
      if (turn !== _turn || !el.isConnected) return;
      if (doc.hidden) _timer = /** @type {any} */ (setTimeout(again, EVERY_MS));
      else
        void fill(el, turn).then(() => turn === _turn && (_timer = /** @type {any} */ (setTimeout(again, EVERY_MS))));
    };
    _timer = /** @type {any} */ (setTimeout(again, EVERY_MS));
  }
  return true;
}

/** Settings › Widgets: the "Virtual machines" choice shows only for people who may see the machines. */
export function showVmWidgetChoice(doc = document) {
  const row = /** @type {HTMLElement | null} */ (doc.querySelector('.widget-sortable-item[data-widget-id="vms"]'));
  if (row) row.hidden = !maySeeVms();
  return row ? !row.hidden : false;
}
