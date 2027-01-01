// Groups of people on People (E6): "family", "kids", "office". A group gets a level on a shared
// folder at once (Shared folders -> Who can open each); a person's own level there still wins.
import { guardDirtyNavigation, isSettingsDirty, markSettingsClean, snapshotPane } from './management/dirty-guard.js';
import { api } from '../api.js';
import { escapeHtml } from '../utils.js';
import { t } from '../i18n.js';
import { showToast, showConfirmToast } from '../toast.js';

export const GROUP_NAME = /^[a-z0-9][a-z0-9_-]{0,31}$/;

/** A name typed in the box, as the server keeps it: small letters, spaces become dashes. */
export function cleanGroupName(raw) {
  return String(raw || '')
    .trim()
    .toLowerCase()
    .replace(/\s+/g, '-');
}

function groupListHtml(groups) {
  return groups.length
    ? `<ul class="pg-list">${groups
        .map(
          (g) => `<li class="pg-row"><span class="pg-name">${escapeHtml(g.name)}</span>
        <span class="pg-members">${escapeHtml(
          g.members.length ? g.members.join(', ') : t('pgrp.nobody', 'Nobody yet')
        )}</span>
        <button type="button" class="btn-pill-toggle" data-pg-edit="${escapeHtml(g.name)}">${escapeHtml(t('pgrp.edit', 'Change'))}</button>
        <button type="button" class="btn-pill-toggle" data-pg-delete="${escapeHtml(g.name)}">${escapeHtml(t('pgrp.delete', 'Remove'))}</button></li>`
        )
        .join('')}</ul>`
    : `<p class="hh-note">${escapeHtml(t('pgrp.none', 'No groups yet.'))}</p>`;
}

function groupMembersHtml(people, current) {
  const chosen = new Set(current?.members || []);
  const boxes = people
    .map(
      (p) =>
        `<label class="pg-person"><input type="checkbox" role="switch" class="sth-switch" data-pg-member value="${escapeHtml(p)}"${chosen.has(p) ? ' checked' : ''}> <span>${escapeHtml(p)}</span></label>`
    )
    .join('');
  return `<legend data-i18n="pgrp.members">${escapeHtml(t('pgrp.members', 'Members'))}</legend>${boxes}`;
}

/** The list of groups, and the form to make or change one ("editing" is a group's name or ''). */
export function groupsHtml(groups, people, editing = '') {
  const current = groups.find((g) => g.name === editing);
  return `${groupListHtml(groups)}
    <form class="pg-form" data-pg-form data-mgmt-manual-form>
      <div class="hh-row"><label class="hh-label" for="pg-name">${escapeHtml(
        current ? t('pgrp.change_title', 'Who is in {name}', { name: current.name }) : t('pgrp.new', 'New group')
      )}</label>
      <input id="pg-name" class="tz-select-input" data-pg-name maxlength="32" autocomplete="off"
        value="${escapeHtml(current?.name || '')}"${current ? ' readonly' : ''}
        placeholder="${escapeHtml(t('pgrp.name_hint', 'family'))}"></div>
      <fieldset class="pg-people">${groupMembersHtml(people, current)}</fieldset>
      <div class="hh-row"><button type="submit" data-mgmt-async-save="1" class="btn-pill-toggle is-primary">${escapeHtml(t('pgrp.save', 'Save group'))}</button>
      ${current ? `<button type="button" class="btn-pill-toggle" data-pg-cancel>${escapeHtml(t('pgrp.cancel', 'Cancel'))}</button>` : ''}</div>
      <p class="hh-note">${escapeHtml(
        t(
          'pgrp.note',
          'Give a group a level on a shared folder under Shared folders. A person’s own level there wins over their groups.'
        )
      )}</p>
    </form>`;
}

/** The Groups section, made after Household rules the first time (the page shell stays light). */
export function groupsMount(doc = document) {
  const there = doc.getElementById('groups-mount');
  if (there) return there;
  // People's Groups page (setcv-f), else after the household's rules
  const page = doc.getElementById('ppl-groups');
  const after = page ? null : doc.getElementById('household-mount')?.closest('section');
  if (!page && !after) return null;
  const section = doc.createElement('section');
  section.className = 'invite-card';
  section.hidden = true;
  section.setAttribute('aria-labelledby', 'pgrp-title');
  section.innerHTML = `<h3 id="pgrp-title" class="invite-title" data-i18n="pgrp.title">${escapeHtml(t('pgrp.title', 'Groups'))}</h3>
    <p class="invite-meta" data-i18n="pgrp.desc">${escapeHtml(
      t(
        'pgrp.desc',
        'Put people in groups such as family or office, then give a whole group a level on a shared folder at once.'
      )
    )}</p><div id="groups-mount"></div>`;
  if (page) page.append(section);
  else after?.after(section);
  return doc.getElementById('groups-mount');
}

// Keep keyboard focus without leaving old permissions in a clean editor.
function refreshFocusedForm(form, groups, people) {
  const name = form.querySelector('[data-pg-name][readonly]')?.value;
  const group = groups.find((g) => g.name === name);
  if (name && !group) return false;
  const boxes = [...form.querySelectorAll('[data-pg-member]')];
  if (boxes.length !== people.length || boxes.some((box, i) => box.value !== people[i])) {
    const active = form.ownerDocument.activeElement;
    const username = boxes.includes(active) ? active.value : null;
    form.querySelector('.pg-people').innerHTML = groupMembersHtml(people, group);
    if (username) {
      const member = [...form.querySelectorAll('[data-pg-member]')].find((box) => box.value === username);
      (member ?? form.querySelector('[data-pg-name]')).focus({ preventScroll: true });
    }
  } else if (group) {
    const members = new Set(group.members);
    for (const box of boxes) box.checked = members.has(box.value);
  }
  snapshotPane(form);
  return true;
}

