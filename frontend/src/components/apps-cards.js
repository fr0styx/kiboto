/**
 * The cards view of Apps (the table stays the default): one card per app with its state and the
 * reason, a live CPU line with memory beside it, Open, the main action, its notes and the "···"
 * menu. The choice is remembered in this browser. The buttons carry the same data-action hooks as
 * the table's rows, so one click handler serves both.
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { html, raw } from '../html.js';
import { reconcileKeyedTable } from '../utils.js';
import { conditionView, statusLine } from './app-condition.js';
import { appIconHtml, mainAction, telemetryText, weaknessBadgeHtml } from './docker-table.js';
import { loadHistory, sparkPoints, notesKnown, notesSupported } from './app-more.js';
import { appKey } from './apps-layout.js';
import { foldButtonHtml } from './apps-stack-fold.js';

const VIEW_KEY = 'kiboto_apps_view';

const prefsHolder = () => {
  const u = /** @type {any} */ (globalThis).kibotoUser || null;
  if (!u) return null;
  return u.preferences ? u : u.user && u.user.preferences ? u.user : u;
};

/** 'cards' or 'table' (the default): the person's choice, kept with their account (appui-b); a
 *  choice made in this browser before stands in until they choose again. */
export function appsView() {
  const saved = prefsHolder()?.preferences?.apps_view;
  if (saved === 'cards' || saved === 'table') return saved;
  try {
    return localStorage.getItem(VIEW_KEY) === 'cards' ? 'cards' : 'table';
  } catch {
    return 'table';
  }
}

export function saveAppsView(view) {
  const v = view === 'cards' ? 'cards' : 'table';
  try {
    localStorage.setItem(VIEW_KEY, v);
  } catch {
    // a private window keeps no choice here; the account still does
  }
  const holder = prefsHolder();
  if (!holder) return false;
  holder.preferences = { ...(holder.preferences || {}), apps_view: v };
  api.put('/api/auth/me/preferences', { apps_view: v }).catch(() => {});
  return true;
}

function openUrlOf(c, host) {
  if (c.state !== 'running' || !c.webui_url) return '';
  const url = String(c.webui_url).replace('[HOST]', host);
  return /^https?:\/\//i.test(url) ? url : '';
}

function sparkLabel(c) {
  const telem = telemetryText(c);
  return telem
    ? t('apv.load_label', 'CPU {cpu}, memory {mem}', { cpu: telem.cpu, mem: telem.mem })
    : t('apv.load_none', 'Not running');
}

/** The inside of one card (every value escaped). */
export function cardInner(c, host, updateInfo) {
  const view = conditionView(c);
  const telem = telemetryText(c);
  const main = mainAction(c);
  const mainLabel = t(main.key, main.english);
  const url = openUrlOf(c, host);
  const note = notesKnown(appKey(c));
  const points = sparkPoints(loadHistory(c).cpu);
  const shown = c.label || c.name; // the name in words (ui-apps-plain-app-names); actions keep c.name
  return html`
    <div class="cw-card-head">
      ${raw(appIconHtml(c))}
      <div class="cw-card-titles">
        <button class="btn-docker-name-link cw-card-name" data-id="${c.id}" data-name="${c.name}">${shown}</button>
        ${(c.hardware_badges || []).map((b) => html`<span class="docker-hw-badge docker-hw-${b.id} is-mini">${b.label}</span>`)}
        ${updateInfo?.has_update ? html`<button class="ci-badge badge-update-ready btn-container-act btn-docker-update-badge" data-id="${c.id}" data-name="${c.name}" data-action="update-single">⬆️ ${t('dkt.update_badge', 'Update')}</button>` : ''}
        ${raw(weaknessBadgeHtml(c))}
      </div>
    </div>
    <div class="docker-condition is-${view.look}" title="${c.status || ''}">
      <span class="docker-state-badge"><span aria-hidden="true">${view.icon}</span> ${view.word}</span>
      ${view.dismissed ? html`<span class="cw-seen-tag">${t('apv.seen', 'Seen')}</span>` : ''}
    </div>
    <p class="cw-card-why">${view.why || statusLine(c) || ' '}</p>
    <div class="cw-card-load">
      <svg class="cw-spark" viewBox="0 0 96 24" preserveAspectRatio="none" role="img" aria-label="${sparkLabel(c)}"><polyline class="cw-spark-line" points="${points}"></polyline></svg>
      <span class="cw-card-nums">${telem ? html`<span class="telem-cpu">${telem.cpu}</span> <span class="telem-mem">${telem.mem}</span>` : html`<span class="cw-dash">—</span>`}</span>
    </div>
    ${note ? html`<p class="cw-card-note" title="${note}">📝 ${note}</p>` : ''}
    ${raw(c.kept_html || '')}
    <div class="cw-card-foot">
      ${url ? html`<a class="btn-pill-toggle cw-open-btn" href="${url}" target="_blank" rel="noopener noreferrer" aria-label="${t('apps.open_name', 'Open {name}', { name: shown })}">${t('apps.open', 'Open')}</a>` : ''}
      <button class="btn-container-act cw-main-act ${main.cls}" data-id="${c.id}" data-name="${c.name}" data-action="${main.act}" aria-label="${`${mainLabel}: ${shown}`}"><span aria-hidden="true">${main.icon}</span><span class="cw-main-label">${mainLabel}</span></button>
      ${notesSupported() ? html`<button class="btn-container-act btn-docker-notes" data-id="${c.id}" data-name="${c.name}" data-action="notes" aria-label="${t('apv.notes_title', 'Notes for {name}', { name: c.name })}" title="${t('apv.notes_title', 'Notes for {name}', { name: c.name })}">📝</button>` : ''}
      <button class="btn-container-act cw-more-btn" data-id="${c.id}" data-name="${c.name}" data-image="${c.image || ''}" data-action="more-sheet" aria-haspopup="menu" aria-label="${t('apv.more_named', 'More for {name}', { name: shown })}">···</button>
    </div>`;
}

