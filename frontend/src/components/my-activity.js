/**
 * My activity (the Activity app; everyone): a person's own sign-ins and the changes they made, in
 * plain sentences by day, newest first. The server reads the account from the session
 * (/api/activity/mine), so nobody sees anyone else's entries. "Needs a look" puts sign-ins from a
 * new device and repeated wrong passwords on top ("This was me", "Sign out that device"); the
 * devices signed in now sit beside the list; "Who else can see this" says it truly. A kid gets a
 * plain list without devices or addresses, with this week's counts on top. "This wasn't me" leads
 * to a new password and signing out every other device, and lists what else signs in as the person.
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { formatDateTime } from '../format.js';
import { html } from '../html.js';
import { showToast, showDangerConfirm } from '../toast.js';
import { deviceName } from '../device-name.js';
import {
  WHEN,
  chipRow,
  drawDays,
  isAdmin,
  keptText,
  loadPlaces,
  placeWord,
  pressChip,
  stateHtml,
  timeText,
} from './activity-rows.js';

export const CHIPS = [
  ['', 'actlog.cat.any', 'Everything'],
  ['signins', 'actlog.cat.signins', 'Sign-ins'],
  ['settings', 'actlog.cat.settings', 'Settings'],
  ['files', 'actlog.cat.files', 'Files'],
  ['apps', 'actlog.cat.apps', 'Apps'],
  ['storage', 'actlog.cat.storage', 'Storage'],
];
const SPAN_SECS = { day: 86400, week: 7 * 86400, month: 30 * 86400, year: 365 * 86400, all: 0 };

// Kiboto's own roles by their names in the role list; a household's own role keeps the name it was given
const ROLE_NAMES = {
  superadmin: ['role.superadmin', 'Administrator'],
  storage_admin: ['role.storage_admin', 'Storage admin'],
  auditor: ['role.auditor', 'Viewer'],
  backup_operator: ['role.backup_operator', 'Backup manager'],
  app_operator: ['role.app_operator', 'App manager'],
  share_user: ['role.share_user', 'Family member'],
  kid: ['role.kid', 'Kid'],
  guest: ['role.guest', 'Guest'],
};

/** A role by its name in the reader's language (Kiboto's own) or the name the household gave it. */
export function roleName(r) {
  return ROLE_NAMES[r.id] ? t(ROLE_NAMES[r.id][0], ROLE_NAMES[r.id][1]) : r.name;
}

/** The people of a role as the subject of a sentence: "Storage admins" (a role's name is one
 *  person's title: "Storage admin see …" read wrong), "people with the role Archivist" for others. */
export function peopleOf(r) {
  if (r.id === 'storage_admin') return t('actv.people_storage_admin', 'Storage admins');
  return t('actv.people_role', 'people with the role {role}', { role: roleName(r) });
}

const capitalized = (s) => s.charAt(0).toLocaleUpperCase() + s.slice(1);

/**
 * Who else sees a person's entries, as the server lists the roles (GET /api/activity/mine
 * `readers`): all of them (audit:read), or only file changes in shared folders (`files_only`,
 * Storage admins, 9 Dec answers). The words had named administrators and Viewers only.
 * @param {{ id: string, name: string, files_only?: boolean }[] | undefined} readers
 */
export function readersText(readers) {
  if (!readers?.length) return '';
  const all = readers.filter((r) => !r.files_only).map(roleName);
  const files = readers.filter((r) => r.files_only).map(peopleOf);
  const out = [];
  if (all.length)
    out.push(
      t('actlog.mine_who', 'Besides you, people with these roles see them: {roles}.', { roles: all.join(', ') })
    );
  if (files.length)
    out.push(
      t('actv.mine_files', '{roles} see only your file changes in shared folders.', {
        roles: capitalized(files.join(', ')),
      })
    );
  out.push(t('actv.mine_nobody', 'Nobody can change or delete it, you included.'));
  return out.join(' ');
}

/** Puts the password fields of My account in view and the cursor in the first one. */
export function goToPassword(doc = document) {
  const form = doc.getElementById('acc-pwd-form'); // the form opens in place (My account)
  if (form) form.hidden = false;
  // the form starts with the current password (trial 41: the cursor went to the second field)
  const field = /** @type {HTMLInputElement | null} */ (doc.getElementById('sec-cur-pwd'));
  field?.scrollIntoView?.({ block: 'center' });
  field?.focus();
  return Boolean(field);
}

