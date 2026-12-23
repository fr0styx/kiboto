/**
 * Terminal sessions that keep running after their tab closes (persistent terminals): the Terminal window's
 * Sessions list, its two settings, and the words for what the server says about a session (why it ended, a
 * screen closed for no typing). Every word here is written out in this module only, so they load as a part of
 * their own (tsess) with the Terminal window and nothing is added to the first load or the Terminal's own part.
 */
import { api } from '../../api.js';
import { formatTime } from '../../format.js';
import { html, raw } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { attachSheetSwipe } from '../../mobile-sheet.js';
import { showActionToast, showDangerConfirm, showToast } from '../../toast.js';
import { uiField } from '../../ui/primitives.js';

await loadTexts('tsess');

/** The background limits an administrator can choose (seconds), as the server takes them. */
export const BG_CHOICES = [3600, 28800, 86400, 259200];

const REASONS = {
  exited: () => t('tsess.r_exited', 'The shell ended.'),
  ended_by_owner: () => t('tsess.r_ended_by_owner', 'Ended.'),
  ended_by_admin: () => t('tsess.r_ended_by_admin', 'Ended by another administrator.'),
  background_limit: () => t('tsess.r_background_limit', 'Ended after its time in the background.'),
  life_limit: () => t('tsess.r_life_limit', 'Ended after 7 days.'),
  keeping_off: () => t('tsess.r_keeping_off', 'Ended when keeping sessions was turned off.'),
  host_shell_off: () => t('tsess.r_host_shell_off', 'Ended when the host shell was turned off.'),
  owner_removed: () => t('tsess.r_owner_removed', 'Ended: the account is no longer an administrator.'),
  signed_out_everywhere: () => t('tsess.r_signed_out', 'Ended when you signed out everywhere.'),
  app_stopped: () => t('tsess.r_app_stopped', 'The app stopped.'),
  kiboto_restarted: () => t('tsess.r_kiboto_restarted', 'Kiboto restarted.'),
  machine_restarted: () => t('tsess.r_machine_restarted', 'This Kiboto restarted.'),
  ended_away: () => t('tsess.r_ended_away', 'The session ended while Kiboto was away.'),
};

/** Why a session ended, in words. */
export function reasonText(reason) {
  const key = String(reason || '');
  const fn = Object.hasOwn(REASONS, key) ? REASONS[key] : null;
  return fn ? fn() : t('tsess.r_other', 'The session ended.');
}

/** A length of time as "7 h 20 min" (hours and minutes), or "1 min" at least. */
export function durationText(seconds) {
  const total = Math.max(60, Math.round(Number(seconds) || 0));
  const h = Math.floor(total / 3600);
  const m = Math.round((total % 3600) / 60);
  const parts = [];
  if (h) parts.push(t('tsess.dur_h', '{value} h', { value: h }));
  if (m || !h) parts.push(t('tsess.dur_m', '{value} min', { value: m || 1 }));
  return parts.join(' ');
}

/** The label of a background limit choice. */
export function bgLabel(seconds) {
  const n = Number(seconds);
  if (n === 3600) return t('tsess.bg_1h', '1 hour');
  if (n === 86400) return t('tsess.bg_24h', '24 hours');
  if (n === 259200) return t('tsess.bg_3d', '3 days');
  return t('tsess.bg_8h', '8 hours');
}

/**
 * The line a terminal shows for a note the server sends about its session ('' when it shows none).
 * @param {{ type?: string, reason?: string, minutes?: number, in_s?: number }} frame
 */
export function frameLine(frame) {
  if (!frame || typeof frame !== 'object') return '';
  if (frame.type === 'idle')
    return t('tsess.idle_line', 'Closed after {min} minutes without typing. The session is still running.', {
      min: Number(frame.minutes) || 1,
    });
  if (frame.type === 'ending')
    return t('tsess.ending_line', 'This session reaches its 7-day limit and ends in {time}.', {
      time: durationText(frame.in_s),
    });
  if (frame.type === 'ended') return reasonText(frame.reason);
  return '';
}