/** What makes a card worth drawing again: anything but the live load (that is patched in place). */
function cardSig(c, updateInfo) {
  const v = conditionView(c);
  return [
    c.id,
    c.name,
    c.label || '',
    c.state,
    v.condition,
    v.look,
    v.why,
    updateInfo?.has_update ? 1 : 0,
    c.weakness ? `${c.weakness.serious}:${c.weakness.look}` : '',
    notesKnown(appKey(c)) || '',
    notesSupported() ? 1 : 0,
    c.webui_url || '',
    c.logo || '',
    c.kept_html || '', // the line of the old versions its updates kept (apps-kept.js)
  ].join('|');
}

function createCard(c, host, updateInfo, draggable) {
  const el = document.createElement('article');
  el.className = 'cw-card';
  el.dataset.id = c.id || '';
  el.dataset.dragKey = appKey(c);
  el.tabIndex = -1; // its own controls are the Tab stop (apps-roving.js)
  el.setAttribute('aria-label', c.label || c.name || '');
  el.draggable = draggable;
  el.dataset.sig = cardSig(c, updateInfo);
  el.innerHTML = cardInner(c, host, updateInfo);
  return el;
}

/** Only the live parts of a card: the line, the numbers and the line's words. */
export function patchCard(el, c) {
  const points = sparkPoints(loadHistory(c).cpu);
  const line = el.querySelector('.cw-spark-line');
  if (line && line.getAttribute('points') !== points) line.setAttribute('points', points);
  const svg = el.querySelector('.cw-spark');
  const label = sparkLabel(c);
  if (svg && svg.getAttribute('aria-label') !== label) svg.setAttribute('aria-label', label);
  const telem = telemetryText(c);
  const cpu = el.querySelector('.telem-cpu');
  const mem = el.querySelector('.telem-mem');
  if (telem && cpu && mem) {
    if (cpu.textContent !== telem.cpu) cpu.textContent = telem.cpu;
    if (mem.textContent !== telem.mem) mem.textContent = telem.mem;
  }
}

function updateCard(el, c, host, updateInfo, draggable) {
  el.draggable = draggable;
  el.dataset.dragKey = appKey(c);
  const sig = cardSig(c, updateInfo);
  if (el.dataset.sig !== sig) {
    el.dataset.sig = sig;
    el.innerHTML = cardInner(c, host, updateInfo);
    return;
  }
  patchCard(el, c);
}

/** A stack's heading across the grid (apps-stack-fold.js): its arrow folds the stack's cards away. */
function updateGroupHead(el, head) {
  const sig = `${head.__stack}|${head.open}|${head.count}|${head.running}|${head.look}`;
  if (el.dataset.sig === sig) return;
  el.dataset.sig = sig;
  const focused = el.contains(document.activeElement);
  el.innerHTML = foldButtonHtml(head);
  if (focused) /** @type {HTMLElement | null} */ (el.querySelector('.cw-fold'))?.focus();
}

function createGroupHead(head) {
  const el = document.createElement('div');
  el.className = 'cw-group-head';
  el.setAttribute('role', 'heading');
  el.setAttribute('aria-level', '3');
  updateGroupHead(el, head);
  return el;
}

/**
 * Draws the cards of the shown apps, keeping the cards that are there; a stack's heading item
 * ({ __stack }) draws its heading across the grid.
 * @param {HTMLElement} grid
 * @param {any[]} rows
 * @param {{ host: string, updateInfo: (c: any) => any, draggable: boolean }} ctx
 */
export function renderCards(grid, rows, ctx) {
  if (!grid) return;
  if (!rows.length) {
    grid.innerHTML = html`<p class="cwm-muted-center">${t('mgmt.docker_no_matching', 'No apps match your search or filter.')}</p>`;
    return;
  }
  const isHead = (c) => c.__stack !== undefined;
  reconcileKeyedTable(
    grid,
    rows,
    (c) => (isHead(c) ? `__cw-group-${c.__stack}` : c.id || c.name),
    (c) => (isHead(c) ? createGroupHead(c) : createCard(c, ctx.host, ctx.updateInfo(c), ctx.draggable)),
    (el, c) => (isHead(c) ? updateGroupHead(el, c) : updateCard(el, c, ctx.host, ctx.updateInfo(c), ctx.draggable))
  );
}

/** The live tick: each card's load only. */
export function patchCards(grid, byId) {
  if (!grid) return;
  for (const el of /** @type {NodeListOf<HTMLElement>} */ (grid.querySelectorAll('.cw-card'))) {
    const c = byId.get(el.dataset.id || '');
    if (c) patchCard(el, c);
  }
}
