/**
 * "People at home" in the share sheet for an administrator in a shared folder (filescv-b: the board
 * FilesShare): an "Add a person or a group" field that suggests the people and groups who can't
 * open the folder yet, a row per person or group who can, each with a "Can change / Can only look"
 * menu and Remove, and the administrators as they are (they always can, so their rows are fixed).
 * It is the same list as Settings › Shared folders › Who can open it (share access, one list for
 * Files and the network): the same calls, the same levels, nothing new. A guest only ever looks.
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { html, raw } from '../html.js';
import { showToast } from '../toast.js';
import { shareOf } from './fm-details.js';
import { currentUser } from './fm-view-prefs.js';
import { loadWho } from './fm-who.js';
import { saveShareAccess, shareConflict } from './share-access.js';

const MAX_SUGGESTIONS = 8;

/** A role in a word, under a person's name. */
export function roleWord(role) {
  const words = {
    superadmin: t('role.superadmin', 'Administrator'),
    storage_admin: t('role.storage_admin', 'Storage admin'),
    share_user: t('role.share_user', 'Family member'),
    kid: t('role.kid', 'Kid'),
    guest: t('role.guest', 'Guest'),
    auditor: t('role.auditor', 'Viewer'),
    backup_operator: t('role.backup_operator', 'Backup manager'),
    app_operator: t('role.app_operator', 'App manager'),
  };
  return words[String(role || '')] || '';
}

/** A share's saved access as it is sent back (people, groups, default): the PUT replaces the list whole. */
function kept(sh) {
  return {
    users: { ...(sh.users || {}) },
    ...(sh.groups && Object.keys(sh.groups).length ? { groups: { ...sh.groups } } : {}),
    ...(sh.default ? { default: sh.default } : {}),
  };
}

/**
 * Every share's entry with one person's or group's level set (`level` null: the group is taken
 * off the list), as PUT /storage/share-access takes it.
 * @param {any} access GET /storage/share-access
 * @param {string} share
 * @param {{ kind: 'person' | 'group', id: string }} who
 * @param {string | null} level
 */
export function accessWith(access, share, who, level) {
  /** @type {Record<string, any>} */
  const shares = {};
  for (const s of access?.shares || []) shares[s.name] = kept(s);
  const entry = shares[share] || { users: {} };
  if (who.kind === 'group') {
    const groups = { ...(entry.groups || {}) };
    if (level) groups[who.id] = level;
    else delete groups[who.id];
    if (Object.keys(groups).length) entry.groups = groups;
    else delete entry.groups;
  } else entry.users = { ...(entry.users || {}), [String(who.id).toLowerCase()]: level || 'none' };
  shares[share] = entry;
  return { shares };
}

/**
 * The rows and the suggestions of one shared folder.
 * rows: [{ kind, id, name, note, level, fixed, me }] — the reader first, then administrators, then
 * the others who can open it (those who may change it first); suggestions: the people and groups
 * who can't open it yet.
 * @param {any} share its entry of GET /storage/share-access (name, path, users, groups)
 * @param {any[]} people its people of GET /storage/share-access/who
 * @param {Array<{ name: string, members?: string[] }>} groups GET /groups
 * @param {string} me the reader's user name
 */
export function peopleModel(share, people, groups, me = '') {
  const self = String(me || '').toLowerCase();
  const rows = [];
  const suggestions = [];
  for (const p of people || []) {
    if (p.role === 'helper' || p.cap === 'none') continue;
    const id = String(p.username || '');
    const name = String(p.name || id);
    const mine = Boolean(self) && id.toLowerCase() === self;
    const row = {
      kind: 'person',
      id,
      name: mine ? t('fmshare.you_name', 'You ({name})', { name }) : name,
      face: name,
      note: roleWord(p.role),
      level: p.admin ? 'write' : p.level,
      fixed: Boolean(p.admin),
      me: mine,
      guest: p.role === 'guest',
      readOnly: p.cap === 'read',
    };
    if (p.admin || p.level === 'read' || p.level === 'write') rows.push(row);
    else suggestions.push(row);
  }
  const given = share?.groups || {};
  for (const g of groups || []) {
    const id = String(g?.name || '');
    if (!id) continue;
    const level = given[id];
    const row = {
      kind: 'group',
      id,
      name: t('fmdet.group', 'Group {name}', { name: id }),
      face: id,
      note: t('fmshare.group_n', 'People in it: {n}', { n: (g.members || []).length }),
      level,
      fixed: false,
      me: false,
      guest: false,
    };
    if (level === 'read' || level === 'write') rows.push(row);
    else suggestions.push(row);
  }
  const rank = (r) => (r.me ? 0 : r.fixed ? 1 : r.level === 'write' ? 2 : 3);
  rows.sort((a, b) => rank(a) - rank(b) || a.name.localeCompare(b.name));
  suggestions.sort((a, b) => Number(a.kind === 'group') - Number(b.kind === 'group') || a.name.localeCompare(b.name));
  return { rows, suggestions };
}