/** The existing "Sign out everywhere else" button (it asks before it signs anything out). */
export function signOutOthers(doc = document) {
  const button = /** @type {HTMLButtonElement | null} */ (doc.getElementById('btn-revoke-all-sessions'));
  button?.scrollIntoView?.({ block: 'center' });
  button?.click();
  return Boolean(button);
}

export function goToDevices(doc = document) {
  const devices = doc.getElementById('users-pane-sessions');
  devices?.scrollIntoView?.({ block: 'start' });
  return Boolean(devices);
}

/** Puts an element of My account (or another pane) in view, focusing it when it takes focus. */
function bringIntoView(id, doc = document) {
  const found = /** @type {HTMLElement | null} */ (doc.getElementById(id));
  found?.scrollIntoView?.({ block: 'center' });
  found?.focus?.();
  return Boolean(found);
}

export const goToPasskeys = (doc = document) => bringIntoView('passkeys-card', doc);
export const goToSmbPassword = (doc = document) => bringIntoView('btn-smb-password', doc);

/** Access tokens live under Connections: that pane opens first. */
export async function goToTokens(doc = document) {
  await Promise.resolve(/** @type {any} */ (globalThis).openManagementSection?.('mgmt-pane-connections')).catch(
    () => {}
  );
  return bringIntoView('api-tokens-list', doc);
}

const GO = {
  password: goToPassword,
  signout: signOutOthers,
  devices: goToDevices,
  passkeys: goToPasskeys,
  tokens: goToTokens,
  smb: goToSmbPassword,
};

const lastUsed = (when) =>
  when
    ? t('actlog.ways_used', 'last used {when}', { when: formatDateTime(when) })
    : t('actlog.ways_unused', 'never used');

/** The rows of "Also signs in as you": passkeys, tokens, the shared folders password. */
export function waysInHtml(ways) {
  const row = (what, go, label) =>
    html`<li class="actlog-way"><span>${what}</span> <button type="button" class="btn-pill-toggle is-small" data-go="${go}">${label}</button></li>`;
  const out = [];
  for (const k of ways?.passkeys || [])
    out.push(
      row(
        t('actlog.way_passkey', 'Passkey "{name}", {used}', { name: k.name || '—', used: lastUsed(k.last_used_at) }),
        'passkeys',
        t('actlog.way_remove', 'Remove')
      )
    );
  for (const k of ways?.tokens || [])
    out.push(
      row(
        t('actlog.way_bearer', 'Access token "{name}", {used}', {
          name: k.name || '—',
          used: lastUsed(k.last_used_at),
        }),
        'tokens',
        t('actlog.way_remove', 'Remove')
      )
    );
  if (ways?.smb === 'own')
    out.push(
      row(
        t('actlog.way_smb_own', 'Your shared folders password (SMB)'),
        'smb',
        t('actlog.way_smb_new', 'Make a new one')
      )
    );
  else if (ways?.smb)
    out.push(
      row(
        t('actlog.way_smb_account', 'Your account password also opens the shared folders (SMB)'),
        'password',
        t('actlog.new_password', 'Choose a new password')
      )
    );
  return out.join('');
}

/** Runs one of the "go" buttons, after `before` (opening My account) when there is one. */
export async function goTo(go, before = null) {
  const run = GO[go];
  if (!run) return false;
  if (before) await before().catch(() => {});
  return run();
}

/** The person's own Activity settings (Activity → Settings → For me). */
export function myPrefs(user = /** @type {any} */ (globalThis).kibotoUser) {
  const prefs = (user && (user.preferences || user.user?.preferences)) || {};
  return { open: 'mine', times: 'friendly', mail_new_device: false, ok: [], ...(prefs.activity || {}) };
}

/** Keeps the person's Activity settings with their account (and in the copy this page holds). */
export function saveMyPrefs(changes, user = /** @type {any} */ (globalThis).kibotoUser) {
  const next = { ...myPrefs(user), ...changes };
  if (user) {
    const holder = user.preferences ? user : user.user?.preferences ? user.user : user;
    holder.preferences = { ...(holder.preferences || {}), activity: next };
  }
  return api.put('/api/auth/me/preferences', { activity: next }).then(() => next);
}

