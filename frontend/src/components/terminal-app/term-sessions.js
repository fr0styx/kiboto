/**
 * Terminal sessions that keep running after their tab closes (persistent terminals): the Terminal window's
 * Sessions list, its two settings, and the words for what the server says about a session (why it ended, a
 * screen closed for no typing). Every word here is written out in this module only, so they load as a part of
 * their own (tsess) with the Terminal window and nothing is added to the first load or the Terminal's own part.
 */
import { api } from '../../api.js';
import { html, raw } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { showActionToast, showDangerConfirm, showToast } from '../../toast.js';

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
  machine_restarted: () => t('tsess.r_machine_restarted', 'The NAS restarted.'),
};

/** Why a session ended, in words. */
export function reasonText(reason) {
  const fn = REASONS[String(reason || '')];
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

/** The Terminal settings' rows for keeping sessions (the switch, then the background limit while it is on). */
export function keepSettingsHtml(keep, limit) {
  const on = Boolean(keep);
  const current = BG_CHOICES.includes(Number(limit)) ? Number(limit) : 28800;
  const opts = BG_CHOICES.map(
    (secs) => html`<option value="${secs}" ${secs === current ? raw('selected') : raw('')}>${bgLabel(secs)}</option>`
  ).join('');
  return html`<div class="tm-panel-row">
      <button type="button" class="tm-btn${on ? ' is-primary' : ''}" data-tm-act="toggle-keep" aria-pressed="${on ? 'true' : 'false'}">
        ${on ? t('tsess.keep_on', 'Keep sessions running after I close the tab: On') : t('tsess.keep_off', 'Keep sessions running after I close the tab: Off')}
      </button>
      ${
        on
          ? html`<div class="tm-field-inline">
              <label for="tm-bg-select" class="tm-field-label">${t('tsess.bg_label', 'End background sessions after:')}</label>
              <select id="tm-bg-select" class="tm-select">${raw(opts)}</select>
            </div>`
          : raw('')
      }
    </div>
    <p class="tm-panel-sub">${t('tsess.keep_note', 'Sessions keep running on this NAS after you close the tab. Open them again from any device with your password.')}</p>`;
}

/** The toolbar's Sessions button, with the number of sessions running in the background. */
export function sessionsButtonHtml(background, open) {
  const n = Math.max(0, Number(background) || 0);
  return html`<button type="button" class="tm-btn is-ghost" data-tm-act="toggle-sessions" data-mobile-overflow="1" aria-pressed="${open ? 'true' : 'false'}" title="${t('tsess.sessions_tip', 'Terminal sessions running on this NAS')}">
    <span>${t('tsess.sessions', 'Sessions')}</span>
    ${n ? html`<span class="tm-count-badge" aria-hidden="true">${n}</span><span class="sr-only">${t('tsess.background_n', 'In the background: {n}', { n })}</span>` : raw('')}
  </button>`;
}

function statusText(row) {
  if (row.viewers > 0) return t('tsess.open_screens', 'Open on screens: {n}', { n: row.viewers });
  if (row.busy) return t('tsess.busy', 'Busy: {name}', { name: row.busy });
  if (row.background_left_s != null)
    return t('tsess.bg_left', 'In the background, ends in {time}', { time: durationText(row.background_left_s) });
  return t('tsess.background', 'In the background');
}

/**
 * The Sessions list: each running session with Open and End.
 * @param {{ sessions?: any[], loading?: boolean, error?: string }} state
 */
export function sessionsPanelHtml(state) {
  const rows = Array.isArray(state?.sessions) ? state.sessions : [];
  let body;
  if (state?.error) body = html`<p class="tm-panel-sub" role="alert">${state.error}</p>`;
  else if (state?.loading && !rows.length)
    body = html`<p class="tm-panel-sub">${t('tsess.loading', 'Loading sessions…')}</p>`;
  else if (!rows.length) body = html`<p class="tm-panel-sub">${t('tsess.none', 'No sessions are running.')}</p>`;
  else
    body = html`<ul class="tsess-list">${raw(
      rows
        .map(
          (row) => html`<li class="tsess-row">
            <span class="tsess-main">
              <span class="tsess-name">${row.name}</span>
              <span class="tsess-meta">${row.kind === 'host' ? t('tsess.where_host', 'This NAS') : row.app || row.name} · ${statusText(row)}</span>
            </span>
            <span class="tsess-acts">
              <button type="button" class="tm-btn" data-tm-act="sess-open" data-sid="${row.id}">${t('tsess.open', 'Open')}</button>
              <button type="button" class="tm-btn is-ghost" data-tm-act="sess-end" data-sid="${row.id}">${t('tsess.end', 'End')}</button>
            </span>
          </li>`
        )
        .join('')
    )}</ul>`;
  return html`<div class="tm-settings-wrap">
    <section class="tm-settings-card" aria-labelledby="tsess-title">
      <div class="tm-settings-head">
        <strong class="tm-panel-title" id="tsess-title">${t('tsess.panel_title', 'Running sessions')}</strong>
        <button type="button" class="tm-icon-btn" data-tm-act="toggle-sessions" title="${t('tsess.close', 'Close sessions')}" aria-label="${t('tsess.close', 'Close sessions')}">×</button>
      </div>
      ${body}
    </section>
  </div>`;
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
