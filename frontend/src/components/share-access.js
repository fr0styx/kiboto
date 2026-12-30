/**
 * Share access grid (SEC-10): which user may use which share in the file manager.
 * Rows are shares, columns are users; each cell is "inherit", "none", "read" or "write".
 */
import { api } from '../api.js';
import { escapeHtml } from '../utils.js';
import { showToast } from '../toast.js';

import { t } from '../i18n.js';
const LEVELS = ['none', 'read', 'write'];

/** A share's saved access as it is sent back: people, groups (E6) and default, so a save that
 * changes one person keeps the groups too. */
export function keptEntry(sh) {
  return {
    users: { ...(sh.users || {}) },
    ...(sh.groups && Object.keys(sh.groups).length ? { groups: { ...sh.groups } } : {}),
    ...(sh.default ? { default: sh.default } : {}),
  };
}

/** New servers accept just the affected folders if the rules have not changed.
 * Older servers replace the full list and do not supply a revision. */
export function saveShareAccess(access, body, names = null) {
  const url = '/api/storage/share-access';
  if (!access.revision) return api.put(url, body);
  const shares = names ? Object.fromEntries(names.map((name) => [name, body.shares[name]])) : body.shares;
  return api.put(url, { ...body, shares }, { headers: { 'If-Match': access.revision } });
}

export const shareConflict = () => t('who.conflict', 'Permissions changed. Reopen the folder and try again.');

/** Gives one person these levels ({share: 'read'|'write'}), keeping every other grant (B11, SEC-21). */
export async function grantShares(person, levels) {
  const picked = Object.entries(levels || {}).filter(([, lvl]) => LEVELS.includes(lvl) && lvl !== 'none');
  if (!person || !picked.length) return false;
  const current = await api.get('/api/storage/share-access');
  const shares = {};
  for (const sh of current?.shares || []) {
    shares[sh.name] = keptEntry(sh);
  }
  const who = String(person).toLowerCase();
  for (const [name, lvl] of picked) {
    shares[name] = { ...(shares[name] || {}), users: { ...(shares[name]?.users || {}), [who]: lvl } };
  }
  await saveShareAccess(
    current,
    { shares },
    picked.map(([name]) => name)
  );
  return true;
}

/** One row per share with a none/read/write choice, for the "Add a person" dialog. */
export function shareChoicesHtml(shares) {
  const label = {
    none: t('share.level_none', 'No access'),
    read: t('share.level_read', 'Can view'),
    write: t('share.level_write', 'Can view and change'),
  };
  return (shares || [])
    .map(
      (s) => `
    <div class="add-user-share-row">
      <span class="add-user-share-name" title="${escapeHtml(s.path || '')}">${escapeHtml(s.name)}</span>
      <select class="add-user-share-level" data-add-user-share="${escapeHtml(s.name)}" aria-label="${escapeHtml(s.name)}">
        ${LEVELS.map((l) => `<option value="${l}"${l === 'none' ? ' selected' : ''}>${escapeHtml(label[l])}</option>`).join('')}
      </select>
    </div>`
    )
    .join('');
}

function levelSelect(attrs, value, withInherit) {
  // in words, not the stored values (OS9-UI-23l)
  const label = {
    inherit: t('share.level_inherit', 'Not set (the folder decides)'),
    none: t('share.level_none', 'No access'),
    read: t('share.level_read', 'Can view'),
    write: t('share.level_write', 'Can view and change'),
  };
  const opts = (withInherit ? ['inherit', ...LEVELS] : LEVELS)
    .map((l) => `<option value="${l}"${l === value ? ' selected' : ''}>${escapeHtml(label[l] || l)}</option>`)
    .join('');
  return `<select class="sha-xs-strong-box" ${attrs}>${opts}</select>`;
}

export function buildShareAccessHtml(data, users, groups = []) {
  const userNames = users.map((u) => String(u.username || '').toLowerCase()).filter(Boolean);
  const groupNames = groups.map((g) => String(g.name || '')).filter(Boolean);
  const head =
    userNames.map((u) => `<th class="sha-xs">${escapeHtml(u)}</th>`).join('') +
    groupNames
      .map((g) => `<th class="sha-xs">${escapeHtml(t('sa.group_col', 'Group: {name}', { name: g }))}</th>`)
      .join('');
  const rows = (data.shares || [])
    .map((s) => {
      const cells = userNames
        .map(
          (u) =>
            `<td class="sha-x">${levelSelect(`data-share="${escapeHtml(s.name)}" data-user="${escapeHtml(u)}"`, (s.users || {})[u] || 'inherit', true)}</td>`
        )
        .join('');
      const groupCells = groupNames
        .map(
          (g) =>
            `<td class="sha-x">${levelSelect(`data-share="${escapeHtml(s.name)}" data-group="${escapeHtml(g)}"`, (s.groups || {})[g] || 'inherit', true)}</td>`
        )
        .join('');
      return `<tr class="sha-box">
      <td class="sha-bold" title="${escapeHtml(s.path)}">${escapeHtml(s.name)}</td>
      <td class="sha-x">${levelSelect(`data-share-default="${escapeHtml(s.name)}"`, s.default || 'inherit', true)}</td>
      ${cells}${groupCells}</tr>`;
    })
    .join('');
  return `
    <div class="sha-row-xs">
      <span>${t('sa.everyone_else', 'Everyone else, on shares without a setting:')}</span>${levelSelect('id="share-access-global"', data.default_level || 'none', false)}
    </div>
    <div class="sha-x-2"><table class="sha-xs-box">
      <thead><tr class="sha-muted"><th class="sha-x-3">${t('sa.share', 'Share')}</th><th class="sha-x-4">${t('sa.default', 'Default')}</th>${head}</tr></thead>
      <tbody>${rows || `<tr><td class="sha-muted-2" colspan="${2 + userNames.length + groupNames.length}">${t('sa.no_shares', 'No shares found.')}</td></tr>`}</tbody>
    </table></div>
    <div class="sha-xs-muted">${t('sa.help', `Administrators always open every folder. Everyone always has their own folder. This table is the one list for the network and Files: "inherit" uses the folder’s default, then the setting above.`)}</div>`;
}

