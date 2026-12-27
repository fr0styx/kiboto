/**
 * Install on a PC (ADR 0032, pxe-1): Kiboto OS starts a PC on the home network from the network and
 * installs Kiboto OS on it. Administrators only, off by default, Kiboto OS only (Companion: not yet).
 *
 * The safety rules are the server's (backend/services/netboot.py): the network starter answers only
 * a PC an administrator readied (with their password and a confirmation), only once, for 30 minutes;
 * every menu starts the PC's own disk by itself after 30 seconds. This window draws what the server
 * says and sends what the administrator chose. Opened from Start (#/vms/netboot). Loaded on demand.
 * pxe-2: "Install another system" lists the catalog systems a PC can install (netboot-systems.js).
 */
import '../../styles/drive-tools-lazy.css';
import '../../styles/netboot-lazy.css';
import { api } from '../../api.js';
import { isSwrSame, readSwr, writeSwr } from '../../app-swr.js';
import { html } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { showConfirmToast, showToast } from '../../toast.js';
import { askElevationPassword } from '../elevation-password.js';
import { catalogJobText, checking, chooserHtml, systemsButtonHtml, systemsErrorText } from './netboot-systems.js';

await loadTexts('netboot');

const URL = '/api/netboot';
const PASSWORD_NEEDED = 'netboot_password_needed'; // gitleaks:allow (an error code)
const POLL_MS = 3000;

/** A refusal in the reader's language, by the server's code; the server's English otherwise. */
export function errorText(err) {
  const code = String(/** @type {any} */ (err)?.error || '');
  const words = {
    netboot_edition: () => t('nbt.e_edition', 'Not available in Kiboto Companion yet.'),
    netboot_off: () => t('nbt.e_off', 'Turn on Install on a PC first.'),
    netboot_port: () => t('nbt.e_port', 'That network port is not connected to a home network now.'),
    netboot_known_mac: () => t('nbt.e_known', 'A PC with that network card address is already listed.'),
    netboot_own_mac: () => t('nbt.e_own', 'That is this Kiboto’s own network card.'),
    netboot_busy: () => t('nbt.e_busy', 'This PC already has a job. Stop it first.'),
    netboot_too_many: () => t('nbt.e_many', 'Too many PCs. Stop or remove one first.'),
    netboot_not_ready: () => t('nbt.e_not_ready', 'Kiboto’s install files could not be made ready. Try again later.'),
    netboot_failed: () =>
      t('nbt.e_failed', 'The network starter did not start. Another program may answer PCs on this network.'),
  };
  if (code in words) return words[code]();
  return systemsErrorText(code) || /** @type {any} */ (err)?.message || String(err);
}

