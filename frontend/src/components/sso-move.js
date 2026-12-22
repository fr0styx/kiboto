/**
 * Moving an app from Pocket ID to Kiboto's own sign-in, one app at a time (sso-5): the button beside
 * each connected app on the family sign-in card, the look at what would change, the move and the way
 * back. Pocket ID stays; its client for the app is left in place so the app can move back.
 * Its words are its own part (ssomv), loaded with it.
 */
import { api } from '../api.js';
import { html } from '../html.js';
import { loadTexts, t } from '../i18n.js';
import { showDangerConfirm, showToast } from '../toast.js';

await loadTexts('ssomv');

const why = (err) => {
  const e = /** @type {any} */ (err);
  return (e && e.body && (e.body.detail || e.body.message)) || (e instanceof Error ? e.message : String(e));
};

const url = (key, tail = '') => `/api/family-signin/apps/${encodeURIComponent(key)}/move${tail}`;

/** The button beside a connected app: move it, or move it back. */
export function moveButtonHtml(key, moved) {
  return moved
    ? html`<span class="nsv-xs-muted">${t('ssomv.on_kiboto', "on Kiboto's sign-in")}</span>
        <button type="button" class="btn-pill-toggle is-small" data-ssomv-back="${key}">
          ${t('ssomv.back', 'Move back to Pocket ID')}
        </button>`
    : html`<button type="button" class="btn-pill-toggle is-small" data-ssomv-look="${key}">
        ${t('ssomv.move', "Move to Kiboto's sign-in")}
      </button>`;
}

function row(label, value) {
  return html`<div class="fs-row">
    <span>${label}</span><code>${value}</code>
    <button type="button" class="btn-pill-toggle is-small" data-fs-copy="${value}">${t('ssomv.copy', 'Copy')}</button>
  </div>`;
}

function personHtml(p) {
  const open = p.may_open ? t('ssomv.may_open', 'may sign in') : t('ssomv.may_not', 'not shared with them');
  // the one line that warns of a second account for the same person: in the warning colour
  const mail = p.email_told
    ? t('ssomv.mail_told', 'confirmed e-mail: their account is matched by it')
    : html`<span class="pa-warn" data-ssomv-mail-none>
        ${t('ssomv.mail_none', 'no confirmed e-mail: the app may make them a new account')}
      </span>`;
  return html`<li><strong>${p.name}</strong> · ${open} · ${mail}</li>`;
}

/** The look at a move: what changes, for whom, and the button that does it. */
export function lookHtml(p) {
  const how =
    p.way === 'app'
      ? t('ssomv.way_app', 'Kiboto writes the sign-in settings into {app} itself; {app} restarts.', { app: p.name })
      : t('ssomv.way_steps', 'You paste the new settings into {app}: they are shown after the move.', {
          app: p.name,
        });
  const before =
    p.lets_in_before === 'family'
      ? t('ssomv.before_family', 'Now: the whole family may sign in with Pocket ID.')
      : t('ssomv.before_shared', 'Now: the people it is shared with may sign in with Pocket ID.');
  return html`<div class="fs-result" data-ssomv-plan="${p.app}">
    <strong>${t('ssomv.look_title', "Move {app} to Kiboto's sign-in?", { app: p.name })}</strong>
    <p class="nsv-xs-muted">${how}</p>
    ${row(t('ssomv.issuer', 'Issuer URL'), p.issuer)}
    <div class="nsv-xs-muted">${t('ssomv.addresses', 'Return addresses')}</div>
    <ul class="fs-apps">
      ${(p.redirect_uris || []).map((u) => html`<li><code>${u}</code></li>`)}
    </ul>
    <p class="nsv-xs-muted">${before}</p>
    <p class="nsv-xs-muted">
      ${t(
        'ssomv.after',
        'After: only administrators and the people {app} is shared with (Who can open it). Accounts are matched by confirmed e-mail only; linking by e-mail stays off.',
        { app: p.name }
      )}
    </p>
    <ul class="fs-people">
      ${(p.people || []).map(personHtml)}
    </ul>
    <div class="nsv-xs-muted-2">
      ${t('ssomv.keeps', 'Pocket ID keeps its client for {app}, so you can move it back.', { app: p.name })}
    </div>
    <button type="button" class="btn-pill-toggle is-small is-primary" data-ssomv-go="${p.app}" data-seen="${p.seen}">
      ${t('ssomv.go', 'Move')}
    </button>
    <button type="button" class="btn-pill-toggle is-small" data-ssomv-cancel>${t('ssomv.cancel', 'Cancel')}</button>
  </div>`;
}

