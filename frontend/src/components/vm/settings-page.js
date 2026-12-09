/**
 * Virtual Machines settings (VM redesign part 2, 9 Dec; mockup VMSettings): the gear in the window
 * opens a full-width page with a back button. "For me" says what this account may do; "Household"
 * holds the switches for every machine, which had no home and no Off (audit problems 1 and 19):
 * Remote desktop, console share links (with the live links and Stop), the hardware check with a real
 * "Check again", the disc images folder, the network new machines get and the backups of all
 * machines. Only an administrator (system:config, as the routes check) gets the switches; anyone else
 * reads the same facts.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { vmState } from './state.js';
import { kvmFix, kvmWords } from './host-words.js';
import { linkRow } from './console-share-dialog.js';
import { userMay } from './rdp-offer.js';
import { mayChangeHost, mayManageVms, mayOpenConsole } from './rights.js';
import { isoDir } from './words.js';
import { closeMachinePage, setLibraryHidden } from './page.js';
import { openAllBackups } from './backups.js';

const errText = (err) => err?.message || err?.detail || '';
const root = () => /** @type {HTMLElement | null} */ (document.getElementById('vm-settings'));

/** Making and stopping share links: the server's MAKER_SCOPES. */
export function mayShareScreens(user = /** @type {any} */ (globalThis).kibotoUser) {
  if (!(user && (user.scopes || user.user?.scopes))) return true;
  return ['vms:manage', 'vms:console', 'system:config'].some((s) => userMay(s, user));
}

/** A switch row: a real checkbox with role="switch" for an administrator, else the state in words. */
function switchRow(id, label, on, note, admin) {
  const state = on ? t('vmset.on', 'On') : t('vmset.off', 'Off');
  return html`<div class="vmset-row">
    <div class="vmset-text">
      <span class="vmset-label" id="vmset-${id}-label">${label}</span>
      <span class="vmx-hint">${note}</span>
    </div>
    ${
      admin
        ? html`<label class="vmset-switch"
            ><input type="checkbox" role="switch" data-set="${id}" aria-labelledby="vmset-${id}-label" ${on ? 'checked' : ''} />
            <span>${state}</span></label
          >`
        : html`<span class="vmset-state">${state}</span>`
    }
  </div>`;
}

function forMeHtml() {
  const can = [t('vmset.can_look', 'See the machines, their state and their settings')];
  if (mayOpenConsole()) can.push(t('vmset.can_screen', 'Open a machine’s screen and text console'));
  if (mayManageVms())
    can.push(t('vmset.can_manage', 'Start, stop, make, change and delete machines, with their snapshots and backups'));
  if (mayChangeHost()) can.push(t('vmset.can_host', 'Change the household switches below'));
  return html`<section class="vmx-panel vmset-part" aria-labelledby="vmset-me">
    <h4 id="vmset-me">${t('vmset.for_me', 'For me')}</h4>
    <p class="vmx-hint">${t('vmset.can_title', 'What you can do here:')}</p>
    <ul class="vmset-can">${can.map((c) => html`<li>${c}</li>`)}</ul>
  </section>`;
}

function kvmHtml(kvm) {
  const ok = kvm?.substate === 'active';
  const fix = ok ? '' : kvmFix(kvm);
  return html`<div class="vmset-row" id="vmset-kvm">
    <div class="vmset-text">
      <span class="vmset-label">${t('vmset.kvm', 'Hardware virtualization')}</span>
      <span class="vmx-hint" role="status">${kvm ? kvmWords(kvm) : t('vmset.kvm_unknown', 'Not checked yet')}</span>
      ${fix ? html`<span class="vmx-hint">${fix}</span>` : ''}
    </div>
    <button type="button" class="btn-pill-toggle is-small" data-set="kvm">${t('vmset.check_again', 'Check again')}</button>
  </div>`;
}

/**
 * What the host has to give machines, said plainly first (it was Settings' "Virtual machine host"
 * tab until setui-b): its processor threads, faster networking and the bridges on the network.
 * @param {any} tel GET /api/vms/telemetry
 */
