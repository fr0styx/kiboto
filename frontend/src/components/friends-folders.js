/**
 * Shared folders with friends' boxes (Friends' Kiboto F6, ADR 0028), inside the Friends' Kiboto card on
 * Away from home: the shared folders this box shares with friends' boxes (to read, or to read and change;
 * the last change a friend's box made; stop), and the folders friends' boxes share with this one, with
 * who here may open each (people and groups, the lower of both boxes' levels). A friend's folder then
 * shows in Files under Cloud, and can be kept in step with a shared folder here (F7, friends-sync.js).
 * Its words are a part of their own (locale-parts.mjs "fedfold").
 */
import { api } from '../api.js';
import { formatDateTime } from '../format.js';
import { html } from '../html.js';
import { loadTexts, t } from '../i18n.js';
import { showDangerConfirm, showToast } from '../toast.js';

await loadTexts('fedfold');

const BASE = '/api/federation/folders';

/** "to read" or "to read and change". */
export function levelText(level) {
  return level === 'write' ? t('fedfold.lv_write', 'to read and change') : t('fedfold.lv_read', 'to read');
}

/** The last change a friend's box made in a shared folder, or that it made none yet. */
export function lastText(s) {
  if (!s.last) return t('fedfold.no_change', 'No change from {box} yet.', { box: s.box });
  return t('fedfold.last', 'Last change: {who}, {when}', {
    who: s.last.who,
    when: formatDateTime((s.last.at || 0) * 1000),
  });
}

/** Who here may open a friend's folder, in one line. */
export function peopleText(f) {
  if (f.everyone) return t('fedfold.everyone', 'Everyone here can open it.');
  if (!f.people) return t('fedfold.nobody', 'Nobody here can open it yet: pick who can.');
  return t('fedfold.people', '{n, plural, one {# person or group} other {# people or groups}} can open it.', {
    n: f.people,
  });
}

function warn(text) {
  return html`<div class="fedbk-warn" role="status">${text}</div>`;
}

/** One folder this box shares with a friend's box. */
export function shareHtml(s) {
  const lines = [html`<div class="nsv-xs-muted-2">${lastText(s)}</div>`];
  if (!s.allowed)
    lines.push(
      warn(
        t('fedfold.no_sharing', "{box} may no longer see what is shared with it: it can't open this folder now.", {
          box: s.box,
        })
      )
    );
  if (s.gone)
    lines.push(warn(t('fedfold.gone', '{folder} is no longer one of the shared folders here.', { folder: s.folder })));
  const other = s.level === 'write' ? 'read' : 'write';
  return html`<div class="nsv-col-box" data-fedfold-share="${s.id}">
    <div class="nsv-row-3 fedbk-head"><div class="nsv-fs13-bold-strong">${t(
      'fedfold.share_title',
      '{folder} with {box}',
      {
        folder: s.folder,
        box: s.box,
      }
    )}</div><span class="nsv-xs-muted">${levelText(s.level)}</span></div>
    ${lines}
    <div class="ddns-actions">
      <button type="button" class="btn-pill-toggle is-small" data-fedfold-level="${s.id}" data-level="${other}">${
        other === 'write' ? t('fedfold.allow_changes', 'Allow changes') : t('fedfold.read_only', 'Make it read only')
      }</button>
      <button type="button" class="btn-pill-toggle is-small is-danger" data-fedfold-stop="${s.id}">${t('fedfold.stop', 'Stop sharing…')}</button>
    </div>
  </div>`;
}

/** One folder a friend's box shares with this one. */
export function incomingHtml(f) {
  const lines = [html`<div class="nsv-xs-muted-2">${peopleText(f)}</div>`];
  if (f.away_since)
    lines.push(
      warn(
        t('fedfold.away', '{box} has not answered since {when}. The folder opens again when it does.', {
          box: f.box,
          when: formatDateTime(f.away_since * 1000),
        })
      )
    );
  return html`<div class="nsv-col-box" data-fedfold-in="${f.id}">
    <div class="nsv-row-3 fedbk-head"><div class="nsv-fs13-bold-strong">${t('fedfold.in_title', '{folder} from {box}', {
      folder: f.name,
      box: f.box,
    })}</div><span class="nsv-xs-muted">${t('fedfold.given', '{box} shares it {level}', {
      box: f.box,
      level: levelText(f.level),
    })}</span></div>
    ${lines}
    <div class="ddns-actions"><button type="button" class="btn-pill-toggle is-small" data-fedfold-who="${f.remote}" data-given="${f.level}">${t(
      'fedfold.who',
      'Who can open it…'
    )}</button></div>
    <div class="fedfold-panel" data-fedfold-panel="${f.remote}" hidden></div>
  </div>`;
}