/** How long until a time (seconds since 1970), as m:ss. */
export function leftText(until, now = Date.now() / 1000) {
  const s = Math.max(0, Math.round(Number(until) - now));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

/** The firmware a PC said it has, in words. */
export function firmwareText(fw) {
  if (fw === 'uefi') return t('nbt.fw_uefi', 'UEFI');
  if (fw === 'bios') return t('nbt.fw_bios', 'BIOS (legacy)');
  return t('nbt.fw_unknown', 'Not known yet');
}

/** A PC's live job, in words: waiting for it, started, or ''. */
export function jobText(job, now = Date.now() / 1000) {
  if (!job) return '';
  if (job.state === 'armed')
    return t('nbt.j_armed', 'Ready. Start the PC from the network within {left}.', {
      left: leftText(job.expires_at, now),
    });
  if (job.state === 'started' && job.what?.kind === 'catalog') return catalogJobText(job);
  if (job.state === 'started') {
    const n = (job.fetched || []).length;
    return n
      ? t('nbt.j_files', 'Started. The installer is loading ({n} of 3 files).', { n })
      : t('nbt.j_started', 'Started. The PC shows its menu now.');
  }
  return '';
}

/** A finished job, in words. */
export function endedText(job) {
  if (job.state === 'expired') return t('nbt.j_expired', 'Not started in time');
  if (job.state === 'stopped') return t('nbt.j_stopped', 'Stopped');
  return t('nbt.j_ended', 'Done');
}

const live = (data, id) => (data?.jobs || []).find((j) => j.machine === id && ['armed', 'started'].includes(j.state));

function machineHtml(m, data, state = {}) {
  const job = live(data, m.id);
  const last = (data?.jobs || []).filter((j) => j.machine === m.id && !['armed', 'started'].includes(j.state)).pop();
  return html`<li class="nbt-pc" data-nbt-row="${m.id}">
    <div class="nbt-what">
      <span class="nbt-name" translate="no">${m.name}</span>
      <span class="nbt-meta"><span translate="no">${m.mac}</span> · ${firmwareText(m.firmware)}</span>
      ${job ? html`<span class="nbt-live" role="status">${jobText(job)}</span>` : ''}
      ${!job && last ? html`<span class="nbt-meta">${t('nbt.last', 'Last time: {what}', { what: endedText(last) })}</span>` : ''}
    </div>
    <div class="nbt-acts">
      ${
        job
          ? html`<button type="button" class="btn-pill-toggle" data-nbt-stop="${m.id}">${t('nbt.stop', 'Stop')}</button>`
          : html`<button type="button" class="btn-pill-toggle is-primary" data-nbt-arm="${m.id}">${t('nbt.arm', 'Install Kiboto OS')}</button>
            ${systemsButtonHtml(m)}
            <button type="button" class="btn-pill-toggle" data-nbt-remove="${m.id}">${t('nbt.remove', 'Remove')}</button>`
      }
    </div>
    ${!job && state.choose === m.id ? chooserHtml(m, state.systems) : ''}
  </li>`;
}

function seenHtml(data) {
  const look = Number(data?.look_until) || 0;
  if (!look)
    return html`<p class="nbt-hint">${t('nbt.look_lead', 'Not sure of a PC’s network card address? Look for PCs, then start the PC from the network: it shows up here. Nothing is answered while looking.')}</p>
      <button type="button" class="btn-pill-toggle" data-nbt-look="1">${t('nbt.look', 'Look for PCs')}</button>`;
  const seen = (data?.seen || []).filter((s) => !s.known);
  return html`<p class="nbt-live" role="status">${t('nbt.looking', 'Looking for PCs for {left}. Start the PC and choose network boot in its start menu.', { left: leftText(look) })}</p>
    ${
      seen.length
        ? html`<ul class="nbt-list">${seen.map(
            (s) => html`<li class="nbt-pc">
              <div class="nbt-what"><span translate="no">${s.mac}</span><span class="nbt-meta">${firmwareText(s.firmware)}</span></div>
              <div class="nbt-acts"><button type="button" class="btn-pill-toggle is-primary" data-nbt-take="${s.mac}" data-nbt-fw="${s.firmware}">${t('nbt.add_this', 'Add this PC')}</button></div>
            </li>`
          )}</ul>`
        : html`<p class="nbt-hint">${t('nbt.none_seen', 'No PC has asked yet.')}</p>`
    }
    <button type="button" class="btn-pill-toggle" data-nbt-look="0">${t('nbt.look_stop', 'Stop looking')}</button>`;
}

function offHtml(data) {
  const ports = data?.ports || [];
  return html`<p>${t('nbt.off_lead', 'Install Kiboto OS on another PC at home over the network, with no USB stick. Turning this on downloads Debian’s network installer (about 65 MB) and checks it with Debian’s signing key.')}</p>
    <ul class="drive-guide-steps">
      <li>${t('nbt.rule_once', 'Only a PC you ready here is answered, once, for 30 minutes.')}</li>
      <li>${t('nbt.rule_disk', 'Its menu starts the PC’s own disk by itself after 30 seconds.')}</li>
      <li>${t('nbt.rule_router', 'Your router keeps handing out addresses. Kiboto only tells the readied PC where to start.')}</li>
    </ul>
    ${
      ports.length
        ? html`<label class="nbt-field">${t('nbt.port', 'Home network port')}
            <select data-nbt-port>${ports.map((p) => html`<option value="${p.interface}">${p.interface} · ${p.network}</option>`)}</select>
          </label>
          <div class="drive-guide-actions"><button type="button" class="btn-pill-toggle is-primary" data-nbt-on>${t('nbt.turn_on', 'Turn on')}</button></div>`
        : html`<p class="nbt-hint">${t('nbt.no_port', 'No network port of this Kiboto is on a home network now.')}</p>`
    }`;
}

function prepareHtml(p) {
  if (p?.state === 'failed')
    return html`<p class="nbt-bad" role="alert">${t('nbt.prep_failed', 'Getting ready failed: {error}', { error: p.error || '' })}</p>
      <button type="button" class="btn-pill-toggle" data-nbt-on>${t('nbt.retry', 'Try again')}</button>`;
  const step =
    p?.state === 'packages'
      ? t('nbt.prep_packages', 'Installing Debian’s network starter (dnsmasq and iPXE)…')
      : t('nbt.prep_download', 'Downloading and checking Debian’s network installer…');
  return html`<p class="nbt-live" role="status">${step}</p>`;
}

function readyHtml(data, state) {
  const pcs = data?.machines || [];
  return html`<h3 class="nbt-h">${t('nbt.pcs', 'PCs')}</h3>
    ${pcs.length ? html`<ul class="nbt-list">${pcs.map((m) => machineHtml(m, data, state))}</ul>` : html`<p class="nbt-hint">${t('nbt.no_pcs', 'No PCs yet. Add one by its network card address, or look for it.')}</p>`}
    <form class="nbt-add" data-nbt-add>
      <label class="nbt-field">${t('nbt.name', 'Name')}<input name="name" maxlength="60" required value="${state.name || ''}" /></label>
      <label class="nbt-field">${t('nbt.mac', 'Network card address')}<input name="mac" required maxlength="17" pattern="[0-9A-Fa-f]{2}([:\\-]?[0-9A-Fa-f]{2}){5}" placeholder="52:54:00:12:34:56" value="${state.mac || ''}" translate="no" /></label>
      <button type="submit" class="btn-pill-toggle">${t('nbt.add', 'Add PC')}</button>
    </form>
    <h3 class="nbt-h">${t('nbt.find', 'Find a PC')}</h3>
    ${seenHtml(data)}`;
}

/** The whole window's body. `state`: {error, name, mac, choose, systems}. */
export function bodyHtml(data, state = {}) {
  let main = html`<p class="nbt-hint">${t('nbt.loading', 'Loading…')}</p>`;
  if (data && !data.edition_ok)
    main = html`<p>${t('nbt.companion', 'Installing on a PC over the network is not available in Kiboto Companion yet. It needs Kiboto OS.')}</p>`;
  else if (data && !data.enabled) main = offHtml(data);
  else if (data && data.prepare?.state !== 'ready') main = prepareHtml(data.prepare);
  else if (data) main = readyHtml(data, state);
  return html`<h2 id="nbt-title" class="drive-guide-title">${t('nbt.title', 'Install on a PC')}</h2>
    <p class="drive-guide-who">${t('nbt.lead', 'Start a PC at home from the network and install Kiboto OS on it. Its own installer asks which disk to use before anything is written.')}</p>
    ${main}
    <p class="dmf-error nbt-bad" role="alert" ${state.error ? '' : 'hidden'}>${state.error || ''}</p>
    <div class="drive-guide-actions">
      ${data?.enabled ? html`<button type="button" class="btn-pill-toggle" data-nbt-off>${t('nbt.turn_off', 'Turn off')}</button>` : ''}
      <button type="button" class="btn-pill-toggle" data-nbt-close>${t('dg.close', 'Close')}</button>
    </div>`;
}

let _dlg = null;
let _data = null;
let _timer = 0;
let _loadSeq = 0;
/** @type {any} */
let _lastDrawn = null;
const _state = { error: '', name: '', mac: '', choose: '', systems: null };

function draw() {
  if (!_dlg) return;
  _lastDrawn = { data: _data, state: { ..._state } };
  _dlg.innerHTML = bodyHtml(_data, _state);
}

function busy(data) {
  if (!data?.enabled) return false;
  if (['packages', 'download'].includes(data.prepare?.state)) return true;
  if (_state.choose && checking(_state.systems)) return true;
  return Boolean(Number(data.look_until) || (data.jobs || []).some((j) => ['armed', 'started'].includes(j.state)));
}

async function load({ fromAction = false } = {}) {
  const seq = ++_loadSeq;
  const dlg = _dlg;
  let changed = true;
  try {
    const [next, systems] = await Promise.all([
      api.get(`${URL}?service=${Number(_data?.look_until) ? 1 : 0}`),
      _state.choose ? api.get(`${URL}/systems`) : Promise.resolve(null),
    ]);
    if (seq !== _loadSeq || _dlg !== dlg) return;
    writeSwr('netboot:status', next);
    _data = next;
    if (_state.choose) _state.systems = systems;
    if (!fromAction) _state.error = '';
    changed = !_lastDrawn || !isSwrSame(_lastDrawn, { data: _data, state: _state });
  } catch (e) {
    if (seq !== _loadSeq || _dlg !== dlg) return;
    const status = Number(/** @type {any} */ (e)?.status || 0);
    if (status === 401 || status === 403) _data = null;
    _state.error = errorText(e);
  }
  if (changed) draw();
  clearTimeout(_timer);
  if (busy(_data)) _timer = window.setTimeout(() => _dlg && load(), POLL_MS);
}

/** Sends a step; asks for the password when the server says so. */
async function send(url, body = {}, method = 'post') {
  _state.error = '';
  const go = (extra) => api[method](url, { ...body, ...extra });
  try {
    try {
      return await go({});
    } catch (e) {
      if (/** @type {any} */ (e)?.error !== PASSWORD_NEEDED) throw e;
      return await askElevationPassword(
        { code_needed: Boolean(/** @type {any} */ (e)?.body?.code_needed) },
        (creds) => go(creds),
        {
          title: t('nbt.pw_title', 'Confirm with your password'),
          body: t('nbt.pw_body', 'This starts a service that answers PCs on your home network.'),
          password: t('adminpw.password', 'Your password'),
          allow: t('adminpw.ok', 'Confirm'),
        }
      );
    }
  } catch (e) {
    if (/** @type {any} */ (e)?.error !== 'cancelled') _state.error = errorText(e);
    return null;
  } finally {
    await load({ fromAction: true });
  }
}

function onClick(e) {
  const button = /** @type {HTMLButtonElement | null} */ (/** @type {HTMLElement} */ (e.target).closest('button'));
  if (!button || button.type === 'submit') return;
  const d = button.dataset;
  if (d.nbtClose !== undefined) return void close();
  if (d.nbtOn !== undefined) {
    const port = /** @type {HTMLSelectElement | null} */ (_dlg?.querySelector('[data-nbt-port]'));
    return void send(`${URL}/enable`, { interface: port?.value || _data?.interface || '' });
  }
  if (d.nbtOff !== undefined)
    return void showConfirmToast(
      t('nbt.off_title', 'Turn off Install on a PC?'),
      t('nbt.off_msg', 'Every readied PC stops being answered. The PCs you added stay listed.'),
      () => send(`${URL}/disable`),
      null,
      { okText: t('nbt.turn_off', 'Turn off') }
    );
  if (d.nbtLook) return void send(`${URL}/look`, { on: d.nbtLook === '1' });
  if (d.nbtArm) return void send(`${URL}/machines/${d.nbtArm}/arm`, { what: 'kiboto_os' });
  if (d.nbtStop) return void send(`${URL}/machines/${d.nbtStop}/stop`);
  if (d.nbsOpen) {
    Object.assign(_state, { choose: d.nbsOpen, systems: null });
    draw();
    return void load();
  }
  if (d.nbsClose !== undefined) {
    _state.choose = '';
    return void draw();
  }
  if (d.nbsCheck) return void send(`${URL}/systems/${d.nbsCheck}/check`);
  if (d.nbsArm)
    return void send(`${URL}/machines/${d.nbsPc}/arm`, { what: 'catalog', ref: d.nbsArm }).then((done) => {
      if (done) {
        _state.choose = '';
        draw();
      }
    });
  if (d.nbtRemove) return void send(`${URL}/machines/${d.nbtRemove}`, {}, 'delete');
  if (d.nbtTake) {
    _state.mac = d.nbtTake;
    draw();
    /** @type {HTMLInputElement | null} */ (_dlg?.querySelector('[data-nbt-add] input[name="name"]'))?.focus();
  }
}

async function onSubmit(e) {
  e.preventDefault();
  const form = /** @type {HTMLFormElement} */ (e.target);
  const fields = new FormData(form);
  _state.name = String(fields.get('name') || '').trim();
  _state.mac = String(fields.get('mac') || '').trim();
  const seen = (_data?.seen || []).find((s) => s.mac === _state.mac.toLowerCase());
  const done = await send(`${URL}/machines`, {
    name: _state.name,
    mac: _state.mac,
    firmware: seen?.firmware || 'unknown',
  });
  if (done) {
    Object.assign(_state, { name: '', mac: '' });
    showToast(t('nbt.added', 'PC added'), 'success');
    draw();
  }
}

function close() {
  /** @type {any} */ (window).kibotoPhoneShell?.clearHeader?.('netboot-dialog');
  clearTimeout(_timer);
  if (_dlg && typeof _dlg.close === 'function' && _dlg.open) _dlg.close();
  _dlg?.remove();
  _dlg = null;
}

/** Opens the window (a dialog over the page; a full sheet on a phone). Returns the dialog. */
export async function openNetboot() {
  close();
  Object.assign(_state, { error: '', name: '', mac: '', choose: '', systems: null });
  const dlg = document.createElement('dialog');
  dlg.id = 'netboot-dialog';
  dlg.className = 'drive-guide dt-dialog nbt-dialog';
  dlg.setAttribute('aria-labelledby', 'nbt-title');
  dlg.addEventListener('click', onClick);
  dlg.addEventListener('submit', onSubmit);
  dlg.addEventListener('cancel', (ev) => {
    ev.preventDefault();
    close();
  });
  _dlg = dlg;
  _lastDrawn = null;
  _data = readSwr('netboot:status')?.data || null;
  /** @type {any} */ (dlg).pageBack = () => {
    if (_state.choose) {
      _state.choose = '';
      draw();
      return true;
    }
    close();
    return true;
  };
  document.body.append(dlg);
  draw();
  if (document.body?.classList.contains('phone-shell')) {
    /** @type {any} */ (window).kibotoPhoneShell?.setHeader?.({
      pageId: 'netboot-dialog',
      title: t('nbt.title', 'Install on a PC'),
      onBack: () => /** @type {any} */ (dlg).pageBack?.(),
    });
  }
  if (typeof dlg.showModal === 'function') dlg.showModal();
  else dlg.setAttribute('open', '');
  await load();
  return dlg;
}