/** Whether the signed-in person is a kid: their list is plain (no devices, addresses or download). */
export function isKid(user = /** @type {any} */ (globalThis).kibotoUser) {
  return String(user?.role_id || user?.user?.role_id || '') === 'kid';
}

/** "Needs a look": the attention items not marked "This was me" (GET /api/activity/mine/attention). */
export function attentionItems(att, ok = [], { plain = false } = {}) {
  const out = [];
  const place = (x) =>
    plain || !(x.address || x.outside)
      ? ''
      : x.outside
        ? t('actv.outside', 'from outside the home')
        : t('actv.at_home', 'at home');
  for (const d of att?.new_devices || [])
    if (!ok.includes(d.key))
      out.push({
        key: d.key,
        kind: 'device',
        device: plain ? '' : d.device,
        // the session that sign-in made, while it is signed in ('' once it is not)
        session: plain ? '' : String(d.session || ''),
        title: t('actv.look_device', "You signed in on a device this NAS hadn't seen before"),
        sub: [plain ? '' : d.device, timeText(d.ts), place(d)].filter(Boolean).join(' · '),
      });
  const w = att?.wrong_passwords;
  if (w && !ok.includes(w.key))
    out.push({
      key: w.key,
      kind: 'wrong',
      title: t('actv.look_wrong', 'Wrong passwords for your account: {n}', { n: w.count }),
      sub: [formatDateTime(w.ts), plain ? '' : w.device, place(w)].filter(Boolean).join(' · '),
    });
  return out;
}

function lookHtml(items) {
  if (!items.length) return '';
  return html`<section class="actlog-look" aria-labelledby="actlog-look-h">
    <h3 class="actlog-h" id="actlog-look-h">${t('actv.needs_look', 'Needs a look')}</h3>
    ${items.map(
      (i) => html`<div class="actlog-look-item" data-look="${i.key}">
        <div class="actlog-look-text"><b>${i.title}</b><span>${i.sub}</span></div>
        <div class="actlog-actions">
          <button type="button" class="btn-pill-toggle" data-ok="${i.key}">${t('actv.was_me', 'This was me')}</button>
          ${
            i.kind === 'device' && i.session
              ? html`<button type="button" class="btn-pill-toggle is-danger" data-signout-session="${i.session}" data-device="${i.device}">${t('actv.sign_out_device', 'Sign out that device')}</button>`
              : html`<button type="button" class="btn-pill-toggle" data-go="password">${t('actv.change_pw', 'Change password')}</button>`
          }
        </div>
      </div>`
    )}
  </section>`;
}

/** The devices signed in now (GET /api/auth/sessions), each with Sign out; this one says so. */
export function devicesHtml(sessions) {
  const list = sessions || [];
  if (!list.length) return '';
  return html`<section class="actlog-devices" aria-labelledby="actlog-dev-h">
    <h3 class="actlog-h" id="actlog-dev-h">${t('actv.signed_in_now', 'Signed in now')} <span class="actlog-n">${list.length}</span></h3>
    <ul>${list.map(
      (s) => html`<li class="actlog-device">
        <span class="actlog-device-t"><b>${deviceName(s.user_agent) || t('actv.unknown_device', 'A device')}</b>
        <span>${[s.ip_address ? placeWord(s.ip_address) : '', s.last_active_at ? formatDateTime(s.last_active_at) : ''].filter(Boolean).join(' · ')}</span></span>
        ${
          s.is_current
            ? html`<span class="actlog-this">${t('actv.this_one', 'This one')}</span>`
            : html`<button type="button" class="btn-pill-toggle" data-signout="${s.session_id_hash}">${t('actv.sign_out', 'Sign out')}</button>`
        }
      </li>`
    )}</ul>
    ${list.length > 1 ? html`<button type="button" class="btn-pill-toggle is-danger" data-signout-others>${t('users.sign_out_others', 'Sign out everywhere else')}</button>` : ''}
    <p class="kb-sub">${t('actv.places_note', 'At home or outside is read from the network address.')}</p>
  </section>`;
}

/** The words under the list: how long entries are kept, and that the home folder never is. */
export const mineKeptText = (r) => keptText(r || {}, true);

