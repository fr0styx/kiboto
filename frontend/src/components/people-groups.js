// Groups of people on People (E6): "family", "kids", "office". A group gets a level on a shared
// folder at once (Shared folders -> Who can open each); a person's own level there still wins.
import { guardDirtyNavigation, isSettingsDirty, markSettingsClean } from './management/dirty-guard.js';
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

/** The list of groups, and the form to make or change one ("editing" is a group's name or ''). */
export function groupsHtml(groups, people, editing = '') {
  const rows = groups.length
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
  const current = groups.find((g) => g.name === editing);
  const chosen = new Set(current?.members || []);
  const boxes = people
    .map(
      (p) =>
        `<label class="pg-person"><input type="checkbox" role="switch" class="sth-switch" data-pg-member value="${escapeHtml(p)}"${chosen.has(p) ? ' checked' : ''}> <span>${escapeHtml(p)}</span></label>`
    )
    .join('');
  return `${rows}
    <form class="pg-form" data-pg-form data-mgmt-manual-form>
      <div class="hh-row"><label class="hh-label" for="pg-name">${escapeHtml(
        current ? t('pgrp.change_title', 'Who is in {name}', { name: current.name }) : t('pgrp.new', 'New group')
      )}</label>
      <input id="pg-name" class="tz-select-input" data-pg-name maxlength="32" autocomplete="off"
        value="${escapeHtml(current?.name || '')}"${current ? ' readonly' : ''}
        placeholder="${escapeHtml(t('pgrp.name_hint', 'family'))}"></div>
      <fieldset class="pg-people"><legend data-i18n="pgrp.members">${escapeHtml(t('pgrp.members', 'Members'))}</legend>${boxes}</fieldset>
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

/** Fills the mount; hidden for someone who may not see the groups. */
export async function renderGroups(mount = groupsMount(), editing = '') {
  if (!mount) return;
  let groups;
  let people;
  try {
    const [g, u] = await Promise.all([api.get('/api/groups'), api.get('/api/users')]);
    // The People pane can finish refreshing after someone starts typing.
    if (isSettingsDirty(mount)) return;
    groups = g?.groups || [];
    people = (u?.users || []).map((p) => String(p.username || '').toLowerCase()).filter(Boolean);
  } catch {
    const section = /** @type {HTMLElement | null} */ (mount.closest('section'));
    if (section) section.hidden = true;
    return;
  }
  const section = /** @type {HTMLElement | null} */ (mount.closest('section'));
  if (section) section.hidden = false;
  mount.innerHTML = groupsHtml(groups, people, editing);
  mount.querySelectorAll('[data-pg-edit]').forEach((b) => {
    /** @type {HTMLElement} */ (b).onclick = () => {
      guardDirtyNavigation(() => renderGroups(mount, /** @type {HTMLElement} */ (b).dataset.pgEdit));
    };
  });
  const cancel = /** @type {HTMLElement | null} */ (mount.querySelector('[data-pg-cancel]'));
  if (cancel)
    cancel.onclick = () => {
      if (isSettingsDirty(mount)) markSettingsClean(mount.querySelector('[data-pg-form]'));
      renderGroups(mount);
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
              renderGroups(mount);
            } catch (err) {
              showToast(/** @type {Error} */ (err)?.message || t('pgrp.failed', "That didn't save."), 'error');
            }
          }
        )
      );
  });
  const form = /** @type {HTMLFormElement | null} */ (mount.querySelector('[data-pg-form]'));
  if (!form) return;
  let revision = 0;
  form.addEventListener('input', () => revision++);
  form.onsubmit = async (ev) => {
    const submitted = revision;
    ev.preventDefault();
    const input = /** @type {HTMLInputElement} */ (form.querySelector('[data-pg-name]'));
    const name = cleanGroupName(input.value);
    if (!GROUP_NAME.test(name)) {
      showToast(t('pgrp.bad_name', 'A group name is letters, digits, - and _, up to 32.'), 'error');
      input.focus();
      return;
    }
    const members = [...form.querySelectorAll('[data-pg-member]:checked')].map(
      (b) => /** @type {HTMLInputElement} */ (b).value
    );
    try {
      await api.put(`/api/groups/${encodeURIComponent(name)}`, { members });
      showToast(t('pgrp.saved', 'Group saved.'), 'success');
      if (!form.isConnected || revision !== submitted) return;
      if (isSettingsDirty(form)) markSettingsClean(form);
      renderGroups(mount);
    } catch (err) {
      showToast(/** @type {Error} */ (err)?.message || t('pgrp.failed', "That didn't save."), 'error');
    }
  };
}
