/**
 * Boxes (ADR 0030, multi-2): the household's other Kiboto boxes at a glance, read-only. This box
 * first, then each linked box of the household as it lets this one see it: a light (all good, needs a
 * look, away), its version, an update waiting, its storage and its alerts; a box opens a page with
 * Health, Apps, Machines, Updates and Alerts. "All alerts" and "All updates" list every box's at once.
 *
 * What a box shows is the server's (backend/services/boxes_console.py): the last answer it kept,
 * greyed with its time when the box is away. A dialog over the page on a desktop, a full sheet on a
 * phone. Opened from Start (#/boxes). Loaded on demand.
 *
 * Acting on a box (multi-3) is boxes-act.js: once the person linked their account there and that box
 * allows managing, its page offers app, machine, update and drive-finding actions; that box checks each
 * with its own rights. #/boxes/link.<request> is that box's side: who asks to act here.
 *
 * The box itself (M5) is boxes-power.js: restart, shut down, wake, Kiboto's update, a pool's check, a
 * drive's short self-test and a backup now on a box's page; Update all boxes on All updates.
 *
 * Pairing another box of the household (M6) is boxes-pair.js: Pair a box under the list, for a
 * SuperAdmin, opens its page in this window.
 */
import '../../styles/drive-tools-lazy.css';
import '../../styles/boxes-app-lazy.css';
import { api } from '../../api.js';
import { isSwrSame, readSwr, writeSwr } from '../../app-swr.js';
import { html } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { formatBytes, formatDate, formatTime, formatUptime } from '../../format.js';
import { wireTablists } from '../tab-a11y.js';
import {
  alertOps,
  checkOp,
  itemOps,
  meHtml,
  openThere,
  runAction,
  showAccept,
  startLink,
  unlink,
} from './boxes-act.js';
import {
  askShutdown,
  backupOps,
  driveOps,
  heldWord,
  poolOps,
  powerHtml,
  readAll,
  startAll,
  updateAllHtml,
  updateOp,
  wake,
} from './boxes-power.js';
import { showPair, stopPair } from './boxes-pair.js';

await loadTexts('boxv');

const URL = '/api/boxes';
const POLL_MS = 30000;
const POLL_RUN_MS = 5000; // while Update all boxes runs
const TABS = ['health', 'apps', 'machines', 'updates', 'alerts'];
const VIEWS = ['boxes', 'alerts', 'updates'];

/** The alerts of a box that ask for a look (warnings and urgent ones). */
export function looks(card) {
  const items = card?.alerts?.items;
  return (Array.isArray(items) ? items : []).filter((i) => i && ['warning', 'critical'].includes(i.level));
}

/** A box's light: {tone: ok|warn|crit|plain, word}. Words, never colour alone. */
export function light(card) {
  const state = card?.state || 'new';
  if (state === 'ok') {
    const found = looks(card);
    if (found.some((i) => i.level === 'critical')) return { tone: 'crit', word: t('boxv.st_urgent', 'Urgent') };
    if (found.length) return { tone: 'warn', word: t('boxv.st_look', 'Needs a look') };
    return { tone: 'ok', word: t('boxv.st_ok', 'All good') };
  }
  const held = heldWord(card);
  if (held) return { tone: 'plain', word: held };
  const words = {
    away: () =>
      t('boxv.st_away', 'Away since {time}', { time: formatTime(card.away_since || card.at || card.checked_at) }),
    not_watched: () => t('boxv.st_not_watched', 'Doesn’t show its health here'),
    off: () => t('boxv.st_off', 'No longer allows this'),
    old: () => t('boxv.st_old', 'Update {name} to see it here', { name: card.name || '' }),
    clock: () => t('boxv.st_clock', 'The two boxes don’t agree on the time'),
    busy: () => t('boxv.st_busy', 'Busy: asked again soon'),
    new: () => t('boxv.st_new', 'Not asked yet'),
  };
  const tone = state === 'away' ? 'warn' : 'plain';
  return { tone, word: (words[state] || (() => t('boxv.st_refused', 'Can’t be reached')))() };
}

/** Used and total bytes of a box: its pools, else its storage folders. */
export function room(overview) {
  const pools = Array.isArray(overview?.pools) && overview.pools.length ? overview.pools : overview?.storage || [];
  let used = 0;
  let size = 0;
  for (const p of pools) {
    used += Number(p?.used) || 0;
    size += Number(p?.size ?? p?.total) || 0;
  }
  return { used, size };
}

/** Storage this full shows its bar in the warning colour (the shared "storage full" mark:
 * status_summary.STORAGE_FULL_PCT, the dashboard's 90 %). */
export const FULL_SHARE = 0.9;