export function hostHtml(tel) {
  if (!tel) return '';
  /** @type {[string, string][]} */
  const facts = [];
  if (tel.cpu_capacity?.host_threads)
    facts.push([t('mvm.host_threads', 'Processor threads'), String(tel.cpu_capacity.host_threads)]);
  if (typeof tel.vhost_net === 'boolean')
    facts.push([
      t('mvm.vhost', 'Faster networking (vhost-net)'),
      tel.vhost_net ? t('mvm.supported', 'Supported') : t('mvm.vhost_none', 'Not available'),
    ]);
  if (Array.isArray(tel.bridges))
    facts.push([
      t('mvm.bridges', 'Network bridges'),
      tel.bridges.length ? tel.bridges.join(' / ') : t('mvm.bridges_none', 'None found'),
    ]);
  if (!facts.length) return '';
  return html`<div class="vmset-row" id="vmset-host">
    <div class="vmset-text">
      <span class="vmset-label">${t('mgmt.subtab_vms_kvm', 'Virtual machine host')}</span>
      <span class="vmx-hint">${t(
        'mw.hardware_assisted_virtualization_status_vhost_ne',
        'Whether this NAS can run virtual machines at full speed, and what it has to give them. In technical terms: hardware virtualization, faster networking (vhost-net) and memory kept back for the NAS.'
      )}</span>
      <dl class="vmset-facts">${facts.map(([k, v]) => html`<dt>${k}</dt><dd>${v}</dd>`)}</dl>
    </div>
  </div>`;
}

function linksHtml(groups) {
  if (!groups.length) return html`<p class="vmx-hint">${t('vmset.no_links', 'No link is live.')}</p>`;
  return html`${groups.map(
    (g) => html`<div class="vmset-links" data-links-vm="${g.id}">
      <h5>${g.name}</h5>
      <dl class="vmx-facts">${g.links.map((l) => linkRow(l))}</dl>
    </div>`
  )}`;
}

/**
 * The household part.
 * @param {{kvm?: any, desktop?: any, share?: any, links?: any[], tel?: any}} data
 * @param {boolean} admin may change the switches (system:config)
 * @param {boolean} sharer may see and stop the live links
 */
export function householdHtml(data, admin, sharer) {
  const desktop = data.desktop || {};
  const share = data.share || {};
  const desktopNote =
    desktop.enabled && !desktop.running
      ? t('vmset.desktop_down', 'On, but not running yet: Kiboto starts it again when a machine asks for it.')
      : t(
          'vmset.desktop_note',
          'Lets machines be opened with Remote desktop (RDP) in the browser. Off removes its helper.'
        );
  return html`<section class="vmx-panel vmset-part" aria-labelledby="vmset-house">
    <h4 id="vmset-house">${t('vmset.household', 'Household')}</h4>
    <p class="vmx-hint">${t('vmset.house_who', 'For every machine on this NAS. Only administrators can change these.')}</p>
    ${kvmHtml(data.kvm)} ${hostHtml(data.tel)}
    ${switchRow('desktop', t('vmset.desktop', 'Remote desktop'), !!desktop.enabled, desktopNote, admin)}
    ${switchRow(
      'share',
      t('vmset.share', 'Console share links'),
      !!share.allowed,
      t(
        'vmset.share_note',
        'Links that let someone without an account watch or use one machine’s screen for a while. Off stops every live link.'
      ),
      admin
    )}
    ${sharer && share.allowed ? html`<div class="vmset-sub">${linksHtml(data.links || [])}</div>` : ''}
    <div class="vmset-row">
      <div class="vmset-text">
        <span class="vmset-label">${t('vmset.discs', 'Disc images folder')}</span>
        <span class="vmx-hint vmset-path">${isoDir(data.tel)}</span>
      </div>
    </div>
    <div class="vmset-row">
      <div class="vmset-text">
        <span class="vmset-label">${t('vmset.network', 'Network for new machines')}</span>
        <span class="vmx-hint">${t(
          'vmset.network_note',
          'Private: a new machine reaches the internet, and nothing at home reaches it. Some catalog systems choose for themselves: Home Assistant joins the home network.'
        )}</span>
      </div>
    </div>
    <div class="vmset-row">
      <div class="vmset-text">
        <span class="vmset-label">${t('vmset.backups', 'Backups')}</span>
        <span class="vmx-hint">${t('vmset.backups_note', 'Every machine’s backups in one list, those of deleted machines too.')}</span>
      </div>
      <button type="button" class="btn-pill-toggle is-small" data-set="backups">${t('vmx.bk_all', 'Backups of all machines…')}</button>
    </div>
  </section>`;
}

/** The live links of every machine (one read per machine, only when some link is live). */
async function readLinks(share) {
  if (!share?.allowed || !share.live || !mayShareScreens()) return [];
  const groups = [];
  for (const vm of vmState.list || []) {
    const got = await api.get(`/api/vms/${encodeURIComponent(vm.id)}/console-shares`).catch(() => null);
    const links = Array.isArray(got?.links) ? got.links : [];
    if (links.length) groups.push({ id: vm.id, name: vm.name, links });
  }
  return groups;
}

