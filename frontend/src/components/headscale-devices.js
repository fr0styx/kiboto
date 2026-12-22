/**
 * People's devices on this NAS's own private network (Headscale, batch H4), shown only while its
 * server is on: My account › Connected services › Devices away from home (each person's own), a
 * section on a person's page in People (administrators), and the Add a device window: the server's
 * address as a QR code, steps for each system, a single-use key that works for 15 minutes (its QR code
 * only on the person's own screen), or a sign-in link the device shows, pasted back here. Devices stay
 * signed in; each shows when it was last seen, and Remove is one tap. Its words are a part of their
 * own (locale-parts.mjs "hsdev"); it imports no module of the windows that use it.
 */
import { api } from '../api.js';
import { formatDateTime, formatTime } from '../format.js';
import { html, raw } from '../html.js';
import { loadTexts, t } from '../i18n.js';
import { showConfirmToast, showToast } from '../toast.js';
import { copyText } from '../utils.js';
import '../styles/headscale-lazy.css'; // its rows and the Add a device window (lookfix-8)

await loadTexts('hsdev');

const DLG_ID = 'hs-dev-dialog';
const POLL_MS = 5000;
export const SYSTEMS = ['android', 'ios', 'macos', 'windows', 'linux', 'tvos'];
/** Systems that take the one-time key (the others sign in on a web page). */
export const TAKES_KEY = ['android', 'macos', 'windows', 'linux'];

/** The address the page reads a person's devices from. */
export function devicesUrl(userId = '') {
  return userId
    ? `/api/network/headscale/devices/people/${encodeURIComponent(userId)}`
    : '/api/network/headscale/devices';
}

/** A system's name in the picker. */
export function systemName(os) {
  return (
    {
      android: t('hsdv.os_android', 'Android phone or tablet'),
      ios: t('hsdv.os_ios', 'iPhone or iPad'),
      macos: t('hsdv.os_macos', 'Mac (macOS)'),
      windows: t('hsdv.os_windows', 'Windows PC'),
      linux: t('hsdv.os_linux', 'Linux computer'),
      tvos: t('hsdv.os_tvos', 'Apple TV'),
    }[os] || os
  );
}

/** The system this browser runs on, as a first guess for the person's own device. */
export function guessSystem(ua = globalThis.navigator?.userAgent || '') {
  if (/Android/i.test(ua)) return 'android';
  if (/iPhone|iPad|iPod/i.test(ua)) return 'ios';
  if (/Macintosh|Mac OS X/i.test(ua)) return 'macos';
  if (/Windows/i.test(ua)) return 'windows';
  if (/Linux|X11/i.test(ua)) return 'linux';
  return 'android';
}

/** What to do on that system, one line a step. */
export function stepsFor(os) {
  const install = t('hsdv.install', 'Install the Tailscale app from the app store, if it isn’t there yet.');
  const paste = t('hsdv.paste_step', 'When it opens a sign-in page, copy that page’s link and paste it below.');
  const steps = {
    android: [
      install,
      t(
        'hsdv.android_1',
        'In Tailscale, open Settings › Accounts, tap the three dots and choose Use an alternate server. Enter the address above.'
      ),
      t('hsdv.android_2', 'In the same menu, choose Use an auth key and enter the key below.'),
    ],
    ios: [
      install,
      t(
        'hsdv.ios_1',
        'In Tailscale, tap the account icon, then Log in…, then the menu at the top right: Use custom coordination server. Enter the address above.'
      ),
      paste,
    ],
    macos: [t('hsdv.mac_1', 'Install Tailscale for Mac.'), t('hsdv.mac_2', 'Open Terminal and run the command below.')],
    windows: [
      t('hsdv.win_1', 'Install Tailscale for Windows.'),
      t('hsdv.win_2', 'Open Command Prompt or PowerShell and run the command below.'),
    ],
    linux: [
      t('hsdv.linux_1', 'Install Tailscale with your system’s package manager.'),
      t('hsdv.linux_2', 'Run the command below in a terminal (with sudo).'),
    ],
    tvos: [
      install,
      t(
        'hsdv.tv_1',
        'Before signing in: open the TV’s Settings › Apps › Tailscale and set Alternate coordination server URL to the address above.'
      ),
      t(
        'hsdv.tv_2',
        'Open Tailscale and choose Log in. Scan the TV’s code with your phone, copy the link it opens and paste it below.'
      ),
    ],
  };
  return steps[os] || steps.android;
}

