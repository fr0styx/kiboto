/**
 * Settings → Appearance → Desktop: the Start menu's default pins for each role (stage 6b). Only for
 * administrators (system:config): start-button.js mounts this card into the Dock pane each time
 * the pane opens, with the registry and the gates (this lazy module must not import the dock's
 * first-load modules).
 *
 * Why here: Start sits in the dock, and the Desktop tab of Appearance is where the dock is set up.
 * Appearance already holds a household choice that only administrators see (the default
 * wallpaper), and this is the same kind of thing: what everyone starts with until they pick their
 * own.
 *
 * Each role starts with Kiboto's pins (start-model.js DEFAULT_PINS). An administrator adds, removes
 * and moves pins with buttons, or puts Kiboto's pins back; each change is saved at once
 * (PUT /api/start/defaults/{role}, DELETE to reset). A person who changed their own pins keeps
 * theirs. The preview shows what people with the role see: only what the role may open, as in
 * Start itself. Pinning is presentation: every app and page checks the person's rights itself.
 */
import { getLanguage, t } from '../../i18n.js';
import { html } from '../../html.js';
import { api } from '../../api.js';
import { formatRole } from '../role-names.js';
import { kibotoPins, mayList } from './start-model.js';

const CARD_ID = 'stdef-card';

/** @type {any} */
let _ctx = null;
/** @type {HTMLElement | null} */
let _card = null;
/** @type {{id: string, name: string, scopes: string[], kib: boolean, pins: string[] | null}[]} */
let _roles = [];
let _role = '';
let _max = 24;
/** @type {any[]} the household's apps, for the list to add from */
let _apps = [];
let _busy = false;

const roleById = (id) => _roles.find((r) => r.id === id) || null;
const current = () => roleById(_role);
/** The role's pins now: the household's, else Kiboto's. */
const pinsOf = (role) => (role?.pins ? [...role.pins] : kibotoPins(role?.id || ''));

/** What an id stands for: one of Kiboto's apps, a view inside one (an old entry that moved there:
 *  app-registry.js VIEW_ALIASES), a household app, a machine, or unknown. */
function entryOf(id) {
  const own = (_ctx?.apps || []).find((/** @type {any} */ a) => a.id === id && a.listed !== false);
  if (own) return { id, name: own.title(), icon: own.icon, entry: own, kind: 'app' };
  const view = (_ctx?.views || []).find((/** @type {any} */ v) => v.id === id);
  const home = view && (_ctx.apps || []).find((/** @type {any} */ a) => a.id === view.app);
  if (home) return { id, name: view.title(), icon: view.icon || home.icon, entry: view, home, kind: 'view' };
  if (id.startsWith('docker:')) {
    const app = _apps.find((/** @type {any} */ a) => `docker:${a.name}` === id);
    return { id, name: app?.label || id.slice(7), kind: 'household' };
  }
  if (id.startsWith('vm:')) return { id, name: id.slice(3), kind: 'vm' };
  return { id, name: id, kind: 'unknown' };
}

function iconHtml(e) {
  if (e.icon)
    return html`<span class="stdef-ico" aria-hidden="true"><svg class="ic"><use href="${e.icon}" /></svg></span>`;
  const letter = (e.name.match(/[\p{L}\p{N}]/u)?.[0] || '?').toUpperCase();
  return html`<span class="stdef-ico stdef-letter" aria-hidden="true">${letter}</span>`;
}

/** Whether people with the role see the entry in Start (true, false, or 'maybe' for a household
 *  app or machine: that depends on whom it is shared with). */
function seenBy(role, e) {
  if (e.kind === 'household' || e.kind === 'vm') return 'maybe';
  if (e.kind !== 'app' && e.kind !== 'view') return false;
  const user = { id: '', role_id: role.id, scopes: role.scopes || [], ai: { chat: role.kib !== false } };
  const gate = { user, canOpen: _ctx.canOpen, hasScope: _ctx.hasScope, hasLcd: _ctx.hasLcd };
  // a view: the view's gate and its app's, as Start's search checks them
  return mayList(e.entry, gate) && (!e.home || mayList(e.home, gate));
}

/* ---------- drawing ---------- */

