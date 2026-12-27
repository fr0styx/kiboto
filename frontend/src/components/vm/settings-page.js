/**
 * Virtual Machines settings (the VMSettings board, 13 Dec): the gear in the window opens a full-width
 * page of cards for every machine on this NAS: the memory the NAS keeps, the network new machines
 * get, which machines start with the NAS and in what order, what happens when the NAS shuts down,
 * where machines live, who may make and use them, the screen and its share links, and backups.
 * A header holds the hardware check with a real "Check again" and "Show advanced" (host facts for
 * experts). Every value comes from the server (GET /api/vms/household and the routes the switches
 * always had); only an administrator (system:config, as the routes check) may change them, anyone
 * else sees the same cards with the controls off. Settings › Apps keeps a link to this page.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { formatBytes, formatTime } from '../../format.js';
import { showToast } from '../../toast.js';
import { formatRole } from '../role-names.js';
import { vmState } from './state.js';
import { kvmFix, kvmWords } from './host-words.js';
import { userMay } from './rdp-offer.js';
import { mayChangeHost, mayManageVms, mayOpenConsole } from './rights.js';
import { isoDir } from './words.js';
import { closeMachinePage, hideOtherPages, openMachinePage, setLibraryHidden } from './page.js';
import { backupFacts, noBackupWords } from './library.js';
import { openPlanEditor } from './backup-plans.js';
import { openAllBackups } from './backups-all.js';
import { LAYOUTS } from './layouts.js';
import { oldCopiesHtml, openPlaceDialog, removeOldCopies } from './move-place.js';
import { bindBridgeLink, mayMakeBridge } from './edit-extra.js';

const errText = (err) => err?.message || err?.detail || '';
const root = () => /** @type {HTMLElement | null} */ (document.getElementById('vm-settings'));
/** "Show advanced": host facts for experts, for as long as the window is open. */
const view = { advanced: false };
/** The recommended backup plan ("Use the recommended plan"): weekly on Sunday at 03:00, 4 kept. */
const RECOMMENDED = { schedule: 'weekly', hour: 3, keep: { daily: 0, weekly: 4, monthly: 0 }, test: 'monthly' };

/** Making and stopping share links: the server's MAKER_SCOPES. */
export function mayShareScreens(user = /** @type {any} */ (globalThis).kibotoUser) {
  if (!(user && (user.scopes || user.user?.scopes))) return true;
  return ['vms:manage', 'vms:console', 'system:config'].some((s) => userMay(s, user));
}

/** Disables a control for someone who may only look, with the reason as its title (and the key for the translation pass). */
function off(admin) {
  if (admin) return '';
  const why = t('vmhs.admins_only', 'Only administrators can change this.');
  return html`disabled data-i18n-title="vmhs.admins_only" title="${why}"`;
}

/** A card of the grid. */
const card = (id, title, body) =>
  html`<section class="vmset-card kb-box" aria-labelledby="vmset-h-${id}" data-card="${id}">
    <h4 class="vmset-h" id="vmset-h-${id}">${title}</h4>
    ${body}
  </section>`;

/**
 * A group of radios, each with its plain label and a note under it.
 * @param {string} name
 * @param {string} value the chosen one
 * @param {{ value: string, label: string, note: string, disabled?: string }[]} choices
 * @param {boolean} admin
 * @param {string} label
 */
function radios(name, value, choices, admin, label) {
  return html`<div class="vmset-radios" role="radiogroup" aria-label="${label}">
    ${choices.map(
      (c) => html`<label class="vmset-radio${c.value === value ? ' is-on' : ''}"
        ><input type="radio" name="vmset-${name}" value="${c.value}" data-house="${name}" ${c.value === value ? 'checked' : ''}
          ${c.disabled ? html`disabled title="${c.disabled}"` : off(admin)} />
        <span class="vmset-radio-text"><span class="vmset-label">${c.label}</span><span class="vmx-hint">${c.note}</span></span></label
      >`
    )}
  </div>`;
}

/**
 * A switch row: a checkbox with role="switch", off for anyone but an administrator.
 * @param {string} id what it changes: a household setting, or "desktop" / "share"
 */
function switchRow(id, label, on, note, admin, attr = 'data-house') {
  return html`<label class="vmset-row">
    <span class="vmset-text">
      <span class="vmset-label" id="vmset-${id}-label">${label}</span>
      <span class="vmx-hint">${note}</span>
    </span>
    <input type="checkbox" role="switch" class="vmset-switch" ${attr === 'data-house' ? html`data-house="${id}"` : html`data-set="${id}"`}
      aria-labelledby="vmset-${id}-label" ${on ? 'checked' : ''} ${off(admin)} />
  </label>`;
}