/** The one command that joins a computer, with the server and its key; "" for phones and TVs. */
export function commandFor(os, url, key) {
  if (!url || !key) return '';
  if (os === 'linux') return `sudo tailscale up --login-server=${url} --auth-key=${key}`;
  if (os === 'macos' || os === 'windows') return `tailscale login --login-server=${url} --auth-key=${key}`;
  return '';
}

/** A QR code of our own text (the qrcode library draws it as SVG). */
export async function qrSvg(text) {
  try {
    const { default: QRCode } = await import('qrcode');
    return raw(await QRCode.toString(text, { type: 'svg', margin: 1, width: 148 }));
  } catch {
    return '';
  }
}

/** When a device was last seen, in a few words. */
export function seenWords(d) {
  if (d.online) return t('hsdv.online', 'Online now');
  if (!d.last_seen) return t('hsdv.never_seen', 'Not seen yet');
  return t('hsdv.last_seen', 'Last seen {when}', { when: formatDateTime(d.last_seen * 1000) });
}

/** A phone or a computer, guessed from the device's name (the server keeps no system for it). */
export function deviceIcon(d) {
  return /phone|iphone|ipad|pixel|android|galaxy|tablet|mobile/i.test(`${d.name} ${d.hostname}`) ? '📱' : '💻';
}

/** One device (the PeopleDevicesAway board): an icon, its name and tags, address and when seen, Remove. */
export function deviceHtml(d) {
  const tags = [
    d.unseen
      ? html`<span class="kb-tag kb-tag--warn">${t('hsdv.unseen', 'Not seen for 90 days: remove it if it’s gone')}</span>`
      : '',
    d.expired ? html`<span class="kb-tag kb-tag--warn">${t('hsdv.expired', 'Signed out')}</span>` : '',
  ];
  const parts = [
    d.hostname !== d.name ? html`<span>${d.hostname}</span>` : '',
    d.ip ? html`<code>${d.ip}</code>` : '',
    html`<span class="${d.online ? 'hsd-online' : ''}">${seenWords(d)}</span>`,
  ].filter(Boolean);
  return html`<div class="hsd-row" data-hsd-device="${d.id}">
    <span class="hsd-ic" aria-hidden="true">${deviceIcon(d)}</span>
    <div class="hsd-text">
      <div class="hsd-name"><code>${d.name || d.hostname}</code> ${tags}</div>
      <div class="hsd-sub">${parts.map((x, i) => html`${i ? ' · ' : ''}${x}`)}</div>
    </div>
    <button type="button" class="btn-pill-toggle is-small" data-hsd-remove="${d.id}" data-hsd-name="${d.name}">
      ${t('hsdv.remove', 'Remove')}
    </button>
  </div>`;
}

/** The list and its buttons. who: the person's name on an administrator's view ("" for your own). */
export function devicesHtml(st, who = '') {
  if (!st || !st.on) return '';
  if (!st.running)
    return html`<p class="hsd-hint">${t('hsdv.not_running', 'The remote access server is not running right now.')}</p>`;
  const list = st.devices || [];
  const empty = html`<p class="hsd-hint">
    ${who ? t('hsdv.none_theirs', 'No devices yet.') : t('hsdv.none', 'None yet. Add your phone or laptop to reach this NAS from anywhere.')}
  </p>`;
  const rules = st.rules_error
    ? html`<p><span class="kb-tag kb-tag--warn">${t('hsdv.rules_refused', 'The server refused the newest access rules; the ones before stay in force: {error}', { error: st.rules_error })}</span></p>`
    : '';
  const add = st.can_add
    ? html`<button type="button" class="btn-pill-toggle is-small is-primary" data-hsd-add>${t('hsdv.add', 'Add a device…')}</button>`
    : '';
  const all =
    who && list.length > 1
      ? html`<button type="button" class="btn-pill-toggle is-small is-danger" data-hsd-remove-all>${t('hsdv.remove_all', 'Remove all of {name}’s devices', { name: who })}</button>`
      : '';
  let note = '';
  if (!st.group)
    note = html`<p class="hsd-hint">${t('hsdv.no_devices', 'Guests have no devices on the private network.')}</p>`;
  else if (!st.can_add)
    note = html`<p class="hsd-hint">${t('hsdv.ask_admin', 'An administrator adds your devices, in People.')}</p>`;
  return html`${rules}${list.length ? html`<div class="hsd-list">${list.map(deviceHtml)}</div>` : empty}${note}
    ${add || all ? html`<div class="hsd-acts">${add}${all}</div>` : ''}`;
}