/**
 * @param {HTMLElement | null} host
 * @param {{ before?: () => Promise<unknown> }} [opts] `before` runs ahead of the buttons that lead to
 *   Settings → My account (a new password, passkeys): the Activity app opens it with it.
 */
export async function renderMyActivity(host = document.getElementById('my-activity-mount'), opts = {}) {
  if (!host) return null;
  const kid = isKid();
  const f = { span: 'week', category: '' };
  let cursor = null;
  let ticket = 0;
  host.classList.add('actlog', 'actlog--mine');
  host.classList.toggle('is-kid', kid);
  host.innerHTML = html`
    <p class="kb-sub">${kid ? t('actv.kid_what', 'What you did with your account.') : t('actv.mine_what', 'Everything done with your account, on any device.')}</p>
    <div class="actlog-week-mount"></div>
    <div class="actlog-look-mount"></div>
    <div class="actlog-mine-grid">
      <div class="actlog-mine-main">
        <div class="actlog-filters">
          ${chipRow('when', t('actv.when', 'When'), WHEN, f.span)}
          ${chipRow('cat', t('actv.kind', 'Type'), CHIPS, f.category, true)}
          <button type="button" class="btn-pill-toggle actlog-clear" hidden>${t('actv.clear', 'Clear')}</button>
        </div>
        <div class="actlog-state-mount"></div>
        <ol class="actlog-list" data-i18n-aria-label="account.my_activity" aria-label="${t('account.my_activity', 'My activity')}"></ol>
        <button type="button" class="btn-pill-toggle actlog-older" hidden>${t('actv.older', 'Show older')}</button>
        <p class="kb-sub actlog-kept" data-actlog-kept></p>
      </div>
      <aside class="actlog-mine-side">
        <div class="actlog-devices-mount"></div>
        <section class="actlog-who-sees" aria-labelledby="actlog-who-h">
          <h3 class="actlog-h" id="actlog-who-h">${t('actv.who_sees', 'Who else can see this')}</h3>
          <p class="kb-sub" data-actlog-readers></p>
        </section>
      </aside>
    </div>
    ${kid ? '' : notMeHtml()}`;
  const $ = (sel) => /** @type {HTMLElement} */ (host.querySelector(sel));
  const list = $('.actlog-list');
  const state = $('.actlog-state-mount');
  const older = /** @type {HTMLButtonElement} */ ($('.actlog-older'));
  const rowOpts = { mine: true, actions: false, admin: isAdmin(), plain: kid, friendly: myPrefs().times !== 'exact' };

  async function load(append = false) {
    pressChip(host, 'when', f.span);
    pressChip(host, 'cat', f.category);
    $('.actlog-clear').hidden = f.span === 'week' && !f.category;
    const mine = ++ticket;
    const p = new URLSearchParams({ limit: '50' });
    if (f.category) p.set('category', f.category);
    if (SPAN_SECS[f.span]) p.set('since', String(Math.floor(Date.now() / 1000 - SPAN_SECS[f.span])));
    if (append && cursor) p.set('cursor', cursor);
    if (!append) {
      list.setAttribute('aria-busy', 'true');
      if (!list.children.length) state.innerHTML = stateHtml('loading', t('actv.loading', 'Loading the activity…'));
    }
    let res;
    try {
      [res] = await Promise.all([api.get(`/api/activity/mine?${p}`), loadPlaces()]); // places: Files' names
    } catch (err) {
      if (mine !== ticket) return;
      list.removeAttribute('aria-busy');
      state.innerHTML = stateHtml(
        'error',
        t('actlog.load_failed', "Couldn't load the activity: {error}", { error: err?.message || '' }),
        t('actv.retry', 'Try again')
      );
      return;
    }
    if (mine !== ticket) return;
    list.removeAttribute('aria-busy');
    $('[data-actlog-readers]').textContent = readersText(res.readers);
    $('[data-actlog-kept]').textContent = mineKeptText(res.retention);
    if (!append) {
      list.replaceChildren();
      list.dataset.day = '';
    }
    drawDays(list, res.items || [], rowOpts);
    cursor = res.next || null;
    older.hidden = !cursor;
    state.innerHTML =
      !append && !(res.items || []).length
        ? stateHtml(
            'empty',
            f.span === 'all' && !f.category
              ? t('actlog.mine_none', 'Nothing recorded for you yet.')
              : t('actv.mine_none_here', 'Nothing here for you in this time.'),
            f.span === 'all' ? '' : t('actv.further', 'Look further back')
          )
        : '';
  }

  async function loadSide() {
    try {
      const att = await api.get('/api/activity/mine/attention');
      $('.actlog-look-mount').innerHTML = lookHtml(attentionItems(att, myPrefs().ok, { plain: kid }));
    } catch {
      $('.actlog-look-mount').innerHTML = '';
    }
    if (kid) {
      api
        .get('/api/activity/mine/summary')
        .then((s) => ($('.actlog-week-mount').innerHTML = kidWeekHtml(s.counts)))
        .catch(() => {});
      return;
    }
    try {
      $('.actlog-devices-mount').innerHTML = devicesHtml((await api.get('/api/auth/sessions')).sessions);
    } catch {
      $('.actlog-devices-mount').innerHTML = '';
    }
  }

  host.onclick = (ev) =>
    onMineClick(/** @type {HTMLElement} */ (ev.target), { f, load, loadSide, state, before: opts.before });
  older.addEventListener('click', () => load(true));
  const ways = /** @type {HTMLDetailsElement | null} */ (host.querySelector('.actlog-ways-box'));
  ways?.addEventListener('toggle', () => {
    if (ways.open && !ways.dataset.loaded) loadWaysIn(ways);
  });
  loadSide();
  await load(false);
  return { load, filters: f };
}

