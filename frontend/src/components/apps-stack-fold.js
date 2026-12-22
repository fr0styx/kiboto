/**
 * Installed's stacks, folded and unfolded (ui-apps-stacks): with the Docker details, each stack
 * has a heading in the list and in the cards, with an arrow that folds its apps away; the apps in no
 * stack come last under "Standalone", which folds the same way. Everything starts unfolded. What a
 * person folds is remembered for them in this browser (not on the server: it is only how they like
 * to look at the list here).
 */
import { t } from '../i18n.js';
import { html } from '../html.js';
import { iconSvg } from './apps-icons.js';
import { needsLook } from './app-condition.js';

const STORE = 'kiboto_apps_folded'; // gitleaks:allow (a storage key name)

/** @type {{ who: string | null, folded: Set<string> }} */
const _state = { who: null, folded: new Set() };

/** This browser's storage name for the signed-in person (each person folds their own). */
function storeName() {
  const u = /** @type {any} */ (globalThis).kibotoUser || null;
  const id = u && (u.id || u.user?.id || u.username || u.user?.username);
  return id ? `${STORE}:${id}` : STORE;
}

function folded() {
  const who = storeName();
  if (_state.who !== who) {
    _state.who = who;
    _state.folded = new Set();
    try {
      const saved = JSON.parse(localStorage.getItem(who) || '[]');
      if (Array.isArray(saved)) _state.folded = new Set(saved.map(String));
    } catch {
      // nothing kept (a private window, or something else's value): all unfolded
    }
  }
  return _state.folded;
}

function save() {
  try {
    localStorage.setItem(/** @type {string} */ (_state.who), JSON.stringify([...folded()]));
  } catch {
    // a private window keeps no choice; this page still does
  }
}

/** Whether a stack's apps are folded away ('' = the apps in no stack). */
export const isFolded = (stack) => folded().has(String(stack || ''));

/** Folds or unfolds one stack. */
export function setFolded(stack, on) {
  const set = folded();
  if (on) set.add(String(stack || ''));
  else set.delete(String(stack || ''));
  save();
}

/** Folds or unfolds every stack shown. */
export function setAllFolded(stacks, on) {
  for (const s of stacks) setFolded(s, on);
}

/** Forgets what was read for whoever was signed in (tests; a change of person reads again by itself). */
export function resetFoldsForTesting() {
  _state.who = null;
  _state.folded = new Set();
}

/**
 * The list cut into groups: a heading item before each stack's apps (in the order given; the apps
 * of no stack last, under "Standalone"), its apps left out while it is folded. Each heading counts
 * the apps of its group that are shown. Unchanged when no app is in a stack.
 * @param {any[]} list rows sorted so that a stack's apps sit together
 */
export function withFolds(list) {
  if (!list.some((c) => c && c.stack)) return list;
  /** @type {Map<string, any[]>} */
  const groups = new Map();
  for (const c of list) {
    const s = String((c && c.stack) || '');
    if (!groups.has(s)) groups.set(s, []);
    /** @type {any[]} */ (groups.get(s)).push(c);
  }
  const order = [...groups.keys()].filter(Boolean);
  if (groups.has('')) order.push('');
  const out = [];
  for (const s of order) {
    const rows = /** @type {any[]} */ (groups.get(s));
    const open = !isFolded(s);
    out.push({
      __stack: s,
      open,
      count: rows.length,
      running: rows.filter((c) => c.state === 'running').length,
      look: rows.filter(needsLook).length,
    });
    if (open) out.push(...rows);
  }
  return out;
}

/** A group's name: the stack's, or "Standalone" for the apps in none. */
export const groupName = (head) => head.__stack || t('mgmt.docker_filter_standalone', 'Standalone');

/** "4 apps · 3 running · 1 needs a look" */
export function groupCounts(head) {
  const parts = [
    t('astk.apps', '{count, plural, one {# app} other {# apps}}', { count: head.count }),
    t('aps.count_running', '{n} running', { n: head.running }),
  ];
  if (head.look)
    parts.push(t('astk.look', '{count, plural, one {# needs a look} other {# need a look}}', { count: head.look }));
  return parts.join(' · ');
}

/** The heading's button: the arrow, the name and the counts; Enter or Space (or a click) folds it. */
export function foldButtonHtml(head) {
  return html`<button type="button" class="cw-fold" data-stack="${head.__stack}" aria-expanded="${head.open ? 'true' : 'false'}"
    >${iconSvg('chevron', 'cw-fold-ic')}<span class="cw-stack-name">${groupName(head)}</span><span class="cw-stack-counts"
      >${groupCounts(head)}</span
    ></button
  >`;
}

/** The "···" menu's item: fold every group shown, or unfold them all when all are folded. */
export function foldAllItem(stacks, redraw) {
  const allFolded = stacks.length > 0 && stacks.every(isFolded);
  return {
    icon: allFolded ? '📂' : '🗂', // drawn as line icons (icons/emoji-icons.json)
    label: allFolded ? t('astk.unfold_all', 'Unfold all stacks') : t('astk.fold_all', 'Fold all stacks'),
    group: 'apps',
    key: 'fold-all',
    onClick: () => {
      setAllFolded(stacks, !allFolded);
      redraw();
    },
  };
}