function kvmHtml(kvm) {
  const ok = kvm?.substate === 'active';
  const fix = ok || !kvm ? '' : kvmFix(kvm);
  return html`<span class="vmset-kvm" id="vmset-kvm" data-tone="${ok ? 'ok' : kvm ? 'warn' : ''}"
    ><i class="vmx-dot" aria-hidden="true"></i
    ><span role="status" title="${fix}">${kvm ? kvmWords(kvm) : t('vmset.kvm_unknown', 'Not checked yet')}</span>
    <button type="button" class="vmx-link" data-set="kvm">${t('vmset.check_again', 'Check again')}</button></span
  >`;
}

const gb = (n) => t('vmhs.gb', '{n} GB', { n: Math.round(Number(n || 0) * 10) / 10 });

function memoryCard(house, admin) {
  const s = house.settings;
  const mem = house.memory || {};
  const fixed = s.memory === 'fixed';
  const most = Math.max(1, Math.floor((Number(mem.total_gb) || 2) - 1));
  return card(
    'memory',
    t('vmhs.memory', 'Memory this Kiboto keeps'),
    html`${radios(
      'memory',
      s.memory,
      [
        {
          value: 'auto',
          label: t('vmhs.mem_auto', 'Automatic'),
          note: t('vmhs.mem_auto_note', '{gb}: 2 GB or a tenth, whichever is more, plus what apps and Kib use now.', {
            gb: gb(mem.auto_kept_gb),
          }),
        },
        {
          value: 'fixed',
          label: t('vmhs.mem_fixed', 'A fixed amount'),
          note: t('vmhs.mem_fixed_note', 'For when you know better.'),
        },
      ],
      admin,
      t('vmhs.memory', 'Memory this Kiboto keeps')
    )}
      ${
        fixed
          ? html`<label class="vmset-line"
              ><span class="vmset-label">${t('vmhs.mem_amount', 'This Kiboto keeps')}</span>
              <span class="vmset-num"
                ><input type="number" class="vmx-input" data-house="memory_gb" min="1" max="${most}" step="0.5"
                  value="${s.memory_gb || mem.kept_gb || 2}" ${off(admin)} /> ${t('vmhs.gb_unit', 'GB')}</span
              ></label
            >`
          : ''
      }
      <div class="vmset-bar" role="img" aria-label="${t(
        'vmhs.mem_bar',
        'This Kiboto keeps {kept}, machines may use up to {free} of {total}',
        {
          kept: gb(mem.kept_gb),
          free: gb(mem.machines_gb),
          total: gb(mem.total_gb),
        }
      )}">
        <span class="vmset-bar-nas" data-pct="${mem.total_gb ? Math.round((100 * Number(mem.kept_gb || 0)) / Number(mem.total_gb)) : 0}"></span>
      </div>
      <div class="vmset-legend" aria-hidden="true">
        <span><i class="vmx-swatch is-nas"></i>${t('vmhs.mem_nas', 'Kiboto {gb}', { gb: gb(mem.kept_gb) })}</span>
        <span><i class="vmx-swatch is-run"></i>${t('vmhs.mem_vms', 'Machines up to {gb}', { gb: gb(mem.machines_gb) })}</span>
      </div>
      <span class="vmx-hint">${t('vmhs.mem_why', 'A machine that doesn’t fit won’t start, and Kiboto says why.')}</span>`
  );
}

/** A folder as "pool › vms": its last two names, the whole path in its title. */
function place(path) {
  const parts = String(path || '')
    .split('/')
    .filter(Boolean);
  return html`<b class="vmset-path" title="${path}">${parts.slice(-2).join(' › ') || path}</b>`;
}

/** "Change" in a place's box: for an administrator, where the server offers pools to choose from. */
function changeButton(which, house, admin) {
  if (!admin || !house.choices?.places?.length) return '';
  return html`<button type="button" class="btn-pill-toggle is-small vmset-change" data-set="${which}">${t('vmcv.change', 'Change')}</button>`;
}

/** The pool's free space from its last reading, when the place is one of the pools offered. */
function freeAt(house, key, path) {
  const c = (house.choices?.places || []).find((p) => p[key] === path);
  return c?.space ? t('vmmv.free', '{size} free', { size: formatBytes(c.space.free) }) : '';
}

function whereCard(house, tel, admin) {
  const images = house.places?.images || isoDir(tel);
  const count = Array.isArray(vmState.isos) && vmState.isos.length ? vmState.isos.length : null;
  return card(
    'where',
    t('vmhs.where', 'Where machines live'),
    html`<div class="vmset-field"><span class="vmset-label">${t('vmhs.where_new', 'New machines')}</span>
        <span class="vmset-place">${place(house.places?.machines)}<span class="vmx-hint">${
          freeAt(house, 'machines', house.places?.machines) || house.places?.machines || ''
        }</span>${changeButton('where-machines', house, admin)}</span></div>
      <div class="vmset-field"><span class="vmset-label">${t('vmset.discs', 'Disc images folder')}</span>
        <span class="vmset-place">${place(images)}<span class="vmx-hint">${
          count === null ? images : t('vmhs.images', 'Images: {n}', { n: count })
        }</span>${changeButton('where-images', house, admin)}</span></div>
      ${oldCopiesHtml(house.places?.old_copies, admin)}
      <span class="vmx-hint vmset-moon">${t('vmhs.awake', 'A running machine keeps its pool’s drives awake.')}</span>`
  );
}

