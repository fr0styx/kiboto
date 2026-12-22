/**
 * Sign-in to apps with Kiboto, sso-2.
 *  - Settings (administrators): the apps that sign in with Kiboto, "Add an app by hand", New secret
 *    and Disconnect. A secret shows once, right after it is made.
 *  - My account (everyone): the apps the reader signed in to, "Sign out of this app", and confirming
 *    the account's e-mail address with a code, so apps may be told it.
 * Its words are its own part (ssoa), loaded with it.
 */
import { api } from '../api.js';
import { formatDate } from '../format.js';
import { html } from '../html.js';
import { loadTexts, t } from '../i18n.js';
import { showConfirmToast, showDangerConfirm, showToast } from '../toast.js';
import { copyText } from '../utils.js';
import '../styles/sso-lazy.css';

await loadTexts('ssoa');

const lines = (text) =>
  String(text || '')
    .split(/[\n,]+/)
    .map((s) => s.trim())
    .filter(Boolean);

function day(ts) {
  return ts ? formatDate(ts * 1000, { dateStyle: 'medium' }, '') : '';
}

// --- Settings: the apps (administrators) ------------------------------------------------------

function clientRow(c) {
  const kind = c.public ? t('ssoa.kind_public', 'No secret (PKCE)') : t('ssoa.kind_conf', 'With a secret');
  return html`<li class="ssoa-client sso-app" data-client="${c.client_id}">
    <div class="sso-row-text">
      <span><span class="sso-row-name">${c.name}</span> <span class="sso-sub">· ${c.app} · ${kind}</span></span>
      <code class="sso-mono sso-sub">${c.client_id}</code>
    </div>
    <div class="sso-app-acts">
      ${
        c.public
          ? ''
          : html`<button type="button" class="btn-pill-toggle" data-ssoa="rekey">${t('ssoa.rekey', 'New secret')}</button>`
      }
      <button type="button" class="btn-pill-toggle" data-ssoa="remove">${t('ssoa.disconnect', 'Disconnect')}</button>
    </div>
  </li>`;
}

function appChoice(names) {
  if (!names.length)
    return html`<input name="app" class="tz-select-input sso-input" autocomplete="off" required maxlength="128" />`;
  return html`<select name="app" class="tz-select-input sso-input" required>
    ${names.map((n) => html`<option value="${n}">${n}</option>`)}
  </select>`;
}

/** A tick with its words, in the form. */
function tick(name, words) {
  return html`<label class="sso-tick"><input type="checkbox" name="${name}" /><span>${words}</span></label>`;
}

/** The form "Add an app by hand": a box with its title, the fields two to a row, the ticks. */
export function addFormHtml(names) {
  return html`<form class="sso-box sso-form ssoa-add" data-ssoa="add-form" hidden>
    <p class="sso-row-name">${t('ssoa.add_by_hand', 'Add an app by hand')}</p>
    <div class="sso-grid">
      <label class="sso-field"
        ><span class="sso-field-name">${t('ssoa.f_name', 'App name')}</span
        ><input name="name" class="tz-select-input sso-input" autocomplete="off" required maxlength="80"
      /></label>
      <label class="sso-field"
        ><span class="sso-field-name">${t('ssoa.f_app', 'Which Kiboto app it is (its sharing decides who may sign in)')}</span
        >${appChoice(names)}</label
      >
      <label class="sso-field"
        ><span class="sso-field-name">${t('ssoa.f_redirects', 'Addresses the app sends people back to, one per line (exact)')}</span
        ><textarea name="redirect_uris" class="tz-select-input sso-input sso-mono" rows="2" required></textarea
      ></label>
      <label class="sso-field"
        ><span class="sso-field-name">${t('ssoa.f_logout', 'Addresses after signing out (optional)')}</span
        ><textarea name="post_logout_uris" class="tz-select-input sso-input sso-mono" rows="2"></textarea
      ></label>
    </div>
    ${tick('public', t('ssoa.f_public', 'The app runs in the browser or on a phone: no secret, PKCE required'))}
    ${tick('placeholder_email', t('ssoa.f_placeholder', 'The app needs an e-mail address: send a stand-in when none is confirmed'))}
    ${tick('refresh', t('ssoa.f_refresh', 'Keep people signed in (the app may renew the sign-in)'))}
    <div><button type="submit" class="btn-pill-toggle">${t('ssoa.add', 'Add the app')}</button></div>
  </form>`;
}