function rowHtml(e, i, count) {
  const first = i === 0;
  const last = i === count - 1;
  return html`<li class="stdef-row">
    ${iconHtml(e)}<span class="stdef-name">${e.name}</span>
    <span class="stdef-acts">
      <button type="button" class="btn-pill-toggle is-small" data-act="up" data-id="${e.id}"
        aria-label="${t('stdef.up_one', 'Move {name} up', { name: e.name })}"
        title="${first ? t('stdef.first', 'Already first') : ''}" ${first ? 'disabled' : ''}>${t('stdef.up', 'Up')}</button>
      <button type="button" class="btn-pill-toggle is-small" data-act="down" data-id="${e.id}"
        aria-label="${t('stdef.down_one', 'Move {name} down', { name: e.name })}"
        title="${last ? t('stdef.last', 'Already last') : ''}" ${last ? 'disabled' : ''}>${t('stdef.down', 'Down')}</button>
      <button type="button" class="btn-pill-toggle is-small" data-act="remove" data-id="${e.id}"
        aria-label="${t('stdef.remove_one', 'Remove {name}', { name: e.name })}">${t('stdef.remove', 'Remove')}</button>
    </span>
  </li>`;
}

function groupLabel(g) {
  const names = {
    files: () => t('stm.grp_files', 'Files & media'),
    installed: () => t('stm.grp_installed', 'Installed apps'),
    vms: () => t('stm.grp_vms', 'Machines'),
    tools: () => t('stm.grp_tools', 'Tools'),
    storage: () => t('stm.grp_storage', 'Storage & backup'),
    system: () => t('stm.grp_system', 'System'),
  };
  return (names[/** @type {keyof typeof names} */ (g)] || (() => g))();
}

/** The apps that can be added: Kiboto's by group, then the household's, each not pinned yet. */
function addOptions(pins) {
  const collator = new Intl.Collator(getLanguage() || undefined, { numeric: true, sensitivity: 'base' });
  const byName = (/** @type {any} */ a, /** @type {any} */ b) => collator.compare(a.name, b.name);
  const groups = (_ctx.groups || []).map((/** @type {string} */ g) => {
    const own = (_ctx.apps || [])
      .filter((/** @type {any} */ a) => a.listed !== false && a.group === g && !pins.includes(a.id))
      .map((/** @type {any} */ a) => ({ id: a.id, name: a.title() }));
    const household =
      g === 'installed'
        ? _apps.map((a) => ({ id: `docker:${a.name}`, name: a.label || a.name })).filter((a) => !pins.includes(a.id))
        : [];
    return [g, [...own, ...household].sort(byName)];
  });
  return groups.filter(([, list]) => list.length);
}

function previewHtml(role, pins) {
  const entries = pins.map(entryOf);
  const shown = entries.filter((e) => seenBy(role, e));
  const hidden = entries.filter((e) => !seenBy(role, e));
  return html`<h4 class="stdef-h" id="stdef-preview-h">
      ${t('stdef.preview', 'What people with this role see')}
    </h4>
    ${
      shown.length
        ? html`<ul class="stdef-preview" role="list" aria-labelledby="stdef-preview-h">
          ${shown.map(
            (e) => html`<li class="stdef-tile">
              ${iconHtml(e)}<span class="stdef-name">${e.name}</span>
              ${seenBy(role, e) === 'maybe' ? html`<span class="stdef-sub">${t('stdef.if_shared', 'If shared with them')}</span>` : ''}
            </li>`
          )}
        </ul>`
        : html`<p class="stdef-note">${t('stdef.preview_none', 'Nothing pinned that this role can open.')}</p>`
    }
    ${
      hidden.length
        ? html`<p class="stdef-note">
          ${t('stdef.not_shown', 'Not shown, because this role cannot open them: {names}', {
            names: hidden.map((e) => e.name).join(', '),
          })}
        </p>`
        : ''
    }`;
}

