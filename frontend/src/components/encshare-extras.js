/**
 * Encrypted shared folders, extras (fextras-1): Files' lock card for an encrypted shared folder
 * (locked or open, Unlock and Lock for its people), a person's own password for one, and the list of
 * who may open one (from the folder's card in Settings › Shared folders).
 *
 * Routes: GET /api/storage/encrypted-shares (what this person may open), the shares' own
 * /unlock and /lock, PUT /encryption-people (the folder's password or recovery key, never an
 * administrator's own) and PUT/DELETE /own-password. Its words are a part of their own (locale-parts.mjs
 * "encx"), so it imports only the shell's modules and Files' dialog frame (whose words are the shell's).
 */
import { api } from '../api.js';
import { KibotoEventBus } from '../event-bus.js';
import { html } from '../html.js';
import { loadTexts, t } from '../i18n.js';
import { showToast } from '../toast.js';
import { dlgButton, openFmDialog } from './fm-dialog.js';
import { sideIcon } from './fm-icons.js';

await loadTexts('encx');

const base = (name) => `/api/storage/shares/${encodeURIComponent(name)}`;

/** A labelled password field for a Files dialog. */
function secretField(id, label, auto) {
  const wrap = document.createElement('label');
  wrap.className = 'fm-br-field';
  wrap.htmlFor = id;
  const span = document.createElement('span');
  span.textContent = label;
  const input = document.createElement('input');
  input.type = 'password';
  input.id = id;
  input.className = 'fm-br-input';
  input.autocomplete = auto;
  input.maxLength = 256;
  input.required = true;
  wrap.append(span, input);
  return { wrap, input };
}

/**
 * A Files dialog with password fields; `send(values)` may throw, its message is shown in the dialog.
 * @param {{ id: string, title: string, intro: string, fields: Array<{ name: string, label: string, auto: string }>,
 *   ok: string, send: (v: Record<string, string>) => Promise<void>, done: () => void, extra?: HTMLElement[] }} o
 */
function secretsDialog(o) {
  const dlg = openFmDialog({ id: o.id, title: o.title });
  const intro = document.createElement('p');
  intro.className = 'fm-br-note';
  intro.textContent = o.intro;
  const inputs = o.fields.map((f) => ({ f, ...secretField(`${o.id}-${f.name}`, f.label, f.auto) }));
  const err = document.createElement('p');
  err.className = 'fm-br-note';
  err.setAttribute('role', 'alert');
  err.hidden = true;
  dlg.body.append(intro, ...inputs.map((i) => i.wrap), err);
  const ok = dlgButton(o.ok, 'is-primary');
  const cancel = dlgButton(t('common.cancel', 'Cancel'));
  cancel.addEventListener('click', dlg.close);
  ok.addEventListener('click', async () => {
    const values = Object.fromEntries(inputs.map((i) => [i.f.name, i.input.value]));
    if (inputs.some((i) => !i.input.value)) {
      inputs.find((i) => !i.input.value)?.input.focus();
      return;
    }
    err.hidden = true;
    ok.disabled = true;
    try {
      await o.send(values);
      dlg.close();
      o.done();
    } catch (ex) {
      err.textContent = ex?.message || String(ex);
      err.hidden = false;
    } finally {
      ok.disabled = false;
    }
  });
  dlg.actions.append(...(o.extra || []), cancel, ok);
  inputs[0]?.input.focus();
  return dlg;
}

/** Unlock from Files: the folder's password, one's own, or its recovery key. */
export function openUnlock(folder, done = () => {}) {
  const name = folder.name;
  return secretsDialog({
    id: 'encx-unlock',
    title: t('encx.unlock_title', 'Unlock {name}', { name }),
    intro: folder.own_password
      ? t('encx.unlock_intro_own', 'Type your own password for this folder, its password, or its recovery key.')
      : t('encx.unlock_intro', 'Type the folder’s password. If it is lost, its recovery key opens the folder as well.'),
    fields: [{ name: 'secret', label: t('encx.what_opens', 'Password or recovery key'), auto: 'current-password' }],
    ok: t('encx.unlock', 'Unlock'),
    send: async (v) => {
      await api.post(`${base(name)}/unlock`, { secret: v.secret });
      showToast(t('encx.unlocked', '{name} is unlocked.', { name }), 'success');
    },
    done,
  });
}

