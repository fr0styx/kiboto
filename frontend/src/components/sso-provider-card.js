/**
 * Settings › Security › Keys for apps and scripts: "Sign in to apps with Kiboto" (sso-1), for
 * administrators. Kiboto's own OpenID Connect provider: off until turned on here; the household
 * switch "Skip it for adults"; the address apps use (issuer); the signing keys and Rotate now.
 * Its words are its own part (ssop), loaded with it.
 */
import { api } from '../api.js';
import { formatDate } from '../format.js';
import { html } from '../html.js';
import { loadTexts, t } from '../i18n.js';
import { showDangerConfirm, showToast } from '../toast.js';
import '../styles/sso-lazy.css';

await loadTexts('ssop');

const MOUNT_ID = 'sso-provider-card';

/** The name of an issuer kind. */
function kindName(kind) {
  const names = {
    tailnet: t('ssop.kind_tailnet', 'Tailscale address (HTTPS)'),
    home: t('ssop.kind_home', 'Home address with its own certificate (HTTPS)'),
    local: t('ssop.kind_local', 'This network’s name (.local, Kiboto’s certificate)'),
  };
  return names[kind] || kind;
}

function keyState(state) {
  const names = {
    signing: t('ssop.key_signing', 'signs now'),
    next: t('ssop.key_next', 'published, signs soon'),
    previous: t('ssop.key_previous', 'kept a few days'),
  };
  return names[state] || state;
}

function day(ts) {
  return formatDate(ts * 1000, { dateStyle: 'medium' }, '');
}

/** The issuer picker: automatic (the order) or one of the addresses offered. */
function issuerRow(st) {
  const kinds = Object.keys(st.available || {});
  if (!kinds.length)
    return html`<p class="sso-note is-warn ssop-warn">${t(
      'ssop.no_issuer',
      'There is no HTTPS address for apps to reach yet. Turn on HTTPS under Network first.'
    )}</p>`;
  const opts = kinds.map(
    (k) =>
      html`<option value="${st.available[k]}" ${st.issuer === st.available[k] ? 'selected' : ''}>${kindName(k)}: ${st.available[k]}</option>`
  );
  return html`<label class="sso-field"
    ><span class="sso-field-name">${t('ssop.issuer', 'Address apps use to reach Kiboto')}</span>
    <select class="tz-select-input sso-input" data-ssop="issuer">
      <option value="" ${st.issuer ? '' : 'selected'}>${t('ssop.issuer_auto', 'Automatic: {url}', { url: st.issuer_now || '' })}</option>
      ${opts}
    </select></label
  >`;
}

/** The signing keys: a head with Rotate now at its end, then a box of rows (the key, how it stands). */
function keysBlock(st) {
  const rows = (st.keys || []).map(
    (k) =>
      html`<li class="sso-key"><code class="sso-mono">${String(k.kid).slice(0, 12)}</code><span class="sso-sub">${keyState(k.state)} · ${t('ssop.key_from', 'from {date}', { date: day(k.use_from) })}</span></li>`
  );
  return html`<div class="ssop-keys">
    <div class="sso-row">
      <span class="sso-row-text"
        ><span class="sso-row-name">${t('ssop.signers', 'Signing keys')}</span
        ><span class="sso-sub">${t('ssop.keys_help', 'A new key is published a week before it is used, every 90 days.')}</span></span
      >
      <button type="button" class="btn-pill-toggle" data-ssop="rotate">${t('ssop.rotate', 'Rotate now')}</button>
    </div>
    <ul class="sso-box ssop-list">
      ${rows}
    </ul>
  </div>`;
}

/** A setting as a row: its name (and a line under it), its switch at the row's end. */
function switchRow(key, on, name, sub = '') {
  return html`<label class="sso-row"
    ><span class="sso-row-text"><span class="sso-row-name">${name}</span>${sub ? html`<span class="sso-sub">${sub}</span>` : ''}</span
    ><input type="checkbox" class="sth-switch" role="switch" data-ssop="${key}" ${on ? 'checked' : ''}
  /></label>`;
}

