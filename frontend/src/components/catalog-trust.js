/**
 * Before installing from the catalog: who made the template and whether Kiboto checked it, whether
 * the image is signed, the catalog's version beside the maker's newest, and what the app may do on
 * this machine in plain words (catalog `trust`); the server's checks of this machine (port in use,
 * processor type, disk and memory: POST /api/docker/catalog/{id}/precheck); and the apps it works
 * with (catalog `wires`: "Connect Radarr to Prowlarr?"). Each part shows only when the server
 * sends it.
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { html } from '../html.js';
import { showToast } from '../toast.js';
import { installedIndex } from './catalog-view.js';
import { copyText } from '../utils.js';

let _catalog = [];

/** The catalog as last loaded, for the install dialog and the wiring questions. */
export function rememberCatalog(apps) {
  _catalog = Array.isArray(apps) ? apps : [];
}

export async function catalogApp(id) {
  let app = _catalog.find((a) => a && a.id === id);
  if (app) return app;
  try {
    const res = await api.get('/api/docker/catalog');
    rememberCatalog(res?.templates || res?.apps || (Array.isArray(res) ? res : []));
    app = _catalog.find((a) => a && a.id === id);
  } catch {
    app = null;
  }
  return app || null;
}

// what an app may do on this machine, when the server's own words are not in this page's language
const PRIVILEGES = {
  docker_socket: ['apv.priv_docker', 'Controls every app on this machine (it gets the Docker socket)'],
  privileged: ['apv.priv_privileged', 'Has full control of the machine'],
  host_network: ['apv.priv_network', "Uses the machine's network directly, not its own"],
  devices: ['apv.priv_devices', 'Uses devices of the machine (a graphics card, a USB stick)'],
  capabilities: ['apv.priv_caps', 'Has extra system rights'],
  host_paths: ['apv.priv_paths', 'Reads or writes folders outside its own'],
  ports: ['apv.priv_ports', 'Opens ports on this machine'],
};

/** One privilege in words. */
export function privilegeText(p) {
  const [key, english] = PRIVILEGES[p?.key] || ['', String(p?.key || '')];
  const fallback = key ? t(key, english) : english;
  return p?.text_key ? t(p.text_key, fallback, p.params || {}) : fallback;
}

const isCurated = (trust) =>
  ['curated', 'builtin', 'built-in', 'kiboto'].includes(String(trust?.source || '').toLowerCase());

/** The small labels on a catalog card ('' without trust facts). */
export function trustBadgesHtml(app) {
  const trust = app && app.trust;
  if (!trust || typeof trust !== 'object') return '';
  const privs = Array.isArray(trust.privileges) ? trust.privileges : [];
  const parts = [
    isCurated(trust)
      ? html`<span class="cat-badge cat-badge-ok" title="${t('apv.trust_curated_hint', 'Kiboto tested this template')}" data-i18n-title="apv.trust_curated_hint">${t('apv.trust_curated', 'Checked by Kiboto')}</span>`
      : html`<span class="cat-badge cat-badge-warn" title="${t('apv.trust_community_hint', 'Made by other people; Kiboto did not review it')}" data-i18n-title="apv.trust_community_hint">${t('apv.trust_community', 'Community')}</span>`,
  ];
  // only a check of the exact digest it installs gives the badge (P2-4)
  if (trust.signed === true)
    parts.push(html`<span class="cat-badge cat-badge-source">${t('apv.trust_signed', 'Signed image')}</span>`);
  else if (trust.signature === 'mismatch')
    parts.push(
      html`<span class="cat-badge cat-badge-crit">${t('apv.sig_mismatch_badge', 'Signature does not match')}</span>`
    );
  if (privs.length)
    parts.push(
      html`<span class="cat-badge cat-badge-crit" title="${privs.map(privilegeText).join('; ')}">${t('apv.trust_asks', '{count, plural, one {Asks for # right} other {Asks for # rights}}', { count: privs.length })}</span>`
    );
  return String(html`${parts}`);
}

