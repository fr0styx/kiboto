/**
 * The Linux permissions editor (filesui-b: under "For experts" in Files' details, for administrators
 * only): the mode as a number and as nine tick boxes, the owner and group, "also to everything
 * inside it" and "Give to this folder's people". It was the Inspector's Permissions tab, drawn for
 * everyone although only administrators may change permissions (PUT /fs/permissions).
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { html } from '../html.js';
import { showToast } from '../toast.js';
import { openFmDialog, dlgButton } from './fm-dialog.js';

const GUARDED = [
  '/boot',
  '/etc',
  '/sys',
  '/proc',
  '/dev',
  '/usr',
  '/bin',
  '/sbin',
  '/var',
  '/appdata',
  '/mnt/user/appdata',
];

/** True for a system folder whose permissions are never changed here. */
export function isGuardedSystemDir(path) {
  if (!path) return false;
  const normalized = String(path).replace(/\\/g, '/').toLowerCase();
  return GUARDED.some((p) => normalized === p || normalized.startsWith(`${p}/`));
}

const BITS = [
  ['owner', 0o400, 0o200, 0o100],
  ['group', 0o040, 0o020, 0o010],
  ['others', 0o004, 0o002, 0o001],
];

/** "0755" from a mode number. */
export function octalOf(mode) {
  return `0${(Number(mode) & 0o777).toString(8).padStart(3, '0')}`;
}

/** "-rwxr-xr-x" (or "d…" for a folder) from a mode number. */
export function humanMode(mode, isDir = false) {
  const m = Number(mode) & 0o777;
  const rwx = (shift) => ['r', 'w', 'x'].map((c, i) => (m & ((0o4 >> i) << shift) ? c : '-')).join('');
  return `${isDir ? 'd' : '-'}${rwx(6)}${rwx(3)}${rwx(0)}`;
}

/** A typed mode ("755", "0644"), or null when it isn't one. */
export function parseMode(text) {
  const s = String(text || '').trim();
  return /^0?[0-7]{3}$/.test(s) ? parseInt(s, 8) : null;
}

function bodyHtml(item, guarded) {
  const who = {
    owner: t('fm.i_owner', 'Owner'),
    group: t('fm.i_group', 'Group'),
    others: t('fm.i_others', 'Everyone else'),
  };
  const can = [
    t('fm.i_may_read', 'may read'),
    t('fm.i_may_write', 'may change'),
    t('fm.i_may_run', 'may run it, or open the folder'),
  ];
  return html`${guarded ? html`<p class="fm-perm-guarded">${t('fm.i_protected', 'A system folder: its permissions can’t be changed here.')}</p>` : ''}
    <label class="fm-perm-field"><span>${t('fm.i_octal', 'Mode as a number (e.g. 0755, 0644)')}</span>
      <span class="fm-perm-row"><input type="text" class="tz-text-input fm-perm-octal" maxlength="4" inputmode="numeric" ${guarded ? 'disabled' : ''} /><code class="fm-perm-human"></code></span></label>
    <div class="fm-perm-grid" role="group" aria-label="${t('fm.i_posix', 'Who may read and change it')}" data-i18n-aria-label="fm.i_posix">
      <span></span>${can.map((c, i) => html`<span class="fm-perm-head" title="${c}">${['R', 'W', 'X'][i]}</span>`)}
      ${BITS.map(
        ([k, ...bits]) =>
          html`<span class="fm-perm-who">${who[k]}</span>${bits.map(
            (b, i) =>
              html`<input type="checkbox" class="fm-perm-bit" data-bit="${b}" aria-label="${who[k]}: ${can[i]}" ${guarded ? 'disabled' : ''} />`
          )}`
      )}
    </div>
    <div class="fm-perm-pair">
      <label class="fm-perm-field"><span>${t('fm.i_owner_user', 'Owner (a person)')}</span><input type="text" class="tz-text-input fm-perm-owner" ${guarded ? 'disabled' : ''} /></label>
      <label class="fm-perm-field"><span>${t('fm.i_group', 'Group')}</span><input type="text" class="tz-text-input fm-perm-group" ${guarded ? 'disabled' : ''} /></label>
    </div>
    ${item.is_dir && !guarded ? html`<label class="fm-perm-check"><input type="checkbox" class="fm-perm-recursive" /> <span>${t('fm.i_recursive', 'Also to everything inside it')}</span></label>` : ''}`;
}

