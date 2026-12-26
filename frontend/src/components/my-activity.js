/**
 * My activity (the Activity app; everyone): a person's own sign-ins and the changes they made, in
 * plain sentences by day, newest first. The server reads the account from the session
 * (/api/activity/mine), so nobody sees anyone else's entries. "Needs a look" puts sign-ins from a
 * new device and repeated wrong passwords on top ("This was me", "Sign out that device"); the
 * devices signed in now sit beside the list; "Who else can see this" says it truly. A kid gets a
 * plain list without devices or addresses, with this week's counts on top. "Sign out everywhere
 * else" ends every other device's sessions, and "What else signs in as you" lists the person's
 * app tokens and keys. On a phone the filters fold behind one Filter button, with chips.
 */
import { api } from '../api.js';
import { invalidateSwrPrefix, isSwrSame, readSwr, writeSwr } from '../app-swr.js';
import { loadTexts, t } from '../i18n.js';
import { formatDate, formatDateTime, formatTime } from '../format.js';
import { html } from '../html.js';
import { showToast, showDangerConfirm } from '../toast.js';
import { deviceName } from '../device-name.js';
import {
  SPAN_SECS,
  WHEN,
  chipRow,
  drawDays,
  isAdmin,
  keptText,
  loadPlaces,
  placeWord,
  pressChip,
  stateHtml,
  svgIcon,
} from './activity-rows.js';

await loadTexts('myact');

// the Kind chips of My activity (Settings includes Storage; the server reads it so)
export const CHIPS = [
  ['', 'actlog.cat.any', 'Everything'],
  ['signins', 'actlog.cat.signins', 'Sign-ins'],
  ['files', 'actlog.cat.files', 'Files'],
  ['sharing', 'actlog.cat.sharing', 'Sharing'],
  ['settings', 'actlog.cat.settings', 'Settings'],
  ['apps', 'actlog.cat.apps', 'Apps'],
  ['kib', 'actlog.cat.kib', 'Kib'],
];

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
 * @param {{ id: string, name: string, files_only?: boolean, people?: string[] }[] | undefined} readers
 */