/** A JSON note of a kept session (text frame), or null when the text is terminal output. */
export function parseFrame(data) {
  if (typeof data !== 'string' || data[0] !== '{') return null;
  try {
    const frame = JSON.parse(data);
    return frame && typeof frame === 'object' && typeof frame.type === 'string' ? frame : null;
  } catch {
    return null;
  }
}

/** The texts of the password dialog that turns keeping on. */
export function keepElevationTexts() {
  return {
    title: t('tsess.elev_title', 'Keep sessions running?'),
    body: t(
      'tsess.elev_body',
      'Enter your administrator password to let terminal sessions keep running after their tab closes.'
    ),
    allow: t('tsess.elev_allow', 'Turn on'),
  };
}

/**
 * A settings row with a switch: its name (and a line under it), the switch on the right. The switch is a button
 * that says on or off (role="switch"); a click does what `act` names, as the On/Off buttons did.
 */
export function switchRowHtml(id, label, act, on, note = '') {
  return html`<div class="tm-set-row">
    <span class="tm-set-text">
      <span class="tm-set-label" id="${id}">${label}</span>
      ${note ? html`<span class="tm-set-note">${note}</span>` : raw('')}
    </span>
    <button type="button" class="tm-switch" role="switch" aria-checked="${on ? 'true' : 'false'}" aria-labelledby="${id}" data-tm-act="${act}"><span class="tm-switch-knob" aria-hidden="true"></span></button>
  </div>`;
}

/** The Terminal settings' rows for keeping sessions (the switch, then the background limit while it is on). */
export function keepSettingsHtml(keep, limit) {
  const on = Boolean(keep);
  const current = BG_CHOICES.includes(Number(limit)) ? Number(limit) : 28800;
  const opts = BG_CHOICES.map(
    (secs) => html`<option value="${secs}" ${secs === current ? raw('selected') : raw('')}>${bgLabel(secs)}</option>`
  ).join('');
  return html`${raw(
    switchRowHtml(
      'tm-set-keep',
      t('tsess.keep_label', 'Keep sessions running after I close the tab'),
      'toggle-keep',
      on,
      t(
        'tsess.keep_note',
        'Sessions keep running on Kiboto after you close the tab. Open them again from any device with your password.'
      )
    )
  )}
    ${
      on
        ? html`<div class="tm-set-row">
            ${raw(
              uiField({
                id: 'tm-bg-select',
                label: t('tsess.bg_label', 'End background sessions after'),
                control: `<select id="tm-bg-select" class="tz-select-input tm-set-select">${opts}</select>`,
              })
            )}
          </div>`
        : raw('')
    }`;
}

/** The toolbar's Sessions button, with the number of sessions running in the background. */
export function sessionsButtonHtml(background, open) {
  const n = Math.max(0, Number(background) || 0);
  return html`<button type="button" class="tm-btn is-ghost" data-tm-act="toggle-sessions" data-mobile-overflow="1" aria-pressed="${open ? 'true' : 'false'}" title="${t('tsess.sessions_tip', 'Terminal sessions running on this Kiboto')}">
    <span>${t('tsess.sessions', 'Sessions')}</span>
    ${n ? html`<span class="tm-count-badge" aria-hidden="true">${n}</span><span class="sr-only">${t('tsess.background_n', 'In the background: {n}', { n })}</span>` : raw('')}
  </button>`;
}

/** Where a session runs: this NAS, or the app's name. */
function whereText(row) {
  if (row.kind === 'light') return t('tsess.where_light', 'Light machine {name}', { name: row.container_id || '' });
  return row.kind === 'host' ? t('tsess.where_host', 'This Kiboto') : row.app || row.name || '';
}

/** A time of day (hours and minutes) for a Unix time in seconds; '' when there is none. */
export function clockText(seconds) {
  const n = Number(seconds) || 0;
  if (n <= 0) return '';
  return formatTime(n * 1000, undefined, '');
}