/** The Add a device window's body. v: {os, url, key, until, own, qrUrl, qrKey, added, closed}. */
export function addHtml(v) {
  if (v.added && v.added.length)
    return html`<p><span class="kb-tag kb-tag--ok" role="status">${t('hsdv.added', 'Added: {names}', { names: v.added.join(', ') })}</span></p>`;
  if (v.closed)
    return html`<p role="status">${t('hsdv.closed', 'This window has closed and its key no longer works. Open Add a device again.')}</p>`;
  const cmd = commandFor(v.os, v.url, v.key);
  const takesKey = TAKES_KEY.includes(v.os);
  return html`<label class="hsd-field"
      ><span>${t('hsdv.which', 'Which device?')}</span>
      <select class="tz-select-input" data-hsd-os>
        ${SYSTEMS.map((os) => html`<option value="${os}" ${os === v.os ? 'selected' : ''}>${systemName(os)}</option>`)}
      </select>
    </label>
    <div class="hsd-addr">
      ${v.qrUrl ? html`<div class="remote-qr hs-qr" role="img" aria-label="${t('hsdv.qr_url', 'Code with the server’s address')}">${v.qrUrl}</div>` : ''}
      <div class="hsd-addr-text">
        <span class="hsd-label">${t('hsdv.address', 'The server’s address:')}</span>
        <code class="hsd-url" data-hsd-url>${v.url}</code>
        <button type="button" class="btn-pill-toggle is-small" data-hsd-copy="url">${t('hsdv.copy_address', 'Copy the address')}</button>
      </div>
    </div>
    <ol class="kb-zvpn-steps hsd-steps">${stepsFor(v.os).map((s) => html`<li>${s}</li>`)}</ol>
    ${
      takesKey
        ? html`<div class="hsd-field">
            <span>${t('hsdv.onetime', 'One-time key (works once, until {time}):', { time: formatTime(v.until * 1000) })}</span>
            <div class="hsd-key">
              <code data-hsd-key>${cmd || v.key}</code>
              <button type="button" class="btn-pill-toggle is-small" data-hsd-copy="${cmd ? 'cmd' : 'key'}">
                ${cmd ? t('hsdv.copy_cmd', 'Copy the command') : t('hsdv.copy_code', 'Copy the one-time code')}
              </button>
            </div>
          </div>
          ${v.own && v.qrKey && v.os === 'android' ? html`<div class="remote-qr hs-qr" role="img" aria-label="${t('hsdv.qr_onetime', 'QR code of the one-time sign-in')}">${v.qrKey}</div>` : ''}`
        : html`<p class="hsd-hint">${t('hsdv.window_until', 'This window stays open until {time}.', { time: formatTime(v.until * 1000) })}</p>`
    }
    <form class="hsd-field" data-hsd-paste>
      <label for="hsd-code">${t('hsdv.paste', 'The sign-in link the device showed')}</label>
      <div class="hsd-key">
        <input type="text" class="tz-text-input" id="hsd-code" name="code" autocomplete="off" spellcheck="false" maxlength="600" required>
        <button type="submit" class="btn-pill-toggle is-small">${t('hsdv.paste_add', 'Add this device')}</button>
      </div>
    </form>
    <p class="hsd-hint">${t('hsdv.watching', 'The device shows up here once it has joined.')}</p>`;
}

/**
 * Opens Add a device for yourself (userId "") or, for an administrator, another person.
 * @param {{ userId?: string, name?: string, after?: () => any, http?: any }} [opts]
 */