/**
 * Opens the editor on `item` ({path, name, is_dir}); resolves the dialog's parts once the current
 * permissions are read.
 * @param {{ path: string, name: string, is_dir?: boolean }} item
 */
export async function openPermEditor(item) {
  const guarded = isGuardedSystemDir(item.path);
  const dlg = openFmDialog({
    id: 'fm-perm-editor',
    title: t('fmdet.perms_title', 'Permissions of {name}', { name: item.name }),
  });
  dlg.body.innerHTML = bodyHtml(item, guarded);
  const q = (sel) => /** @type {HTMLInputElement} */ (dlg.body.querySelector(sel));
  const octal = q('.fm-perm-octal');
  const bits = /** @type {HTMLInputElement[]} */ ([...dlg.body.querySelectorAll('.fm-perm-bit')]);
  const shown = (mode) => {
    octal.value = octalOf(mode);
    for (const b of bits) b.checked = Boolean(mode & Number(b.dataset.bit));
    q('.fm-perm-human').textContent = humanMode(mode, item.is_dir);
  };
  const fromBits = () => bits.reduce((m, b) => (b.checked ? m | Number(b.dataset.bit) : m), 0);
  for (const b of bits) b.addEventListener('change', () => shown(fromBits()));
  octal.addEventListener('input', () => {
    const m = parseMode(octal.value);
    if (m === null) return;
    for (const b of bits) b.checked = Boolean(m & Number(b.dataset.bit));
    q('.fm-perm-human').textContent = humanMode(m, item.is_dir);
  });
  const apply = dlgButton(t('ui.apply_permissions', 'Apply permissions'), 'is-primary');
  if (guarded) {
    apply.disabled = true;
    apply.title = t('fm.why_guarded', 'System folder: its permissions are protected');
  }
  apply.addEventListener('click', () => applyPerms(item, dlg, apply, q));
  const give = item.is_dir && !guarded ? dlgButton(t('fm.i_give', "Give to this folder's people")) : null;
  if (give) {
    give.title = t(
      'fm.i_give_hint',
      "Files and folders in here that still belong to the system get this folder's owner, so its people can change them over the network share too. Nothing that belongs to someone else is changed."
    );
    give.addEventListener('click', () => giveToPeople(item, give));
  }
  const done = dlgButton(t('btn.done', 'Done'));
  done.addEventListener('click', dlg.close);
  dlg.actions.append(...[give, done, apply].filter(Boolean));
  try {
    const p = await api.get(`/api/fs/permissions?path=${encodeURIComponent(item.path)}`);
    shown(parseMode(p.mode_octal) ?? 0o755);
    q('.fm-perm-owner').value = p.owner || '';
    q('.fm-perm-group').value = p.group || '';
  } catch (err) {
    shown(0o755);
    showToast(err?.message || String(err), 'error');
  }
  return dlg;
}

async function applyPerms(item, dlg, btn, q) {
  const mode = parseMode(q('.fm-perm-octal').value);
  if (mode === null) {
    q('.fm-perm-octal').focus();
    return;
  }
  btn.disabled = true;
  try {
    await api.put('/api/fs/permissions', {
      path: item.path,
      mode_octal: octalOf(mode),
      owner: q('.fm-perm-owner').value.trim() || null,
      group: q('.fm-perm-group').value.trim() || null,
      recursive: Boolean(q('.fm-perm-recursive')?.checked),
    });
    showToast(t('toast.permissions_updated_successfully', 'Permissions updated successfully!'), 'success');
    dlg.close();
  } catch (err) {
    showToast(
      t('toast.failed_updating_permissions', 'Failed updating permissions: {error}', { error: err.message }),
      'error'
    );
    btn.disabled = false;
  }
}

/** What is still the system's in this folder goes to the folder's people; everyone else's stays. */
async function giveToPeople(item, btn) {
  btn.disabled = true;
  try {
    const said = await api.post('/api/fs/permissions/like-folder', { path: item.path });
    showToast(
      t(
        'toast.given_back',
        "{count, plural, =0 {Nothing in here still belonged to the system.} one {# item now belongs to this folder's people.} other {# items now belong to this folder's people.}}",
        { count: Number(said?.given) || 0 }
      ),
      'success'
    );
  } catch (err) {
    showToast(
      t('toast.failed_updating_permissions', 'Failed updating permissions: {error}', { error: err.message }),
      'error'
    );
  }
  btn.disabled = false;
}