/** The storage bar of a box's card: green, or the warning colour when it is nearly full. */
export function roomHtml(used, size) {
  const full = size > 0 && used / size >= FULL_SHARE;
  return html`<span class="bxv-room"><meter class="bxv-meter${full ? ' is-full' : ''}" min="0" max="${size}" value="${used}"></meter>
    <span class="kb-sub">${t('boxv.storage', '{used} of {size} used', { used: formatBytes(used), size: formatBytes(size) })}</span></span>`;
}

/** An app's or machine's state in words. */
export function stateWord(state) {
  const s = String(state || '');
  if (s === 'running') return t('boxv.running', 'Running');
  if (['exited', 'stopped', 'shutoff', 'created', 'dead'].includes(s)) return t('boxv.stopped', 'Stopped');
  if (s === 'paused') return t('boxv.paused', 'Paused');
  return s;
}

/** @type {Array<[RegExp, () => string]>} */
const KINDS = [
  [/^drive_/, () => t('boxv.k_drive', 'Drive {subject}')],
  [/^(pool_|disk_|scrub_|damaged_|storage_|locked_)/, () => t('boxv.k_pool', 'Storage {subject}')],
  [/^(backup_|snapshot_|kit_)/, () => t('boxv.k_backup', 'Backup {subject}')],
  [/^(on_battery|ups_|power_)/, () => t('boxv.k_power', 'Power')],
  [/^too_hot$/, () => t('boxv.k_heat', 'Too hot')],
  [/^(default_password|security_|writes_frozen)/, () => t('boxv.k_security', 'Security')],
];

/** What an alert of another box is about, in a few words: its subject and, when it says one, why. */
export function alertText(item) {
  const kind = String(item?.kind || '');
  const found = KINDS.find(([re]) => re.test(kind));
  const subject = String(item?.subject || '');
  const what = found ? found[1]().replace('{subject}', subject).trim() : subject || kind;
  const detail = item?.detail_key
    ? t(item.detail_key, item.detail || '', item.detail_params || {})
    : item?.detail || '';
  return detail && !/^\d+$/.test(String(detail)) ? `${what}: ${detail}` : what;
}

const tag = (tone, word) => html`<span class="kb-tag kb-tag--${tone}">${word}</span>`;

function lightHtml(card) {
  const l = light(card);
  return html`<span class="bxv-light"><span class="bxv-dot bxv-dot--${l.tone}" aria-hidden="true"></span>${l.word}</span>`;
}

/** A box's card: one button (no buttons inside it). */
export function cardHtml(card, here = false) {
  const ov = card?.overview || {};
  const { used, size } = room(ov);
  const n = looks(card).length;
  const away = card?.state && card.state !== 'ok';
  const name = here ? ov.name || '' : card?.name || ov.name || '';
  const version = card?.version || ov.version || '';
  return html`<li>
    <button type="button" class="bxv-card${away && !here ? ' is-away' : ''}" data-bxv-open="${card?.id || ''}">
      <span class="bxv-card-top">
        <span class="bxv-name" translate="no">${name}</span>
        ${here ? tag('plain', t('boxv.this', 'This box')) : ''}
      </span>
      ${lightHtml(card)}
      <span class="kb-sub">${version ? t('boxv.version', 'Kiboto {version}', { version }) : ''}</span>
      ${ov.kiboto_update?.waiting ? tag('info', t('boxv.update_waiting', 'Update waiting')) : ''}
      ${size ? roomHtml(used, size) : ''}
      ${n ? html`<span class="kb-sub">${t('boxv.alerts_n', '{count, plural, one {# alert} other {# alerts}}', { count: n })}</span>` : ''}
    </button>
  </li>`;
}

function listHtml(data) {
  const boxes = data?.boxes || [];
  return html`<ul class="bxv-cards">
      ${data?.this ? cardHtml(data.this, true) : ''} ${boxes.map((c) => cardHtml(c))}
    </ul>
    ${boxes.length ? '' : html`<p class="kb-sub">${t('boxv.none', 'No other box of this household is linked yet. Boxes paired with a pairing code appear here once both have Manage several boxes on.')}</p>`}`;
}

/** Every box's alerts, each with its box. */
export function allAlertsHtml(data) {
  const rows = [data?.this, ...(data?.boxes || [])]
    .filter(Boolean)
    .flatMap((c) => looks(c).map((i) => ({ box: c.name || c.overview?.name || '', item: i })));
  if (!rows.length) return html`<p class="kb-sub">${t('boxv.no_alerts', 'Nothing needs a look.')}</p>`;
  return html`<ul class="bxv-rows">${rows.map(
    (r) => html`<li class="bxv-row">
      ${tag(r.item.level === 'critical' ? 'crit' : 'warn', r.item.level === 'critical' ? t('boxv.st_urgent', 'Urgent') : t('boxv.st_look', 'Needs a look'))}
      <span class="bxv-what"><span translate="no">${r.box}</span> · ${alertText(r.item)}</span>
    </li>`
  )}</ul>`;
}