export async function openAddDevice({ userId = '', name = '', after = () => {}, http = api } = {}) {
  const body = userId ? { user_id: userId } : {};
  let got;
  try {
    got = await http.post('/api/network/headscale/devices/add', body);
  } catch (err) {
    showToast(/** @type {Error} */ (err).message || String(err), 'error');
    return null;
  }
  const own = !userId;
  const v = {
    os: own ? guessSystem() : 'android',
    url: got.url,
    key: got.key,
    until: got.until,
    own,
    qrUrl: await qrSvg(got.url),
    qrKey: own ? await qrSvg(got.key) : '',
    added: /** @type {string[]} */ ([]),
    closed: false,
  };
  document.getElementById(DLG_ID)?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = DLG_ID;
  dlg.className = 'drive-guide hs-dialog';
  dlg.setAttribute('aria-labelledby', 'hsd-dlg-title');
  const title = own ? t('hsdv.add_title', 'Add a device') : t('hsdv.add_for', 'Add a device for {name}', { name });
  const draw = () => {
    dlg.innerHTML = html`<h2 id="hsd-dlg-title" class="drive-guide-title">${title}</h2>
      <div class="hs-body" data-hsd-body>${addHtml(v)}</div>
      <div class="drive-guide-actions">
        <button type="button" class="btn-pill-toggle" data-hsd-close>${t('hsdv.close', 'Close')}</button>
      </div>`;
  };
  const timer = setInterval(async () => {
    try {
      const st = await http.get(devicesUrl(userId));
      if (st.added && st.added.length) v.added = st.added;
      else if (!st.window) v.closed = true;
      else return;
      clearInterval(timer);
      v.key = ''; // no longer kept in the page
      draw();
      await after();
    } catch {
      /* the next look tries again */
    }
  }, POLL_MS);
  let done = false;
  const finish = async () => {
    if (done) return;
    done = true;
    clearInterval(timer);
    v.key = '';
    dlg.remove();
    if (!v.added.length && !v.closed) await http.post('/api/network/headscale/devices/close', body).catch(() => {});
    await after();
  };
  dlg.addEventListener('close', finish);
  dlg.addEventListener('change', (e) => {
    const el = /** @type {HTMLSelectElement} */ (e.target);
    if (!el.matches?.('[data-hsd-os]')) return;
    v.os = el.value;
    draw();
    /** @type {HTMLElement | null} */ (dlg.querySelector('[data-hsd-os]'))?.focus();
  });
  dlg.addEventListener('click', async (e) => {
    const b = e.target instanceof Element ? e.target.closest('[data-hsd-close], [data-hsd-copy]') : null;
    if (!b) return;
    if (b.hasAttribute('data-hsd-close')) {
      dlg.close?.();
      await finish();
      return;
    }
    const what = /** @type {HTMLElement} */ (b).dataset.hsdCopy;
    const text = what === 'url' ? v.url : what === 'cmd' ? commandFor(v.os, v.url, v.key) : v.key;
    await copyText(text);
    showToast(t('hsdv.copied', 'Copied.'), 'success');
  });
  dlg.addEventListener('submit', async (e) => {
    const form = /** @type {HTMLFormElement} */ (e.target);
    if (!form.matches?.('[data-hsd-paste]')) return;
    e.preventDefault();
    const input = /** @type {HTMLInputElement} */ (form.elements.namedItem('code'));
    try {
      const r = await http.post('/api/network/headscale/devices/register', { ...body, code: input.value.trim() });
      clearInterval(timer);
      v.added = [r.device?.name || r.device?.hostname || ''];
      v.key = '';
      draw();
      await after();
    } catch (err) {
      showToast(/** @type {Error} */ (err).message || String(err), 'error');
    }
  });
  draw();
  document.body.append(dlg);
  if (typeof dlg.showModal === 'function') dlg.showModal();
  return dlg;
}