/** The form to share a folder: which, with which box, how. */
export function shareFormHtml(st) {
  const boxes = (st.friends || []).filter((f) => f.sharing);
  return html`<div class="fedbk-row">
    <label class="ddns-field">${t('fedfold.folder', 'Shared folder')}<select class="tz-select-input" data-fedfold-field="folder">${(
      st.shareable || []
    ).map((s) => html`<option value="${s.name}">${s.name}</option>`)}</select></label>
    <label class="ddns-field">${t('fedfold.box', "Friend's box")}<select class="tz-select-input" data-fedfold-field="peer">${boxes.map(
      (f) => html`<option value="${f.id}">${f.name}</option>`
    )}</select></label>
    <label class="ddns-field">${t('fedfold.how', 'They may')}<select class="tz-select-input" data-fedfold-field="level">
      <option value="read">${t('fedfold.may_read', 'Read')}</option>
      <option value="write">${t('fedfold.may_write', 'Read and change')}</option>
    </select></label>
    <button type="button" class="btn-pill-toggle is-primary" data-fedfold-go>${t('fedfold.share', 'Share')}</button>
  </div>
  <div class="nsv-xs-muted-2">${t(
    'fedfold.share_hint',
    "Their administrator picks who there may open it. Deletes go to this box's Recycle Bin."
  )}</div>`;
}

function select(name, value, levels) {
  const words = {
    none: t('fedfold.lvl_none', 'No access'),
    read: t('fedfold.may_read', 'Read'),
    write: t('fedfold.may_write', 'Read and change'),
  };
  return html`<select class="tz-select-input" data-fedfold-access="${name}">${levels.map(
    (l) => html`<option value="${l}"${l === value ? html` selected` : ''}>${words[l]}</option>`
  )}</select>`;
}

/** Who here may open a friend's folder: people, groups, everyone else (no more than the friend's box gives). */
export function accessHtml(data, given) {
  const levels = given === 'write' ? ['none', 'read', 'write'] : ['none', 'read'];
  const cap = (v) => (levels.includes(v) ? v : levels[levels.length - 1]);
  const users = data.access?.users || {};
  const groups = data.access?.groups || {};
  const people = (data.people || []).filter((p) => !['superadmin', 'storage_admin'].includes(p.role_id));
  const row = (label, control) => html`<label class="ddns-field">${label}${control}</label>`;
  return html`<div class="nsv-xs-muted-2">${t(
    'fedfold.who_hint',
    'Admins can always open it. Kids can only read; guests only when named here.'
  )}</div>
    <div class="fedbk-row">
      ${people.map((p) => row(p.username, select(`u:${p.username}`, cap(users[p.username] || 'none'), levels)))}
      ${(data.groups || []).map((g) => row(g, select(`g:${g}`, cap(groups[g] || 'none'), levels)))}
      ${row(t('fedfold.everyone_else', 'Everyone else'), select('default', cap(data.access?.default || 'none'), levels))}
    </div>
    <div class="ddns-actions"><button type="button" class="btn-pill-toggle is-primary" data-fedfold-save>${t('fedfold.save', 'Save')}</button></div>`;
}

/** The access the panel's selects say. */
export function accessValues(el) {
  const out = { users: {}, groups: {}, default: 'none' };
  el.querySelectorAll('[data-fedfold-access]').forEach((s) => {
    const key = s.dataset.fedfoldAccess || '';
    const v = /** @type {HTMLSelectElement} */ (s).value;
    if (key === 'default') out.default = v;
    else if (key.startsWith('u:')) out.users[key.slice(2)] = v;
    else if (key.startsWith('g:')) out.groups[key.slice(2)] = v;
  });
  return out;
}