function cardHtml() {
  const role = current();
  if (!role)
    return html`<p class="stdef-note">${t('stdef.no_roles', 'The roles could not be read. Try again in a moment.')}</p>`;
  const pins = pinsOf(role);
  const own = Boolean(role.pins);
  const full = pins.length >= _max;
  const options = addOptions(pins);
  const cannotAdd = full
    ? t('stdef.full', 'A role can have at most {max} pins.', { max: _max })
    : !options.length
      ? t('stdef.all_added', 'Every app is pinned already.')
      : '';
  return html`<div class="stdef-head">
      <div>
        <h3 class="dck-fs135-bold-strong stdef-title" id="stdef-title">${t('stdef.title', 'Start menu: pins for each role')}</h3>
        <p class="dck-xs-muted">
          ${t('stdef.desc', 'What Start pins for people who have not changed their own pins. Each person sees only the apps they may open.')}
        </p>
      </div>
    </div>
    <div class="stdef-bar">
      <label class="dck-xs-bold-muted" for="stdef-role">${t('stdef.role', 'Role')}</label>
      <select id="stdef-role" class="stdef-select">
        ${_roles.map((r) => html`<option value="${r.id}" ${r.id === role.id ? 'selected' : ''}>${formatRole(r.id, r.name)}</option>`)}
      </select>
      <span class="stdef-state">${own ? t('stdef.own', 'Chosen for this household') : t('stdef.kiboto', 'Kiboto’s defaults')}</span>
      <button type="button" class="btn-pill-toggle is-small" data-act="reset"
        title="${own ? '' : t('stdef.reset_none', 'This role has Kiboto’s pins already.')}" ${own ? '' : 'disabled'}>
        ${t('stdef.reset', 'Reset to Kiboto’s defaults')}
      </button>
    </div>
    <h4 class="stdef-h" id="stdef-list-h">${t('stdef.pinned', 'Pinned, in this order')}</h4>
    ${
      pins.length
        ? html`<ol class="stdef-list" aria-labelledby="stdef-list-h">
          ${pins.map((id, i) => rowHtml(entryOf(id), i, pins.length))}
        </ol>`
        : html`<p class="stdef-note">${t('stdef.empty', 'Nothing pinned: people with this role start with an empty Pinned row.')}</p>`
    }
    <div class="stdef-bar">
      <label class="dck-xs-bold-muted" for="stdef-add">${t('stdef.add_label', 'Add an app')}</label>
      <select id="stdef-add" class="stdef-select" ${cannotAdd ? 'disabled' : ''} title="${cannotAdd}">
        ${options.map(
          ([g, list]) => html`<optgroup label="${groupLabel(g)}">
            ${list.map((/** @type {any} */ a) => html`<option value="${a.id}">${a.name}</option>`)}
          </optgroup>`
        )}
      </select>
      <button type="button" class="btn-pill-toggle is-small" data-act="add" title="${cannotAdd}" ${cannotAdd ? 'disabled' : ''}>
        ${t('stdef.add', 'Add')}
      </button>
    </div>
    ${previewHtml(role, pins)}
    <div class="sr-only" role="status" aria-live="polite" id="stdef-status"></div>`;
}

/** Draws the card again, keeping focus on the same control (or the list's next one). */
function render(focus = null) {
  if (!_card) return;
  const was = /** @type {HTMLElement | null} */ (document.activeElement);
  const keep = focus || (was && _card.contains(was) ? { act: was.dataset.act, id: was.dataset.id, el: was.id } : null);
  _card.innerHTML = cardHtml();
  if (!keep) return;
  const pick = (/** @type {string} */ sel) => /** @type {HTMLElement | null} */ (_card?.querySelector(sel));
  const target =
    (keep.el && pick(`#${keep.el}`)) ||
    (keep.act && keep.id && pick(`[data-act="${keep.act}"][data-id="${CSS.escape(keep.id)}"]:not([disabled])`)) ||
    (keep.id && pick(`[data-id="${CSS.escape(keep.id)}"]:not([disabled])`)) ||
    (keep.act && pick(`[data-act="${keep.act}"]:not([disabled])`)) ||
    pick('.stdef-list button:not([disabled])') ||
    pick('#stdef-add:not([disabled])') ||
    pick('#stdef-role');
  target?.focus();
}

function say(text) {
  const status = _card?.querySelector('#stdef-status');
  if (status) status.textContent = text;
}

/* ---------- changes ---------- */

async function save(pins, said, focus) {
  const role = current();
  if (!role || _busy) return;
  _busy = true;
  try {
    const res = await api.put(`/api/start/defaults/${encodeURIComponent(role.id)}`, { pins });
    role.pins = Array.isArray(res?.pins) ? res.pins : pins;
    render(focus);
    say(said);
  } catch {
    _ctx.toast?.(t('stm.change_failed', 'That did not save. Try again.'), 'error');
  } finally {
    _busy = false;
  }
}