function networkCard(house, admin) {
  const home = !!house.home_network;
  return card(
    'network',
    t('vmset.network', 'Network for new machines'),
    html`${radios(
      'network',
      house.settings.network,
      [
        {
          value: 'private',
          label: t('vmhs.net_private', 'Private'),
          note: t(
            'vmhs.net_private_note',
            'Shares this Kiboto’s internet. Your other devices can’t see it. Choose this if unsure.'
          ),
        },
        {
          value: 'home',
          label: t('vmhs.net_home', 'On my home network'),
          note: home
            ? t('vmhs.net_home_note', 'Gets its own address from your router, like another computer.')
            : t(
                'vmhs.net_home_none',
                'This Kiboto has no home network bridge yet: new machines get the private network.'
              ),
          disabled:
            home || house.settings.network === 'home'
              ? ''
              : t('vmhs.net_home_none_short', 'No home network bridge yet'),
        },
      ],
      admin,
      t('vmset.network', 'Network for new machines')
    )}
      <span class="vmx-hint">${t('vmhs.net_catalog', 'Some catalog systems choose for themselves: Home Assistant joins the home network.')}</span>
      ${!home && mayMakeBridge() ? html`<button type="button" class="vmx-link vmbr-link" data-make-bridge>${t('vmbr.make', 'Create a bridge…')}</button>` : ''}`
  );
}

function shutdownCard(house, admin) {
  const s = house.settings;
  const waits = house.choices?.shutdown_wait_s || [60, 120, 180, 300, 600];
  return card(
    'shutdown',
    t('vmhs.down', 'When this Kiboto shuts down'),
    html`${radios(
      'shutdown_mode',
      s.shutdown_mode || 'shutdown',
      [
        {
          value: 'shutdown',
          label: t('vmhs.down_shut', 'Shut the machines down'),
          note: t('vmhs.down_shut_note', 'Asks each system to close, like pressing its power button.'),
        },
        {
          value: 'save',
          label: t('vmhs.down_save', 'Save them as they are'),
          note: t(
            'vmhs.down_save_on',
            'Each machine is paused and kept in its disk, and goes on where it was when this Kiboto is back. One that can’t be saved is shut down instead.'
          ),
        },
      ],
      admin,
      t('vmhs.down', 'When this Kiboto shuts down')
    )}
      <label class="vmset-line"><span class="vmset-label">${t('vmhs.down_after', 'Then turn off after')}</span>
        <select class="vmx-input vmset-select" data-house="shutdown_wait_s" ${off(admin)}>
          ${waits.map(
            (w) =>
              html`<option value="${w}" ${w === s.shutdown_wait_s ? 'selected' : ''}>${t('pwh.secs', '{count, plural, one {# second} other {# seconds}}', { count: w })}</option>`
          )}
        </select></label>
      <span class="vmx-hint">${t('vmhs.down_never', 'Kiboto never restarts by itself.')}</span>`
  );
}

function startsList(starts) {
  if (!starts.length)
    return html`<p class="vmx-hint">${t('vmhs.start_none_yet', 'No machine starts with this Kiboto.')}</p>`;
  return html`<ol class="vmset-order">
    ${starts.map((o, i) => {
      const last = i === starts.length - 1;
      let wait = '';
      if (!last && o.ready) wait = t('vmhs.start_ready', 'then wait until it is ready');
      else if (!last && o.then_wait_s) wait = t('vmhs.start_wait', 'then wait {n} s', { n: o.then_wait_s });
      return html`<li><span class="vmset-n" aria-hidden="true">${i + 1}</span><b>${o.name}</b><span class="vmx-hint">${wait}</span></li>`;
    })}
  </ol>`;
}

function startCard(house, admin) {
  return card(
    'start',
    t('vmhs.start', 'Start with this Kiboto'),
    html`${startsList(Array.isArray(house.starts) ? house.starts : [])}
      <span class="vmx-hint"
        >${t('vmhs.start_note', 'After storage and network are ready. One order for apps and machines.')}
        ${admin ? html`<button type="button" class="vmx-link" data-set="order">${t('vmhs.start_edit', 'Edit order')}</button>` : ''}</span
      >
      <div class="vmset-sep">
        ${switchRow(
          'start_none',
          t('vmhs.start_off', 'Don’t start any machines'),
          !!house.settings.start_none,
          t('vmhs.start_off_note', 'For maintenance. Machines stay off until you turn this off.'),
          admin
        )}
      </div>`
  );
}

