/**
 * Split panes in a Terminal tab (later-terminal): a tab holds up to four panes, each its own session (a host shell,
 * an app or a light machine) opened with the same checks as a new tab. This module keeps the layout of a tab (a small
 * tree of splits), where each pane and divider sits, the remembered form of a layout, and the markup and words of the
 * split menu, a new pane's "Open in this pane" list, a pane's head and the pane switcher. Every word here is
 * written out in this module only, so they load as a part of their own (tpanes) and nothing is added to the first
 * load or the Terminal's own part.
 */
import { html, raw } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';

await loadTexts('tpanes');

/** Panes in one tab, at most. */
export const MAX_PANES = 4;
/** A divider never leaves a pane smaller than this share of its split. */
const MIN_RATIO = 0.15;
const MAX_RATIO = 0.85;
/** One press of an arrow key on a divider moves it this far. */
export const RATIO_STEP = 0.05;

/**
 * A layout: a pane, or two parts split side by side ('row': a left and a right) or one above the other ('col').
 * @typedef {{ t: 'pane', id: string } | { t: 'split', dir: 'row' | 'col', ratio: number, a: Layout, b: Layout }} Layout
 */

/** @param {string} id @returns {Layout} */
export function paneLeaf(id) {
  return { t: 'pane', id };
}

/** The panes of a layout, left to right and top to bottom. @param {Layout | null} node @returns {string[]} */
export function leafIds(node) {
  if (!node) return [];
  if (node.t === 'pane') return [node.id];
  return [...leafIds(node.a), ...leafIds(node.b)];
}

/** Whether any panes of a layout sit side by side. @param {Layout | null | undefined} node @returns {boolean} */
export function hasSideBySide(node) {
  if (!node || node.t === 'pane') return false;
  return node.dir === 'row' || hasSideBySide(node.a) || hasSideBySide(node.b);
}

/**
 * The layout with pane `target` split in two: the new pane `newId` to its right ('right') or below it ('down').
 * @param {Layout} node @param {string} target @param {string} newId @param {'right' | 'down'} how
 * @returns {Layout}
 */
export function splitPane(node, target, newId, how) {
  if (node.t === 'pane') {
    if (node.id !== target) return node;
    return { t: 'split', dir: how === 'down' ? 'col' : 'row', ratio: 0.5, a: node, b: paneLeaf(newId) };
  }
  return { ...node, a: splitPane(node.a, target, newId, how), b: splitPane(node.b, target, newId, how) };
}

/** The layout without pane `id` (its neighbour takes its room), or null when it was the last one.
 *  @param {Layout | null} node @param {string} id @returns {Layout | null} */
export function removePane(node, id) {
  if (!node) return null;
  if (node.t === 'pane') return node.id === id ? null : node;
  const a = removePane(node.a, id);
  const b = removePane(node.b, id);
  if (!a) return b;
  if (!b) return a;
  return { ...node, a, b };
}

/** The layout with pane `from` named `to` (a new pane's place taken by the session opened in it).
 *  @param {Layout} node @param {string} from @param {string} to @returns {Layout} */
export function renamePane(node, from, to) {
  if (node.t === 'pane') return node.id === from ? paneLeaf(to) : node;
  return { ...node, a: renamePane(node.a, from, to), b: renamePane(node.b, from, to) };
}

/** @param {number} r */
function clampRatio(r) {
  const n = Number(r);
  if (!Number.isFinite(n)) return 0.5;
  return Math.min(MAX_RATIO, Math.max(MIN_RATIO, n));
}

/** The layout with the divider at `path` ('' for the outermost, then 'a'/'b' per level) moved to `ratio`.
 *  @param {Layout} node @param {string} path @param {number} ratio @returns {Layout} */
export function setRatio(node, path, ratio) {
  if (node.t === 'pane') return node;
  if (!path) return { ...node, ratio: clampRatio(ratio) };
  const side = path[0] === 'b' ? 'b' : 'a';
  return { ...node, [side]: setRatio(node[side], path.slice(1), ratio) };
}

/** The split at `path`, or null. @param {Layout} node @param {string} path */
export function splitAt(node, path) {
  let cur = node;
  for (const step of path) {
    if (!cur || cur.t !== 'split') return null;
    cur = step === 'b' ? cur.b : cur.a;
  }
  return cur && cur.t === 'split' ? cur : null;
}