/** Every box's waiting updates: Kiboto's own and its apps'. */
export function allUpdatesHtml(data) {
  const rows = [];
  for (const c of [data?.this, ...(data?.boxes || [])].filter(Boolean)) {
    const ov = c.overview || {};
    const box = c.name || ov.name || '';
    if (ov.kiboto_update?.waiting)
      rows.push({
        box,
        what: t('boxv.kiboto_update', 'Kiboto {version} is ready to install.', {
          version: ov.kiboto_update.latest || '',
        }),
      });
    for (const a of ov.apps || []) if (a?.update) rows.push({ box, what: a.name });
  }
  if (!rows.length) return html`<p class="kb-sub">${t('boxv.no_updates', 'No updates waiting.')}</p>`;
  return html`<ul class="bxv-rows">${rows.map(
    (r) =>
      html`<li class="bxv-row">${tag('info', t('boxv.update_waiting', 'Update waiting'))}<span class="bxv-what"><span translate="no">${r.box}</span> · <span translate="no">${r.what}</span></span></li>`
  )}</ul>`;
}

function haWords(role) {
  if (role === 'first') return t('boxv.ha_first', 'The first box of a standby pair');
  if (role === 'second') return t('boxv.ha_second', 'The second box of a standby pair');
  if (role === 'took_over') return t('boxv.ha_took_over', 'Stands in for the first box of its standby pair');
  return '';
}

const VERDICTS = {
  ok: () => t('boxv.d_ok', 'Healthy'),
  watch: () => t('boxv.d_watch', 'Keep an eye on it'),
  soon_replace: () => t('boxv.d_soon_replace', 'Replace soon'),
  now_replace: () => t('boxv.d_now_replace', 'Replace now'),
  soon_other: () => t('boxv.d_soon_other', 'Needs attention'),
  now_other: () => t('boxv.d_now_other', 'Needs attention now'),
  unknown: () => t('boxv.d_unknown', 'Not read yet'),
};

/** A drive's verdict as Drive Health words it (drive_health.LABELS). */
export function verdictWord(key) {
  return (VERDICTS[key] || VERDICTS.unknown)();
}

function driveHtml(d, card) {
  const where =
    d.bay == null ? d.name : d.m2 ? t('boxv.m2', 'M.2 slot {n}', { n: d.bay }) : t('boxv.bay', 'Bay {n}', { n: d.bay });
  const verdict = verdictWord(d.verdict);
  return html`<li class="bxv-row">
    <span class="bxv-what"><span translate="no">${where}</span>${d.model ? html` · <span translate="no">${d.model}</span>` : ''}</span>
    <span class="kb-sub">${verdict}</span>
    <span class="bxv-num">${d.asleep ? t('boxv.asleep', 'Asleep') : d.temp != null ? `${d.temp} °C` : ''}</span>
    ${driveOps(card, d)}
  </li>`;
}

export function healthHtml(card) {
  const ov = card?.overview || {};
  const now = ov.now || {};
  const parts = [];
  if (ov.uptime) parts.push(t('boxv.uptime', 'Running for {time}', { time: formatUptime(ov.uptime) }));
  if (now.cpu_pct != null) parts.push(t('boxv.cpu', 'Processor {pct} %', { pct: Math.round(now.cpu_pct) }));
  if (now.cpu_temp != null) parts.push(`${Math.round(now.cpu_temp)} °C`);
  if (now.mem_pct != null) parts.push(t('boxv.mem', 'Memory {pct} %', { pct: Math.round(now.mem_pct) }));
  const ha = haWords(ov.ha_role);
  return html`<p class="bxv-num">${parts.join(' · ')}</p>
    ${ha ? html`<p class="kb-sub">${ha}</p>` : ''}
    <h3 class="bxv-h">${t('boxv.pools', 'Storage pools')}</h3>
    <ul class="bxv-rows">${(ov.pools || []).map(
      (p) => html`<li class="bxv-row"><span class="bxv-what" translate="no">${p.name}</span>
        <span class="kb-sub">${t('boxv.storage', '{used} of {size} used', { used: formatBytes(p.used), size: formatBytes(p.size) })}</span>
        <span class="kb-sub" translate="no">${p.state}</span>${poolOps(card, p)}</li>`
    )}</ul>
    <h3 class="bxv-h">${t('boxv.drives', 'Drives')}</h3>
    <ul class="bxv-rows">${(ov.drives || []).map((d) => driveHtml(d, card))}</ul>
    <h3 class="bxv-h">${t('boxv.backups', 'Off-site backups')}</h3>
    ${
      (ov.backups || []).length
        ? html`<ul class="bxv-rows">${ov.backups.map(
            (b) => html`<li class="bxv-row"><span class="bxv-what" translate="no">${b.name}</span>
              <span class="kb-sub">${b.last_backup ? formatDate(b.last_backup, { dateStyle: 'medium', timeStyle: 'short' }) : t('boxv.never', 'Never')}</span>
              <span class="kb-sub" translate="no">${b.last_result || ''}</span>${backupOps(card, b)}</li>`
          )}</ul>`
        : html`<p class="kb-sub">${t('boxv.no_backups', 'No off-site backups.')}</p>`
    }
    ${(ov.unread || []).length ? html`<p class="kb-sub">${t('boxv.unread', 'Some parts could not be read: {parts}', { parts: ov.unread.join(', ') })}</p>` : ''}`;
}