const roleList = (roles) =>
  (Array.isArray(roles) ? roles : []).map((r) => formatRole(r.id, r.name)).join(', ') || t('vmhs.nobody', 'Nobody');

function youCan() {
  if (mayChangeHost()) return t('vmhs.you_admin', 'You can change everything on this page.');
  if (mayManageVms())
    return t('vmhs.you_manage', 'You can make, start and change machines; an administrator changes this page.');
  if (mayOpenConsole())
    return t('vmhs.you_use', 'You can open a machine’s screen; an administrator changes this page.');
  return t('vmhs.you_look', 'You can look at the machines and these settings.');
}

/**
 * A select of household choices, saved as it changes (off for anyone but an administrator).
 * @param {string} name the setting
 * @param {string|number} value
 * @param {[string|number, string][]} choices
 * @param {boolean} admin
 * @param {string} label
 */
function selectHtml(name, value, choices, admin, label) {
  return html`<select class="vmx-input vmset-select" data-house="${name}" aria-label="${label}" ${off(admin)}>
    ${choices.map(([v, text]) => html`<option value="${v}" ${String(v) === String(value) ? 'selected' : ''}>${text}</option>`)}
  </select>`;
}

function whoCard(house, admin) {
  const adults = house.settings?.makers === 'adults';
  return card(
    'who',
    t('vmhs.who', 'Who may use machines'),
    html`<label class="vmset-line"><span class="vmset-label">${t('vmhs.who_make', 'Make new machines')}</span>${selectHtml(
      'makers',
      house.settings?.makers || 'admins',
      [
        ['admins', t('apset.who_admins', 'Administrators')],
        ['adults', t('calx.adults', 'Adults')],
      ],
      admin,
      t('vmhs.who_make', 'Make new machines')
    )}</label>
      <span class="vmx-hint">${
        adults
          ? t('vmhs.who_adults_note', 'Every adult may make, start and change machines. Kids and guests never.')
          : t('vmhs.who_admins_note', 'Also anyone whose role lets them: {roles}.', { roles: roleList(house.makers) })
      }</span>
      <div class="vmset-field"><span class="vmset-label">${t('vmhs.who_use', 'Use a machine')}</span>
        <span class="vmx-hint">${t(
          'vmhs.who_use_note',
          'Open its screen: {roles}. Kids and guests never by default. People get roles in Settings › People.',
          {
            roles: roleList(house.users),
          }
        )}</span></div>
      <span class="vmx-hint vmset-you">${youCan()}</span>`
  );
}

/** Whether the Light machines card has something to say (Kiboto OS, or Companion for an administrator):
 *  only then are its words and markup loaded (lxc-settings.js, the light machines' own words). */
function lightWanted(house, admin) {
  if (!house) return false;
  if (house.containers_here) return true;
  if (house.containers_edition === 'companion') return admin;
  return house.containers_edition === 'os' && house.containers_why === 'tools_missing';
}

/**
 * The host facts for experts (Show advanced): its processor threads, faster networking, the network
 * bridges and ports, and the cards kept for machines, said plainly first.
 * @param {any} tel GET /api/vms/telemetry
 * @param {any} [adv] the household answer's `advanced`
 */
export function hostHtml(tel, adv = null) {
  if (!tel && !adv) return '';
  /** @type {[string, string][]} */
  const facts = [];
  if (tel?.cpu_capacity?.host_threads)
    facts.push([t('mvm.host_threads', 'Processor threads'), String(tel.cpu_capacity.host_threads)]);
  if (typeof tel?.vhost_net === 'boolean')
    facts.push([
      t('mvm.vhost', 'Faster networking (vhost-net)'),
      tel.vhost_net ? t('mvm.supported', 'Supported') : t('mvm.vhost_none', 'Not available'),
    ]);
  const bridges = Array.isArray(tel?.bridges) ? tel.bridges : adv?.bridges;
  if (Array.isArray(bridges))
    facts.push([
      t('mvm.bridges', 'Network bridges'),
      bridges.length ? bridges.join(' / ') : t('mvm.bridges_none', 'None found'),
    ]);
  if (Array.isArray(adv?.uplinks) && adv.uplinks.length)
    facts.push([t('vmhs.adv_port', 'Home-network port this Kiboto uses'), adv.uplinks.join(' / ')]);
  if (typeof adv?.cards_kept === 'number')
    facts.push([t('vmhs.adv_cards', 'Graphics and other cards kept for machines'), String(adv.cards_kept)]);
  if (!facts.length) return '';
  return html`<div class="vmset-host" id="vmset-host">
    <span class="vmx-hint">${t(
      'mw.hardware_assisted_virtualization_status_vhost_ne',
      'Whether this Kiboto can run virtual machines at full speed, and what it has to give them. In technical terms: hardware virtualization, faster networking (vhost-net) and memory kept back for this Kiboto.'
    )}</span>
    <dl class="vmset-facts">${facts.map(([k, v]) => html`<dt>${k}</dt><dd>${v}</dd>`)}</dl>
  </div>`;
}