/** "Also open on other screens: 1" for a tab whose session other screens show too ('' when only this one). */
export function screensText(viewers) {
  const others = Math.max(0, (Number(viewers) || 0) - 1);
  return others ? t('tsess.other_screens', 'Also open on other screens: {n}', { n: others }) : '';
}

/**
 * The text size that shows a session's columns on this screen: smaller while another screen of a wider size typed
 * last (8 px at least; past that the terminal scrolls sideways), the usual size otherwise.
 */
export function fitFontSize(base, ownCols, sessionCols, min = 8) {
  const size = Number(base) || 13;
  const own = Number(ownCols) || 0;
  const want = Number(sessionCols) || 0;
  if (!own || !want || want <= own) return size;
  return Math.max(min, Math.min(size, Math.floor((size * own) / want)));
}

function statusText(row) {
  if (row.viewers > 0) return t('tsess.open_screens', 'Open on screens: {n}', { n: row.viewers });
  if (row.busy) return t('tsess.busy', 'Busy: {name}', { name: row.busy });
  if (row.background_left_s != null)
    return t('tsess.bg_left', 'In the background, ends in {time}', { time: durationText(row.background_left_s) });
  return t('tsess.background', 'In the background');
}

function renameFormHtml(row) {
  return html`<form class="tsess-rename" data-sid="${row.id}">
    <label class="sr-only" for="tsess-rename-input">${t('tsess.rename_label', 'Session name')}</label>
    <input type="text" id="tsess-rename-input" class="tm-input" maxlength="40" value="${row.name}" autocomplete="off" />
    <button type="submit" class="tm-btn is-primary">${t('tsess.save', 'Save')}</button>
    <button type="button" class="tm-btn is-ghost" data-tm-act="sess-rename-cancel">${t('tsess.cancel', 'Cancel')}</button>
  </form>`;
}

function runningRowHtml(row, renaming) {
  return html`<li class="tsess-row">
    ${
      renaming === row.id
        ? renameFormHtml(row)
        : html`<span class="tsess-main">
            <span class="tsess-name">${row.name}</span>
            <span class="tsess-meta">${whereText(row)} · ${statusText(row)}</span>
          </span>
          <span class="tsess-acts">
            <button type="button" class="tm-btn" data-tm-act="sess-open" data-sid="${row.id}">${t('tsess.open', 'Open')}</button>
            <button type="button" class="tm-btn is-ghost" data-tm-act="sess-rename" data-sid="${row.id}" aria-label="${t('tsess.rename_aria', 'Rename {name}', { name: row.name })}">${t('tsess.rename', 'Rename')}</button>
            <button type="button" class="tm-btn is-ghost" data-tm-act="sess-end" data-sid="${row.id}" aria-label="${t('tsess.end_aria', 'End {name}', { name: row.name })}">${t('tsess.end', 'End')}</button>
          </span>`
    }
  </li>`;
}

function endedReason(row) {
  if (row.reason === 'ended_by_admin' && row.by) return t('tsess.ended_by', 'Ended by {name}.', { name: row.by });
  return reasonText(row.reason);
}

function endedHtml(rows) {
  if (!rows.length) return raw('');
  return html`<h3 class="tsess-sub">${t('tsess.ended_title', 'Ended in the last day')}</h3>
    <ul class="tsess-list is-ended">${rows.map(
      (row) => html`<li class="tsess-row">
        <span class="tsess-main">
          <span class="tsess-name">${row.name}</span>
          <span class="tsess-meta">${whereText(row)} · ${endedReason(row)}${row.ended_at ? html` · ${clockText(row.ended_at)}` : ''}</span>
        </span>
      </li>`
    )}</ul>`;
}