// what a signature check found (P2-4): said, never guessed; null (not checked) says only that it can be
const SIGNATURE = {
  verified: ['apv.sig_verified', 'Signed by its maker: the signature of this exact image ({digest}) checks out.'],
  not_signed: ['apv.sig_none', 'No signature was found for this image, so where it comes from cannot be checked.'],
  mismatch: [
    'apv.sig_mismatch',
    'The signature does not match: this image was not signed by its maker, or it was changed. Do not install it unless you know why.',
  ],
  unreachable: ['apv.sig_unreachable', 'The signature could not be checked: the registry could not be reached.'],
  // parts were there but none could be read (too large, or broken): nothing is known, so it is not red
  unreadable: [
    'apv.sig_unreadable',
    'The signature could not be checked: a part of it could not be read. That does not mean it is wrong.',
  ],
  unavailable: ['apv.sig_unavailable', 'Kiboto can’t check signatures on this system.'],
};

/** A signature check's answer in words ('' for one that says nothing: no signer named). A verified
 *  answer names the image it checked; without its digest it says so without empty brackets. */
export function signatureText(res) {
  const digest = String(res?.digest || '')
    .replace(/^sha256:/, '')
    .slice(0, 12);
  if (res?.state === 'verified' && !digest)
    return t('apv.sig_verified_plain', 'Signed by its maker: the signature of this exact image checks out.');
  const [key, english] = SIGNATURE[res?.state] || ['', ''];
  return key ? t(key, english, { digest }) : '';
}

/** The signature line of the install dialog: a check's answer, or "Check the signature" when the
 *  maker signs and nobody checked this image yet. */
function signatureLineHtml(trust) {
  if (!trust.signer) return '';
  const known = trust.signature ? signatureText({ state: trust.signature, digest: trust.signature_digest }) : '';
  return html`<li class="adm-sig" data-sig-state="${trust.signature || ''}">
    <span class="adm-sig-text">${known || t('apv.sig_can_check', 'Its maker signs its images; this one is not checked yet.')}</span>
    <button type="button" class="btn-pill-toggle is-small adm-sig-check">${t('apv.sig_check', 'Check the signature')}</button></li>`;
}

/** The trust facts in the install dialog: where it comes from, signed or not, versions, what it may do. */
export function trustPanelHtml(app) {
  const trust = app && app.trust;
  if (!trust || typeof trust !== 'object') return '';
  const privs = Array.isArray(trust.privileges) ? trust.privileges : [];
  const lines = [
    isCurated(trust)
      ? t('apv.trust_from_curated', 'From the Kiboto catalog: Kiboto tested this template.')
      : t('apv.trust_from_community', 'From the community catalog: other people made it and Kiboto did not review it.'),
  ];
  // signed: true or false when it was checked; null (not checked yet) says nothing. A maker the
  // catalog names gets its own line with the check (signatureLineHtml)
  if (!trust.signer && trust.signed === true) lines.push(t('apv.trust_is_signed', 'The image is signed by its maker.'));
  else if (!trust.signer && trust.signed === false)
    lines.push(t('apv.trust_not_signed', 'The image is not signed, so where it comes from cannot be checked.'));
  if (trust.catalog_version && trust.upstream_version && trust.catalog_version !== trust.upstream_version)
    lines.push(
      t('apv.trust_versions', 'The catalog installs {catalog}; the maker’s newest is {upstream}.', {
        catalog: trust.catalog_version,
        upstream: trust.upstream_version,
      })
    );
  else if (trust.catalog_version)
    lines.push(t('apv.trust_version', 'The catalog installs version {catalog}.', { catalog: trust.catalog_version }));
  return String(html`<div class="adm-trust-head">${t('apv.trust_title', 'Before you install')}</div>
    <ul class="adm-trust-list">${lines.map((l) => html`<li>${l}</li>`)}${signatureLineHtml(trust)}</ul>
    ${
      privs.length
        ? html`<div class="adm-trust-head">${t('apv.trust_rights', 'What it may do on this machine')}</div>
          <ul class="adm-trust-list adm-trust-rights">${privs.map((p) => html`<li>${privilegeText(p)}</li>`)}</ul>`
        : html`<p class="adm-trust-ok">${t('apv.trust_no_rights', 'It asks for nothing beyond its own folders and port.')}</p>`
    }`);
}