// A background People refresh can overlap an explicit Change, Cancel or post-save refresh.
// Carry forward the pending destination, but only let the newest response update this mount.
const pendingRefresh = new WeakMap();

/** A background refresh keeps the focused editor. An explicit empty name opens New group. */
export async function renderGroups(mount = groupsMount(), editing = null) {
  if (!mount) return;
  const request = { editing: editing ?? pendingRefresh.get(mount)?.editing ?? null };
  pendingRefresh.set(mount, request);
  const section = mount.closest('section');
  let groups;
  let people;
  try {
    const [g, u] = await Promise.all([api.get('/api/groups'), api.get('/api/users')]);
    if (pendingRefresh.get(mount) !== request) return;
    groups = g?.groups || [];
    people = (u?.users || []).map((p) => String(p.username || '').toLowerCase()).filter(Boolean);
  } catch {
    if (pendingRefresh.get(mount) === request && section) section.hidden = true;
    return;
  } finally {
    if (pendingRefresh.get(mount) === request) pendingRefresh.delete(mount);
  }
  // Restore access after a failed refresh, even when we must keep the existing draft.
  if (section) section.hidden = false;
  if (mount.querySelector('[data-pg-form][aria-busy="true"]')) return;
  const current = mount.querySelector('[data-pg-form]');
  const dirty = isSettingsDirty(mount);
  const focused = request.editing === null && current?.contains(mount.ownerDocument.activeElement);
  const keepForm = current && (dirty || (focused && refreshFocusedForm(current, groups, people)));
  if (keepForm) {
    current.previousElementSibling?.remove();
    current.insertAdjacentHTML('beforebegin', groupListHtml(groups));
  } else {
    mount.innerHTML = groupsHtml(groups, people, request.editing ?? '');
  }
  mount.querySelectorAll('[data-pg-edit]').forEach((b) => {
    /** @type {HTMLElement} */ (b).onclick = () => {
      guardDirtyNavigation(() => renderGroups(mount, /** @type {HTMLElement} */ (b).dataset.pgEdit));
    };
  });
  const cancel = /** @type {HTMLElement | null} */ (mount.querySelector('[data-pg-cancel]'));
  if (cancel)
    cancel.onclick = () => {
      if (isSettingsDirty(mount)) markSettingsClean(mount.querySelector('[data-pg-form]'));
      renderGroups(mount, '');
    };
  mount.querySelectorAll('[data-pg-delete]').forEach((b) => {
    const name = /** @type {HTMLElement} */ (b).dataset.pgDelete || '';
    /** @type {HTMLElement} */ (b).onclick = () =>
      guardDirtyNavigation(() =>
        showConfirmToast(
          t('pgrp.delete_q', 'Remove the group {name}?', { name }),
          t('pgrp.delete_msg', 'Its levels on shared folders go too. The people in it keep their own access.'),
          async () => {
            try {
              await api.delete(`/api/groups/${encodeURIComponent(name)}`);
              showToast(t('pgrp.deleted', 'Group removed.'), 'success');
              renderGroups(mount, '');
            } catch (err) {
              showToast(/** @type {Error} */ (err)?.message || t('pgrp.failed', "That didn't save."), 'error');
            }
          }
        )
      );
  });
  if (keepForm) return;
  const form = /** @type {HTMLFormElement | null} */ (mount.querySelector('[data-pg-form]'));
  if (!form) return;
  form.onsubmit = async (ev) => {
    ev.preventDefault();
    if (form.ariaBusy === 'true') return;
    const input = /** @type {HTMLInputElement} */ (form.querySelector('[data-pg-name]'));
    const name = cleanGroupName(input.value);
    if (!GROUP_NAME.test(name)) {
      showToast(t('pgrp.bad_name', 'A group name is letters, digits, - and _, up to 32.'), 'error');
      input.focus();
      return;
    }
    const boxes = /** @type {HTMLInputElement[]} */ ([...form.querySelectorAll('[data-pg-member]')]);
    const members = boxes.filter((box) => box.checked).map((box) => box.value);
    // Save and the sticky Apply action submit the same form. Keep the submitted
    // membership stable until the server accepts it or allows a retry.
    const controls = /** @type {NodeListOf<HTMLInputElement | HTMLButtonElement>} */ (
      form.querySelectorAll('input, button')
    );
    form.ariaBusy = 'true';
    for (const control of controls) control.disabled = true;
    try {
      await api.put(`/api/groups/${encodeURIComponent(name)}`, { members });
      // Discard can reset even disabled controls. Restore what the server accepted
      // before unlocking, without clearing a newer draft in another pane.
      input.value = name;
      for (const box of boxes) box.checked = members.includes(box.value);
    } catch (err) {
      showToast(/** @type {Error} */ (err)?.message || t('pgrp.failed', "That didn't save."), 'error');
      return;
    } finally {
      for (const control of controls) control.disabled = false;
      form.removeAttribute('aria-busy');
    }
    showToast(t('pgrp.saved', 'Group saved.'), 'success');
    if (!form.isConnected) return;
    if (isSettingsDirty(form)) markSettingsClean(form);
    else snapshotPane(form);
    renderGroups(mount, '');
  };
}