/** After the move: what to paste into the app (the secret is shown this once), or that Kiboto did it. */
export function movedHtml(r) {
  if (r.way === 'app') {
    const left = (r.unfinished || []).length
      ? html`<div class="pa-warn">
          ${t('ssomv.unfinished', 'Not finished: {steps}. Press Set up again on its Who can open it sheet.', {
            steps: r.unfinished.join(', '),
          })}
        </div>`
      : '';
    return html`<div class="fs-result">
      <strong>${t('ssomv.done_app', '{app} signs people in with Kiboto now.', { app: r.name })}</strong>${left}
    </div>`;
  }
  return html`<div class="fs-result">
    <strong>${t('ssomv.paste', 'Paste into {app}:', { app: r.name })}</strong>
    ${row(t('ssomv.issuer', 'Issuer URL'), r.issuer)} ${row(t('ssomv.client_id', 'Client ID'), r.client_id)}
    ${row(t('ssomv.secret', 'Client secret'), r.client_secret)}
    <div class="nsv-xs-muted">${r.where}</div>
    <div class="pa-warn">${t('ssomv.secret_once', 'The secret is shown only now.')}</div>
  </div>`;
}

/** After moving back. */
export function backHtml(r) {
  if (r.way === 'app')
    return html`<div class="fs-result">
      <strong>${t('ssomv.back_app', '{app} has its own sign-in settings back and signs in with Pocket ID again.', { app: r.name })}</strong>
    </div>`;
  return html`<div class="fs-result">
    <strong>${t('ssomv.back_paste', "Put Pocket ID's settings back into {app}:", { app: r.name })}</strong>
    ${row(t('ssomv.issuer', 'Issuer URL'), r.issuer)} ${row(t('ssomv.client_id', 'Client ID'), r.client_id)}
    <div class="nsv-xs-muted">
      ${t('ssomv.back_secret', 'Its secret is the one you had. Lost it? Press New secret.')}
    </div>
  </div>`;
}

/**
 * Fills each connected app's move button on the card and wires the card's move clicks once.
 * @param {HTMLElement} mount the family sign-in card
 * @param {any} st the card's state (`moved`: the apps moved, by key)
 * @param {() => Promise<void>} redraw draws the card again from the server
 */
export function fillMoves(mount, st, redraw) {
  const moved = st.moved || {};
  mount.querySelectorAll('[data-fs-move]').forEach((el) => {
    const key = el.getAttribute('data-fs-move') || '';
    el.innerHTML = moveButtonHtml(key, Boolean(moved[key]));
  });
  if (mount.dataset.ssomv) return;
  mount.dataset.ssomv = '1';
  mount.addEventListener('click', (e) => onClick(mount, e, redraw));
}

const box = (mount) => /** @type {HTMLElement | null} */ (mount.querySelector('[data-fs-result]'));

async function show(mount, redraw, markup) {
  await redraw();
  const b = box(mount);
  if (b) b.innerHTML = markup;
}

async function look(mount, key) {
  const host = typeof window !== 'undefined' ? window.location.hostname : '';
  try {
    const p = await api.get(url(key, `?host=${encodeURIComponent(host)}`));
    const b = box(mount);
    if (b) b.innerHTML = lookHtml(p);
  } catch (err) {
    showToast(t('ssomv.failed', 'That did not work: {error}', { error: why(err) }), 'error');
  }
}

async function go(mount, key, seen, redraw) {
  const host = typeof window !== 'undefined' ? window.location.hostname : '';
  mount.querySelectorAll('[data-ssomv-go]').forEach((b) => (/** @type {HTMLButtonElement} */ (b).disabled = true));
  try {
    const r = await api.post(url(key), { host, seen });
    await show(mount, redraw, movedHtml(r));
  } catch (err) {
    showToast(t('ssomv.failed', 'That did not work: {error}', { error: why(err) }), 'error');
    await redraw();
  }
}

function back(mount, key, redraw) {
  showDangerConfirm(
    t('ssomv.back_title', 'Move it back to Pocket ID?'),
    t(
      'ssomv.back_msg',
      "Kiboto's client for it is removed and everyone signed in to it through Kiboto is signed out. Pocket ID's client is still there."
    ),
    async () => {
      try {
        const r = await api.post(`/api/family-signin/apps/${encodeURIComponent(key)}/move-back`, {});
        await show(mount, redraw, backHtml(r));
      } catch (err) {
        showToast(t('ssomv.failed', 'That did not work: {error}', { error: why(err) }), 'error');
      }
    }
  );
}

function onClick(mount, e, redraw) {
  const el = /** @type {Element} */ (e.target);
  const hit = (attr) => el.closest(`[${attr}]`);
  const lookAt = hit('data-ssomv-look')?.getAttribute('data-ssomv-look');
  if (lookAt) return look(mount, lookAt);
  const goBtn = hit('data-ssomv-go');
  if (goBtn) return go(mount, goBtn.getAttribute('data-ssomv-go') || '', goBtn.getAttribute('data-seen') || '', redraw);
  const backKey = hit('data-ssomv-back')?.getAttribute('data-ssomv-back');
  if (backKey) return back(mount, backKey, redraw);
  if (hit('data-ssomv-cancel')) {
    const b = box(mount);
    if (b) b.innerHTML = '';
  }
  return undefined;
}