function appsHtml(card) {
  const apps = card.overview?.apps || [];
  if (!apps.length) return html`<p class="kb-sub">${t('boxv.no_apps', 'No apps.')}</p>`;
  return html`<ul class="bxv-rows">${apps.map(
    (a) => html`<li class="bxv-row"><span class="bxv-what" translate="no">${a.name}</span>
      <span class="kb-sub">${stateWord(a.state)}</span>${a.update ? tag('info', t('boxv.update_waiting', 'Update waiting')) : ''}${itemOps(card, 'app', a)}</li>`
  )}</ul>`;
}

function machinesHtml(card) {
  const vms = card.overview?.machines || [];
  if (!vms.length) return html`<p class="kb-sub">${t('boxv.no_machines', 'No machines.')}</p>`;
  return html`<ul class="bxv-rows">${vms.map(
    (m) =>
      html`<li class="bxv-row"><span class="bxv-what" translate="no">${m.name}</span><span class="kb-sub">${stateWord(m.state)}</span>${itemOps(card, 'vm', m)}</li>`
  )}</ul>`;
}

function updatesHtml(card) {
  const ov = card.overview || {};
  const k = ov.kiboto_update || {};
  return html`<p>${k.waiting ? t('boxv.kiboto_update', 'Kiboto {version} is ready to install.', { version: k.latest || '' }) : t('boxv.kiboto_current', 'Kiboto is up to date.')}</p>
    ${allUpdatesHtml({ this: null, boxes: [{ name: '', overview: { apps: ov.apps || [] } }] })}${checkOp(card)}
    ${updateOp(card) ? html`<div class="drive-guide-actions">${updateOp(card)}</div>` : ''}`;
}

function alertsHtml(card) {
  const items = looks(card);
  if (!items.length) return html`<p class="kb-sub">${t('boxv.no_alerts', 'Nothing needs a look.')}</p>`;
  return html`<ul class="bxv-rows">${items.map(
    (i) => html`<li class="bxv-row">
      ${tag(i.level === 'critical' ? 'crit' : 'warn', i.level === 'critical' ? t('boxv.st_urgent', 'Urgent') : t('boxv.st_look', 'Needs a look'))}
      <span class="bxv-what">${alertText(i)}</span>${alertOps(card, i)}</li>`
  )}</ul>
    <p class="kb-sub">${t('boxv.on_box', 'Deal with it on {name} itself.', { name: card.name || card.overview?.name || '' })}</p>`;
}

const TAB_WORDS = {
  health: () => t('boxv.t_health', 'Health'),
  apps: () => t('boxv.t_apps', 'Apps'),
  machines: () => t('boxv.t_machines', 'Machines'),
  updates: () => t('boxv.t_updates', 'Updates'),
  alerts: () => t('boxv.t_alerts', 'Alerts'),
};

/** The tabs a box has for this person (Apps and Machines only when the server sent them). */
export function tabsOf(card) {
  const ov = card?.overview || {};
  return TABS.filter((tab) =>
    tab === 'apps' ? Array.isArray(ov.apps) : tab === 'machines' ? Array.isArray(ov.machines) : true
  );
}

const BACK_ICON = html`<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="M15 6l-6 6 6 6"/></svg>`;