/** Lock from Files: Samba stops serving it, then its files are put away. */
export async function lockFolder(folder, done = () => {}) {
  try {
    await api.post(`${base(folder.name)}/lock`, {});
    showToast(t('encx.locked', '{name} is locked.', { name: folder.name }), 'success');
    done();
    return true;
  } catch (err) {
    showToast(err?.message || String(err), 'error');
    return false;
  }
}

/** A person's own password for the folder: added with the folder's password or recovery key once,
 *  changed with their own, or removed. */
export function openOwnPassword(folder, done = () => {}) {
  const name = folder.name;
  const has = Boolean(folder.own_password);
  /** @type {HTMLElement[]} */
  const extra = [];
  let dlg = null;
  if (has) {
    const remove = dlgButton(t('encx.own_remove', 'Remove my password'), 'is-danger');
    remove.addEventListener('click', async () => {
      try {
        await api.delete(`${base(name)}/own-password`);
        showToast(t('encx.own_removed', 'Your own password for {name} is removed.', { name }), 'success');
        dlg?.close();
        done();
      } catch (err) {
        showToast(err?.message || String(err), 'error');
      }
    });
    extra.push(remove);
  }
  dlg = secretsDialog({
    id: 'encx-own',
    title: t('encx.own_title', 'Your own password for {name}', { name }),
    intro: has
      ? t('encx.own_intro_change', 'Type your own password as it is now, or the folder’s password, then the new one.')
      : t(
          'encx.own_intro_new',
          'A password of your own opens this folder for you. Type the folder’s password or its recovery key once to add it.'
        ),
    fields: [
      has
        ? { name: 'secret', label: t('encx.own_now', 'Your password now, or the folder’s'), auto: 'current-password' }
        : { name: 'secret', label: t('encx.folder_secret', 'Folder password or recovery key'), auto: 'off' },
      { name: 'next', label: t('encx.own_new', 'New password'), auto: 'new-password' },
      { name: 'again', label: t('encx.own_again', 'Password again'), auto: 'new-password' },
    ],
    ok: t('encx.save', 'Save'),
    send: async (v) => {
      if (v.next !== v.again) throw new Error(t('encx.mismatch', 'The two passwords are not the same.'));
      await api.put(`${base(name)}/own-password`, { secret: v.secret, new_password: v.next });
      showToast(t('encx.own_saved', 'Your own password for {name} is saved.', { name }), 'success');
    },
    done,
    extra,
  });
  return dlg;
}

/** The words and buttons of Files' strip for an encrypted shared folder; `reload()` after a change. */
export function fillEncBar(bar, folder, reload) {
  const open = Boolean(folder.unlocked);
  const mine = Boolean(folder.member || folder.manage);
  const note = document.createElement('span');
  note.className = 'fm-part-note';
  note.textContent = open
    ? t('encx.bar_open', 'This encrypted folder is open. Lock it when you are done.')
    : t('encx.bar_locked', 'This encrypted folder is locked: unlock it to see its files.');
  const icon = document.createElement('span');
  icon.className = 'fm-enc-ico';
  icon.setAttribute('aria-hidden', 'true');
  icon.innerHTML = sideIcon('lock', 17); // the board's line lock, our own fixed picture
  /** @type {HTMLElement[]} */
  const buttons = [];
  const add = (label, act, cls = '') => {
    const b = dlgButton(label, `is-small${cls ? ` ${cls}` : ''}`);
    b.addEventListener('click', act);
    buttons.push(b);
  };
  if (mine && open) add(t('encx.lock', 'Lock'), () => lockFolder(folder, reload));
  if (mine && !open) add(t('encx.unlock', 'Unlock'), () => openUnlock(folder, reload), 'is-primary');
  if (folder.member) add(t('encx.own', 'My password'), () => openOwnPassword(folder, reload)); // either engine
  bar.dataset.encName = folder.name;
  bar.dataset.encState = open ? 'open' : 'locked';
  bar.replaceChildren(icon, note, ...buttons);
}

/** The list of who may open a folder, from its card in Settings: the folder's password or recovery
 *  key is asked, and people's own passwords may be taken away. */