/** The suggestions that match what is typed (name or sign-in name), a few at most. */
export function matching(suggestions, typed) {
  const q = String(typed || '')
    .trim()
    .toLowerCase();
  return suggestions
    .filter((s) => !q || s.name.toLowerCase().includes(q) || s.id.toLowerCase().includes(q))
    .slice(0, MAX_SUGGESTIONS);
}

const PERSON_PLUS =
  '<svg viewBox="0 0 24 24" width="16" height="16" stroke="currentColor" stroke-width="2" fill="none" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M15 19v-1a4 4 0 0 0-4-4H7a4 4 0 0 0-4 4v1 M9 10a3 3 0 1 0 0-6 3 3 0 0 0 0 6z M19 8v6 M16 11h6"></path></svg>';

function rowHtml(r, i) {
  const levels = r.guest || r.readOnly ? ['read'] : ['write', 'read'];
  const words = {
    write: t('fmhome.can_change', 'Can change'),
    read: t('fmdet.can_look', 'Can only look'),
  };
  const right = r.fixed
    ? html`<span class="fm-sp-fixed">${words.write}</span>`
    : html`<select class="fm-share-select fm-sp-level" data-sp-row="${i}" aria-label="${t('fmshare.level_of', 'What {name} can do', { name: r.name })}">
        ${levels.map((l) => html`<option value="${l}"${raw(l === r.level ? ' selected' : '')}>${words[l]}</option>`)}
        <option value="none">${t('fmshare.remove', 'Remove')}</option>
      </select>`;
  return html`<li class="fm-sp-row${raw(r.kind === 'group' ? ' is-group' : '')}">
      <span class="fm-det-avatar fm-sp-face" aria-hidden="true">${String(r.face || r.name)
        .slice(0, 1)
        .toUpperCase()}</span>
      <span class="fm-sp-words"><span class="fm-sp-name">${r.name}</span>${r.note ? html`<span class="fm-sp-note">${r.note}</span>` : ''}</span>
      ${right}
    </li>`;
}

function partHtml(model, host) {
  return html`<div class="fm-sp-add">
      ${raw(PERSON_PLUS)}
      <input type="text" id="fm-share-add-input" class="fm-sp-input" role="combobox" autocomplete="off"
        aria-autocomplete="list" aria-expanded="false" aria-controls="fm-share-suggest"
        aria-label="${t('fmshare.add_person', 'Add a person or a group')}" data-i18n-aria-label="fmshare.add_person"
        placeholder="${t('fmshare.add_person', 'Add a person or a group')}" data-i18n-placeholder="fmshare.add_person" />
      <ul class="fm-sp-suggest" id="fm-share-suggest" role="listbox" hidden></ul>
    </div>
    <ul class="fm-sp-rows">${model.rows.map((r, i) => rowHtml(r, i))}</ul>
    ${host ? html`<p class="fm-det-muted">${t('fmdet.host', 'Over the network, {host} decides.', { host })}</p>` : ''}`;
}

/**
 * The suggestions under the field: arrows move, Enter or a click adds, Escape closes the list (and
 * only the list). Calls `pick(row)`.
 */
