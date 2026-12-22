/**
 * This NAS joins its own remote access server (Headscale, batch H3): the last step of the setup
 * window, a "This NAS (its own server)" choice in Use from anywhere, and the one-tap way back to the
 * Tailscale sign-in that joining keeps. Before switching it lists what stops while the NAS is on its
 * own server (Tailscale's own services, read live). Administrators who may change settings only.
 * Its words are a part of their own (locale-parts.mjs "hsjoin"); it imports no module of the
 * windows that use it.
 */
import { api } from '../api.js';
import { html } from '../html.js';
import { loadTexts, t } from '../i18n.js';
import { showToast } from '../toast.js';
import '../styles/headscale-lazy.css'; // its list and warning line (lookfix-8)

await loadTexts('hsjoin');

const DLG_ID = 'hs-join-dialog';
// Joining can make Tailscale's container again and waits for it to sign in.
const JOIN_TIMEOUT_MS = 90000;

/** Whether this account may switch the NAS (the server's rule for system:config). */
export function mayChange(user = /** @type {any} */ (globalThis).kibotoUser) {
  const scopes = (user && user.scopes) || [];
  return !user || ['*', 'system:*', 'system:config'].some((s) => scopes.includes(s));
}

/** The setup window's step name for this step. */
export function joinStepName() {
  return t('hsjn.step', 'This NAS');
}

/** What stops while the NAS is on its own server, one line per service. */
export function stopWords(id) {
  return (
    {
      share_links: t('hsjn.stop_links', 'Share links from anywhere (Funnel)'),
      family_portal: t('hsjn.stop_portal', 'The family portal'),
      public_apps: t('hsjn.stop_apps', 'Apps from anywhere (Funnel)'),
      invites: t('hsjn.stop_invites', 'Tailscale share invites'),
      tsnet_https: t('hsjn.stop_https', 'The https://….ts.net addresses'),
    }[id] || id
  );
}