/** This week's counts in a kid's words, above their list. */
export function kidWeekHtml(c) {
  if (!c) return '';
  const total = Object.entries(c)
    .filter(([k]) => !['failed_signins', 'new_devices'].includes(k))
    .reduce((n, [, v]) => n + (Number(v) || 0), 0);
  return html`<section class="actlog-week is-kid" aria-label="${t('actv.this_week', 'This week')}" data-i18n-aria-label="actv.this_week"><h3 class="actlog-h">${t('actv.this_week', 'This week')}</h3><ul>
    <li><b>${c.signins || 0}</b> <span>${t('actv.wk_signins', 'sign-ins')}</span></li>
    <li><b>${c.files || 0}</b> <span>${t('actv.wk_files', 'files changed')}</span></li>
    <li><b>${total}</b> <span>${t('actv.wk_all', 'things in all')}</span></li>
  </ul></section>`;
}

function notMeHtml() {
  return html`<div class="actlog-notme kb-box">
      <div class="actlog-notme-title">${t('actlog.not_me', "This wasn't me")}</div>
      <p class="kb-sub">${t('actlog.not_me_desc', "If you see a sign-in or a change you don't recognise, choose a new password, then sign out every other device.")}</p>
      <div class="actlog-actions">
        <button type="button" class="btn-pill-toggle" data-go="password">${t('actlog.new_password', 'Choose a new password')}</button>
        <button type="button" class="btn-pill-toggle is-danger" data-signout-others>${t('users.sign_out_others', 'Sign out everywhere else')}</button>
      </div>
      <details class="actlog-ways-box">
        <summary>${t('actlog.ways_title', 'What else signs in as you')}</summary>
        <p class="kb-sub actlog-ways-msg">${t('actlog.ways_intro', 'These also sign in as you. Remove or change any you did not set up:')}</p>
        <ul class="actlog-ways"></ul>
      </details>
    </div>`;
}

/** Signs out the one session a sign-in made, after asking: never another session of the same kind
 *  of device (two phones of the same make are two devices). Resolves whether it was signed out. */
export function signOutSession(session, device, after = () => {}) {
  return new Promise((resolve, reject) =>
    showDangerConfirm(
      t('actv.sign_out_device', 'Sign out that device'),
      t('actv.sign_out_device_q', '{device} will have to sign in again. Sign it out?', { device }),
      async () => {
        try {
          await api.delete(`/api/auth/sessions/${encodeURIComponent(session)}`);
        } catch (err) {
          reject(err);
          return;
        }
        showToast(t('actv.signed_out', '{device} is signed out', { device }), 'success');
        after();
        resolve(true);
      },
      () => resolve(false)
    )
  );
}