/** The card's body for GET /api/sso-provider (the SettingsKeysSso board). */
export function cardHtml(st) {
  const intro = html`<div class="sso-head">
      <div class="kb-title sso-title">${t('ssop.title', 'Sign in to apps with Kiboto')}</div>
      <p class="sso-sub">
        ${t(
          'ssop.intro',
          'Apps that support OpenID Connect sign people in with their Kiboto account. Who may sign in follows each app’s “Who can open it”, and only Kiboto administrators become administrators inside apps.'
        )}
      </p>
    </div>
    ${switchRow('enabled', st.enabled, t('ssop.turn_on', 'Turn on sign-in to apps'))}`;
  if (!st.enabled) return intro;
  return html`${intro}
    ${switchRow(
      'skip',
      st.skip_adults,
      t('ssop.skip', 'Skip “Continue as” for adults'),
      t('ssop.skip_help', 'Adults go straight into the app. Children and guests always see the page and tap Continue.')
    )}
    ${issuerRow(st)} ${keysBlock(st)}
    <div data-ssop-apps></div>`;
}

async function save(mount, body) {
  try {
    const st = await api.put('/api/sso-provider', body);
    draw(mount, st);
  } catch (err) {
    showToast(t('ssop.save_failed', 'Not saved: {error}', { error: err.message }), 'error');
    renderSsoProviderCard();
  }
}

function wire(mount, st) {
  const on = /** @type {HTMLInputElement|null} */ (mount.querySelector('[data-ssop="enabled"]'));
  if (on) on.onchange = () => save(mount, { enabled: on.checked });
  const skip = /** @type {HTMLInputElement|null} */ (mount.querySelector('[data-ssop="skip"]'));
  if (skip) skip.onchange = () => save(mount, { skip_adults: skip.checked });
  const issuer = /** @type {HTMLSelectElement|null} */ (mount.querySelector('[data-ssop="issuer"]'));
  if (issuer) issuer.onchange = () => save(mount, { issuer: issuer.value });
  const rotate = mount.querySelector('[data-ssop="rotate"]');
  if (rotate)
    rotate.addEventListener('click', () =>
      showDangerConfirm(
        t('ssop.rotate_title', 'Rotate the signing key now?'),
        t(
          'ssop.rotate_msg',
          'Apps fetch the new key by themselves; an app that does not may ask people to sign in again once.'
        ),
        async () => {
          try {
            draw(mount, await api.post('/api/sso-provider/keys/rotate', {}));
            showToast(t('ssop.rotated', 'A new signing key is in use.'), 'success');
          } catch (err) {
            showToast(err.message, 'error');
          }
        },
        null,
        { okText: t('ssop.rotate', 'Rotate now') }
      )
    );
  return st;
}

function draw(mount, st) {
  mount.innerHTML = cardHtml(st);
  wire(mount, st);
  const apps = mount.querySelector('[data-ssop-apps]'); // the apps (sso-2)
  if (apps) import('./sso-apps.js').then((m) => m.renderClients(apps)).catch(() => {});
}

/** The card's mount: before the company sign-in card in the same pane. */
function mountPoint(doc = document) {
  let el = doc.getElementById(MOUNT_ID);
  if (el) return el;
  const next = doc.getElementById('sec-sso-card');
  if (!next || !next.parentElement) return null;
  el = doc.createElement('div');
  el.id = MOUNT_ID;
  el.className = 'kb-card kb-card--divided sso-card';
  next.parentElement.insertBefore(el, next);
  return el;
}

export async function renderSsoProviderCard(doc = document) {
  const mount = mountPoint(doc);
  if (!mount) return false;
  try {
    draw(mount, await api.get('/api/sso-provider'));
  } catch {
    mount.replaceChildren();
    return false;
  }
  return true;
}