/** "Go back to Tailscale", or to the other server the NAS was on. */
export function backWords(back) {
  if (back && back.login_server)
    return t('hsjn.back_to', 'Go back to {server}', { server: back.login_server.replace(/^https:\/\//, '') });
  return t('hsjn.back', 'Go back to Tailscale');
}

function stopsHtml(stops) {
  if (!stops || !stops.length) return '';
  return html`<p class="hs-text">${t('hsjn.stops_intro', 'While this NAS is on its own server, these Tailscale services stop:')}</p>
    <ul class="hs-stops" data-hsj-stops>
      ${stops.map(
        (s) =>
          html`<li data-hsj-stop="${s.id}">
            <span>${stopWords(s.id)}</span>
            ${s.in_use ? html`<span class="kb-tag kb-tag--warn">${t('hsjn.in_use', 'In use now')}</span>` : ''}
          </li>`
      )}
    </ul>
    <p class="hs-text">
      ${t(
        'hsjn.stops_devices',
        'Phones and laptops still on your Tailscale account can’t reach this NAS until they join this server too.'
      )}
      ${t('hsjn.kept', 'Your Tailscale sign-in is kept: going back takes one tap.')}
    </p>`;
}

/** The step's body for GET /api/network/headscale/join. */
export function joinHtml(st) {
  if (!st || st.server !== 'running')
    return html`<p class="dr-intro">${t('hsjn.server_first', 'Start the server first (the step before).')}</p>`;
  if (st.joined)
    return html`<p>
        <span class="kb-tag kb-tag--ok">${t('hsjn.joined', 'This NAS is on its own server’s private network.')}</span>
      </p>
      ${
        st.back
          ? html`<div class="kb-row remote-actions">
              <button type="button" class="btn-pill-toggle is-small" data-hsj="back">${backWords(st.back)}</button>
            </div>`
          : ''
      }`;
  if (st.tailscale === 'host')
    return html`<p class="dr-intro">
        ${t(
          'hsjn.by_hand',
          'Tailscale on this NAS is the system’s own program, which Kiboto leaves alone. Sign it in to this server with:'
        )}
      </p>
      <p><code data-hsj-command>${st.command}</code></p>`;
  const otherContainer = st.tailscale === 'container' && !st.kiboto_made && !st.loopback;
  return html`<p class="dr-intro">
      ${t(
        'hsjn.intro',
        'This NAS joins its own private network as a device of its own, not as anyone’s account. It reaches the server on this machine, whatever your router does.'
      )}
    </p>
    ${st.tailscale === 'none' ? html`<p class="hs-text">${t('hsjn.install', 'Kiboto puts Tailscale on this NAS first, in a container of its own.')}</p>` : ''}
    ${
      otherContainer
        ? html`<p class="hs-warn-line">
            <span aria-hidden="true">⚠</span>
            ${t(
              'hsjn.other_container',
              'Tailscale’s container here wasn’t made by Kiboto, so this NAS reaches its server through your router: the router must forward to itself (NAT loopback).'
            )}
          </p>`
        : ''
    }
    ${stopsHtml(st.stops)}
    <p class="hs-warn-line" data-hsj-home>
      <span aria-hidden="true">⚠</span>
      ${t('hsjn.from_home', 'Do this from home: switching cuts connections that come through a private network.')}
    </p>
    <div class="kb-row remote-actions">
      <button type="button" class="btn-pill-toggle is-small is-primary" data-hsj="join">
        ${t('hsjn.join', 'Put this NAS on its own server')}
      </button>
    </div>`;
}

/** The two actions; each answers with the new state. */
export async function runJoin(action) {
  if (action === 'back') return api.post('/api/network/headscale/back', {});
  const { withElevationPassword } = await import('./elevation-password.js');
  // Kiboto OS: Tailscale's container gets the host's network only with an admin's password
  return withElevationPassword((extra) =>
    api.post('/api/network/headscale/join', { ...extra }, { timeout: JOIN_TIMEOUT_MS })
  );
}

/** Handles [data-hsj] buttons inside `root`; `done(state)` after each. */
export function bindJoin(root, done) {
  root.addEventListener('click', async (e) => {
    const b = e.target instanceof Element ? e.target.closest('[data-hsj]') : null;
    if (!b || b.hasAttribute('disabled')) return;
    b.setAttribute('disabled', '');
    try {
      const st = await runJoin(/** @type {HTMLElement} */ (b).dataset.hsj || '');
      showToast(
        st.joined
          ? t('hsjn.done_join', 'This NAS is on its own server.')
          : t('hsjn.done_back', 'This NAS is back on Tailscale.'),
        'success'
      );
      await done(st);
    } catch (err) {
      b.removeAttribute('disabled');
      if (/** @type {any} */ (err)?.error === 'cancelled') return;
      showToast(/** @type {Error} */ (err).message || String(err), 'error');
    }
  });
}

/** The join step in a window of its own (from Use from anywhere); `after(state)` once it changed.
 *  @param {(st: any) => any} [after] */
export async function openJoinDialog(after = (_st) => {}) {
  document.getElementById(DLG_ID)?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = DLG_ID;
  dlg.className = 'drive-guide hs-dialog';
  dlg.setAttribute('aria-labelledby', 'hsj-dlg-title');
  const draw = (st) => {
    dlg.innerHTML = html`<h2 id="hsj-dlg-title" class="drive-guide-title">${t('hsjn.title', 'This NAS on its own server')}</h2>
      <div class="hs-body" data-hsj-body>${joinHtml(st)}</div>
      <div class="drive-guide-actions">
        <button type="button" class="btn-pill-toggle" data-hsj-close>${t('hsjn.close', 'Close')}</button>
      </div>`;
  };
  dlg.addEventListener('click', (e) => {
    if (e.target instanceof Element && e.target.closest('[data-hsj-close]')) {
      dlg.close?.();
      dlg.remove();
    }
  });
  bindJoin(dlg, async (st) => {
    draw(st);
    await after(st);
  });
  draw(null);
  document.body.append(dlg);
  if (typeof dlg.showModal === 'function') dlg.showModal();
  try {
    draw(await api.get('/api/network/headscale/join'));
  } catch (err) {
    showToast(/** @type {Error} */ (err).message || String(err), 'error');
  }
  return dlg;
}

/** Use from anywhere, for someone who may change settings, while the own server runs: the choice
 *  "This NAS's own server" in the connect form, and in the connected card the switch to it or the
 *  way back. `redraw()` draws the card again after a change. */
export async function decorateRemoteCard(card, status, redraw = async () => {}) {
  if (!card || !mayChange()) return false;
  const st = await api.get('/api/network/headscale/join').catch(() => null);
  if (!st || st.server !== 'running') return false;
  const after = async () => redraw();
  const form = card.querySelector('[data-remote-form]');
  const fieldset = form?.querySelector('fieldset');
  if (form && fieldset && !fieldset.querySelector('[value="kiboto"]')) {
    const label = document.createElement('label');
    label.className = 'remote-choice';
    label.innerHTML = html`<input type="radio" name="remote-kind" value="kiboto" />
      ${t('hsjn.choice', 'This NAS’s own server (no account anywhere)')}`;
    fieldset.append(label);
    // before remote-access.js's own submit: the own server is joined through its window (the card
    // stays while its form is drawn again, so it listens once and looks at the form of the moment)
    if (card.dataset.hsjSubmit) return true;
    card.dataset.hsjSubmit = '1';
    card.addEventListener(
      'submit',
      (e) => {
        const chosen = /** @type {HTMLInputElement | null} */ (
          card.querySelector('[data-remote-form] [value="kiboto"]')
        );
        if (!chosen?.checked) return;
        e.preventDefault();
        e.stopPropagation();
        openJoinDialog(after);
      },
      true
    );
    return true;
  }
  if (status?.state !== 'Running') return false;
  const actions = card.querySelector('.away-change .remote-actions');
  if (status.own) {
    const head = card.querySelector('.away-how-text strong');
    if (head) head.textContent = t('hsjn.on_own', 'Connected to this NAS’s own server');
  }
  if (!actions || actions.querySelector('[data-hsj], [data-hsj-open]')) return true;
  const b = document.createElement('button');
  b.type = 'button';
  b.className = 'btn-pill-toggle is-small';
  if (status.own && st.back) {
    b.dataset.hsj = 'back';
    b.textContent = backWords(st.back);
    bindJoin(actions, after);
  } else if (!status.own) {
    b.dataset.hsjOpen = '';
    b.textContent = t('hsjn.switch', 'Switch to this NAS’s own server…');
    b.addEventListener('click', () => openJoinDialog(after));
  } else return true;
  actions.append(b);
  return true;
}