// a check's problem in words, when the server's own words are not in this page's language
const PROBLEMS = {
  port_in_use: ['apv.pre_port', 'Port {port} is already in use.'],
  arch: ['apv.pre_arch', 'This app is not made for this machine’s processor ({machine}).'],
  disk: ['apv.pre_disk', 'There may not be enough free space where it keeps its data.'],
  memory: ['apv.pre_memory', 'There may not be enough memory: {free_mb} MB free, it needs {need_mb} MB.'],
  name_taken: ['apv.pre_name', 'Another app is already called {name}.'],
};

export function problemText(p) {
  const params = { port: '', machine: '', free_mb: '', need_mb: '', name: '', ...(p?.params || {}) };
  const [key, english] = PROBLEMS[p?.kind] || ['apv.pre_other', 'Something may get in the way: {kind}.'];
  const fallback = t(key, english, { ...params, kind: p?.kind || '' });
  return p?.text_key ? t(p.text_key, fallback, params) : fallback;
}

/** The checks' result as HTML: all fine, or what may get in the way. */
export function precheckHtml(res) {
  if (!res || typeof res !== 'object') return '';
  const problems = Array.isArray(res.problems) ? res.problems : [];
  if (res.ok && !problems.length)
    return String(html`<p class="adm-pre-ok">✓ ${t('apv.pre_ok', 'This machine has what the app needs.')}</p>`);
  return String(html`<div class="adm-trust-head">${t('apv.pre_title', 'Check before you install')}</div>
    <ul class="adm-trust-list adm-pre-problems">${problems.map((p) => html`<li>⚠ ${problemText(p)}</li>`)}</ul>`);
}

/**
 * Checks the image's signature when somebody asks (the button in the trust box): never on its own.
 * The answer is kept on the catalog entry, so the card's "Signed image" badge follows it.
 * @param {HTMLElement} box the trust box
 * @param {any} app the catalog entry
 */
export async function checkSignature(box, app) {
  const line = /** @type {HTMLElement | null} */ (box.querySelector('.adm-sig'));
  const btn = /** @type {HTMLButtonElement | null} */ (box.querySelector('.adm-sig-check'));
  const text = box.querySelector('.adm-sig-text');
  if (!line || !btn || !text) return null;
  btn.disabled = true;
  text.textContent = t('apv.sig_checking', 'Checking the signature…');
  let res;
  try {
    res = await api.post(`/api/docker/catalog/${encodeURIComponent(app.id)}/signature`);
  } catch (err) {
    res = { state: 'unreachable', signed: null, reason: /** @type {Error} */ (err).message };
  }
  btn.disabled = false;
  text.textContent =
    signatureText(res) || t('apv.sig_can_check', 'Its maker signs its images; this one is not checked yet.');
  line.dataset.sigState = res?.state || '';
  if (app.trust && ['verified', 'not_signed', 'mismatch'].includes(res?.state)) {
    app.trust.signed = res.signed;
    app.trust.signature = res.state;
    app.trust.signature_digest = res.digest || null;
  }
  return res;
}

/**
 * Fills the install dialog's trust and check boxes for one catalog app (each stays hidden without data).
 * @param {string} appId
 * @param {Document | HTMLElement} [root]
 */