function othersHtml(rows, open) {
  if (!rows.length) return raw('');
  return html`<details class="tsess-others" data-tsess-others ${open ? raw('open') : raw('')}>
    <summary class="tsess-sub">${t('tsess.others_title', 'Other administrators: {n}', { n: rows.length })}</summary>
    <p class="tm-panel-sub">${t('tsess.others_note', 'You can end their sessions, never open them.')}</p>
    <ul class="tsess-list">${rows.map(
      (row) => html`<li class="tsess-row">
        <span class="tsess-main">
          <span class="tsess-name">${row.owner}</span>
          <span class="tsess-meta">${row.kind === 'host' ? t('tsess.where_host', 'This Kiboto') : row.kind === 'light' ? t('tsess.where_light_any', 'A light machine') : t('tsess.where_app', 'An app')} · ${t('tsess.started_at', 'Started {time}', { time: clockText(row.started_at) })}${row.viewers ? html` · ${t('tsess.open_screens', 'Open on screens: {n}', { n: row.viewers })}` : ''}</span>
        </span>
        <span class="tsess-acts">
          <button type="button" class="tm-btn is-ghost" data-tm-act="sess-end-other" data-sid="${row.id}" data-owner="${row.owner}" aria-label="${t('tsess.end_other_aria', 'End the session of {owner}', { owner: row.owner })}">${t('tsess.end', 'End')}</button>
        </span>
      </li>`
    )}</ul>
  </details>`;
}

/**
 * The Sessions list: each running session with Open, Rename and End, what ended in the last day and why, and other
 * administrators' sessions folded away with End only. On a phone it is a sheet from the bottom.
 * @param {{ sessions?: any[], ended?: any[], others?: any[], loading?: boolean, error?: string, renaming?: string, othersOpen?: boolean, sheet?: boolean }} state
 */
export function sessionsPanelHtml(state) {
  const rows = Array.isArray(state?.sessions) ? state.sessions : [];
  const ended = Array.isArray(state?.ended) ? state.ended : [];
  const others = Array.isArray(state?.others) ? state.others : [];
  let body;
  if (state?.error) body = html`<p class="tm-panel-sub" role="alert">${state.error}</p>`;
  else if (state?.loading && !rows.length)
    body = html`<p class="tm-panel-sub">${t('tsess.loading', 'Loading sessions…')}</p>`;
  else if (!rows.length) body = html`<p class="tm-panel-sub">${t('tsess.none', 'No sessions are running.')}</p>`;
  else body = html`<ul class="tsess-list">${rows.map((row) => runningRowHtml(row, state?.renaming || ''))}</ul>`;
  const sheet = Boolean(state?.sheet);
  return html`<div class="tm-settings-wrap${sheet ? ' tsess-sheet-wrap' : ''}">
    ${sheet ? html`<div class="tsess-backdrop" data-tm-act="toggle-sessions" aria-hidden="true"></div>` : ''}
    <section class="tm-settings-card${sheet ? ' tsess-sheet' : ''}" aria-labelledby="tsess-title" tabindex="-1">
      ${sheet ? html`<span class="tsess-grip" aria-hidden="true"></span>` : ''}
      <div class="tm-settings-head">
        <strong class="tm-panel-title" id="tsess-title">${t('tsess.panel_title', 'Running sessions')}</strong>
        <button type="button" class="tm-icon-btn" data-tm-act="toggle-sessions" title="${t('tsess.close', 'Close sessions')}" aria-label="${t('tsess.close', 'Close sessions')}">×</button>
      </div>
      ${body}
      ${endedHtml(ended)}
      ${othersHtml(others, Boolean(state?.othersOpen))}
    </section>
  </div>`;
}

/** On a phone: the list's sheet closes with a downward swipe. Returns what undoes it. */
export function wireSessionsSheet(slot, onClose) {
  const card = slot?.querySelector?.('.tsess-sheet');
  if (!(card instanceof HTMLElement)) return () => {};
  card.focus({ preventScroll: true });
  return attachSheetSwipe(card, onClose, { backdrop: slot.querySelector('.tsess-backdrop') });
}