/**
 * Where each pane and divider sits, in percent of the tab's area.
 * @param {Layout} node
 * @returns {{ panes: Record<string, {x: number, y: number, w: number, h: number}>,
 *   dividers: {path: string, dir: 'row' | 'col', ratio: number, x: number, y: number, w: number, h: number,
 *     area: {x: number, y: number, w: number, h: number}}[] }}
 */
export function layoutBoxes(node) {
  /** @type {Record<string, {x: number, y: number, w: number, h: number}>} */
  const panes = {};
  /** @type {any[]} */
  const dividers = [];
  const walk = (n, x, y, w, h, path) => {
    if (n.t === 'pane') {
      panes[n.id] = { x, y, w, h };
      return;
    }
    const r = clampRatio(n.ratio);
    if (n.dir === 'row') {
      walk(n.a, x, y, w * r, h, `${path}a`);
      walk(n.b, x + w * r, y, w * (1 - r), h, `${path}b`);
      dividers.push({ path, dir: 'row', ratio: r, x: x + w * r, y, w: 0, h, area: { x, y, w, h } });
    } else {
      walk(n.a, x, y, w, h * r, `${path}a`);
      walk(n.b, x, y + h * r, w, h * (1 - r), `${path}b`);
      dividers.push({ path, dir: 'col', ratio: r, x, y: y + h * r, w, h: 0, area: { x, y, w, h } });
    }
  };
  walk(node, 0, 0, 100, 100, '');
  return { panes, dividers };
}

/**
 * The saved form of a layout: pane names become their place in the saved list of sessions; panes that were still
 * choosing what to open are left out. Null when no pane with a session is left.
 * @param {Layout | null} node @param {(id: string) => number} indexOf @returns {any}
 */
export function saveLayout(node, indexOf) {
  if (!node) return null;
  if (node.t === 'pane') {
    const i = indexOf(node.id);
    return i >= 0 ? i : null;
  }
  const a = saveLayout(node.a, indexOf);
  const b = saveLayout(node.b, indexOf);
  if (a === null) return b;
  if (b === null) return a;
  return { d: node.dir === 'col' ? 'col' : 'row', r: Math.round(clampRatio(node.ratio) * 1000) / 1000, a, b };
}

/**
 * A saved layout back as a layout, with each place named by `idOf` (null for a session that could not be opened
 * again: its neighbour takes its room). At most MAX_PANES panes, each place once.
 * @param {any} raw @param {(index: number) => string | null} idOf @returns {Layout | null}
 */
export function loadLayout(raw, idOf) {
  const seen = new Set();
  const walk = (n, depth) => {
    if (depth > MAX_PANES) return null;
    if (Number.isInteger(n)) {
      if (seen.has(n) || seen.size >= MAX_PANES) return null;
      const id = idOf(n);
      if (!id) return null;
      seen.add(n);
      return paneLeaf(id);
    }
    if (!n || typeof n !== 'object') return null;
    const a = walk(n.a, depth + 1);
    const b = walk(n.b, depth + 1);
    if (!a) return b;
    if (!b) return a;
    return /** @type {Layout} */ ({ t: 'split', dir: n.d === 'col' ? 'col' : 'row', ratio: clampRatio(n.r), a, b });
  };
  return walk(raw, 0);
}

// ---- words and markup ----

const ICON_RIGHT = raw(
  '<svg class="ic tm-ic-sm" viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2" fill="none" stroke="currentColor" stroke-width="2"/><path d="M12 4v16" fill="none" stroke="currentColor" stroke-width="2"/></svg>'
);
const ICON_DOWN = raw(
  '<svg class="ic tm-ic-sm" viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2" fill="none" stroke="currentColor" stroke-width="2"/><path d="M3 12h18" fill="none" stroke="currentColor" stroke-width="2"/></svg>'
);
const ICON_NEXT = raw(
  '<svg class="ic tm-ic-sm" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>'
);
const ICON_CLOSE = raw(
  '<svg class="ic tm-ic-sm" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>'
);

/** "A tab holds up to 4 panes." */
export function fullText() {
  return t('tpanes.full', 'A tab holds up to {max} panes.', { max: MAX_PANES });
}