export async function fillInstallExtras(appId, root = document) {
  const trustBox = /** @type {HTMLElement | null} */ (root.querySelector('#adm-trust'));
  const preBox = /** @type {HTMLElement | null} */ (root.querySelector('#adm-precheck'));
  const wireBox = /** @type {HTMLElement | null} */ (root.querySelector('#adm-wires'));
  for (const box of [trustBox, preBox, wireBox]) if (box) box.hidden = true;
  const app = await catalogApp(appId);
  if (trustBox && app) {
    trustBox.innerHTML = trustPanelHtml(app);
    trustBox.hidden = !trustBox.innerHTML;
    trustBox.onclick = (e) => {
      if (/** @type {HTMLElement} */ (e.target).closest('.adm-sig-check')) checkSignature(trustBox, app);
    };
  }
  if (wireBox && app) await showWiresBefore(wireBox, app);
  if (preBox) {
    try {
      const res = await api.post(`/api/docker/catalog/${encodeURIComponent(appId)}/precheck`);
      preBox.innerHTML = precheckHtml(res);
      preBox.hidden = !preBox.innerHTML;
      preBox.dataset.tone = res && !res.ok ? 'warn' : 'ok';
    } catch {
      preBox.hidden = true; // a server without the checks: the dialog's own port check stays
    }
  }
}

// ---- wiring: apps that work together ----

const ROLES = {
  needs: ['apv.role_database', 'keeps its data'],
  works_with: ['apv.role_other', 'works with it'],
  indexer: ['apv.role_indexer', 'finds releases for it'],
  download_client: ['apv.role_download', 'downloads for it'],
  database: ['apv.role_database', 'keeps its data'],
  cache: ['apv.role_cache', 'speeds it up'],
};
const roleText = (w) => {
  const [key, english] = ROLES[w?.role] || ['apv.role_other', 'works with it'];
  return t(key, english);
};
const label = (id) => _catalog.find((a) => a && a.id === id)?.name || id;

/** The installed app (its name) made from a catalog app, or ''. */
function installedName(id, containers) {
  const app = _catalog.find((a) => a && a.id === id);
  const box = app ? installedIndex(containers)(app) : null;
  return box ? box.name : ''; // the container itself: one Compose project can hold several such apps
}

async function currentContainers() {
  try {
    const list = await api.get('/api/docker/containers');
    return Array.isArray(list) ? list : [];
  } catch {
    return [];
  }
}

async function showWiresBefore(box, app) {
  const wires = Array.isArray(app.wires) ? app.wires : [];
  if (!wires.length) return;
  const containers = await currentContainers();
  box.innerHTML = html`<div class="adm-trust-head">${t('apv.wire_title', 'Works with')}</div>
    <ul class="adm-trust-list">${wires.map((w) => {
      if (w.bundled)
        return html`<li>${t('apv.wire_bundled', '{to} comes with it and is set up for it.', { to: label(w.app) })}</li>`;
      const there = installedName(w.app, containers);
      return html`<li>${t('apv.wire_line', '{to} {role}.', { to: label(w.app), role: roleText(w) })} ${there ? t('apv.wire_there', 'It is installed: Kiboto offers to connect them after the install.') : t('apv.wire_missing', 'It is not installed yet.')}</li>`;
    })}</ul>`;
  box.hidden = false;
}

const FILLED = {
  network: ['apv.wire_network', 'Shared network'],
  address: ['apv.wire_address', 'Address'],
  api_key: ['apv.wire_key', 'API key'],
};
const NEEDS = {
  address: ['apv.wire_need_address', 'Kiboto could not work out the address of {to}: enter it in the app yourself.'],
  api_key: ['apv.wire_need_key', 'Copy the API key from the settings of {to}.'],
  password: ['apv.wire_need_password', 'Enter the user name and password of {to}.'],
  paste: ['apv.wire_need_paste', 'Open {app} and add {to} in its settings with these details.'],
};

/** One thing the person still does, in words. */
export function needText(n, app, to) {
  const [key, english] = NEEDS[n?.key] || NEEDS.paste;
  const params = { app, to, ...(n?.params || {}) };
  if (!params.app) params.app = app;
  const fallback = t(key, english, params);
  return n?.text_key ? t(n.text_key, fallback, params) : fallback;
}