/** One box's page: its light, when it was last seen, and its tabs. */
export function pageHtml(card, tab = 'health') {
  const ov = card?.overview;
  const tabs = tabsOf(card);
  const on = tabs.includes(tab) ? tab : 'health';
  const seen = card?.at
    ? t('boxv.seen', 'Last seen {time}', { time: formatDate(card.at, { dateStyle: 'medium', timeStyle: 'short' }) })
    : '';
  let body;
  if (!ov) {
    body =
      card?.state === 'not_watched'
        ? html`<p>${t('boxv.hint_not_watched', 'On {name}, open Settings › Away from home › Manage several boxes and tick Show its health there for this box.', { name: card.name || '' })}</p>`
        : html`<p class="kb-sub">${light(card).word}</p>`;
  } else if (on === 'apps') body = appsHtml(card);
  else if (on === 'machines') body = machinesHtml(card);
  else if (on === 'updates') body = updatesHtml(card);
  else if (on === 'alerts') body = alertsHtml(card);
  else body = healthHtml(card);
  return html`<button type="button" class="btn-pill-toggle is-ghost bxv-back" data-bxv-back>${BACK_ICON}${t('boxv.back', 'All boxes')}</button>
    <h3 class="bxv-page-name" translate="no">${card?.name || ov?.name || ''}</h3>
    <p class="bxv-page-meta">${lightHtml(card)} <span class="kb-sub">${seen}</span></p>
    ${meHtml(card)}
    ${powerHtml(card)}
    ${
      ov
        ? html`<div class="bxv-tabs" role="tablist" aria-label="${card?.name || ''}">${tabs.map(
            (id) =>
              html`<button type="button" role="tab" class="btn-pill-toggle is-ghost" aria-selected="${String(id === on)}" data-bxv-tab="${id}">${TAB_WORDS[id]()}</button>`
          )}</div>`
        : ''
    }
    <div class="bxv-${card?.state === 'ok' ? 'live' : 'kept'}" role="tabpanel">${body}</div>`;
}

const VIEW_WORDS = {
  boxes: () => t('boxv.v_boxes', 'Boxes'),
  alerts: () => t('boxv.v_alerts', 'All alerts'),
  updates: () => t('boxv.v_updates', 'All updates'),
};

const HUB_WORDS = {
  boxes: () => t('boxv.hub_boxes', 'My Boxes'),
  friends: () => t('friends.title', "Friends' Kiboto"),
};

/** Returns true when the signed-in user may manage Friends' Kiboto (admins / system:config). */
export function canUseFriends(user = /** @type {any} */ (globalThis).kibotoUser) {
  const scopes = user?.scopes || user?.user?.scopes;
  if (!Array.isArray(scopes)) return true; // unknown user until hydrated: server still enforces RBAC
  return scopes.includes('*') || scopes.includes('system:config');
}

/** The whole window. `ui`: {hub, view, box, tab, error, note, link, pair}. `data.can_pair`: Pair a box is
 * offered (a SuperAdmin signed in as a person, with Manage several boxes on). */
export function bodyHtml(
  data,
  ui = { hub: 'boxes', view: 'boxes', box: '', tab: 'health', error: '', note: '', link: false, pair: false }
) {
  const hub = ui.hub === 'friends' ? 'friends' : 'boxes';
  let main = ui.link
    ? html`<div class="bxa-accept"></div>`
    : html`<p class="kb-sub">${t('boxv.loading', 'Loading…')}</p>`;
  const card = ui.box ? [data?.this, ...(data?.boxes || [])].find((c) => c && c.id === ui.box) : null;
  if (!ui.link && hub === 'friends') {
    main = html`<div class="bxv-friends-panel" data-bxv-friends-panel>
      <div class="bxv-friends-mount" data-bxv-friends-mount><p class="kb-sub">${t('boxv.loading', 'Loading…')}</p></div>
      <div data-friends-restore data-bxv-friends-restore hidden></div>
    </div>`;
  } else if (data && !data.enabled)
    main = html`<p>${t('boxv.off', 'Manage several boxes is off on this box. Turn it on in Settings › Away from home, then, on each other box, let this one see its health.')}</p>
      <div class="drive-guide-actions"><button type="button" class="btn-pill-toggle is-primary" data-bxv-settings>${t('boxv.open_settings', 'Open Away from home')}</button></div>`;
  else if (data && ui.pair) main = html`<div class="bxq-page" data-bxq-mount></div>`;
  else if (data && card) main = pageHtml(card, ui.tab);
  else if (data)
    main = html`<div class="bxv-tabs bxv-views" role="tablist" aria-label="${t('boxes.title', 'Boxes')}">${VIEWS.map(
      (id) =>
        html`<button type="button" role="tab" class="btn-pill-toggle is-ghost" aria-selected="${String(id === ui.view)}" data-bxv-view="${id}">${VIEW_WORDS[id]()}</button>`
    )}</div>
      <div role="tabpanel">${ui.view === 'alerts' ? allAlertsHtml(data) : ui.view === 'updates' ? html`${allUpdatesHtml(data)}${updateAllHtml(data.update_all)}` : listHtml(data)}</div>`;
  const allowFriends = canUseFriends();
  const visibleHubTabs = allowFriends ? ['boxes', 'friends'] : ['boxes'];
  const hubTabs =
    ui.link || card || visibleHubTabs.length < 2
      ? ''
      : html`<div class="bxv-tabs bxv-hub-tabs" role="tablist" aria-label="${t('boxv.hub_title', 'Boxes & Friends')}">${visibleHubTabs.map(
          (id) =>
            html`<button type="button" role="tab" class="btn-pill-toggle ${id === hub ? 'is-primary' : 'is-ghost'}" aria-selected="${String(id === hub)}" data-bxv-hub="${id}">${HUB_WORDS[id]()}</button>`
        )}</div>`;
  return html`<h2 id="bxv-title" class="drive-guide-title">${t('boxv.hub_title', 'Boxes & Friends')}</h2>
    <p class="drive-guide-who">${
      hub === 'friends'
        ? t(
            'boxv.friends_lead',
            "Encrypted backups, shared folders, and invitations with trusted friends' Kiboto boxes."
          )
        : t('boxv.lead_m3', 'The household’s other Kiboto boxes, as far as each one lets this box see and manage them.')
    }</p>
    ${hubTabs}
    ${main}
    <p class="kb-sub" role="status">${ui.note || ''}</p>
    <p class="bxv-bad" role="alert" ${ui.error ? '' : 'hidden'}>${ui.error || ''}</p>
    ${ui.link ? '' : footHtml(data, card, { ...ui, hub })}`;
}