/** The toolbar's Split button (it opens the split menu). @param {{open: boolean, disabled: boolean}} s */
export function splitButtonHtml({ open, disabled }) {
  const tip = disabled ? t('tpanes.no_tab', 'Open a tab first') : t('tpanes.split_tip', 'Split this tab into panes');
  return html`<button type="button" class="tm-btn is-ghost tm-split-btn" data-tm-act="toggle-split-menu" aria-haspopup="menu" aria-expanded="${open ? 'true' : 'false'}" aria-controls="tm-split-menu" title="${tip}" ${disabled ? raw('disabled') : raw('')}>
    ${ICON_RIGHT}<span>${t('tpanes.split', 'Split')}</span>
  </button>`;
}

/**
 * The split menu under the Split button.
 * @param {{count: number}} s how many panes the tab has now
 */
export function splitMenuHtml({ count }) {
  const full = count >= MAX_PANES;
  const dis = full ? html`disabled title="${fullText()}"` : raw('');
  const split = count > 1;
  return html`<div class="tm-split-menu" id="tm-split-menu" role="menu" aria-label="${t('tpanes.split', 'Split')}">
    <button type="button" class="tm-split-item" role="menuitem" data-tm-act="split-right" ${dis}>
      ${ICON_RIGHT}<span class="tm-split-word">${t('tpanes.split_right', 'Split right')}</span><kbd class="tm-kbd">${t('tpanes.sc_right', 'Ctrl+Shift+D')}</kbd>
    </button>
    <button type="button" class="tm-split-item" role="menuitem" data-tm-act="split-down" ${dis}>
      ${ICON_DOWN}<span class="tm-split-word">${t('tpanes.split_down', 'Split down')}</span><kbd class="tm-kbd">${t('tpanes.sc_down', 'Ctrl+Shift+E')}</kbd>
    </button>
    ${
      split
        ? html`<button type="button" class="tm-split-item" role="menuitem" data-tm-act="next-pane">
              ${ICON_NEXT}<span class="tm-split-word">${t('tpanes.next', 'Next pane')}</span><kbd class="tm-kbd">${t('tpanes.sc_next', 'Ctrl+Shift+→')}</kbd>
            </button>
            <button type="button" class="tm-split-item" role="menuitem" data-tm-act="close-pane">
              ${ICON_CLOSE}<span class="tm-split-word">${t('tpanes.close_this', 'Close this pane')}</span>
            </button>`
        : ''
    }
    <p class="tm-split-note">${t(
      'tpanes.note',
      'Up to {max} panes in a tab. Each pane is its own session and asks for a password like a new tab.',
      {
        max: MAX_PANES,
      }
    )}</p>
  </div>`;
}

/** A pane's head when its tab is split: its state, its name and its close button.
 *  @param {{id: string, label: string, status: string, kind?: string, picker?: boolean}} p */
export function paneHeadHtml(p) {
  const dot = p.picker
    ? ' is-muted'
    : p.status === 'open'
      ? ' is-ok'
      : p.status === 'connecting'
        ? ' is-warn'
        : ' is-muted';
  const name = p.picker ? t('tpanes.new_pane', 'New pane') : p.label;
  const kindTag =
    !p.picker && p.kind === 'host'
      ? t('tpanes.kind_host', 'Host')
      : !p.picker && p.kind === 'container'
        ? t('tpanes.kind_container', 'App')
        : !p.picker && p.kind === 'light'
          ? t('tpanes.kind_light', 'Light')
          : '';
  return html`<span class="tm-status-dot${dot}" aria-hidden="true"></span>
    <span class="tm-pane-name">${name}</span>
    ${kindTag ? html`<span class="tm-pane-kind" data-tm-kind="${p.kind || ''}">${kindTag}</span>` : ''}
    <button type="button" class="tm-icon-btn tm-pane-x" data-tm-pane-close="${p.id}" title="${t('tpanes.close', 'Close pane {name}', { name })}" aria-label="${t('tpanes.close', 'Close pane {name}', { name })}">×</button>`;
}

/**
 * A new pane's list of what it can open: the host shell (when it is on), the running apps and the light machines.
 * `prefer` (the target of the pane it was split from) is marked and takes the focus first.
 * @param {{pick: string, hostOn: boolean, apps: any[], lights: any[], prefer: string, lightLine: (m: any) => string}} s
 */