/** The wiring answer as HTML: what Kiboto filled (each with Copy), and what the person still does. */
export function wiringHtml(res, app, to) {
  const filled = (Array.isArray(res?.filled) ? res.filled : []).filter((f) => f.key !== 'network');
  const needs = Array.isArray(res?.needs_user) ? res.needs_user : [];
  return html`<h2 class="own-app-title" id="app-wire-title">${t('apv.wire_copy_title', 'Copy these into {app}', { app })}</h2>
    ${res?.linked ? html`<p class="own-app-help">${t('apv.wire_linked', '{app} and {to} now share a network, so {app} reaches {to} by its name.', { app, to })}</p>` : ''}
    ${
      filled.length
        ? html`<dl class="adm-wire-filled">${filled.map((f) => {
            const [key, english] = FILLED[f.key] || ['', f.key];
            return html`<div class="adm-wire-fact"><dt>${key ? t(key, english) : english}</dt><dd><code>${f.value}</code>
        ${f.masked ? html`<button type="button" class="btn-pill-toggle is-small" data-wire-show="1">${t('apv.wire_show_key', 'Show the key')}</button>` : html`<button type="button" class="btn-pill-toggle is-small" data-wire-copy="${f.value}">${t('apv.wire_copy', 'Copy')}</button>`}</dd></div>`;
          })}</dl>`
        : ''
    }
    ${needs.length ? html`<ol class="adm-trust-list">${needs.map((n) => html`<li>${needText(n, app, to)}</li>`)}</ol>` : ''}`;
}