/** Show advanced's household settings: processor threads kept for the NAS, and the screen scaling and
 *  keyboard layout NEW machines get (a machine made earlier keeps its own). */
function advancedSettingsHtml(house, admin) {
  const s = house?.settings || {};
  const threads = Number(house?.choices?.host_threads) || 0;
  const most = Math.max(0, Math.min(8, threads - 1));
  /** @type {[string|number, string][]} */
  const cpu = [[0, t('vmhs.mem_auto', 'Automatic')]];
  for (let n = 1; n <= most; n += 1) cpu.push([n, String(n)]);
  if (Number(s.cpu_kept) > most) cpu.push([Number(s.cpu_kept), String(s.cpu_kept)]);
  /** @type {[string|number, string][]} */
  const layouts = [
    ['', t('vmhs.kbd_auto', 'The language of whoever opens it')],
    ...LAYOUTS.map(([id, name]) => /** @type {[string, string]} */ ([id, name])),
  ];
  return html`<label class="vmset-line"><span class="vmset-label">${t('vmhs.adv_cpu', 'CPU threads kept for this Kiboto')}</span>${selectHtml(
    'cpu_kept',
    Number(s.cpu_kept) || 0,
    cpu,
    admin,
    t('vmhs.adv_cpu', 'CPU threads kept for this Kiboto')
  )}</label>
    <span class="vmx-hint">${t('vmhs.adv_cpu_note', 'Machines without their own choice use the other threads from their next start.')}</span>
    <label class="vmset-line"><span class="vmset-label">${t('vmhs.adv_scale', 'Screen scaling for new machines')}</span>${selectHtml(
      'screen_scale',
      s.screen_scale || 'fit',
      [
        ['fit', t('vmx.scale_fit', 'Fit to window')],
        ['actual', t('vmx.scale_actual', 'Actual size')],
      ],
      admin,
      t('vmhs.adv_scale', 'Screen scaling for new machines')
    )}</label>
    <label class="vmset-line"><span class="vmset-label">${t('vmhs.adv_kbd', 'Keyboard layout for new machines')}</span>${selectHtml(
      'keyboard_layout',
      s.keyboard_layout || '',
      layouts,
      admin,
      t('vmhs.adv_kbd', 'Keyboard layout for new machines')
    )}</label>
    <span class="vmx-hint">${t('vmhs.adv_new_only', 'Machines made before keep their own.')}</span>`;
}

function advancedCard(data, admin) {
  if (!view.advanced)
    return html`<div class="vmset-note"><span class="vmx-hint"
        ><b>${t('vmhs.adv', 'Show advanced')}</b> ${t(
          'vmhs.adv_more',
          'adds CPU kept for this Kiboto, the home-network port, graphics cards for machines, the USB rule, screen scaling and keyboard layout.'
        )}</span
      ></div>`;
  return card(
    'advanced',
    t('vmhs.adv_title', 'Advanced'),
    html`${advancedSettingsHtml(data.house, admin)} ${hostHtml(data.tel, data.house?.advanced)}
      <span class="vmx-hint">${t('vmhs.adv_usb', 'USB rule: a USB network adapter this Kiboto reaches its network through is never given to a machine, nor is the port above.')}</span>`
  );
}

/** The live share links, each with Stop it. */
function linksHtml(groups) {
  return html`${groups.map((g) =>
    g.links.map(
      (l) => html`<div class="vmx-note is-warn vmset-link" data-links-vm="${g.id}">
        <span>${t('vmhs.link_live', '{name}: a link made by {who} works until {time}.', {
          name: g.name,
          who: l.created_by_name || '?',
          time: formatTime(Number(l.expires_at) * 1000),
        })}</span>
        <button type="button" class="btn-pill-toggle is-small" data-stop="${l.id}">${t('vmhs.stop_it', 'Stop it')}</button>
      </div>`
    )
  )}`;
}