/** What the administrator copies into the app, the secret once: a box of names and values. */
export function madeHtml(client, secret) {
  return html`<div class="sso-box sso-made ssoa-made" role="status">
    <p class="sso-row-name">${t('ssoa.made_title', 'Copy these into {app} now', { app: client.name })}</p>
    <dl class="sso-dl">
      <dt>${t('ssoa.issuer', 'Issuer')}</dt>
      <dd class="sso-mono">${client.issuer}</dd>
      <dt>${t('ssoa.client_id', 'Client ID')}</dt>
      <dd class="sso-mono">${client.client_id}</dd>
      ${
        secret
          ? html`<dt>${t('ssoa.pass_word', 'Client secret')}</dt>
            <dd class="sso-mono" data-ssoa="secret">${secret}</dd>`
          : ''
      }
    </dl>
    ${
      secret
        ? html`<div class="sso-row">
            <span class="sso-sub">${t('ssoa.shown_once', 'The secret is shown only now. Kiboto keeps only a fingerprint of it.')}</span>
            <button type="button" class="btn-pill-toggle" data-ssoa="copy">${t('ssoa.copy', 'Copy the secret')}</button>
          </div>`
        : ''
    }
  </div>`;
}

export function clientsHtml(clients, names) {
  return html`<p class="sso-row-name">${t('ssoa.apps', 'Apps that sign in with Kiboto')}</p>
    ${
      clients.length
        ? html`<ul class="sso-box ssoa-list">
          ${clients.map(clientRow)}
        </ul>`
        : html`<p class="sso-sub">${t('ssoa.none', 'No app signs in with Kiboto yet.')}</p>`
    }
    <div data-ssoa="made"></div>
    ${addFormHtml(names)}
    <div>
      <button type="button" class="btn-pill-toggle" data-ssoa="open-add" aria-expanded="false">
        ${t('ssoa.add_by_hand', 'Add an app by hand')}
      </button>
    </div>`;
}

function formBody(form) {
  const fd = new FormData(form);
  return {
    name: String(fd.get('name') || '').trim(),
    app: String(fd.get('app') || '').trim(),
    redirect_uris: lines(fd.get('redirect_uris')),
    post_logout_uris: lines(fd.get('post_logout_uris')),
    public: fd.get('public') === 'on',
    placeholder_email: fd.get('placeholder_email') === 'on',
    refresh: fd.get('refresh') === 'on',
  };
}

function showMade(mount, client, secret) {
  const box = mount.querySelector('[data-ssoa="made"]');
  if (!box) return;
  box.innerHTML = madeHtml(client, secret);
  const copy = box.querySelector('[data-ssoa="copy"]');
  if (copy)
    copy.addEventListener('click', () =>
      copyText(secret).then(
        () => showToast(t('ssoa.copied', 'Copied.'), 'success'),
        () => {}
      )
    );
}

async function appNames() {
  try {
    const res = await api.get('/api/apps/mine');
    return [...new Set((res?.apps || []).map((a) => String(a.name || '')).filter(Boolean))];
  } catch {
    return [];
  }
}