export function pickerHtml({ pick, hostOn, apps, lights, prefer, lightLine }) {
  const row = (key, attrs, body, sub) =>
    html`<button type="button" class="tm-pick-row${key === prefer ? ' is-preferred' : ''}" data-tm-pick="${pick}" data-tm-pick-key="${key}" ${raw(attrs)}>
      ${body}<span class="tm-pick-sub">${sub}</span>
    </button>`;
  const rows = [];
  if (hostOn)
    rows.push(
      row(
        'host',
        'data-tm-pick-kind="host"',
        html`<svg class="ic tm-ic-sm" aria-hidden="true"><use href="#i-terminal"/></svg><span class="tm-pick-name">${t('tpanes.host', 'Host shell')}</span>`,
        t('tpanes.this_machine', 'This machine')
      )
    );
  for (const c of apps) {
    if (c.state && c.state !== 'running') continue;
    rows.push(
      row(
        `app:${c.id}`,
        String(html`data-tm-pick-kind="container" data-tm-pick-id="${c.id}" data-tm-pick-name="${c.name}"`),
        html`<span class="tm-status-dot is-ok" aria-hidden="true"></span><span class="tm-pick-name">${c.name}</span>`,
        t('tpanes.app', 'App')
      )
    );
  }
  for (const m of lights)
    rows.push(
      row(
        `light:${m.name}`,
        String(html`data-tm-pick-kind="light" data-tm-pick-id="${m.name}"`),
        html`<span class="tm-status-dot is-ok" aria-hidden="true"></span><span class="tm-pick-name">${m.name}</span>`,
        t('tpanes.light', 'Light machine · {what}', { what: lightLine(m) || '' })
      )
    );
  return html`<div class="tm-pick">
    <h3 class="tm-pick-title">${t('tpanes.open_here', 'Open in this pane')}</h3>
    <p class="tm-pick-sub-line">${t('tpanes.open_sub', 'Each pane is its own session, with the same checks as a new tab.')}</p>
    ${
      rows.length
        ? html`<div class="tm-pick-list">${rows}</div>`
        : html`<p class="tm-pick-sub-line">${t('tpanes.nothing', 'Nothing to open: turn on the host shell or start an app.')}</p>`
    }
  </div>`;
}

/** The pane switcher of a phone or a narrow window: a split tab shows one pane at a time.
 *  @param {{id: string, label: string, status: string, picker?: boolean}[]} panes @param {string} current */
export function switcherHtml(panes, current) {
  return html`${panes.map((p, i) => {
    const on = p.id === current;
    const dot = p.picker
      ? ' is-muted'
      : p.status === 'open'
        ? ' is-ok'
        : p.status === 'connecting'
          ? ' is-warn'
          : ' is-muted';
    return html`<button type="button" class="tm-pane-tab${on ? ' is-active' : ''}" role="tab" aria-selected="${on ? 'true' : 'false'}" data-tm-pane-go="${p.id}">
      <span class="tm-status-dot${dot}" aria-hidden="true"></span><span class="tm-pane-num">${i + 1}</span><span class="tm-pane-name">${p.picker ? t('tpanes.new_pane', 'New pane') : p.label}</span>
    </button>`;
  })}`;
}

/** The pane count on a split tab. @param {number} n */
export function countBadgeHtml(n) {
  if (n < 2) return raw('');
  const words = t('tpanes.count', 'Panes: {n}', { n });
  return html`<span class="tm-tab-panes" title="${words}">${ICON_RIGHT}<span class="sr-only">${words}</span><span aria-hidden="true">${n}</span></span>`;
}

/** "Pane 2 of 3" in the status line. @param {number} i @param {number} n */
export function paneOfText(i, n) {
  return t('tpanes.pane_of', 'Pane {i} of {n}', { i, n });
}

/** "New pane", the name of a pane still choosing what to open. */
export function newPaneText() {
  return t('tpanes.new_pane', 'New pane');
}

/** The divider's name for screen readers. */
export function dividerLabel() {
  return t('tpanes.resize', 'Resize panes');
}

/** The pane switcher's name. */
export function switcherLabel() {
  return t('tpanes.switcher', 'Panes in this tab');
}