/** The window's last row: Pair a box (for a SuperAdmin on the list) and Close; on a phone a bar pinned to
 * the bottom of the sheet. A link request's page has its own (acceptHtml), so Close and Link stand side by
 * side there. */
function footHtml(data, card, ui) {
  return html`<div class="drive-guide-actions bxv-foot">${
    ui.hub !== 'friends' && data?.enabled && data?.can_pair && !card && !ui.pair
      ? html`<button type="button" class="btn-pill-toggle is-primary" data-bxv-pair>${t('boxq.pair', 'Pair a box')}</button>`
      : ''
  }<button type="button" class="btn-pill-toggle" data-bxv-close>${t('dg.close', 'Close')}</button></div>`;
}

let _dlg = null;
let _data = null;
let _timer = 0;
let _loadSeq = 0;
/** @type {any} */
let _lastDrawn = null;
const _ui = { hub: 'boxes', view: 'boxes', box: '', tab: 'health', error: '', note: '', link: false, pair: false };

const FOCUS_KEYS = [
  'data-bxv-back',
  'data-bxv-tab',
  'data-bxv-hub',
  'data-bxv-view',
  'data-bxv-open',
  'data-bxv-close',
  'data-bxa-op',
  'data-bxa-link',
  'data-bxa-unlink',
  'data-bxa-open-box',
  'data-bxp-shutdown',
  'data-bxp-wake',
  'data-bxp-update-all',
  'data-bxv-pair',
];

/** The control that has the focus, as a selector that finds it again after the window is drawn anew. */
function focusKey() {
  const el = document.activeElement;
  if (!_dlg || !el || !_dlg.contains(el)) return '';
  const name = FOCUS_KEYS.find((a) => el.hasAttribute(a));
  if (!name) return '';
  const value = el.getAttribute(name);
  return value ? `[${name}="${value}"]` : `[${name}]`;
}

function mountFriendsTab() {
  const mount = /** @type {HTMLElement | null} */ (_dlg?.querySelector('[data-bxv-friends-mount]'));
  if (!mount) return;
  const showDenied = () => {
    mount.hidden = false;
    mount.innerHTML = String(
      html`<p class="kb-sub" role="status">${t('boxv.friends_admin_only', "Only administrators can manage Friends' Kiboto.")}</p>`
    );
  };
  if (!canUseFriends()) {
    showDenied();
    return;
  }
  import('../friends-kiboto.js')
    .then(async (m) => {
      const res = await m.renderFriendsCard(mount);
      if (res === null && mount.isConnected) showDenied();
    })
    .catch(() => {
      if (mount.isConnected) showDenied();
    });
}

function draw() {
  if (!_dlg) return;
  const key = focusKey();
  _lastDrawn = { data: _data, ui: { ..._ui } };
  _dlg.innerHTML = bodyHtml(_data, _ui);
  wireTablists(_dlg);
  if (_ui.hub === 'friends' && !_ui.link) mountFriendsTab();
  if (key) focusFirst(key); // a refresh every 30 seconds must not throw the keyboard back to the start
}