export function collectShareAccess(root) {
  const out = { default_level: root.querySelector('#share-access-global')?.value || 'none', shares: {} };
  root.querySelectorAll('[data-share-default]').forEach((sel) => {
    const name = sel.dataset.shareDefault;
    out.shares[name] = out.shares[name] || { users: {} };
    if (sel.value !== 'inherit') out.shares[name].default = sel.value;
  });
  root.querySelectorAll('select[data-share][data-user]').forEach((sel) => {
    const name = sel.dataset.share;
    out.shares[name] = out.shares[name] || { users: {} };
    if (sel.value !== 'inherit') out.shares[name].users[sel.dataset.user] = sel.value;
  });
  // E6: a group's level on a share; a person's own level still wins
  root.querySelectorAll('select[data-share][data-group]').forEach((sel) => {
    const name = sel.dataset.share;
    out.shares[name] = out.shares[name] || { users: {} };
    if (sel.value === 'inherit') return;
    out.shares[name].groups = { ...(out.shares[name].groups || {}), [sel.dataset.group]: sel.value };
  });
  return out;
}

export async function openShareAccessModal() {
  let data;
  let users;
  let groups;
  try {
    [data, users, groups] = await Promise.all([
      api.get('/api/storage/share-access'),
      api.get('/api/users'),
      api.get('/api/groups').catch(() => ({ groups: [] })),
    ]);
  } catch (err) {
    showToast(
      t('toast.could_not_load_share_access', 'Could not load share access: {error}', { error: err.message }),
      'error'
    );
    return;
  }
  const list = Array.isArray(users) ? users : users?.users || [];
  const plain = list.filter((u) => !['superadmin', 'storage_admin'].includes(u.role_id || u.role));

  let backdrop = document.getElementById('share-access-modal');
  if (backdrop) backdrop.remove();
  backdrop = document.createElement('div');
  backdrop.id = 'share-access-modal';
  backdrop.className = 'smart-modal-backdrop open';
  backdrop.style.zIndex = '10050';
  backdrop.innerHTML = `
    <div class="smart-modal-window kb-dialog share-access-window sha-size" role="dialog" aria-modal="true" aria-labelledby="share-access-title">
      <div class="smart-modal-header kb-dialog-head">
        <span class="kb-dialog-icon" aria-hidden="true"><svg class="ic"><use href="#i-users"/></svg></span>
        <div class="kb-dialog-titles">
          <h2 class="smart-modal-title kb-dialog-title" id="share-access-title">${t('sa.title', 'Share access')}</h2>
        </div>
        <button type="button" id="share-access-close" class="kb-dialog-close" title="${t('diagnostics.close_btn', 'Close')}" data-i18n-title="diagnostics.close_btn" aria-label="${t('diagnostics.close_btn', 'Close')}" data-i18n-aria-label="diagnostics.close_btn">×</button>
      </div>
      <div class="smart-modal-body kb-dialog-body">
        <div id="share-access-body">${buildShareAccessHtml(data, plain, groups?.groups || [])}</div>
      </div>
      <div class="kb-dialog-foot sha-row">
        <button type="button" id="share-access-cancel" class="btn-pill-toggle is-small">${t('common.cancel', 'Cancel')}</button>
        <button type="button" id="share-access-save" class="btn-pill-toggle is-primary is-small">${t('common.save', 'Save')}</button>
      </div>
    </div>`;
  document.body.appendChild(backdrop);
  const close = () => backdrop.remove();
  backdrop.querySelector('#share-access-cancel').onclick = close;
  backdrop.querySelector('#share-access-close').onclick = close;
  backdrop.addEventListener('click', (e) => {
    if (e.target === backdrop) close();
  });
  backdrop.querySelector('#share-access-save').onclick = async () => {
    try {
      await saveShareAccess(data, collectShareAccess(backdrop));
      showToast(t('toast.share_access_saved', 'Share access saved.'), 'success');
      close();
    } catch (err) {
      if (err.status === 412) {
        showToast(shareConflict(), 'error');
        close();
        return;
      }
      showToast(t('toast.could_not_save', 'Could not save: {error}', { error: err.message }), 'error');
    }
  };
}
