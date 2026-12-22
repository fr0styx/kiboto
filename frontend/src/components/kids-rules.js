/**
 * Kids' rules in one place (NUX-18): for each kid and guest account, when they may sign in and
 * whether their devices are filtered, plus whether kids may ask Kib or use AI search, and for each kid
 * whether Kiboto's own music server leaves out songs tagged explicit (off until turned on). Each
 * rule is still stored where it was (the person, the family filter, AI access); this page shows
 * them together and changes them from here.
 *
 * Drawn as the settings boards draw a page (kidsrules-1, the SettingsKidsRules board): the page's head
 * is in the Settings markup; here a card of rows, one per kid or guest (their initial, name and role,
 * "May sign in" and "Their devices", the Hide explicit songs switch, Change hours and Filter devices at
 * the end), then a card with a row per role and its Ask Kib and AI search switches.
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { html, raw } from '../html.js';
import { showToast } from '../toast.js';
import { dayNames } from './signin-hours.js';
import { formatRole } from './role-names.js';
import '../styles/kids-rules-lazy.css';

export const KID_ROLES = ['kid', 'guest'];

/** "Mon–Fri 07:00–20:00", two rows joined ("Mon–Fri 07:00–20:00 · Sat–Sun 09:00–21:00"), or "Any time". */
export function hoursText(hours, names = dayNames()) {
  if (hours && Array.isArray(hours.rows)) return hours.rows.map((r) => hoursText(r, names)).join(' · ');
  if (!hours || !Array.isArray(hours.days)) return t('kids.any_time', 'Any time');
  const days = [...hours.days].sort((a, b) => a - b);
  let when;
  if (days.length === 7) when = t('kids.every_day', 'Every day');
  else if (days.length > 2 && days[days.length - 1] - days[0] === days.length - 1)
    when = `${names[days[0]]}–${names[days[days.length - 1]]}`;
  else when = days.map((d) => names[d]).join(', ');
  return `${when} ${hours.start}–${hours.end}`;
}

const roleName = (roleId) => formatRole(roleId);

/** The person's initial in a circle; users.js hands in session.js's avatarHtml, which shows a picture too. */
export function initialHtml(u, cls) {
  const first = String(u?.display_name || u?.username || '').match(/[\p{L}\p{N}]/u);
  return String(
    html`<span class="${cls} kb-avatar" aria-hidden="true">${(first ? first[0] : '?').toUpperCase()}</span>`
  );
}

/** A labelled switch at a row's end: the words, then the switch. */
function aiSwitch(feature, role, on, label) {
  return html`<label class="kr-sw"><span>${label}</span><input type="checkbox" role="switch" class="sth-switch" data-kids-ai="${feature}" data-role="${role}" ${on ? 'checked' : ''}></label>`;
}

/** Kib's card: a row per kid role with its Ask Kib and AI search switches; null when AI access isn't the viewer's to change. */
export function aiSwitchesHtml(access) {
  const roles = (access?.roles || [])
    .filter((r) => KID_ROLES.includes(r.id))
    .sort((a, b) => KID_ROLES.indexOf(a.id) - KID_ROLES.indexOf(b.id)); // Kid, then Guest
  if (!roles.length) return null;
  return html`<h3 class="sth-h" id="kr-kib-h">${t('kids.ai', 'Kib, the AI helper')}</h3>
    <div class="sth-box kr-card" role="group" aria-labelledby="kr-kib-h">
    ${roles.map(
      (
        r
      ) => html`<div class="kr-row kr-kib" role="group" aria-label="${roleName(r.id)}"><strong class="kr-name kr-grow">${roleName(r.id)}</strong>
        ${aiSwitch('roles', r.id, r.on, t('ai.access_ask', 'Ask Kib'))}
        ${aiSwitch('search_roles', r.id, r.search !== false, t('ai.access_search', 'AI search'))}</div>`
    )}</div>`;
}

function filterText(people, username) {
  const saved = (people || {})[username];
  const n = saved?.devices?.length || 0;
  return n
    ? t('ff.filtered', '{n, plural, one {# device filtered} other {# devices filtered}}', { n })
    : t('ff.not_filtered', 'Not filtered');
}

/** A kid's "Hide explicit songs" switch (Kiboto's own music server); a guest hears no music there. */
function musicCell(u, hidden) {
  if (u.role_id !== 'kid') return html`<span class="kr-music"></span>`;
  const name = u.display_name || u.username;
  const on = hidden.includes(String(u.id));
  return html`<label class="kr-music"><input type="checkbox" role="switch" class="sth-switch" data-kids-explicit="${u.id}" aria-label="${t('kids.hide_explicit_for', '{name}: hide explicit songs', { name })}" ${on ? 'checked' : ''}>
    <span class="kr-text"><strong class="kr-name">${t('kids.hide_explicit', 'Hide explicit songs')}</strong><span class="sth-muted">${t('kidsr.music_where', 'Library, search and phone players')}</span></span></label>`;
}

/** A label over its value: "May sign in / Mon–Fri 07:00–20:00". */
const pair = (label, value, cls) =>
  html`<span class="kr-pair ${cls}"><span class="sth-muted">${label}</span><span class="kr-v">${value}</span></span>`;