/** Draws the apps into the Settings card's slot. @returns {Promise<boolean>} */
export async function renderClients(mount) {
  if (!mount) return false;
  let clients;
  try {
    clients = (await api.get('/api/sso-provider/clients')).clients || [];
  } catch {
    mount.replaceChildren();
    return false;
  }
  mount.innerHTML = clientsHtml(clients, await appNames());
  const form = /** @type {HTMLFormElement} */ (mount.querySelector('[data-ssoa="add-form"]'));
  const open = mount.querySelector('[data-ssoa="open-add"]');
  open?.addEventListener('click', () => {
    form.hidden = !form.hidden;
    open.setAttribute('aria-expanded', String(!form.hidden));
  });
  form?.addEventListener('submit', async (e) => {
    e.preventDefault();
    try {
      const res = await api.post('/api/sso-provider/clients', formBody(form));
      await renderClients(mount);
      showMade(mount, res.client, res.secret);
    } catch (err) {
      showToast(t('ssoa.add_failed', 'The app was not added: {error}', { error: err.message }), 'error');
    }
  });
  for (const row of mount.querySelectorAll('[data-client]')) {
    const id = row.getAttribute('data-client') || '';
    const c = clients.find((x) => x.client_id === id);
    row.querySelector('[data-ssoa="rekey"]')?.addEventListener('click', () =>
      showDangerConfirm(
        t('ssoa.rekey_title', 'Make a new secret for {app}?', { app: c?.name || id }),
        t('ssoa.rekey_msg', 'The old secret stops working at once. Put the new one into the app right away.'),
        async () => {
          try {
            const res = await api.post(`/api/sso-provider/clients/${encodeURIComponent(id)}/secret`, {});
            showMade(mount, res.client, res.secret);
          } catch (err) {
            showToast(err.message, 'error');
          }
        },
        null,
        { okText: t('ssoa.rekey', 'New secret') }
      )
    );
    row.querySelector('[data-ssoa="remove"]')?.addEventListener('click', () =>
      showDangerConfirm(
        t('ssoa.remove_title', 'Disconnect {app}?', { app: c?.name || id }),
        t('ssoa.remove_msg', 'People can no longer sign in to it with Kiboto, and every sign-in it was given ends.'),
        async () => {
          try {
            await api.delete(`/api/sso-provider/clients/${encodeURIComponent(id)}`);
            await renderClients(mount);
          } catch (err) {
            showToast(err.message, 'error');
          }
        },
        null,
        { okText: t('ssoa.disconnect', 'Disconnect') }
      )
    );
  }
  return true;
}

// --- My account: the reader's apps and e-mail -------------------------------------------------

function emailHtml(email) {
  if (!email?.address)
    return html`<p class="sso-sub">${t('ssoa.mail_none', 'Apps are not told an e-mail address: your account has none.')}</p>`;
  if (email.told)
    return html`<p class="sso-sub">${t('ssoa.mail_told', 'Apps may be told {address}.', { address: email.address })}</p>`;
  const send = email.can_send
    ? html`<button type="button" class="btn-pill-toggle" data-ssoa="send">
        ${email.pending ? t('ssoa.send_again', 'Send a new code') : t('ssoa.send', 'Send a code')}
      </button>`
    : html`<p class="sso-sub">${t('ssoa.no_mail', 'E-mail is not set up on this Kiboto yet; an administrator can confirm your address instead.')}</p>`;
  // the code and Confirm on one line with "Send a new code" (the SettingsAccountSignin board)
  const form = email.pending
    ? html`<form class="sso-code ssoa-code" data-ssoa="code-form">
        <label class="sso-field"
          ><span class="sso-field-name">${t('ssoa.code_label', 'Code from the e-mail')}</span
          ><input name="code" class="tz-select-input sso-input sso-mono" inputmode="numeric" autocomplete="one-time-code" maxlength="12" required
        /></label>
        <button type="submit" class="btn-pill-toggle">${t('ssoa.confirm', 'Confirm')}</button>
        ${email.can_send ? send : ''}
      </form>`
    : '';
  return html`<p class="sso-sub">
      ${t('ssoa.mail_unconfirmed', 'Apps are not told {address} until you confirm it.', { address: email.address })}
    </p>
    ${email.pending && email.can_send ? '' : send} ${form}`;
}