/** Signs out every other device, after asking (the same as My account's button). */
export function signOutEverywhereElse(after = () => {}) {
  showDangerConfirm(
    t('users.sign_out_others', 'Sign out everywhere else'),
    t('actv.sign_out_others_q', 'Every other device and browser will have to sign in again. This one stays signed in.'),
    async () => {
      try {
        await api.delete('/api/auth/sessions');
        showToast(t('actv.signed_out_others', 'Every other device is signed out'), 'success');
        after();
      } catch {
        showToast(t('users.sign_out_failed', 'That device could not be signed out. Try again.'), 'error');
      }
    }
  );
}

/** One click in My activity: a chip, Clear, Try again, a Needs a look answer, a sign-out, a go-button. */
async function onMineClick(el, { f, load, loadSide, state, before }) {
  const chip = /** @type {HTMLElement | null} */ (el.closest('[data-when],[data-cat]'));
  if (chip) {
    if (chip.dataset.when !== undefined) f.span = chip.dataset.when;
    else f.category = chip.dataset.cat || '';
    return load(false);
  }
  if (el.closest('.actlog-clear')) {
    Object.assign(f, { span: 'week', category: '' });
    return load(false);
  }
  if (el.closest('[data-state-act]')) {
    if (state.querySelector('.is-empty'))
      f.span = WHEN[Math.min(WHEN.findIndex(([v]) => v === f.span) + 1, WHEN.length - 1)][0];
    return load(false);
  }
  const ok = /** @type {HTMLElement | null} */ (el.closest('[data-ok]'))?.dataset.ok;
  if (ok) {
    const keep = [ok, ...myPrefs().ok.filter((k) => k !== ok)].slice(0, 40);
    el.closest('.actlog-look-item')?.remove();
    return saveMyPrefs({ ok: keep }).catch(() => {});
  }
  const failed = () =>
    showToast(t('users.sign_out_failed', 'That device could not be signed out. Try again.'), 'error');
  const that = /** @type {HTMLElement | null} */ (el.closest('[data-signout-session]'));
  if (that) {
    const done = () => {
      that.closest('.actlog-look-item')?.remove();
      loadSide();
    };
    return signOutSession(that.dataset.signoutSession || '', that.dataset.device || '', done).catch(failed);
  }
  const one = /** @type {HTMLElement | null} */ (el.closest('[data-signout]'))?.dataset.signout;
  if (one) {
    await api.delete(`/api/auth/sessions/${encodeURIComponent(one)}`).catch(failed);
    return loadSide();
  }
  if (el.closest('[data-signout-others]')) return signOutEverywhereElse(loadSide);
  const go = /** @type {HTMLElement | null} */ (el.closest('[data-go]'))?.dataset.go;
  if (go) return goTo(go, before);
}

/** My account's way to the Activity app, where the person's own activity and devices live. */
export function renderMyActivityLink(host = document.getElementById('my-activity-mount')) {
  if (!host) return null;
  host.innerHTML = html`<p class="kb-sub is-spaced">${t('actv.link_mine', 'Your sign-ins, the devices signed in as you, your changes and who else can see them are in the Activity app.')}</p>
    <button type="button" class="btn-pill-toggle is-primary" data-actapp-open>${t('actapp.open', 'Open Activity')}</button>`;
  host.querySelector('[data-actapp-open]')?.addEventListener('click', () => {
    import('./activity-app.js').then((m) => m.openActivityApp({ view: 'mine' })).catch(() => {});
  });
  return host;
}

/** Fills "What else signs in as you" once, when it is first opened. */
export async function loadWaysIn(box) {
  box.dataset.loaded = '1';
  const ul = /** @type {HTMLElement} */ (box.querySelector('.actlog-ways'));
  const msg = /** @type {HTMLElement} */ (box.querySelector('.actlog-ways-msg'));
  try {
    const rows = waysInHtml(await api.get('/api/auth/me/ways-in'));
    ul.innerHTML = rows;
    if (!rows) msg.textContent = t('actlog.ways_none', 'Nothing else: only your password signs in as you.');
  } catch (err) {
    delete box.dataset.loaded; // the next opening tries again
    msg.textContent = t('actlog.ways_failed', "Couldn't load the list: {error}", { error: err?.message || '' });
  }
}