/** Wires a devices list in `mount`: Add, Remove and Remove all; `reload()` draws it again. */
function bindList(mount, { userId = '', name = '', reload, http }) {
  if (mount.dataset.hsdBound) return;
  mount.dataset.hsdBound = '1';
  const body = userId ? { user_id: userId } : {};
  mount.addEventListener('click', (e) => {
    const b =
      e.target instanceof Element ? e.target.closest('[data-hsd-add], [data-hsd-remove], [data-hsd-remove-all]') : null;
    if (!b) return;
    const el = /** @type {HTMLElement} */ (b);
    if (el.hasAttribute('data-hsd-add')) {
      openAddDevice({ userId, name, after: reload, http });
      return;
    }
    const every = el.hasAttribute('data-hsd-remove-all');
    const device = el.dataset.hsdName || '';
    const ask = every
      ? t('hsdv.remove_all_ask', 'Remove all of {name}’s devices? Each has to be added again to come back.', { name })
      : t('hsdv.remove_ask', 'Remove {device}? It has to be added again to come back.', { device });
    showConfirmToast(t('hsdv.remove', 'Remove'), ask, async () => {
      try {
        await http.post(
          '/api/network/headscale/devices/remove',
          every ? { ...body, every: true } : { ...body, device_id: el.dataset.hsdRemove }
        );
        showToast(t('hsdv.removed', 'Removed.'), 'success');
        await reload();
      } catch (err) {
        showToast(/** @type {Error} */ (err).message || String(err), 'error');
      }
    });
  });
}

/** The section in My account › Connected services, made here (the window's markup stays as small as it is). */
function mySection(root) {
  const found = /** @type {HTMLElement | null} */ (root.getElementById('account-hsdev-mount'));
  const group = root.getElementById('acc-g-services');
  if (found || !group) return found;
  const section = root.createElement('section');
  section.className = 'account-section';
  section.setAttribute('aria-labelledby', 'acc-hsdev-title');
  section.innerHTML = html`<h4 id="acc-hsdev-title" class="account-h" data-i18n="hsdv.title">${t('hsdv.title', 'Devices away from home')}</h4>
    <p class="acc-row-sub">${t('hsdv.intro', 'Phones and laptops on this NAS’s own private network reach it from anywhere.')}</p>
    <div id="account-hsdev-mount" aria-live="polite"></div>`;
  group.insertBefore(section, group.querySelector('[data-admin-only]'));
  return /** @type {HTMLElement | null} */ (section.querySelector('#account-hsdev-mount'));
}

/**
 * My account › Devices away from home, for everyone with devices, only while the server is on.
 * @param {Document} [root]
 */
export async function installMyDevices(root = document, http = api) {
  const st = await http.get(devicesUrl()).catch(() => null);
  if (!st || !st.on || (!st.group && !(st.devices || []).length)) {
    root.getElementById('account-hsdev-mount')?.closest('section')?.remove();
    return null;
  }
  const mount = mySection(root);
  if (!mount) return null;
  const reload = async () => {
    const now = await http.get(devicesUrl()).catch(() => null);
    if (now) mount.innerHTML = devicesHtml(now);
  };
  mount.innerHTML = devicesHtml(st);
  bindList(mount, { reload, http });
  return mount;
}

/**
 * A person's page in People: their devices, for an administrator, only while the server is on.
 * @param {HTMLElement | null} page the person's page
 * @param {{ id: string, username?: string, display_name?: string }} user
 */
export async function installDevicesFor(page, user, http = api) {
  if (!page || !user) return null;
  const url = devicesUrl(user.id);
  const st = await http.get(url).catch(() => null);
  if (!st || !st.on || (!st.group && !(st.devices || []).length)) return null;
  const name = user.display_name || user.username || '';
  let section = /** @type {HTMLElement | null} */ (page.querySelector('[data-hsd-person]'));
  if (!section) {
    section = document.createElement('section');
    section.className = 'pp-section';
    section.dataset.hsdPerson = '';
    section.setAttribute('aria-labelledby', 'pp-hsdev-h');
    section.innerHTML = html`<h4 class="pp-h" id="pp-hsdev-h">${t('hsdv.title', 'Devices away from home')}</h4><div data-hsd-mount></div>`;
    const after = page.querySelector('[aria-labelledby="pp-signin"]');
    if (after) after.insertAdjacentElement('afterend', section);
    else page.append(section);
  }
  const mount = /** @type {HTMLElement} */ (section.querySelector('[data-hsd-mount]'));
  const reload = async () => {
    const now = await http.get(url).catch(() => null);
    if (now) mount.innerHTML = devicesHtml(now, name);
  };
  mount.innerHTML = devicesHtml(st, name);
  bindList(mount, { userId: user.id, name, reload, http });
  return section;
}