function screenCard(data, admin, sharer) {
  const desktop = data.desktop || {};
  const share = data.share || {};
  const clip = !!data.house.settings.clipboard;
  const desktopNote =
    desktop.enabled && !desktop.running
      ? t('vmhs.desktop_down', 'On, but not running yet: Kiboto starts it again when a machine asks for it.')
      : t('vmhs.desktop_note', 'Runs a small helper app while on.');
  return card(
    'screen',
    t('vmhs.screen', 'Screen and sharing'),
    html`${switchRow(
      'clipboard',
      t('vmhs.clip', 'Copy and paste'),
      clip,
      clip
        ? t('vmhs.clip_on', 'On for new machines. Each machine can still turn it off in its settings.')
        : t('vmhs.clip_off', 'Off for new machines. Turn it on for one machine in its settings.'),
      admin
    )}
      ${switchRow('desktop', t('vmhs.desktop', 'Remote desktop in the browser'), !!desktop.enabled, desktopNote, admin, 'data-set')}
      ${
        sharer
          ? switchRow(
              'share',
              t('vmhs.share', 'Screen share links'),
              !!share.allowed,
              t('vmhs.share_note', 'Lets someone outside watch or use a screen. Off stops every live link.'),
              admin,
              'data-set'
            )
          : ''
      }
      ${sharer ? linksHtml(data.links || []) : ''}`
  );
}

function planPart(data, admin) {
  const house = data.house;
  const plans = Array.isArray(house.plans) ? house.plans : [];
  const avail = data.plans?.available !== false;
  const manage = mayManageVms();
  if (!plans.length)
    return html`<div class="vmset-line"><span class="vmset-label">${t('vmhs.bk_new', 'Plan for new machines')}</span>
        <span class="vmx-hint">${t('vmhs.bk_none', 'None yet')}</span></div>
      ${
        manage
          ? html`<button type="button" class="btn-pill-toggle is-small is-primary vmset-start" data-set="recommend"
              title="${avail ? '' : data.plans?.why_not || ''}" ${avail ? '' : 'disabled'}>${t('vmhs.bk_use', 'Use the recommended plan')}</button>`
          : ''
      }
      <span class="vmx-hint">${t('vmhs.bk_rec', 'Weekly, Sun 03:00 · keep 4 · test start monthly. Wakes the backup pool’s drives at that time.')}</span>`;
  return html`<label class="vmset-line"><span class="vmset-label">${t('vmhs.bk_new', 'Plan for new machines')}</span>
      <select class="vmx-input vmset-select" data-house="backup_plan" ${off(admin)}>
        <option value="" ${house.settings.backup_plan ? '' : 'selected'}>${t('vmhs.bk_no_plan', 'None')}</option>
        ${plans.map((p) => html`<option value="${p.id}" ${p.id === house.settings.backup_plan ? 'selected' : ''}>${p.name}</option>`)}
      </select></label>
    <span class="vmx-hint">${t('vmhs.bk_join', 'A new machine joins this plan when it is made.')}</span>`;
}

function backupsCard(data, admin) {
  const facts = data.facts;
  const missing = facts ? noBackupWords(vmState.list || [], facts) : '';
  const first = (vmState.list || []).find((v) => facts && !facts.covered.has(String(v.id)));
  return card(
    'backups',
    t('vmhs.backups', 'Backups'),
    html`${planPart(data, admin)}
      <div class="vmset-sep">
        ${switchRow(
          'auto_snapshots',
          t('vmhs.snaps', 'Automatic snapshots'),
          !!data.house.settings.auto_snapshots,
          t('vmhs.snaps_note', 'For new machines: daily while running, keep 3.'),
          admin
        )}
      </div>
      ${missing && first ? html`<button type="button" class="vmx-link vmset-warn" data-set="nobackup" data-vm="${first.id}">${missing} ›</button>` : ''}
      <button type="button" class="vmx-link" data-set="backups">${t('vmx.bk_all', 'Backups of all machines…')}</button>`
  );
}

/**
 * The page's cards in the board's four columns.
 * @param {{kvm?: any, tel?: any, desktop?: any, share?: any, links?: any[], house?: any, plans?: any, facts?: any, light?: any}} data
 * @param {boolean} admin may change them (system:config)
 * @param {boolean} sharer may see and stop the live links
 */
export function householdHtml(data, admin, sharer) {
  if (!data.house?.settings)
    return html`<p class="vmx-hint" role="status">${t('vmhs.loading', 'Reading the settings…')}</p>`;
  const d = /** @type {any} */ (data);
  return html`<div class="vmset-grid">
    <div class="vmset-col">${memoryCard(d.house, admin)} ${whereCard(d.house, d.tel, admin)}</div>
    <div class="vmset-col">${networkCard(d.house, admin)} ${shutdownCard(d.house, admin)}</div>
    <div class="vmset-col">${startCard(d.house, admin)} ${whoCard(d.house, admin)} ${d.light ? d.light(d.house, admin, { switchRow, card }) : ''} ${advancedCard(d, admin)}</div>
    <div class="vmset-col">${screenCard(d, admin, sharer)} ${backupsCard(d, admin)}</div>
  </div>`;
}