/** The sessions running in the background, for the Terminal's empty screen: Open each, before a new shell. */
export function emptySessionsHtml(rows) {
  if (!rows.length) return raw('');
  return html`<div class="tsess-empty">
    <h4 class="tsess-sub">${t('tsess.empty_title', 'Still running in the background')}</h4>
    <ul class="tsess-list is-kept">${rows.map(
      (row) => html`<li class="tsess-row">
        <span class="tsess-main">
          <span class="tsess-name" title="${row.name}">${row.name}</span>
          <span class="tsess-meta">${whereText(row)} · ${statusText(row)}</span>
        </span>
        <span class="tsess-acts">
          <button type="button" class="tm-btn" data-tm-act="sess-open" data-sid="${row.id}" aria-label="${t('tsess.open_aria', 'Open {name}', { name: row.name })}">${t('tsess.open', 'Open')}</button>
        </span>
      </li>`
    )}</ul>
  </div>`;
}

/** Renames a session; the new row, or null after saying why not. */
export async function renameSession(sid, name) {
  try {
    return await api.patch(`/api/terminal/sessions/${encodeURIComponent(sid)}`, { name });
  } catch (err) {
    showToast((err && err.message) || t('tsess.rename_failed', 'Could not rename the session.'), 'error');
    return null;
  }
}

/** Before ending another administrator's session. */
export function confirmEndOther(owner, onConfirm) {
  showDangerConfirm(
    t('tsess.end_other_title', 'End this session?'),
    t('tsess.end_other_body', 'It belongs to {owner}. Whatever runs in it stops now.', { owner }),
    onConfirm,
    undefined,
    { okText: t('tsess.end', 'End') }
  );
}

/** Before the host shell is turned off while host sessions run: they end, so ask first. */
export function confirmHostOff(count, onConfirm) {
  showDangerConfirm(
    t('tsess.host_off_title', 'Turn the host shell off?'),
    t('tsess.host_off_body', 'Host sessions that keep running end now: {n}', { n: count }),
    onConfirm,
    undefined,
    { okText: t('tsess.off_confirm', 'End them') }
  );
}

/** The "End session" button for a tab that shows a kept session. */
export function endTabButtonHtml() {
  return html`<button type="button" class="tm-btn is-ghost" data-tm-act="sess-end-tab" data-mobile-overflow="1" title="${t('tsess.end_tab_tip', 'End this session: the shell stops')}">${t('tsess.end_session', 'End session')}</button>`;
}

/** The administrator's sessions ({sessions, ended, others}), or throws with a message to show. */
export async function fetchSessions() {
  try {
    return await api.get('/api/terminal/sessions');
  } catch (err) {
    throw new Error((err && err.message) || t('tsess.load_failed', 'Could not load the sessions.'), { cause: err });
  }
}

/** Ends a session; says so, or why not. */
export async function endSession(sid) {
  try {
    await api.delete(`/api/terminal/sessions/${encodeURIComponent(sid)}`);
    showToast(t('tsess.ended_toast', 'Session ended'), 'success');
    return true;
  } catch (err) {
    showToast((err && err.message) || t('tsess.end_failed', 'Could not end the session.'), 'error');
    return false;
  }
}

/** After a kept session's tab closed: it runs on; the toast says where to find it and offers to end it. */
export function stillRunningToast(onEnd) {
  showActionToast(
    t('tsess.still_running', 'Still running. Find it under Sessions.'),
    t('tsess.end_it', 'End it'),
    onEnd
  );
}

/** Before keeping is turned off while sessions run: they all end, so ask first. */
export function confirmKeepingOff(count, onConfirm) {
  showDangerConfirm(
    t('tsess.off_title', 'Stop keeping sessions?'),
    t('tsess.off_body', 'Running sessions end now: {n}', { n: count }),
    onConfirm,
    undefined,
    { okText: t('tsess.off_confirm', 'End them') }
  );
}