export async function openPeopleEditor(name, done = () => {}) {
  let folder;
  let users;
  try {
    const [listed, all] = await Promise.all([api.get('/api/storage/encrypted-shares'), api.get('/api/users')]);
    folder = (listed?.folders || []).find((f) => f.name === name);
    users = Array.isArray(all) ? all : [];
  } catch (err) {
    showToast(err?.message || String(err), 'error');
    return null;
  }
  if (!folder) return null;
  const on = new Set((folder.people || []).map((p) => String(p).toLowerCase()));
  const own = new Set((folder.people_with_passwords || []).map((p) => String(p).toLowerCase()));
  document.getElementById('encx-people')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'encx-people';
  dlg.className = 'drive-guide kb-dialog';
  dlg.setAttribute('aria-labelledby', 'encx-people-title');
  const rows = users.map((u) => {
    const who = String(u.username || '');
    const low = who.toLowerCase();
    const label = u.display_name || who;
    return html`<div class="pg-choice">
      <label
        ><input type="checkbox" name="person" value="${who}" />
        <span>${label}</span></label
      >
      ${
        own.has(low)
          ? html`<label class="nshare-xs-muted"
            ><input type="checkbox" name="forget" value="${who}" />
            <span>${t('encx.forget_own', 'Remove their own password')}</span></label
          >`
          : ''
      }
    </div>`;
  });
  dlg.innerHTML = html`<header class="kb-dialog-head">
      <div class="kb-dialog-titles">
        <h2 id="encx-people-title" class="drive-guide-title kb-dialog-title">
          ${t('encx.people_title', 'Who may open {name}', { name })}
        </h2>
      </div>
      <button type="button" class="kb-dialog-close" data-encx-close aria-label="${t('common.close', 'Close')}">×</button>
    </header>
    <form class="kb-dialog-form">
      <div class="kb-dialog-body">
        <p class="dr-intro">
          ${t(
            'encx.people_intro',
            'Only the people ticked here open the folder, in Files and over SMB; an administrator who isn’t ticked doesn’t either. Someone taken off loses it at once, with their own password for it.'
          )}
        </p>
        <section class="cpool-box encx-people-sec">
          <h3 class="cpool-xs-bold-muted encx-sec-title">${t('encx.people_legend', 'People')}</h3>
          ${rows}
        </section>
        <div class="cpool-box">
          <label class="cpool-xs-bold-muted" for="encx-people-secret"
            >${t('encx.folder_secret', 'Folder password or recovery key')}</label
          >
          <input
            type="password"
            id="encx-people-secret"
            name="secret"
            class="tz-select-input cpool-xs-strong-box"
            autocomplete="off"
            maxlength="256"
            required
          />
          <span class="nshare-xs-muted"
            >${t('encx.people_secret_why', 'Being an administrator is not enough to change who opens it.')}</span
          >
        </div>
        <p class="fw-error" role="alert" hidden></p>
      </div>
      <footer class="kb-dialog-foot drive-guide-actions">
        <button type="button" class="btn-pill-toggle is-small" data-encx-close>${t('common.cancel', 'Cancel')}</button>
        <button type="submit" class="btn-pill-toggle is-primary is-small">${t('encx.save', 'Save')}</button>
      </footer>
    </form>`;
  const form = /** @type {HTMLFormElement} */ (dlg.querySelector('form'));
  for (const box of form.querySelectorAll('input[name="person"]')) {
    const input = /** @type {HTMLInputElement} */ (box);
    input.checked = on.has(input.value.toLowerCase());
  }
  const err = /** @type {HTMLElement} */ (dlg.querySelector('.fw-error'));
  const ok = /** @type {HTMLButtonElement} */ (dlg.querySelector('button[type="submit"]'));
  const close = () => {
    if (typeof dlg.close === 'function' && dlg.open) dlg.close();
    dlg.remove();
  };
  dlg.querySelectorAll('[data-encx-close]').forEach((b) => b.addEventListener('click', close));
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const ticked = (n) =>
      [...form.querySelectorAll(`input[name="${n}"]:checked`)].map((i) => /** @type {HTMLInputElement} */ (i).value);
    const people = ticked('person');
    err.hidden = true;
    if (!people.length) {
      err.textContent = t('encx.no_people', 'Tick at least one person.');
      err.hidden = false;
      return;
    }
    const secret = /** @type {HTMLInputElement} */ (form.elements.namedItem('secret')).value;
    ok.disabled = true;
    try {
      await api.put(`${base(name)}/encryption-people`, { people, secret, forget_passwords: ticked('forget') });
      showToast(t('encx.people_saved', 'Saved: who may open {name}.', { name }), 'success');
      KibotoEventBus.emit('encx:people', { name }); // Files' "Who can open" reads it again
      close();
      done();
    } catch (ex) {
      err.textContent = ex?.message || String(ex);
      err.hidden = false;
    } finally {
      ok.disabled = false;
    }
  });
  document.body.appendChild(dlg);
  if (typeof dlg.showModal === 'function') dlg.showModal();
  else dlg.setAttribute('open', '');
  return dlg;
}