/** A wiring dialog with `inner` and a status line; `shut` closes and removes it. */
function wireDialog(inner) {
  document.getElementById('app-wire-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'app-wire-dialog';
  dlg.className = 'own-app-dialog';
  dlg.setAttribute('aria-labelledby', 'app-wire-title');
  dlg.innerHTML = html`<div class="own-app-form">${inner}
    <p class="own-app-msg" role="status" aria-live="polite" id="app-wire-msg"></p></div>`;
  document.body.appendChild(dlg);
  const shut = () => {
    if (typeof dlg.close === 'function' && dlg.open) dlg.close();
    dlg.remove();
  };
  dlg.addEventListener('close', () => dlg.remove());
  if (typeof dlg.showModal === 'function') dlg.showModal();
  else dlg.setAttribute('open', '');
  return { dlg, shut };
}

/** What "Connect" will write where, for the person to confirm (P2-6): the receiving app and its
 *  address, each detail (the key by its first characters), and the network the two get. */
export function writePlanHtml(plan, said) {
  const target = said(plan.target);
  const source = said(plan.source);
  const sends = Array.isArray(plan.sends) ? plan.sends : [];
  return html`<h2 class="own-app-title" id="app-wire-title">${t('apv.wire_write_title', 'Connect {app} and {to}?', { app: source, to: target })}</h2>
    <p class="own-app-help">${t('apv.wire_write_where', 'Kiboto writes these details into the settings of {target} ({address}), through its own API:', { target, address: plan.target_address || '' })}</p>
    <dl class="adm-wire-filled">${sends.map((f) => {
      const label =
        f.key === 'api_key'
          ? t('apv.wire_write_key', 'API key of {app}', { app: source })
          : t('apv.wire_write_address', 'Address of {app}', { app: source });
      return html`<div class="adm-wire-fact"><dt>${label}</dt><dd><code>${f.value}</code></dd></div>`;
    })}</dl>
    <p class="own-app-help">${t('apv.wire_write_net', 'Both apps also get a network of their own, so {target} reaches {source} by its name. Nothing is sent anywhere else.', { target, source })}</p>
    <div class="own-app-actions">
      <button type="button" class="btn-pill-toggle is-primary" data-wire-send="1">${t('apv.wire_write_send', 'Send to {target}', { target })}</button>
      <button type="button" class="btn-pill-toggle" data-wire-copy-view="1">${t('apv.wire_write_copy', 'Show the details to copy instead')}</button>
      <button type="button" class="btn-pill-toggle" data-wire-cancel="1">${t('common.cancel', 'Cancel')}</button>
    </div>`;
}

async function confirmWrite(name, to, shownName, shownTo, plan) {
  const said = (n) => (n === name ? shownName : n === to ? shownTo : n);
  const { dlg, shut } = wireDialog(writePlanHtml(plan, said));
  const msg = /** @type {HTMLElement} */ (dlg.querySelector('#app-wire-msg'));
  return new Promise((resolve) => {
    dlg.addEventListener('click', async (e) => {
      const el = /** @type {HTMLButtonElement | null} */ (/** @type {HTMLElement} */ (e.target).closest('button'));
      if (!el) return;
      if (el.dataset.wireCancel) {
        shut();
        resolve(false);
      } else if (el.dataset.wireCopyView) {
        shut();
        resolve(await showWiring(name, to, shownName, shownTo, false));
      } else if (el.dataset.wireSend) {
        el.disabled = true;
        msg.textContent = t('apv.wire_write_sending', 'Sending…');
        try {
          const res = await api.post(`/api/docker/apps/${encodeURIComponent(name)}/wire/write`, {
            to,
            plan_id: plan.plan_id,
          });
          const words = { target: said(plan.target), source: said(plan.source) };
          shut();
          showToast(
            res?.already
              ? t('apv.wire_already', '{target} already has {source} in its settings; nothing was changed.', words)
              : t('apv.wire_written', '{target} now has the address and API key of {source} in its settings.', words),
            'success'
          );
          resolve(true);
        } catch (err) {
          el.disabled = false;
          msg.textContent = t('apv.wire_write_failed', 'Nothing was changed: {error}', {
            error: /** @type {Error} */ (err).message,
          });
        }
      }
    });
    dlg.addEventListener('close', () => resolve(false));
  });
}

/**
 * Connects an installed app to another. Where the receiving app has a documented API for it
 * (Prowlarr's applications, the *arr download clients) Kiboto shows exactly what it will send where
 * and writes it after the person says so; elsewhere it connects them as far as it can (a shared
 * network, the address, the other app's API key read from its own settings) and shows what to paste.
 */
export async function connectApps(name, to, shownName = name, shownTo = to, showKey = false) {
  if (!showKey) {
    // no plan (an older server, or nothing to write): the copy view below says why
    const plan = await api.post(`/api/docker/apps/${encodeURIComponent(name)}/wire/plan`, { to }).catch(() => null);
    if (plan?.can_write) return confirmWrite(name, to, shownName, shownTo, plan);
  }
  return showWiring(name, to, shownName, shownTo, showKey);
}

/** The copy-these-details view: Kiboto does not change the app's own settings. */
async function showWiring(name, to, shownName, shownTo, showKey) {
  let res;
  try {
    res = await api.post(`/api/docker/apps/${encodeURIComponent(name)}/wire`, { to, show_key: showKey });
  } catch (err) {
    showToast(
      t('apv.wire_failed', '{app} could not be connected to {to}: {error}', {
        app: shownName,
        to: shownTo,
        error: /** @type {Error} */ (err).message,
      }),
      'error'
    );
    return false;
  }
  const { dlg, shut } = wireDialog(html`${wiringHtml(res, shownName, shownTo)}
    <div class="own-app-actions"><button type="button" class="btn-pill-toggle is-primary" id="app-wire-done">${t('common.done', 'Done')}</button></div>`);
  dlg.addEventListener('click', async (e) => {
    const el = /** @type {HTMLElement} */ (e.target).closest('button');
    if (!el) return;
    if (el.id === 'app-wire-done') shut();
    else if (el.dataset.wireShow) {
      shut();
      showWiring(name, to, shownName, shownTo, true);
    } else if (el.dataset.wireCopy !== undefined) {
      try {
        await copyText(el.dataset.wireCopy || '');
        const msg = dlg.querySelector('#app-wire-msg');
        if (msg) msg.textContent = t('apv.wire_copied', 'Copied.');
      } catch {
        // the browser refused the clipboard; the text stays on screen to copy by hand
      }
    }
  });
  return true;
}

/** Opens the catalog install of a partner app (its dialog runs the usual checks before an install). */
export async function installPartner(id) {
  const m = await import('./management.js');
  if (typeof m.openAppDeployModal === 'function') await m.openAppDeployModal(id);
}

/**
 * After an install: "Connect Radarr to Prowlarr?" for each partner that is installed, and an install
 * button for each that is not.
 * @param {HTMLElement | null} box
 * @param {string} appId
 * @param {string} name the installed app's name
 * @param {(id: string) => unknown} [install] opens the install dialog of another catalog app
 */
export async function offerWiring(box, appId, name, install) {
  if (!box) return;
  box.hidden = true;
  const app = await catalogApp(appId);
  const wires = (Array.isArray(app?.wires) ? app.wires : []).filter((w) => !w.bundled); // a bundled database is set up already
  if (!wires.length) return;
  const containers = await currentContainers();
  const me = app?.name || name;
  box.innerHTML = html`<div class="adm-trust-head">${t('apv.wire_after', 'Connect it to the apps it works with')}</div>
    ${wires.map((w) => {
      const there = installedName(w.app, containers);
      return there
        ? html`<div class="adm-wire-row"><span>${t('apv.wire_ask', 'Connect {app} to {to}?', { app: me, to: label(w.app) })}</span>
            <button type="button" class="btn-pill-toggle is-small is-primary adm-wire-go" data-to="${there}" data-to-label="${label(w.app)}">${t('apv.wire_go', 'Connect')}</button></div>`
        : html`<div class="adm-wire-row"><span>${t('apv.wire_need', '{to} {role}, and it is not installed.', { to: label(w.app), role: roleText(w) })}</span>
            <button type="button" class="btn-pill-toggle is-small adm-wire-install" data-app="${w.app}">${t('apv.wire_install', 'Install {to}', { to: label(w.app) })}</button></div>`;
    })}`;
  box.hidden = false;
  box.onclick = async (e) => {
    const go = /** @type {HTMLButtonElement | null} */ (/** @type {HTMLElement} */ (e.target).closest('.adm-wire-go'));
    if (go) {
      go.disabled = true;
      await connectApps(name, go.dataset.to || '', me, go.dataset.toLabel || '');
      go.disabled = false;
      return;
    }
    const inst = /** @type {HTMLElement | null} */ (/** @type {HTMLElement} */ (e.target).closest('.adm-wire-install'));
    if (inst && install) install(inst.dataset.app || '');
  };
}

/** Menu items for an installed app: connect it to an installed partner it works with, or install a
 *  partner that is not there yet. */
export function wireItems(row, containers) {
  const index = installedIndex(containers);
  // the containers behind the row: an app row stands for its parts (Radarr and Sonarr can share a stack)
  const names = row && row.__app ? (row.parts || []).map((p) => p.name) : [row && row.name];
  const out = [];
  const offered = new Set();
  for (const app of _catalog) {
    const box = app && Array.isArray(app.wires) && app.wires.length ? index(app) : null;
    if (!box || !names.includes(box.name)) continue;
    for (const w of app.wires.filter((x) => !x.bundled)) {
      const there = installedName(w.app, containers);
      if (!there && _catalog.some((a) => a && a.id === w.app) && !offered.has(w.app)) {
        offered.add(w.app); // "Install Prowlarr", once, however many of the row's parts work with it
        out.push({
          icon: '⬇️',
          label: t('apv.wire_install', 'Install {to}', { to: label(w.app) }),
          onClick: () => installPartner(w.app),
        });
      }
      if (!there || there === box.name) continue;
      out.push({
        icon: '🔗',
        label: t('apv.wire_ask', 'Connect {app} to {to}?', { app: app.name || box.name, to: label(w.app) }),
        onClick: () => connectApps(box.name, there, app.name || box.name, label(w.app)),
      });
    }
  }
  return out;
}