function appRow(a) {
  return html`<li class="ssoa-client sso-app" data-app="${a.client_id}">
    <div class="sso-row-text">
      <span class="sso-row-name">${a.name}</span>
      <span class="sso-sub">${t('ssoa.last', 'Last signed in {date}', { date: day(a.last_at) })}</span>
    </div>
    <div class="sso-app-acts">
      <button type="button" class="btn-pill-toggle" data-ssoa="signout">${t('ssoa.sign_out', 'Sign out of this app')}</button>
    </div>
  </li>`;
}

export function myAppsHtml(me) {
  return html`<div class="sso-mail" data-ssoa="email">${emailHtml(me.email)}</div>
    ${
      me.apps.length
        ? html`<ul class="ssoa-list sso-mine-list">
          ${me.apps.map(appRow)}
        </ul>`
        : html`<p class="sso-sub sso-mine-none">${t('ssoa.my_none', 'You have not signed in to an app with Kiboto yet.')}</p>`
    }`;
}

function mySection(root) {
  const found = /** @type {HTMLElement | null} */ (root.getElementById('account-ssoa-mount'));
  const group = root.getElementById('acc-g-security');
  if (found || !group) return found;
  const section = root.createElement('section');
  section.className = 'account-section sso-mine';
  section.setAttribute('aria-labelledby', 'acc-ssoa-title');
  section.innerHTML = html`<h4 id="acc-ssoa-title" class="account-h">${t('ssoa.my_title', 'Apps you sign in to with Kiboto')}</h4>
    <div id="account-ssoa-mount" aria-live="polite"></div>`;
  group.append(section);
  return /** @type {HTMLElement | null} */ (section.querySelector('#account-ssoa-mount'));
}

async function drawMine(mount, me = null) {
  me = me || (await api.get('/api/sso-provider/me'));
  if (!me?.enabled) {
    mount.closest('section')?.remove();
    return false;
  }
  mount.innerHTML = myAppsHtml(me);
  mount.querySelector('[data-ssoa="send"]')?.addEventListener('click', async () => {
    try {
      await api.post('/api/sso-provider/me/email/send', {});
      showToast(t('ssoa.sent', 'A code is on its way to your e-mail.'), 'success');
      await drawMine(mount);
    } catch (err) {
      showToast(err.message, 'error');
    }
  });
  const codeForm = /** @type {HTMLFormElement|null} */ (mount.querySelector('[data-ssoa="code-form"]'));
  codeForm?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const code = String(new FormData(codeForm).get('code') || '').trim();
    try {
      await api.post('/api/sso-provider/me/email/confirm', { code });
      showToast(t('ssoa.confirmed', 'Your address is confirmed.'), 'success');
      await drawMine(mount);
    } catch {
      showToast(t('ssoa.code_wrong', 'That code did not work.'), 'error');
    }
  });
  for (const row of mount.querySelectorAll('[data-app]')) {
    const id = row.getAttribute('data-app') || '';
    const name = me.apps.find((a) => a.client_id === id)?.name || id;
    row.querySelector('[data-ssoa="signout"]')?.addEventListener('click', () =>
      showConfirmToast(
        t('ssoa.signout_title', 'Sign out of {app}?', { app: name }),
        t(
          'ssoa.signout_msg',
          '{app} can no longer renew your sign-in. A page it has open may stay signed in until you sign out there too.',
          { app: name }
        ),
        async () => {
          try {
            await api.delete(`/api/sso-provider/me/apps/${encodeURIComponent(id)}`);
            await drawMine(mount);
          } catch (err) {
            showToast(err.message, 'error');
          }
        },
        null,
        { okText: t('ssoa.sign_out', 'Sign out of this app') }
      )
    );
  }
  return true;
}

/** My account › Sign-in and security: drawn only while the provider is on. @returns {Promise<boolean>} */
export async function installMySsoApps(root = document) {
  let me;
  try {
    me = await api.get('/api/sso-provider/me');
  } catch {
    me = null;
  }
  if (!me?.enabled) {
    root.getElementById('account-ssoa-mount')?.closest('section')?.remove();
    return false;
  }
  const mount = mySection(root);
  return mount ? drawMine(mount, me) : false;
}