/** Reads the list, and the open box again (asked anew when its answer is 30 seconds old). */
async function load(opts = {}) {
  const skipIfSame = Boolean(opts?.skipIfSame);
  clearTimeout(_timer);
  if (_ui.pair || _ui.hub === 'friends') return; // pairing and Friends' Kiboto manage their own state
  const seq = ++_loadSeq;
  const dlg = _dlg;
  let changed = true;
  try {
    const rawData = await api.get(URL);
    if (seq !== _loadSeq || _dlg !== dlg || _ui.pair) return;
    const data = rawData && typeof rawData === 'object' ? { ...rawData } : rawData;
    if (data?.enabled) {
      const [fresh, updateAll, pairing] = await Promise.all([
        _ui.box && _ui.box !== data.this?.id
          ? api.get(`${URL}/${encodeURIComponent(_ui.box)}`).catch(() => null)
          : Promise.resolve(null),
        !_ui.box && _ui.view === 'updates' ? readAll() : Promise.resolve(null),
        !_ui.box ? api.get(`${URL}/pairing`).catch(() => null) : Promise.resolve(null),
      ]);
      if (seq !== _loadSeq || _dlg !== dlg || _ui.pair) return;
      if (fresh) data.boxes = (data.boxes || []).map((c) => (c.id === fresh.id ? fresh : c));
      if (updateAll !== null) data.update_all = updateAll;
      if (!_ui.box) data.can_pair = Boolean(pairing?.can_pair);
      else data.can_pair = Boolean(_data?.can_pair);
    } else if (data && typeof data === 'object') {
      data.can_pair = Boolean(_data?.can_pair);
    }
    writeSwr('boxes:list', data);
    _data = data;
    _ui.error = '';
    changed = !skipIfSame || !_lastDrawn || !isSwrSame(_lastDrawn, { data: _data, ui: _ui });
  } catch (e) {
    if (seq !== _loadSeq || _dlg !== dlg) return;
    const status = Number(/** @type {any} */ (e)?.status || 0);
    if (status === 401 || status === 403) _data = null;
    _ui.error = t('boxv.error', 'Could not load: {error}', { error: /** @type {any} */ (e)?.message || String(e) });
  }
  if (changed) draw();
  if (_dlg === dlg && _dlg) _timer = window.setTimeout(load, _data?.update_all?.running ? POLL_RUN_MS : POLL_MS);
}

function focusFirst(selector) {
  /** @type {HTMLElement | null | undefined} */ (_dlg?.querySelector(selector))?.focus();
}

/** Asks the open box to do one action, says how it goes, then reads the box again. `more`: what
 * runAction sends with it (a shut down's typed name). */
async function act(op, target, more = {}) {
  const box = _ui.box;
  const dlg = _dlg;
  const say = (text) => {
    _ui.note = text;
    _ui.error = '';
    draw();
  };
  try {
    await runAction(box, op, target, say, () => _dlg === dlg && _ui.box === box, more);
  } catch (e) {
    if (/** @type {any} */ (e)?.error === 'cancelled') return; // the confirmation was cancelled
    _ui.note = '';
    _ui.error = /** @type {any} */ (e)?.message || String(e);
    return void draw(); // read again at the next refresh: the refusal stays in sight
  }
  if (_dlg === dlg) await load();
}

/** Links or unlinks the person's account on the open box. */
async function link(on) {
  try {
    if (on) {
      const out = await startLink(_ui.box);
      _ui.note = out?.url
        ? t('boxv.link_opened', 'Sign in on that box’s page that opened and confirm there.')
        : t('boxv.link_done', 'Linked already.');
    } else await unlink(_ui.box);
    _ui.error = '';
  } catch (e) {
    _ui.error = /** @type {any} */ (e)?.message || String(e);
  }
  await load();
}

/** Opens the open box's own page, signed in there as the person's linked account (M4). */
async function openBox() {
  const card = (_data?.boxes || []).find((c) => c.id === _ui.box);
  try {
    await openThere(_ui.box);
    _ui.error = '';
    _ui.note = t(
      'boxa.opened',
      'Opened {name} in a new tab, signed in as {as}. It ends within 8 hours and is not remembered.',
      {
        name: card?.name || '',
        as: card?.me?.linked_as || '',
      }
    );
  } catch (e) {
    _ui.error = /** @type {any} */ (e)?.message || String(e);
  }
  draw();
}

/** Shut down: that box's name typed first, then the server's own confirmation without asking again. */
async function shutDown() {
  const card = (_data?.boxes || []).find((c) => c.id === _ui.box);
  const typed = card ? await askShutdown(card) : '';
  if (typed) await act('manage.power.shutdown', '', { body: { typed }, options: { confirmed: true } });
}

/** Sends the open box a wake-up from here. */
async function wakeBox() {
  const card = (_data?.boxes || []).find((c) => c.id === _ui.box);
  if (!card) return;
  try {
    _ui.note = await wake(card);
    _ui.error = '';
  } catch (e) {
    _ui.note = '';
    _ui.error = /** @type {any} */ (e)?.message || String(e);
  }
  draw();
}

/** Starts Update all boxes, then follows it. */
async function updateAll() {
  try {
    await startAll();
    _ui.error = '';
  } catch (e) {
    if (/** @type {any} */ (e)?.error === 'cancelled') return;
    _ui.error = /** @type {any} */ (e)?.message || String(e);
  }
  await load();
}