async function reset() {
  const role = current();
  if (!role || _busy) return;
  _busy = true;
  try {
    await api.delete(`/api/start/defaults/${encodeURIComponent(role.id)}`);
    role.pins = null;
    render({ el: 'stdef-role' });
    say(t('stdef.reset_done', '{role}: Kiboto’s pins again', { role: formatRole(role.id, role.name) }));
  } catch {
    _ctx.toast?.(t('stm.change_failed', 'That did not save. Try again.'), 'error');
  } finally {
    _busy = false;
  }
}

function onClick(e) {
  const btn = /** @type {HTMLElement | null} */ (/** @type {Element} */ (e.target).closest('button[data-act]'));
  if (!btn || /** @type {HTMLButtonElement} */ (btn).disabled) return;
  const act = btn.dataset.act || '';
  if (act === 'reset') return reset();
  const pins = pinsOf(current());
  if (act === 'add') {
    const id = /** @type {HTMLSelectElement | null} */ (_card?.querySelector('#stdef-add'))?.value;
    if (!id || pins.includes(id)) return;
    return save([...pins, id], t('stdef.added', '{name}: added', { name: entryOf(id).name }), { el: 'stdef-add' });
  }
  const id = btn.dataset.id || '';
  const i = pins.indexOf(id);
  if (i < 0) return;
  const name = entryOf(id).name;
  if (act === 'remove') {
    const next = pins.filter((p) => p !== id);
    const after = next[Math.min(i, next.length - 1)];
    return save(next, t('stdef.removed', '{name}: removed', { name }), after ? { act: 'remove', id: after } : null);
  }
  const j = act === 'up' ? i - 1 : i + 1;
  if (j < 0 || j >= pins.length) return;
  [pins[i], pins[j]] = [pins[j], pins[i]];
  const said = t('stdef.moved', '{name}: now {pos} of {count}', { name, pos: j + 1, count: pins.length });
  return save(pins, said, { act, id });
}

function onChange(e) {
  const el = /** @type {HTMLSelectElement} */ (e.target);
  if (el.id !== 'stdef-role') return;
  _role = el.value;
  render({ el: 'stdef-role' });
}

/* ---------- mounting ---------- */

async function load() {
  const [defs, mine] = await Promise.all([
    api.get('/api/start/defaults').catch(() => null),
    api.get('/api/apps/mine').catch(() => null),
  ]);
  _roles = Array.isArray(defs?.roles)
    ? defs.roles
        .filter((/** @type {any} */ r) => r && typeof r.id === 'string')
        .map((/** @type {any} */ r) => ({
          id: r.id,
          name: String(r.name || r.id),
          scopes: Array.isArray(r.scopes) ? r.scopes : [],
          kib: r.kib !== false,
          pins: Array.isArray(r.pins) ? r.pins : null,
        }))
    : [];
  if (Number.isInteger(defs?.max) && defs.max > 0) _max = defs.max;
  _apps = Array.isArray(mine?.apps)
    ? mine.apps.filter((/** @type {any} */ a) => a && typeof a.name === 'string' && a.name)
    : [];
  if (!roleById(_role)) _role = (roleById('share_user') || _roles[0])?.id || '';
}

/**
 * Puts the card at the end of the Dock pane (once; drawn again with fresh lists on every call).
 * @param {HTMLElement} pane the Dock pane of Settings → Appearance
 * @param {any} ctx start-button.js's context: apps, groups, canOpen, hasScope, hasLcd, toast
 */
export async function mountStartDefaults(pane, ctx) {
  _ctx = ctx;
  let card = /** @type {HTMLElement | null} */ (document.getElementById(CARD_ID));
  if (!card) {
    card = document.createElement('section');
    card.id = CARD_ID;
    card.className = 'drawer-card dck-box stdef-card';
    card.setAttribute('aria-labelledby', 'stdef-title');
    card.addEventListener('click', onClick);
    card.addEventListener('change', onChange);
  }
  const host = pane.querySelector('.dck-col') || pane;
  if (card.parentElement !== host) host.appendChild(card);
  _card = card;
  await load();
  render();
  return card;
}

/** Tests start from nothing. */
export function resetStartDefaultsForTests() {
  _ctx = null;
  _card = null;
  _roles = [];
  _role = '';
  _max = 24;
  _apps = [];
  _busy = false;
}