/** The live links of every machine (one read per machine, only when some link is live). */
async function readLinks(share) {
  if (!share?.live || !mayShareScreens()) return [];
  const groups = [];
  for (const vm of vmState.list || []) {
    const got = await api.get(`/api/vms/${encodeURIComponent(vm.id)}/console-shares`).catch(() => null);
    const links = Array.isArray(got?.links) ? got.links : [];
    if (links.length) groups.push({ id: vm.id, name: vm.name, links });
  }
  return groups;
}

/** The Light machines card, with "Ask my password for a light machine’s terminal, desktop and Screen" for an administrator (lightterm-1, lxcsec-2). */
async function lightCardWithAsk() {
  const { lightCard } = await import('./lxc-settings.js');
  if (!mayChangeHost()) return lightCard;
  const ask = await import('./lxc-term-setting.js');
  return ask.withAsk(lightCard, await ask.readAsk());
}

async function readAll() {
  const none = Promise.resolve(null);
  const [house, desktop, share, plans, backups] = await Promise.all([
    api.get('/api/vms/household').catch(() => null),
    api.get('/api/vm-desktop').catch(() => null),
    mayShareScreens() ? api.get('/api/console-share/settings').catch(() => null) : none,
    api.get('/api/vms/backup-plans').catch(() => null),
    vmState.backups ? none : api.get('/api/vms/backups').catch(() => null),
  ]);
  const facts = vmState.backups || (backups || plans ? backupFacts(backups, plans) : null);
  return {
    kvm: vmState.telemetry?.kvm,
    tel: vmState.telemetry,
    house,
    desktop,
    share,
    plans,
    facts,
    links: await readLinks(share),
    light: lightWanted(house, mayChangeHost()) ? await lightCardWithAsk() : null,
  };
}

/** The bar's widths come after the markup (no inline styles in it). */
function sizeBar(el) {
  const nas = /** @type {HTMLElement | null} */ (el.querySelector('.vmset-bar-nas'));
  if (nas) nas.style.width = `${Math.min(100, Math.max(0, Number(nas.dataset.pct) || 0))}%`;
}

/** The data drawn last, for a redraw after "Show advanced". */
let shown = /** @type {any} */ ({});

function draw(el, data) {
  shown = data;
  const admin = mayChangeHost();
  el.innerHTML = html`<div class="vmset-top">
      <button type="button" class="btn-pill-toggle is-small vmset-back" data-set-back data-i18n-aria-label="vmhs.back" data-i18n-title="vmhs.back" aria-label="${t('vmhs.back', 'Back to Machines')}"
        title="${t('vmhs.back', 'Back to Machines')}"><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor"
        stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M15 18l-6-6 6-6"/></svg></button>
      <h3 id="vmset-title">${t('vmhs.title', 'Settings')}</h3>
      <span class="vmx-hint vmset-who">${t('vmset.house_who', 'For every machine on this Kiboto. Only administrators can change these.')}</span>
      <span class="vmx-top-gap"></span>
      ${kvmHtml(data.kvm)}
      <label class="vmset-adv"><input type="checkbox" role="switch" class="vmset-switch" data-set="advanced" ${view.advanced ? 'checked' : ''} />
        ${t('vmhs.adv', 'Show advanced')}</label>
    </div>
    ${householdHtml(data, admin, mayShareScreens())}`;
  sizeBar(el);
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
  shown.kvm = kvm;
  el.querySelector('#vmset-kvm')?.replaceWith(htmlNode(kvmHtml(kvm)));
}

/** A switch of the routes that always had one: Remote desktop and share links. */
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

/** The value a household control holds, as the server takes it. */
function houseValue(input) {
  const name = input.dataset.house || '';
  if (input.type === 'checkbox') return /** @type {HTMLInputElement} */ (input).checked;
  if (name === 'shutdown_wait_s' || name === 'cpu_kept') return Number(input.value);
  if (name === 'memory_gb') return Number(input.value);
  return input.value;
}

