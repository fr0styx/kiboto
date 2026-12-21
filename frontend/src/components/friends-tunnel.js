/**
 * Friends' Kiboto across two owners' Headscale servers (ADR 0028, F3), inside the Friends' Kiboto card:
 * the way a new invite reaches this box (from another network through this NAS's own remote access
 * server, or the same tailnet), why this box cannot host a friend on another network, and the health
 * of each friend reached that way: its node on this NAS's server, or the tunnel to their network, with
 * Restart. Its words are a part of their own (locale-parts.mjs "fedtun").
 */
import { api } from '../api.js';
import { formatDateTime } from '../format.js';
import { html } from '../html.js';
import { loadTexts, t } from '../i18n.js';
import { showToast } from '../toast.js';

await loadTexts('fedtun');

const BASE = '/api/federation';

/** Why this box cannot host a friend on another network, in words. */
export function whyText(why) {
  if (why === 'server_down') return t('fedtun.why_down', "This NAS's own remote access server is not running.");
  if (why === 'not_joined')
    return t('fedtun.why_not_joined', 'This NAS has not joined its own remote access server yet.');
  return t(
    'fedtun.why_no_server',
    "To invite a friend on another network, turn on this NAS's own remote access server. Or take their invite, if they run one."
  );
}

/** The invite's way: a choice where this box can host, a reason where it cannot. */
export function wayHtml(tun) {
  const host = tun?.host;
  if (!host) return '';
  if (!host.can) return html`<div class="nsv-xs-muted" data-fedtun-why>${whyText(host.why)}</div>`;
  return html`<label class="nsv-xs-muted" for="fedtun-way">${t('fedtun.way', "How does your friend's box reach this one?")}</label>
    <select id="fedtun-way" class="tz-select-input">
      <option value="headscale" selected>${t('fedtun.way_headscale', "From another network, through this NAS's own server")}</option>
      <option value="tailnet">${t('fedtun.way_tailnet', 'On the same tailnet')}</option>
    </select>`;
}

/** One line on a friend reached through Headscale: its node here, or the tunnel to their network. */
export function healthLine(f) {
  const name = f.name;
  if (f.role === 'host') {
    if (!f.node) return t('fedtun.node_none', "{name}: its box has not joined this NAS's server.", { name });
    if (f.online) return t('fedtun.node_online', "{name}: online on this NAS's server.", { name });
    if (f.last_seen)
      return t('fedtun.node_seen', "{name}: offline on this NAS's server, last seen {when}.", {
        name,
        when: formatDateTime(f.last_seen * 1000),
      });
    return t('fedtun.node_offline', "{name}: offline on this NAS's server.", { name });
  }
  if (f.tunnel === 'up')
    return f.online
      ? t('fedtun.up_online', '{name}: the tunnel is up and their box is online.', { name })
      : t('fedtun.up_offline', '{name}: the tunnel is up, their box is offline.', { name });
  if (f.tunnel === 'starting') return t('fedtun.starting', '{name}: the tunnel is starting.', { name });
  if (f.tunnel === 'signed_out')
    return t('fedtun.signed_out', '{name}: their server signed the tunnel out. Ask them for a new invite.', { name });
  if (f.tunnel === 'stopped') return t('fedtun.stopped', '{name}: the tunnel is stopped.', { name });
  return t('fedtun.missing', '{name}: the tunnel is gone. Unpair and pair again with a new invite.', { name });
}

/** The health of friends on another network; '' when there are none. */
export function healthHtml(tun) {
  const friends = tun?.friends || [];
  if (!friends.length) return '';
  return html`<div class="nsv-col-box" data-fedtun-health>
    <div class="nsv-fs13-bold-strong">${t('fedtun.title', 'Friends on another network')}</div>
    ${friends.map(
      (f) => html`<div class="nsv-row-3" data-fedtun-friend="${f.id}">
        <span class="nsv-xs-muted-2">${healthLine(f)}</span>
        ${
          f.role === 'guest' && f.tunnel !== 'missing'
            ? html`<button type="button" class="btn-pill-toggle is-small" data-fedtun-restart="${f.id}">${t('fedtun.restart', 'Restart the tunnel')}</button>`
            : ''
        }
      </div>`
    )}
  </div>`;
}

/** The way picked for a new invite: '' where there is no choice (the server picks). */
export function inviteWay(mount) {
  return /** @type {HTMLSelectElement | null} */ (mount.querySelector('#fedtun-way'))?.value || '';
}

/** Draws the way and the health into the card's #friends-tunnel, and wires Restart. */
export async function renderTunnels(mount, fail = (_e) => {}) {
  const box = /** @type {HTMLElement | null} */ (mount.querySelector('#friends-tunnel'));
  if (!box) return null;
  let tun;
  try {
    tun = await api.get(`${BASE}/tunnels`);
  } catch {
    box.hidden = true;
    return null;
  }
  box.innerHTML = html`${wayHtml(tun)}${healthHtml(tun)}`;
  box.hidden = !box.innerHTML.trim();
  box.querySelectorAll('[data-fedtun-restart]').forEach((b) =>
    b.addEventListener('click', async () => {
      try {
        await api.post(`${BASE}/friends/${/** @type {HTMLElement} */ (b).dataset.fedtunRestart}/tunnel/restart`, {});
        showToast(t('fedtun.restarted', 'The tunnel was started again.'), 'success');
        await renderTunnels(mount, fail);
      } catch (e) {
        fail(e);
      }
    })
  );
  return tun;
}