function kidRow(u, filter, hidden, avatar) {
  return html`<div class="kr-row kr-kid" role="listitem" data-kid="${u.id}">
    <span class="kr-who">${raw(avatar(u, 'person-avatar kr-av'))}<span class="kr-text"><strong class="kr-name">${u.display_name || u.username}</strong><span class="sth-muted">${roleName(u.role_id)}</span></span></span>
    ${pair(t('kids.col_hours', 'May sign in'), hoursText(u.signin_hours), 'kr-hours')}
    ${pair(t('kids.col_devices', 'Their devices'), filter ? filterText(filter.people, u.username) : '—', 'kr-devices')}
    ${hidden ? musicCell(u, hidden) : ''}
    <span class="kr-acts"><button type="button" class="btn-pill-toggle is-small" data-kids-edit="${u.id}">${t('kids.change_hours', 'Change hours')}</button>
      ${filter ? html`<button type="button" class="btn-pill-toggle is-small" data-kids-filter>${t('kids.change_devices', 'Filter devices')}</button>` : ''}</span></div>`;
}

/**
 * The page's cards: the accounts, then Kib's switches. `filter` is null without AdGuard access,
 * `music` (GET /api/music/own/kids) null without the right to change people, `access` (GET
 * /api/ai/access) null without the right to manage Kib. `avatar(user, cls)` draws the person's circle.
 */
export function kidsRulesHtml(users, access, filter, music = null, avatar = initialHtml) {
  const kids = (users || []).filter((u) => KID_ROLES.includes(u.role_id));
  const hidden = Array.isArray(music?.hide_explicit) ? music.hide_explicit.map(String) : null;
  const rows = kids.length
    ? html`<div class="sth-box kr-card" role="list" aria-labelledby="kr-people-h">${kids.map((u) => kidRow(u, filter, hidden, avatar))}</div>
      ${hidden && kids.some((u) => u.role_id === 'kid') ? html`<p class="sth-muted kr-note">${t('kidsr.music_off', 'Hide explicit songs is off for each kid until an adult turns it on.')}</p>` : ''}`
    : html`<div class="sth-box kr-card"><p class="sth-empty">${t('kids.none', 'No kid or guest accounts yet. Add a person with the Kid role to set their rules here.')}</p></div>`;
  const kib = aiSwitchesHtml(access);
  return html`<div class="kr-part"><h3 class="sth-h" id="kr-people-h">${t('kidsr.people', 'Kids and guests')}</h3>${rows}</div>
    ${kib ? html`<div class="kr-part">${kib}</div>` : ''}`;
}

/**
 * Fills the mount for these accounts. onEdit(userId) opens the person's dialog (sign-in hours); avatar
 * draws a person's picture or initial.
 * @param {HTMLElement | null} mount
 * @param {Array<Record<string, any>>} users
 * @param {{ onEdit?: (id: string) => void, avatar?: (user: any, cls: string) => string }} [opts]
 */
export async function renderKidsRules(mount, users, { onEdit, avatar = initialHtml } = {}) {
  if (!mount) return;
  const [access, filter, music] = await Promise.all([
    api.get('/api/ai/access').catch(() => null),
    api.get('/api/family-filter').catch(() => null),
    api.get('/api/music/own/kids').catch(() => null),
  ]);
  mount.innerHTML = String(kidsRulesHtml(users, access, filter, music, avatar));
  mount.onchange = (e) => {
    const box = /** @type {HTMLInputElement} */ (e.target);
    if (box.dataset?.kidsExplicit) saveExplicit(box);
    else if (box.dataset?.kidsAi) saveAi(box);
  };
  mount.onclick = (e) => {
    const b = /** @type {HTMLElement} */ (e.target).closest('button');
    if (!b) return;
    if (b.dataset.kidsEdit && onEdit) onEdit(b.dataset.kidsEdit);
    else if ('kidsFilter' in b.dataset)
      /** @type {any} */ (window).openContainersManager?.({ view: 'family', part: 'filter' }); // the filter lives in Apps (SET-19)
  };
  // the page head's "Settings › People" (in the Settings markup): the Overview, and People's first page
  mount
    .closest('.set-part')
    ?.querySelectorAll('[data-kids-open]')
    .forEach((link) => {
      /** @type {HTMLElement} */ (link).onclick = () =>
        /** @type {any} */ (window).openManagementSection?.(link.getAttribute('data-kids-open'));
    });
}

/** Saves a switch; it goes back, with a toast saying why, when it could not be saved. */
async function saveSwitch(box, put) {
  box.disabled = true;
  try {
    await put();
  } catch (err) {
    box.checked = !box.checked;
    showToast(t('voff.err_other', 'Could not do that: {error}', { error: err?.message || '' }), 'error');
  } finally {
    box.disabled = false;
  }
}

/** Saves a kid's Hide explicit songs. */
export function saveExplicit(box) {
  return saveSwitch(box, () =>
    api.put(`/api/music/own/kids/${encodeURIComponent(box.dataset.kidsExplicit || '')}`, {
      hide_explicit: box.checked,
    })
  );
}

/** Saves whether a kid role may ask Kib (roles) or use AI search (search_roles), as Kib's settings do. */
export function saveAi(box) {
  return saveSwitch(box, () =>
    api.put('/api/ai/access', { [box.dataset.kidsAi || 'roles']: { [box.dataset.role || '']: box.checked } })
  );
}