async function setHouse(el, input) {
  const name = input.dataset.house || '';
  /** @type {Record<string, any>} */
  const body = { [name]: houseValue(input) };
  if (name === 'memory_gb' && !(body.memory_gb >= 1)) return;
  if (name === 'memory' && body.memory === 'fixed')
    body.memory_gb = shown.house?.settings?.memory_gb || shown.house?.memory?.kept_gb || 2;
  input.disabled = true;
  try {
    const here = shown.house?.containers_here; // kept if a reply leaves it out
    shown.house = { containers_here: here, ...(await api.put('/api/vms/household', body)) };
    showToast(t('vmhs.saved', 'Saved.'), 'success');
    if (name === 'containers') vmState.reload?.(); // the library shows light machines and New machine offers them
  } catch (err) {
    showToast(t('vmset.not_changed', 'Not changed: {error}', { error: errText(err) }), 'error');
  }
  draw(el, shown.house?.settings ? shown : await readAll());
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

/** "Use the recommended plan": the plan editor filled in (it needs a place for the copies), then
 *  the plan for new machines once it is kept. */
function recommend(el) {
  const vms = (vmState.list || []).map((v) => v.id);
  const draft = { ...RECOMMENDED, name: t('vmhs.bk_rec_name', 'Machines weekly'), vms, target: { type: 'local' } };
  openPlanEditor(
    null,
    shown.plans,
    null,
    async (saved) => {
      const fresh = await api.get('/api/vms/backup-plans').catch(() => null);
      const plan = (fresh?.plans || []).find((p) => p.name === saved?.name);
      if (plan && mayChangeHost())
        shown.house = await api.put('/api/vms/household', { backup_plan: plan.id }).catch(() => shown.house);
      draw(el, await readAll());
    },
    draft
  );
}

function htmlNode(markup) {
  const tpl = document.createElement('template');
  tpl.innerHTML = String(markup).trim();
  return /** @type {HTMLElement} */ (tpl.content.firstElementChild);
}

function onClick(el, target) {
  if (target.closest('[data-set-back]')) return closeVmSettings();
  const stop = /** @type {HTMLButtonElement | null} */ (target.closest('button[data-stop]'));
  if (stop) return void stopLink(el, stop);
  const btn = /** @type {HTMLButtonElement | null} */ (target.closest('button[data-set]'));
  const act = btn?.dataset.set;
  if (act === 'kvm') return void checkAgain(el, btn);
  if (act === 'backups') return void openAllBackups();
  if (act === 'order') return void import('../start-order.js').then((m) => m.openStartOrder());
  if (act === 'recommend') return recommend(el);
  if (act === 'where-machines' || act === 'where-images') {
    const again = async () => draw(el, await readAll());
    return void openPlaceDialog(act === 'where-machines' ? 'machines' : 'images', shown.house, again);
  }
  if (act === 'old-copies')
    return removeOldCopies(shown.house?.places?.old_copies, async () => draw(el, await readAll()));
  if (act === 'nobackup') {
    closeVmSettings();
    return void openMachinePage(btn?.dataset.vm || '', 'backups');
  }
}

function bind(el) {
  if (el.dataset.bound) return;
  el.dataset.bound = '1';
  bindBridgeLink(el); // "Create a bridge…" under the network for new machines
  el.addEventListener('click', (e) => onClick(el, /** @type {HTMLElement} */ (e.target)));
  el.addEventListener('change', (e) => {
    const input = /** @type {HTMLInputElement} */ (e.target);
    if (input.dataset.set === 'advanced') {
      view.advanced = input.checked;
      draw(el, shown);
      /** @type {HTMLElement | null} */ (el.querySelector('[data-set="advanced"]'))?.focus();
    } else if (input.matches('[data-house]')) void setHouse(el, input);
    else if (input.dataset.set === 'light-ask') void import('./lxc-term-setting.js').then((m) => m.flipAsk(input));
    else if (input.matches('input[data-set]')) void flip(el, input);
  });
}

/** Opens the settings page in the window (the library is hidden behind it). */
export async function openVmSettings() {
  const el = root();
  if (!el) return;
  closeMachinePage();
  hideOtherPages('vm-settings');
  el.hidden = false;
  setLibraryHidden(true);
  bind(el);
  draw(el, { kvm: vmState.telemetry?.kvm, tel: vmState.telemetry });
  /** @type {HTMLElement | null} */ (el.querySelector('[data-set-back]'))?.focus();
  draw(el, await readAll());
  const vmWin = document.getElementById('vm-manager-window');
  if (
    document.body?.classList.contains('phone-shell') &&
    !el.hidden &&
    vmWin &&
    !vmWin.hidden &&
    !vmWin.classList.contains('window-minimized') &&
    vmWin.style.display !== 'none'
  ) {
    /** @type {any} */ (window).kibotoPhoneShell?.setHeader?.({
      pageId: 'vm-manager-window',
      title: t('vmx.m_edit', 'Settings'),
      backLabel: t('vmcv.title', 'Machines'),
      onBack: () => closeVmSettings(),
    });
  }
  /** @type {HTMLElement | null} */ (el.querySelector('[data-set-back]'))?.focus();
}

/** Back to the machines. */
export function closeVmSettings() {
  const el = root();
  if (el) {
    el.hidden = true;
    el.innerHTML = '';
  }
  if (document.body?.classList.contains('phone-shell')) {
    /** @type {any} */ (window).kibotoPhoneShell?.clearHeader?.('vm-manager-window');
  }
  setLibraryHidden(false);
  /** @type {HTMLElement | null} */ (document.getElementById('btn-vm-settings'))?.focus();
}