function onClick(e) {
  const button = /** @type {HTMLButtonElement | null} */ (/** @type {HTMLElement} */ (e.target).closest('button'));
  if (!button) return;
  const d = button.dataset;
  if (d.bxaOp) return void act(d.bxaOp, d.bxaTarget || '');
  if (d.bxpShutdown !== undefined) return void shutDown();
  if (d.bxpWake !== undefined) return void wakeBox();
  if (d.bxpUpdateAll !== undefined) return void updateAll();
  if (d.bxaLink !== undefined || d.bxaUnlink !== undefined) return void link(d.bxaLink !== undefined);
  if (d.bxaOpenBox !== undefined) return void openBox();
  if (d.bxvClose !== undefined) return void close();
  if (d.bxvPair !== undefined) return void openPair();
  if (d.bxqBack !== undefined) {
    stopPair();
    _ui.pair = false;
    draw();
    focusFirst('[data-bxv-pair]');
    return void load();
  }
  if (d.bxvSettings !== undefined) {
    close();
    window.location.hash = '#/away';
    return;
  }
  if (d.bxvHub) {
    const nextHub = d.bxvHub === 'friends' ? 'friends' : 'boxes';
    if (_ui.hub === nextHub) return;
    stopPair();
    clearTimeout(_timer);
    Object.assign(_ui, { hub: nextHub, pair: false, box: '', error: '', note: '' });
    draw();
    focusFirst(`[data-bxv-hub="${nextHub}"]`);
    if (nextHub === 'boxes') void load();
    return;
  }
  if (d.bxvView) {
    _ui.view = d.bxvView;
    draw();
    focusFirst(`[data-bxv-view="${_ui.view}"]`);
    if (_ui.view === 'updates') void load(); // Update all boxes is read with it
    return;
  }
  if (d.bxvTab) {
    _ui.tab = d.bxvTab;
    draw();
    return void focusFirst(`[data-bxv-tab="${_ui.tab}"]`);
  }
  if (d.bxvBack !== undefined) {
    const was = _ui.box;
    Object.assign(_ui, { box: '', tab: 'health', note: '' });
    draw();
    return void focusFirst(`[data-bxv-open="${was}"]`);
  }
  if (d.bxvOpen) {
    Object.assign(_ui, { box: d.bxvOpen, tab: 'health', note: '' });
    draw();
    focusFirst('[data-bxv-back]');
    void load();
  }
}

/** Pair a box: its page in this window (boxes-pair.js follows it while open). */
function openPair() {
  clearTimeout(_timer);
  Object.assign(_ui, { pair: true, note: '', error: '' });
  draw();
  const mount = /** @type {HTMLElement | null} */ (_dlg?.querySelector('[data-bxq-mount]'));
  if (mount) void showPair(mount);
}

function close() {
  clearTimeout(_timer);
  stopPair();
  if (_dlg && typeof _dlg.close === 'function' && _dlg.open) _dlg.close();
  _dlg?.remove();
  _dlg = null;
}

/** Opens the window (a dialog over the page; a full sheet on a phone). Returns the dialog. With
 * `link` (#/boxes/link.<request>): another box's person asks to act here; the window shows that.
 * With `box`: that box's page (the top bar's box switcher). */
export async function openBoxes({ link: request = '', box = '', hub = '', tab = '' } = {}) {
  close();
  const initialHub = !request && (hub === 'friends' || tab === 'friends') ? 'friends' : 'boxes';
  Object.assign(_ui, {
    hub: initialHub,
    view: 'boxes',
    box,
    tab: 'health',
    error: '',
    note: '',
    link: Boolean(request),
    pair: false,
  });
  const dlg = document.createElement('dialog');
  dlg.id = 'boxes-dialog';
  dlg.className = 'drive-guide dt-dialog bxv-dialog';
  dlg.setAttribute('aria-labelledby', 'bxv-title');
  dlg.addEventListener('click', onClick);
  dlg.addEventListener('cancel', (ev) => {
    ev.preventDefault();
    /** @type {any} */ (dlg).pageBack?.();
  });
  _dlg = dlg;
  _lastDrawn = null;
  _data = request ? null : readSwr('boxes:list')?.data || null;
  const hadCached = Boolean(_data);
  /** @type {any} */ (dlg).pageBack = () => {
    if (_ui.pair) {
      _ui.pair = false;
      stopPair();
      draw();
      return true;
    }
    if (_ui.box) {
      _ui.box = '';
      draw();
      return true;
    }
    close();
    return true;
  };
  document.body.append(dlg);
  draw();

  if (typeof dlg.showModal === 'function') dlg.showModal();
  else dlg.setAttribute('open', '');
  if (request) {
    history.replaceState(null, '', '#/boxes'); // the single-use request leaves the address bar
    const mount = /** @type {HTMLElement | null} */ (dlg.querySelector('.bxa-accept'));
    if (mount) await showAccept(mount, request);
    return dlg; // no list under it: the window is this question
  }
  await load({ skipIfSame: hadCached });
  return dlg;
}