async function readAll() {
  const [desktop, share] = await Promise.all([
    api.get('/api/vm-desktop').catch(() => null),
    mayShareScreens() ? api.get('/api/console-share/settings').catch(() => null) : Promise.resolve(null),
  ]);
  return { kvm: vmState.telemetry?.kvm, tel: vmState.telemetry, desktop, share, links: await readLinks(share) };
}

function draw(el, data) {
  el.innerHTML = html`<div class="vmset-head">
      <button type="button" class="btn-pill-toggle is-small" data-set-back>${t('vmset.back', '‹ Machines')}</button>
      <h3 id="vmset-title">${t('vmset.title', 'Virtual Machines settings')}</h3>
    </div>
    ${forMeHtml()} ${householdHtml(data, mayChangeHost(), mayShareScreens())}`;
}

async function checkAgain(el, btn) {
  btn.disabled = true;
  const kvm = await api.get('/api/vms/kvm/diagnose').catch((err) => {
    showToast(t('vmset.check_failed', 'The check did not run: {error}', { error: errText(err) }), 'error');
    return null;
  });
  btn.disabled = false;
  if (!kvm) return;
  if (vmState.telemetry) vmState.telemetry.kvm = kvm;
  el.querySelector('#vmset-kvm')?.replaceWith(htmlNode(kvmHtml(kvm)));
}

async function flip(el, input) {
  const on = input.checked;
  input.disabled = true;
  try {
    if (input.dataset.set === 'desktop') await api.put('/api/vm-desktop', { on });
    else await api.put('/api/console-share/settings', { allowed: on });
    showToast(on ? t('vmset.turned_on', 'Turned on.') : t('vmset.turned_off', 'Turned off.'), 'success');
  } catch (err) {
    showToast(t('vmset.not_changed', 'Not changed: {error}', { error: errText(err) }), 'error');
  }
  draw(el, await readAll());
}

async function stopLink(el, btn) {
  const vmId = /** @type {HTMLElement | null} */ (btn.closest('[data-links-vm]'))?.dataset.linksVm || '';
  btn.disabled = true;
  try {
    await api.delete(
      `/api/vms/${encodeURIComponent(vmId)}/console-shares/${encodeURIComponent(btn.dataset.stop || '')}`
    );
    showToast(t('vmset.link_stopped', 'The link was stopped.'), 'success');
  } catch (err) {
    showToast(t('vmset.not_changed', 'Not changed: {error}', { error: errText(err) }), 'error');
  }
  draw(el, await readAll());
}

function htmlNode(markup) {
  const tpl = document.createElement('template');
  tpl.innerHTML = String(markup).trim();
  return /** @type {HTMLElement} */ (tpl.content.firstElementChild);
}

function bind(el) {
  if (el.dataset.bound) return;
  el.dataset.bound = '1';
  el.addEventListener('click', (e) => {
    const target = /** @type {HTMLElement} */ (e.target);
    if (target.closest('[data-set-back]')) return closeVmSettings();
    const stop = /** @type {HTMLButtonElement | null} */ (target.closest('button[data-stop]'));
    if (stop) return void stopLink(el, stop);
    const btn = /** @type {HTMLButtonElement | null} */ (target.closest('button[data-set]'));
    if (btn?.dataset.set === 'kvm') return void checkAgain(el, btn);
    if (btn?.dataset.set === 'backups') return void openAllBackups();
  });
  el.addEventListener('change', (e) => {
    const input = /** @type {HTMLInputElement} */ (e.target);
    if (input.matches('input[data-set]')) flip(el, input);
  });
}

/** Opens the settings page in the window (the library is hidden behind it). */
export async function openVmSettings() {
  const el = root();
  if (!el) return;
  closeMachinePage();
  el.hidden = false;
  setLibraryHidden(true);
  bind(el);
  draw(el, { kvm: vmState.telemetry?.kvm, tel: vmState.telemetry });
  draw(el, await readAll());
  /** @type {HTMLElement | null} */ (el.querySelector('[data-set-back]'))?.focus();
}

/** Back to the machines. */
export function closeVmSettings() {
  const el = root();
  if (el) {
    el.hidden = true;
    el.innerHTML = '';
  }
  setLibraryHidden(false);
  /** @type {HTMLElement | null} */ (document.getElementById('btn-vm-settings'))?.focus();
}