export function readersText(readers) {
  if (!readers?.length) return '';
  if (readers.some((r) => Array.isArray(r.people))) return namedReadersText(readers);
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

/** The same with the people of each role (GET /api/activity/mine `readers[].people`): "Den
 *  (Administrator) can see all of it. Alex (Storage admin) sees only your file changes in shared
 *  folders." The person themselves is left out; a role with nobody in it is not named. */
function namedReadersText(readers) {
  // the list names people by their display name where they have one
  const user = /** @type {any} */ (globalThis).kibotoUser || {};
  const me = [user.username, user.display_name].filter(Boolean).map((n) => String(n).toLowerCase());
  const out = [];
  // administrators first, as Activity's Settings lists them; file-changes-only readers last
  const rank = (/** @type {any} */ r) => (r.id === 'superadmin' ? 0 : r.files_only ? 2 : 1);
  for (const r of [...readers].sort((a, b) => rank(a) - rank(b))) {
    const people = (r.people || []).filter((n) => !me.includes(String(n).toLowerCase()));
    if (!people.length) continue;
    const params = { people: people.join(', '), role: roleName(r).toLocaleLowerCase(), n: people.length };
    out.push(
      r.files_only
        ? t(
            'actv.sees_files',
            '{n, plural, one {{people} ({role}) sees only your file changes in shared folders.} other {{people} ({role}) see only your file changes in shared folders.}}',
            params
          )
        : t('actv.sees_all', '{people} ({role}) can see all of it.', params)
    );
  }
  if (!out.length) out.push(t('actv.sees_nobody', 'Nobody else can see it.'));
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
  return { open: 'mine', times: 'friendly', ok: [], ...(prefs.activity || {}) };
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

/** A device in words, from what the server stores ("Firefox on Android") or a User-Agent line:
 *  its kind ("Android phone", "iPhone", "Windows computer", "TV"), the browser or app, an icon. */
export function deviceParts(text) {
  const raw = String(text || '');
  const said = / on /.test(raw) ? raw : deviceName(raw);
  const at = said.lastIndexOf(' on ');
  const system = at > 0 ? said.slice(at + 4) : said;
  const app = at > 0 ? said.slice(0, at) : '';
  if (/SmartTV|SMART-TV|Tizen|Web0S|WebOS|BRAVIA|AFT[A-Z]|\bTV\b/i.test(raw))
    return { name: t('actdev.tv', 'TV'), app: app || t('actdev.app', 'An app'), icon: 'tv', kind: 'tv' };
  const kinds = {
    Android: ['actdev.android', 'Android phone', 'phone'],
    iPhone: ['actdev.iphone', 'iPhone', 'phone'],
    iPad: ['actdev.ipad', 'iPad', 'phone'],
    Windows: ['actdev.windows', 'Windows computer', 'laptop'],
    Mac: ['actdev.mac', 'Mac', 'laptop'],
    ChromeOS: ['actdev.chromeos', 'Chromebook', 'laptop'],
    Linux: ['actdev.linux', 'Linux computer', 'laptop'],
  };
  const k = kinds[system];
  if (!k) return { name: said || t('actv.unknown_device', 'A device'), app: '', icon: 'laptop', kind: 'computer' };
  return { name: t(k[0], k[1]), app, icon: k[2], kind: k[2] === 'phone' ? 'phone' : 'computer' };
}

/** "today 07:42", "yesterday 18:30", or the date and time. */
function whenText(ts, now = Date.now()) {
  const d = new Date(ts * 1000).toDateString();
  if (d === new Date(now).toDateString()) return t('actv.today_at', 'today {time}', { time: formatTime(ts) });
  if (d === new Date(now - 86400000).toDateString())
    return t('actv.yesterday_at', 'yesterday {time}', { time: formatTime(ts) });
  return formatDateTime(ts);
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
    if (!ok.includes(d.key)) {
      const dev = deviceParts(d.device);
      out.push({
        key: d.key,
        kind: 'device',
        icon: dev.icon,
        device: plain ? '' : d.device,
        name: plain ? '' : [dev.name, dev.app].filter(Boolean).join(' · '),
        // the session that sign-in made, while it is signed in ('' once it is not)
        session: plain ? '' : String(d.session || ''),
        title:
          dev.kind === 'phone'
            ? t('actv.look_phone', "You signed in on a phone this Kiboto hasn't seen before")
            : t('actv.look_device', "You signed in on a device this Kiboto hasn't seen before"),
        sub: [plain ? '' : dev.name, plain ? '' : dev.app, whenText(d.ts), place(d)].filter(Boolean).join(' · '),
      });
    }
  const w = att?.wrong_passwords;
  if (w && !ok.includes(w.key))
    out.push({
      key: w.key,
      kind: 'wrong',
      icon: 'lock',
      title: t(
        'actv.look_wrong',
        '{n, plural, one {# wrong password for your account} other {# wrong passwords for your account}}',
        { n: w.count }
      ),
      sub: [whenText(w.ts), plain ? '' : deviceParts(w.device).name, place(w)].filter(Boolean).join(' · '),
    });
  return out;
}

/** Two or more new devices make one card: a card each squeezed the second column on a desktop and
 * filled a phone's first screen. Each device stays amber, with its own Sign out, under Signed in now. */
export function groupNewDevices(items) {
  const devs = items.filter((i) => i.kind === 'device');
  if (devs.length < 2) return items;
  const names = devs.map((d) => d.name).filter(Boolean);
  const shown = names.slice(0, 3).join(', ');
  const more = names.length - 3;
  const group = {
    key: devs.map((d) => d.key).join(' '),
    kind: 'device',
    group: true,
    icon: devs[0].icon,
    title: t(
      'actv.look_devices',
      "{n, plural, one {You signed in on # device this Kiboto hasn't seen before} other {You signed in on # devices this Kiboto hasn't seen before}}",
      { n: devs.length }
    ),
    sub:
      more > 0
        ? t('actv.look_devices_more', '{names} and {n, plural, one {# more} other {# more}}', { names: shown, n: more })
        : shown,
    // each device keeps its own line and the Sign out that ends exactly that sign-in
    rows: devs,
  };
  return [group, ...items.filter((i) => i.kind !== 'device')];
}

/** Needs a look, as cards above the list: a new device in amber, wrong passwords beside it. */
function lookHtml(all) {
  const items = groupNewDevices(all);
  if (!items.length) return '';
  return html`<section class="actlog-look" aria-label="${t('actv.needs_look', 'Needs a look')}" data-i18n-aria-label="actv.needs_look">
    ${items.map(
      (i) => html`<div class="actlog-look-item is-${i.kind}${i.group ? ' is-group' : ''}" data-look="${i.key}">
        <span class="actlog-look-ic" aria-hidden="true">${svgIcon(i.icon)}</span>
        <div class="actlog-look-text">
          ${i.kind === 'device' ? html`<span class="actlog-look-h">${t('actv.needs_look', 'Needs a look')}</span>` : ''}
          <b>${i.title}</b>${
            i.rows
              ? html`<ul class="actlog-look-rows">${i.rows.map(
                  (r) =>
                    html`<li data-look="${r.key}"><span>${r.sub}</span>${
                      r.session
                        ? html`<button type="button" class="actlog-link is-danger" data-signout-session="${r.session}" data-device="${r.device}">${t('actv.sign_out', 'Sign out')}</button>`
                        : ''
                    }</li>`
                )}</ul>`
              : html`<span>${i.sub}</span>`
          }
        </div>
        <div class="actlog-actions">
          <button type="button" class="actlog-btn" data-ok="${i.key}">${i.group ? t('actv.were_me', 'These were me') : i.kind === 'device' ? t('actv.was_me', 'This was me') : t('actv.that_was_me', 'That was me')}</button>
          ${
            i.group
              ? ''
              : i.kind === 'device' && i.session
                ? html`<button type="button" class="actlog-btn is-danger" data-signout-session="${i.session}" data-device="${i.device}">${t('actv.sign_out_device', 'Sign out that device')}</button>`
                : i.kind === 'device'
                  ? ''
                  : html`<button type="button" class="actlog-btn" data-go="password">${t('actv.change_pw', 'Change password')}</button>`
          }
        </div>
      </div>`
    )}
  </section>`;
}

/** "now", "today", "yesterday", "3 days ago": when a device was last used. */
function usedText(ts, now = Date.now()) {
  if (!ts) return '';
  const secs = now / 1000 - ts;
  if (secs < 600) return t('actv.used_now', 'now');
  const day = new Date(ts * 1000).toDateString();
  if (day === new Date(now).toDateString()) return t('actv.used_today', 'today');
  if (day === new Date(now - 86400000).toDateString()) return t('actv.used_yesterday', 'yesterday');
  return t('actv.used_days', '{n, plural, one {# day ago} other {# days ago}}', {
    n: Math.max(2, Math.round(secs / 86400)),
  });
}

/** The sessions of one account grouped by device (the same browser or app on the same system):
 *  newest first, each with every session it holds, so Sign out ends all of them. */
export function deviceGroups(sessions) {
  const groups = new Map();
  for (const s of sessions || []) {
    const key = String(s.user_agent || '');
    const g = groups.get(key) || { ua: key, sessions: [], last: 0, ip: '', current: false };
    g.sessions.push(s.session_id_hash);
    if ((s.last_active_at || 0) >= g.last) {
      g.last = s.last_active_at || 0;
      g.ip = s.ip_address || '';
    }
    g.current ||= Boolean(s.is_current);
    groups.set(key, g);
  }
  return [...groups.values()].sort((a, b) => Number(b.current) - Number(a.current) || b.last - a.last);
}

/** The devices signed in now (GET /api/auth/sessions), one row per device with Sign out; this one
 *  says so, and one first seen today is amber ("new today"). */
export function devicesHtml(sessions, fresh = []) {
  const groups = deviceGroups(sessions);
  if (!groups.length) return '';
  return html`<section class="actlog-devices" aria-labelledby="actlog-dev-h">
    <h3 class="actlog-h" id="actlog-dev-h">${t('actv.signed_in_now', 'Signed in now')} <span class="actlog-n">${t('actv.n_devices', '{n, plural, one {# device} other {# devices}}', { n: groups.length })}</span></h3>
    <ul>${groups.map((g) => {
      const dev = deviceParts(g.ua);
      const isNew = !g.current && g.sessions.some((id) => fresh.includes(id));
      const name = g.current
        ? { phone: t('actdev.this_phone', 'This phone'), tv: t('actdev.this_tv', 'This TV') }[dev.kind] ||
          t('actdev.this_computer', 'This computer')
        : dev.name;
      const sub = [
        dev.app,
        isNew ? t('actv.new_today', 'new today') : '',
        g.ip ? placeWord(g.ip) : '',
        g.current ? t('actv.used_now', 'now') : isNew ? '' : usedText(g.last), // new today says when enough
      ].filter(Boolean);
      return html`<li class="actlog-device${g.current ? ' is-current' : ''}${isNew ? ' is-new' : ''}">
        <span class="actlog-device-ic" aria-hidden="true">${svgIcon(dev.icon)}</span>
        <span class="actlog-device-t"><b>${name}</b><span>${sub.join(' · ')}</span></span>
        ${
          g.current
            ? html`<span class="actlog-this">${t('actv.this_one', 'This one')}</span>`
            : html`<button type="button" class="actlog-link" data-signout="${g.sessions.join(' ')}" data-device="${dev.name}">${t('actv.sign_out', 'Sign out')}</button>`
        }
      </li>`;
    })}</ul>
    ${groups.length > 1 ? html`<button type="button" class="actlog-btn is-wide" data-signout-others>${t('users.sign_out_others', 'Sign out everywhere else')}</button>` : ''}
    <p class="actlog-note">${t('actv.places_note', 'Places are a rough guess from the network address and can be far off on phones.')}</p>
    <button type="button" class="actlog-link is-small" data-ways>${t('actlog.ways_title', 'What else signs in as you')} ›</button>
  </section>`;
}

/** The words under the list: how long entries are kept, and that the home folder never is. */
export const mineKeptText = (r) => keptText(r || {}, true);

/** The top of My activity beside the tabs: its line, the search box and Download mine (adults). */
export function mineToolsHtml(kid) {
  return html`<button type="button" class="actapp-ibtn" data-search-open aria-label="${t('actv.search_mine', 'Search my activity')}" data-i18n-aria-label="actv.search_mine">${svgIcon('search')}</button>
    <button type="button" class="actapp-ibtn" data-filter-open aria-expanded="false" aria-label="${t('actv.filters', 'Filters')}" data-i18n-aria-label="actv.filters">${svgIcon('filter')}</button>
    <span class="actapp-line">${kid ? t('actv.kid_what', 'What you did with your account.') : t('actv.mine_what', 'Everything done with your account, on any device')}</span>
    <label class="actlog-search">${svgIcon('search')}<input type="search" class="actlog-q" placeholder="${t('actv.search_mine', 'Search my activity')}" aria-label="${t('actv.search_mine', 'Search my activity')}" data-i18n-aria-label="actv.search_mine"></label>
    ${kid ? '' : html`<button type="button" class="actlog-btn" data-download-mine>${svgIcon('download')}<span>${t('actv.download_mine', 'Download mine')}</span></button>`}`;
}

/** On a phone the filters fold behind one Filter button; what is chosen shows beside it as
 *  chips, each with a ×: the time chip's × (the usual 7 days too) shows everything kept, the
 *  type chip's shows every type (polish-b, the ActivityPhone board). */
export function filterSumHtml(f) {
  const word = (rows, v) => {
    const row = rows.find((r) => r[0] === v);
    return row ? t(row[1], row[2]) : '';
  };
  const chip = (what, label, undo) =>
    html`<span class="actlog-fchip">${label}${undo ? html`<button type="button" class="actlog-fx" data-unset="${what}" aria-label="${t('actv.unset', 'Remove {what}', { what: label })}">×</button>` : ''}</span>`;
  const span = f.span === 'all' ? '' : word(WHEN, f.span) || word(WHEN, 'week');
  return html`${span ? chip('when', span, true) : ''}${f.category ? chip('cat', word(CHIPS, f.category), true) : ''}`;
}

/** The picked dates' form under the When chips (Pick dates…). */
function pickHtml() {
  return html`<form class="actlog-pick" hidden>
    <label>${t('actv.from', 'From')} <input type="date" name="from" required></label>
    <label>${t('actv.to', 'To')} <input type="date" name="to" required></label>
    <button type="submit" class="actlog-btn">${t('actv.show', 'Show')}</button>
  </form>`;
}

/**
 * @param {HTMLElement | null} host
 * @param {{ before?: () => Promise<unknown>, tools?: HTMLElement | null, openSettings?: () => void }} [opts]
 *   `before` runs ahead of the buttons that lead to Settings → My account (a new password,
 *   passkeys): the Activity app opens it with it. `tools` is where the search box and Download mine
 *   go (the window's bar); without one they sit on top of the list. `openSettings` opens What is recorded.
 */
export async function renderMyActivity(host = document.getElementById('my-activity-mount'), opts = {}) {
  if (!host) return null;
  const kid = isKid();
  /** @type {{ span: string, category: string, q: string, since?: number, until?: number }} */
  const f = { span: 'week', category: '', q: '' };
  let cursor = null;
  let ticket = 0;
  /** @type {any} */
  let lastDefaultRes = null;
  const isDefaultFilter = () => f.span === 'week' && !f.category && !f.q;
  host.classList.add('actlog', 'actlog--mine');
  host.classList.toggle('is-kid', kid);
  const tools = opts.tools || null;
  if (tools) tools.innerHTML = mineToolsHtml(kid);
  host.innerHTML = html`
    ${tools ? '' : html`<div class="actlog-tools">${mineToolsHtml(kid)}</div>`}
    <div class="actlog-week-mount"></div>
    <div class="actlog-look-mount"></div>
    <div class="actlog-fphone">
      <button type="button" class="actlog-btn" data-filter-open aria-expanded="false">${svgIcon('filter')}<span>${t('actv.filter', 'Filters')}</span></button>
      <span class="actlog-fsum" data-actlog-fsum></span>
    </div>
    <div class="actlog-filters">
      <span class="actlog-flabel">${t('actv.when', 'When')}</span>
      ${chipRow('when', t('actv.when', 'When'), WHEN, f.span)}
      <span class="actlog-fsep" aria-hidden="true"></span>
      <span class="actlog-flabel">${t('actv.kind', 'Type')}</span>
      ${chipRow('cat', t('actv.kind', 'Type'), CHIPS, f.category, true)}
      <button type="button" class="actlog-link actlog-clear" hidden>${t('actv.clear', 'Clear')}</button>
    </div>
    ${pickHtml()}
    <div class="actlog-mine-grid">
      <div class="actlog-mine-main actlog-card">
        <div class="actlog-state-mount"></div>
        <ol class="actlog-list" data-i18n-aria-label="account.my_activity" aria-label="${t('account.my_activity', 'My activity')}"></ol>
        <div class="actlog-foot">
          ${svgIcon('clock')}
          <p class="actlog-kept" data-actlog-kept></p>
          <button type="button" class="actlog-btn actlog-older" hidden>${t('actv.older', 'Show older')}</button>
          <button type="button" class="actlog-link actlog-foot-who" data-who-jump>${t('actv.who_can_see', 'Who can see this')}</button>
        </div>
      </div>
      <aside class="actlog-mine-side">
        <div class="actlog-devices-mount"></div>
        <section class="actlog-who-sees" aria-labelledby="actlog-who-h">
          ${svgIcon('shield', 'actlog-svg actlog-who-ic')}
          <div>
            <h3 class="actlog-h" id="actlog-who-h">${t('actv.who_sees', 'Who else can see this')}</h3>
            <p class="actlog-note" data-actlog-readers></p>
            <button type="button" class="actlog-link" data-recorded>${t('actv.what_recorded', 'What is recorded')} ›</button>
          </div>
        </section>
        <div class="actlog-ways-mount"></div>
      </aside>
    </div>`;
  const $ = (sel) => /** @type {HTMLElement} */ (host.querySelector(sel));
  const list = $('.actlog-list');
  const state = $('.actlog-state-mount');
  const older = /** @type {HTMLButtonElement} */ ($('.actlog-older'));
  const pick = /** @type {HTMLFormElement} */ ($('.actlog-pick'));
  const searchIn = /** @type {HTMLInputElement | null} */ ((tools || host).querySelector('.actlog-q'));
  const rowOpts = { mine: true, actions: false, admin: isAdmin(), plain: kid, friendly: myPrefs().times !== 'exact' };

  function params() {
    const p = new URLSearchParams();
    if (f.category) p.set('category', f.category);
    if (f.q) p.set('q', f.q);
    if (f.span === 'pick') {
      if (f.since) p.set('since', String(f.since));
      if (f.until) p.set('until', String(f.until));
    } else if (SPAN_SECS[f.span]) p.set('since', String(Math.floor(Date.now() / 1000 - SPAN_SECS[f.span])));
    return p;
  }

  function applyMineData(res, append = false) {
    $('[data-actlog-readers]').textContent = readersText(res.readers);
    $('[data-actlog-kept]').textContent = [
      mineKeptText(res.retention),
      res.oldest ? t('actv.oldest', 'Oldest entry: {date}.', { date: formatDate(res.oldest * 1000) }) : '',
    ]
      .filter(Boolean)
      .join(' ');
    if (!append) {
      list.replaceChildren();
      list.dataset.day = '';
    }
    drawDays(list, res.items || [], rowOpts);
    cursor = res.next || null;
    older.hidden = !cursor && (f.span === 'all' || f.span === 'pick');
    state.innerHTML =
      !append && !(res.items || []).length
        ? stateHtml(
            'empty',
            f.span === 'all' && !f.category && !f.q
              ? t('actlog.mine_none', 'Nothing recorded for you yet.')
              : t('actv.mine_none_here', 'Nothing here for you in this time.'),
            f.span === 'all' || f.span === 'pick' ? '' : t('actv.further', 'Look further back')
          )
        : '';
  }

  async function load(append = false) {
    pressChip(host, 'when', ['day', 'week', 'month', 'pick'].includes(f.span) ? f.span : '');
    pressChip(host, 'cat', f.category);
    $('.actlog-clear').hidden = f.span === 'week' && !f.category && !f.q;
    $('[data-actlog-fsum]').innerHTML = filterSumHtml(f);
    pick.hidden = f.span !== 'pick' || Boolean(f.since);
    const mine = ++ticket;
    const isDef = !append && isDefaultFilter();
    const p = params();
    p.set('limit', '50');
    if (append && cursor) p.set('cursor', cursor);
    if (!append) {
      list.setAttribute('aria-busy', 'true');
      if (!list.children.length && !lastDefaultRes)
        state.innerHTML = stateHtml('loading', t('actv.loading', 'Loading the activity…'));
    }
    let res;
    try {
      [res] = await Promise.all([api.get(`/api/activity/mine?${p}`), loadPlaces()]); // places: Files' names
    } catch (err) {
      if (mine !== ticket) return;
      list.removeAttribute('aria-busy');
      const status = Number(/** @type {any} */ (err)?.status || 0);
      if (status === 403) invalidateSwrPrefix('activity:mine');
      if (isDef && lastDefaultRes !== null && status !== 401 && status !== 403) {
        return;
      }
      lastDefaultRes = null;
      list.replaceChildren();
      older.hidden = true;
      state.innerHTML = stateHtml(
        'error',
        t('actlog.load_failed', "Couldn't load the activity: {error}", { error: err?.message || '' }),
        t('actv.retry', 'Try again')
      );
      return;
    }
    if (mine !== ticket) return;
    list.removeAttribute('aria-busy');
    if (isDef) writeSwr('activity:mine', res);
    if (isDef && lastDefaultRes !== null && isSwrSame(lastDefaultRes, res)) {
      cursor = res.next || null;
      older.hidden = !cursor && (f.span === 'all' || f.span === 'pick');
      return;
    }
    lastDefaultRes = isDef ? res : null;
    applyMineData(res, append);
  }

  async function loadSide() {
    let att = null;
    try {
      att = await api.get('/api/activity/mine/attention');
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
    const today = new Date().toDateString();
    const fresh = (att?.new_devices || [])
      .filter((d) => new Date(d.ts * 1000).toDateString() === today)
      .map((d) => String(d.session || ''))
      .filter(Boolean);
    try {
      $('.actlog-devices-mount').innerHTML = devicesHtml((await api.get('/api/auth/sessions')).sessions, fresh);
    } catch {
      $('.actlog-devices-mount').innerHTML = '';
    }
  }

  const ctx = { f, load, loadSide, state, before: opts.before, host, openSettings: opts.openSettings, params };
  host.onclick = (ev) => onMineClick(/** @type {HTMLElement} */ (ev.target), ctx);
  if (tools) tools.onclick = (ev) => onMineClick(/** @type {HTMLElement} */ (ev.target), ctx);
  older.addEventListener('click', () => {
    if (cursor) return load(true);
    f.span = f.span === 'day' ? 'week' : f.span === 'week' ? 'month' : 'all';
    return load(false);
  });
  pick.addEventListener('submit', (ev) => {
    ev.preventDefault();
    const day = (name) => /** @type {HTMLInputElement} */ (pick.elements.namedItem(name)).valueAsDate;
    const from = day('from');
    const to = day('to');
    if (!from || !to) return;
    f.since = Math.floor(from.getTime() / 1000);
    f.until = Math.floor(to.getTime() / 1000) + 86400; // the whole last day
    load(false);
  });
  let timer = null;
  searchIn?.addEventListener('input', () => {
    clearTimeout(timer);
    timer = setTimeout(() => {
      f.q = searchIn.value.trim();
      load(false);
    }, 300);
  });
  if (isDefaultFilter()) {
    const cached = readSwr('activity:mine')?.data;
    if (cached && Array.isArray(cached.items)) {
      lastDefaultRes = cached;
      pressChip(host, 'when', 'week');
      pressChip(host, 'cat', '');
      $('.actlog-clear').hidden = true;
      $('[data-actlog-fsum]').innerHTML = filterSumHtml(f);
      applyMineData(cached, false);
    }
  }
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

/** "What else signs in as you", opened from the devices card: passkeys, tokens, the shared
 *  folders password, each with its way to remove or change it. */
function waysBoxHtml() {
  return html`<section class="actlog-ways-box" aria-labelledby="actlog-ways-h">
    <h3 class="actlog-h" id="actlog-ways-h">${t('actlog.ways_title', 'What else signs in as you')}</h3>
    <p class="actlog-note actlog-ways-msg">${t('actlog.ways_intro', 'These also sign in as you. Remove or change any you did not set up:')}</p>
    <ul class="actlog-ways"></ul>
  </section>`;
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

/** Saves the person's own entries as a file (Download mine; adults only, the server checks). */
async function downloadMine(p) {
  p.set('format', 'csv');
  const day = new Date().toISOString().slice(0, 10);
  try {
    await api.downloadBlob(`/api/activity/mine/export?${p}`, `kiboto-my-activity-${day}.csv`);
  } catch (err) {
    showToast(t('actlog.export_failed', "Couldn't save the activity: {error}", { error: err?.message || '' }), 'error');
  }
}

/** Signs out every session of one device, one after the other; resolves whether all went. */
export async function signOutDevice(ids) {
  let ok = true;
  for (const id of ids) {
    try {
      await api.delete(`/api/auth/sessions/${encodeURIComponent(id)}`);
    } catch {
      ok = false;
    }
  }
  return ok;
}

/** One click in My activity: a chip, Clear, Try again, a Needs a look answer, a sign-out, a go-button. */
async function onMineClick(el, { f, load, loadSide, state, before, host, openSettings, params }) {
  const chip = /** @type {HTMLElement | null} */ (el.closest('[data-when],[data-cat]'));
  if (chip) {
    if (chip.dataset.when !== undefined) {
      f.span = chip.dataset.when || 'week';
      delete f.since;
      delete f.until;
    } else f.category = chip.dataset.cat || '';
    return load(false);
  }
  const unset = /** @type {HTMLElement | null} */ (el.closest('[data-unset]'));
  if (unset) {
    if (unset.dataset.unset === 'when') {
      f.span = 'all';
      delete f.since;
      delete f.until;
    } else f.category = '';
    return load(false);
  }
  if (el.closest('[data-filter-open]')) {
    const box = /** @type {HTMLElement} */ (host.querySelector('.actlog-filters'));
    const open = box.classList.toggle('is-open');
    host.ownerDocument
      .querySelectorAll('[data-filter-open]')
      .forEach((b) => b.setAttribute('aria-expanded', open ? 'true' : 'false'));
    return;
  }
  const lens = /** @type {HTMLElement | null} */ (el.closest('[data-search-open]'));
  if (lens) {
    const bar = /** @type {HTMLElement} */ (lens.parentElement);
    bar.classList.toggle('is-searching');
    /** @type {HTMLInputElement | null} */ (bar.querySelector('.actlog-q'))?.focus();
    return;
  }
  if (el.closest('.actlog-clear')) {
    Object.assign(f, { span: 'week', category: '', q: '' });
    const q = /** @type {HTMLInputElement | null} */ (host.ownerDocument.querySelector('.actlog-q'));
    if (q) q.value = '';
    return load(false);
  }
  if (el.closest('[data-state-act]')) {
    if (state.querySelector('.is-empty')) f.span = f.span === 'day' ? 'week' : f.span === 'week' ? 'month' : 'all';
    return load(false);
  }
  if (el.closest('[data-download-mine]')) return downloadMine(params());
  if (el.closest('[data-recorded]')) return openSettings?.();
  if (el.closest('[data-who-jump]')) {
    const card = /** @type {HTMLElement | null} */ (host.querySelector('.actlog-who-sees'));
    card?.scrollIntoView?.({ block: 'center' });
    card?.querySelector('button')?.focus();
    return;
  }
  if (el.closest('[data-ways]')) {
    const mount = /** @type {HTMLElement} */ (host.querySelector('.actlog-ways-mount'));
    if (mount.firstElementChild) {
      mount.replaceChildren();
      return;
    }
    mount.innerHTML = waysBoxHtml();
    return loadWaysIn(/** @type {HTMLElement} */ (mount.firstElementChild));
  }
  const ok = /** @type {HTMLElement | null} */ (el.closest('[data-ok]'))?.dataset.ok;
  if (ok) {
    // one key, or the keys of every device in a grouped card
    const keys = ok.split(' ').filter(Boolean);
    const keep = [...keys, ...myPrefs().ok.filter((k) => !keys.includes(k))].slice(0, 40);
    el.closest('.actlog-look-item')?.remove();
    if (!host.querySelector('.actlog-look-item')) host.querySelector('.actlog-look')?.remove();
    return saveMyPrefs({ ok: keep }).catch(() => {});
  }
  const failed = () =>
    showToast(t('users.sign_out_failed', 'That device could not be signed out. Try again.'), 'error');
  const that = /** @type {HTMLElement | null} */ (el.closest('[data-signout-session]'));
  if (that) {
    const done = () => {
      const card = that.closest('.actlog-look-item');
      that.closest('li[data-look], .actlog-look-item')?.remove();
      if (card && card.querySelector('.actlog-look-rows') && !card.querySelector('li[data-look]')) card.remove();
      loadSide();
    };
    return signOutSession(that.dataset.signoutSession || '', that.dataset.device || '', done).catch(failed);
  }
  const one = /** @type {HTMLElement | null} */ (el.closest('[data-signout]'));
  if (one) {
    const ids = String(one.dataset.signout || '')
      .split(' ')
      .filter(Boolean);
    if (!(await signOutDevice(ids))) failed();
    else showToast(t('actv.signed_out', '{device} is signed out', { device: one.dataset.device || '' }), 'success');
    return loadSide();
  }
  if (el.closest('[data-signout-others]')) return signOutEverywhereElse(loadSide);
  const go = /** @type {HTMLElement | null} */ (el.closest('[data-go]'))?.dataset.go;
  if (go) return goTo(go, before);
}

/** My account's way to the Activity app, where the person's own activity and devices live. */
export function renderMyActivityLink(host = document.getElementById('my-activity-mount')) {
  if (!host) return null;
  host.innerHTML = html`<p class="kb-sub is-spaced">${t('actv.link_mine', 'Your sign-ins, the devices signed in as you, your changes and who else can see them are in the History app.')}</p>
    <button type="button" class="btn-pill-toggle is-primary" data-actapp-open>${t('actapp.open', 'Open History')}</button>`;
  host.querySelector('[data-actapp-open]')?.addEventListener('click', () => {
    import('./activity-app.js').then((m) => m.openActivityApp({ view: 'mine' })).catch(() => {});
  });
  return host;
}

/** Fills "What else signs in as you" once, when it is first shown. */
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