function wireField(box, model, pick) {
  const input = /** @type {HTMLInputElement} */ (box.querySelector('#fm-share-add-input'));
  const list = /** @type {HTMLElement} */ (box.querySelector('#fm-share-suggest'));
  let shown = [];
  let active = -1;
  const mark = () => {
    [...list.children].forEach((li, i) => li.setAttribute('aria-selected', i === active ? 'true' : 'false'));
    if (active >= 0) input.setAttribute('aria-activedescendant', `fm-share-sug-${active}`);
    else input.removeAttribute('aria-activedescendant');
  };
  const close = () => {
    list.hidden = true;
    input.setAttribute('aria-expanded', 'false');
    active = -1;
    mark();
  };
  const open = () => {
    shown = matching(model.suggestions, input.value);
    list.replaceChildren();
    if (!shown.length) {
      const none = document.createElement('li');
      none.className = 'fm-sp-none';
      none.textContent = model.suggestions.length
        ? t('fmshare.no_match', 'Nobody by that name')
        : t('fmshare.all_in', 'Everyone at home can open it already');
      list.append(none);
    }
    shown.forEach((s, i) => {
      const li = document.createElement('li');
      li.id = `fm-share-sug-${i}`;
      li.className = 'fm-sp-option';
      li.setAttribute('role', 'option');
      const name = document.createElement('span');
      name.className = 'fm-sp-name';
      name.textContent = s.name;
      li.append(name);
      if (s.note) {
        const note = document.createElement('span');
        note.className = 'fm-sp-note';
        note.textContent = s.note;
        li.append(note);
      }
      li.addEventListener('mousedown', (e) => e.preventDefault()); // the field keeps the focus
      li.addEventListener('click', () => pick(s));
      list.append(li);
    });
    list.hidden = false;
    input.setAttribute('aria-expanded', 'true');
    active = -1;
    mark();
  };
  input.addEventListener('focus', open);
  input.addEventListener('input', open);
  input.addEventListener('blur', close);
  input.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      if (list.hidden) open();
      if (!shown.length) return;
      active = (active + (e.key === 'ArrowDown' ? 1 : -1) + shown.length) % shown.length;
      mark();
    } else if (e.key === 'Enter') {
      const one = shown[active >= 0 ? active : 0];
      if (!list.hidden && one && (active >= 0 || shown.length === 1)) {
        e.preventDefault();
        pick(one);
      }
    } else if (e.key === 'Escape' && !list.hidden) {
      e.stopPropagation(); // the list closes, not the sheet
      close();
    }
  });
}

/**
 * Fills `slot` with the editor for the shared folder `path` is in. Resolves false (and fills
 * nothing) when it is in no shared folder or the lists can't be read: the caller shows the
 * details panel's own part then.
 * @param {HTMLElement} slot
 * @param {string} path
 */
export async function fillPeopleEditor(slot, path) {
  let access;
  let who;
  let groups;
  try {
    [access, who, groups] = await Promise.all([
      api.get('/api/storage/share-access'),
      api.get('/api/storage/share-access/who'),
      api.get('/api/groups').catch(() => ({ groups: [] })),
    ]);
  } catch {
    return false;
  }
  const share = shareOf(access?.shares, path);
  if (!share || !slot.isConnected) return false;
  if (access.revision !== who?.revision) {
    slot.textContent = shareConflict();
    return true;
  }
  const people = (who?.shares || []).find((s) => s.name === share.name)?.people || [];
  const u = currentUser();
  const model = peopleModel(share, people, groups?.groups || [], String(u?.username || u?.user?.username || ''));
  slot.innerHTML = partHtml(model, who?.host || '');
  const save = async (row, level, focus = '') => {
    try {
      await saveShareAccess(access, accessWith(access, share.name, row, level), [share.name]);
    } catch (err) {
      showToast(err?.status === 412 ? shareConflict() : err?.message || String(err), 'error');
    }
    loadWho(true); // the chips and the "Who can open" column follow
    await fillPeopleEditor(slot, path);
    if (focus) /** @type {HTMLElement | null} */ (slot.querySelector(focus))?.focus();
  };
  wireField(slot, model, (row) => save(row, 'read', '#fm-share-add-input')); // added: can only look, to start
  for (const sel of slot.querySelectorAll('.fm-sp-level'))
    sel.addEventListener('change', () => {
      const row = model.rows[Number(/** @type {HTMLElement} */ (sel).dataset.spRow)];
      const level = /** @type {HTMLSelectElement} */ (sel).value;
      if (row) save(row, level === 'none' ? (row.kind === 'group' ? null : 'none') : level, '#fm-share-add-input');
    });
  return true;
}