export function sectionHtml(st) {
  const canShare = (st.friends || []).some((f) => f.sharing) && (st.shareable || []).length > 0;
  return html`<div class="nsv-fs13-bold-strong">${t('fedfold.title', 'Shared folders with friends')}</div>
    <div class="nsv-xs-muted-2">${t(
      'fedfold.desc',
      "Share a folder live with a friend's box. Each person there gets the lower of both boxes' levels."
    )}</div>
    <div class="fedbk-sub">${t('fedfold.sharing', 'Folders you share')}</div>
    ${
      (st.shares || []).length
        ? st.shares.map(shareHtml)
        : html`<div class="nsv-xs-muted">${t('fedfold.none_shared', "No folder is shared with a friend's box.")}</div>`
    }
    ${
      canShare
        ? html`<div class="ddns-actions"><button type="button" class="btn-pill-toggle is-small" data-fedfold-new>${t(
            'fedfold.new',
            'Share a folder…'
          )}</button></div><div class="fedfold-panel" data-fedfold-panel="new" hidden></div>`
        : html`<div class="nsv-xs-muted">${t(
            'fedfold.need_sharing',
            "Tick See what is shared with it for a friend's box above to share a folder with it."
          )}</div>`
    }
    <div class="fedbk-sub">${t('fedfold.from', 'Folders friends share with you')}</div>
    ${
      (st.incoming || []).length
        ? st.incoming.map(incomingHtml)
        : html`<div class="nsv-xs-muted">${t('fedfold.none_in', "No friend's box shares a folder with this one yet.")}</div>`
    }
    <div class="ddns-actions"><button type="button" class="btn-pill-toggle is-small" data-fedfold-sync>${t(
      'fedfold.sync',
      'Check for new folders'
    )}</button></div>`;
}

/** Draws the section into the card's #friends-folders and wires its buttons. */
export async function renderFolders(mount, fail = (_e) => {}) {
  const box = /** @type {HTMLElement | null} */ (mount.querySelector('#friends-folders'));
  if (!box) return null;
  let st;
  try {
    st = await api.get(BASE);
  } catch {
    box.hidden = true;
    return null;
  }
  if (!st.on) {
    box.hidden = true;
    return st;
  }
  box.innerHTML = sectionHtml(st);
  box.hidden = false;
  const again = () => renderFolders(mount, fail);
  const run = async (fn, done = '') => {
    try {
      await fn();
      if (done) showToast(done, 'success');
      await again();
    } catch (e) {
      fail(e);
    }
  };
  const share = (id) => (st.shares || []).find((s) => s.id === id) || { folder: '', box: '' };
  const on = (sel, fn) =>
    box
      .querySelectorAll(sel)
      .forEach((b) => b.addEventListener('click', (e) => fn(/** @type {HTMLElement} */ (e.currentTarget))));
  on('[data-fedfold-new]', () => {
    const el = /** @type {HTMLElement | null} */ (box.querySelector('[data-fedfold-panel="new"]'));
    if (!el) return;
    el.innerHTML = shareFormHtml(st);
    el.hidden = false;
    el.querySelector('[data-fedfold-go]')?.addEventListener('click', () => {
      const v = (k) =>
        /** @type {HTMLSelectElement | null} */ (el.querySelector(`[data-fedfold-field="${k}"]`))?.value || '';
      run(
        () => api.post(`${BASE}/shares`, { folder: v('folder'), peer: v('peer'), level: v('level') }),
        t('fedfold.shared', "Shared. The friend's box sees it within a minute.")
      );
    });
  });
  on('[data-fedfold-level]', (b) =>
    run(() => api.patch(`${BASE}/shares/${b.dataset.fedfoldLevel}`, { level: b.dataset.level }))
  );
  on('[data-fedfold-stop]', (b) => {
    const s = share(b.dataset.fedfoldStop || '');
    showDangerConfirm(
      t('fedfold.stop', 'Stop sharing…'),
      t('fedfold.stop_msg', "{box} can't open {folder} any more, from now on. Nothing in it is deleted.", {
        box: s.box,
        folder: s.folder,
      }),
      () => run(() => api.delete(`${BASE}/shares/${b.dataset.fedfoldStop}`))
    );
  });
  on('[data-fedfold-sync]', (b) => run(() => api.post(`${BASE}/sync`, {}), t('fedfold.synced', 'Checked.')));
  on('[data-fedfold-who]', async (b) => {
    const name = b.dataset.fedfoldWho || '';
    const el = /** @type {HTMLElement | null} */ (box.querySelector(`[data-fedfold-panel="${CSS.escape(name)}"]`));
    if (!el) return;
    try {
      const data = await api.get(`/api/cloud/folders/${encodeURIComponent(name)}/access`);
      el.innerHTML = accessHtml(data, b.dataset.given || 'read');
      el.hidden = false;
      el.querySelector('[data-fedfold-save]')?.addEventListener('click', () =>
        run(
          () =>
            api.put(`/api/cloud/folders/${encodeURIComponent(name)}/access`, {
              access: accessValues(el),
              auto_mount: Boolean(data.auto_mount),
              read_only: Boolean(data.read_only),
            }),
          t('fedfold.saved', 'Saved. They find it in Files, under Cloud.')
        )
      );
    } catch (e) {
      fail(e);
    }
  });
  if ((st.incoming || []).length || (st.syncs || []).length)
    await import('./friends-sync.js').then((m) => m.drawSync(box, st, again, fail)).catch(fail); // F7: kept in step
  return st;
}
