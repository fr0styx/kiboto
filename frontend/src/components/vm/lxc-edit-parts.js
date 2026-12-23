/**
 * A light machine's settings (lxcset-1), laid out as a machine's settings: the sections, each one's
 * markup from the settings' state, and what is sent back (only what changed). The window that shows
 * them is lxc-edit.js; the server checks every value again (lxc_options.py), so these checks only say
 * early what it would refuse. Markup and pure helpers only, so the tests can draw every section.
 */
import { html, raw } from '../../html.js';
import { t } from '../../i18n.js';
import { formatBytes } from '../../format.js';
import { sizeHtml, sharesHtml, networkWords, mbWords, cpuWords } from './lxc-new.js';
import { shareRows, systemName } from './lxc-form.js';

/** The sections, in the order of the side list. */
export const SECTIONS = [
  'overview',
  'size',
  'disks',
  'network',
  'dns',
  'shares',
  'start',
  'options',
  'snapshots',
  'backups',
  'firewall',
  'notes',
  'advanced',
];

/** Each section's technical term, said second (as a machine's settings do): the words a manual uses. */
const TERMS = {
  size: 'CPU · RAM · swap',
  disks: 'rootfs · mount points',
  network: 'veth · bridge · VLAN',
  dns: 'hostname · resolv.conf',
  shares: 'bind mounts',
  start: 'onboot · order',
  options: 'time zone · tty',
  notes: 'tags',
  advanced: 'nesting · privileged',
};
export const sectionTerm = (id) => TERMS[id] || '';

export function sectionLabel(id) {
  return {
    overview: t('lxcs.s_overview', 'Overview'),
    size: t('lxcs.s_size', 'Size'),
    disks: t('lxcs.s_disks', 'Disks'),
    network: t('lxcs.s_network', 'Network'),
    dns: t('lxcs.s_dns', 'DNS'),
    shares: t('lxcs.s_shares', 'Shared folders'),
    start: t('lxcs.s_start', 'Start and stop'),
    options: t('lxcs.s_options', 'Options'),
    snapshots: t('lxcs.s_snapshots', 'Snapshots'),
    backups: t('lxcs.s_backups', 'Backups'),
    firewall: t('lxcs.s_firewall', 'Firewall'),
    notes: t('lxcs.s_notes', 'Notes'),
    advanced: t('lxcs.s_advanced', 'Advanced'),
  }[id];
}

/** The settings the window changes, with the server's defaults for one that was never set. */
const KEYS = {
  cpus: 1,
  memory_mb: 1024,
  network: 'nat',
  shares: [],
  nesting: false,
  autostart: false,
  cpu_limit: 0,
  cpu_weight: 100,
  pids_max: 4096,
  swap_mb: -1,
  disk_gb: 0,
  disks: [],
  nics: [],
  hostname: '',
  nameservers: [],
  search_domain: '',
  start_order: 0,
  start_delay: 0,
  stop_timeout: 60,
  protection: false,
  timezone: '',
  console: true,
  tty_count: -1,
  keyctl: true,
  fuse: false,
  mknod: false,
  mounts: [],
  devices: [],
  privileged: false,
  notes: '',
  tags: [],
};

const copy = (v) => JSON.parse(JSON.stringify(v));

/** A new interface's settings: DHCP and the router's IPv6, as a new machine's first one. */
export function newNic(name, network = 'nat') {
  return {
    network,
    name,
    mac: '',
    vlan: 0,
    mtu: 0,
    rate_mbps: 0,
    up: true,
    ip4: 'dhcp',
    ip4_address: '',
    gw4: '',
    ip6: 'auto',
    ip6_address: '',
    gw6: '',
  };
}

/**
 * The settings of a light machine (GET /api/containers' row) as the window keeps them: every key, and
 * its one interface spelled out when none was chosen (it is sent only when it changed).
 */
export function settingsState(ct) {
  const s = {};
  for (const [k, d] of Object.entries(KEYS)) s[k] = ct?.[k] === undefined || ct?.[k] === null ? copy(d) : copy(ct[k]);
  if (!s.nics.length) s.nics = [newNic('eth0', s.network)];
  return s;
}

const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

/**
 * What PATCH /api/containers/{name} is sent: only the settings that changed. The one interface a
 * machine always had is sent as `network` while nothing else of it changed, so its file stays as it was.
 */
export function changesOf(s, ct) {
  const was = settingsState(ct);
  const out = {};
  for (const k of Object.keys(KEYS)) if (!same(s[k], was[k])) out[k] = copy(s[k]);
  const chosen = Array.isArray(ct?.nics) && ct.nics.length > 0;
  if (out.nics && !chosen && s.nics.length === 1) {
    const plain = { ...newNic(s.nics[0].name, s.nics[0].network) };
    if (s.nics[0].name === 'eth0' && same(s.nics[0], plain)) {
      delete out.nics;
      if (s.nics[0].network !== was.network) out.network = s.nics[0].network;
    }
  }
  if (out.nics) {
    out.network = s.nics[0]?.network || s.network;
    if (out.network === was.network) delete out.network;
  }
  return out;
}

/** Whether a change needs the administrator's password (Privileged turned on, a device given). */
export function risky(changes, ct) {
  return (
    (changes.privileged === true && !ct?.privileged) ||
    (Array.isArray(changes.devices) && changes.devices.some((d) => !(ct?.devices || []).some((o) => same(o, d))))
  );
}

const IFNAME = /^[a-z][a-z0-9]{0,14}$/;
const INSIDE = /^\/[A-Za-z0-9._+-]+(?:\/[A-Za-z0-9._+-]+){0,15}$/;
const MAC = /^[0-9a-f]{2}(?::[0-9a-f]{2}){5}$/i;
const SYSTEM = ['/proc', '/sys', '/dev', '/run'];

/** Why the settings can't be sent yet, with the section to show, or null. */
export function settingsProblem(s) {
  if (!Number.isInteger(s.pids_max) || s.pids_max < 128 || s.pids_max > 65536)
    return {
      section: 'size',
      words: t('lxcs.pids_bad', 'The process limit is a whole number from 128 to 65536.'),
    };
  const disk = s.disks.find(
    (d) => !INSIDE.test(d.path) || SYSTEM.some((p) => d.path === p || d.path.startsWith(`${p}/`))
  );
  if (disk)
    return {
      section: 'disks',
      words: t(
        'lxcs.disk_path_bad',
        'Give each extra disk a place inside, like /srv/data (not in /proc, /sys, /dev or /run).'
      ),
    };
  const names = s.nics.map((n) => n.name);
  if (names.some((n) => !IFNAME.test(n) || n === 'lo'))
    return {
      section: 'network',
      words: t('lxcs.nic_name_bad', 'Give each interface a name inside, like eth1: small letters and digits.'),
    };
  if (new Set(names).size !== names.length)
    return {
      section: 'network',
      words: t('lxcs.nic_name_twice', 'Two interfaces have the same name inside: give each its own.'),
    };
  if (s.nics.some((n) => n.mac && !MAC.test(n.mac)))
    return {
      section: 'network',
      words: t('lxcs.mac_bad', 'A MAC address is six pairs like 02:16:3e:12:34:56, or empty.'),
    };
  for (const n of s.nics)
    for (const v of [4, 6])
      if (n[`ip${v}`] === 'static' && !String(n[`ip${v}_address`]).includes('/'))
        return {
          section: 'network',
          words: t('lxcs.addr_bad', 'A fixed address needs its prefix, like 192.0.2.40/24 ({name}).', { name: n.name }),
        };
  if (s.nics.some((n) => n.vlan && n.network === 'nat'))
    return {
      section: 'network',
      words: t('lxcs.vlan_nat', 'The private network has no VLANs: pick a bridge for a VLAN tag.'),
    };
  if ((s.mknod || s.mounts.length) && !s.privileged)
    return {
      section: 'advanced',
      words: t('lxcs.needs_priv', 'Device nodes and NFS or SMB mounts inside need Privileged.'),
    };
  return null;
}

// --- small markup helpers ---------------------------------------------------------------------------

const sel = (on) => (on ? 'selected' : '');

/** A switch with its label and a line under it. `k`: the setting it changes. */
function switchRow(k, on, label, note, o = {}) {
  const id = `lxs-${k}`;
  return html`<div class="lxs-row${o.tone ? ` is-${o.tone}` : ''}">
    <div class="lxs-row-t"><label class="lxs-l" for="${id}">${label}${o.badge ? html` <span class="lxs-pw">${o.badge}</span>` : ''}</label>
      ${note ? html`<span class="vmx-hint" id="${id}-d">${note}</span>` : ''}${o.why ? html`<span class="vmx-hint lxs-why">${o.why}</span>` : ''}</div>
    <input type="checkbox" class="vmlx-switch" role="switch" id="${id}" data-k="${k}" data-type="bool" ${on ? 'checked' : ''} ${o.off ? 'disabled' : ''} ${note ? raw(`aria-describedby="${id}-d"`) : ''} />
  </div>`;
}

/** A labelled field: a number or text input, or a select of [value, words] pairs. */
function field(k, label, value, o = {}) {
  const id = o.id || `lxs-${k}`;
  const attrs = raw(
    [
      o.list ? `data-l="${o.list}" data-i="${o.i}" data-f="${k}"` : `data-k="${k}"`,
      o.type === 'number' ? 'data-type="num"' : o.type === 'float' ? 'data-type="float"' : '',
      o.hint ? `aria-describedby="${id}-h"` : '',
    ]
      .filter(Boolean)
      .join(' ')
  );
  const control = o.options
    ? html`<select id="${id}" class="vmx-select" ${attrs} ${o.off ? 'disabled' : ''}>${o.options.map(
        ([v, w]) => html`<option value="${v}" ${sel(String(v) === String(value))}>${w}</option>`
      )}</select>`
    : html`<input id="${id}" class="vmx-input${o.mono ? ' lxs-mono' : ''}" ${attrs} type="${o.type === 'number' || o.type === 'float' ? 'number' : 'text'}" value="${value}"
        ${o.type === 'float' ? raw('step="0.1" inputmode="decimal"') : o.type === 'number' ? raw('step="1" inputmode="numeric"') : raw('spellcheck="false" autocomplete="off"')}
        ${o.min !== undefined ? raw(`min="${o.min}"`) : ''} ${o.max !== undefined ? raw(`max="${o.max}"`) : ''}
        ${o.placeholder ? raw(`placeholder="${String(o.placeholder).replace(/"/g, '&quot;')}"`) : ''} ${o.off ? 'disabled' : ''} />`;
  return html`<div class="lxs-field${o.wide ? ' is-wide' : ''}"><label class="vmx-label" for="${id}">${label}</label>${control}${
    o.hint ? html`<span class="vmx-hint" id="${id}-h">${o.hint}</span>` : ''
  }</div>`;
}

const head = (id, note = '') =>
  html`<h3 class="lxs-title" id="lxs-sec-h" tabindex="-1">${sectionLabel(id)}${
    sectionTerm(id) ? html` <span class="lxs-term" translate="no">${sectionTerm(id)}</span>` : ''
  }</h3>${note ? html`<p class="vmx-hint">${note}</p>` : ''}`;

const infoBox = (words) => html`<p class="vmx-note lxs-info" role="note">${words}</p>`;

// --- the sections ------------------------------------------------------------------------------------

function stateWords(ct) {
  if (ct?.state === 'running') return t('lxcs.state_on', 'Running');
  if (ct?.state === 'stopped') return t('lxcs.state_off', 'Off');
  return String(ct?.state || '');
}

/** The features of Advanced that are on, in words. */
export function advancedOn(s) {
  const out = [];
  if (s.nesting) out.push(t('lxcs.nesting', 'Allow Docker inside'));
  if (s.fuse) out.push('FUSE');
  if (s.mounts.length) out.push(s.mounts.map((m) => (m === 'cifs' ? 'SMB' : 'NFS')).join(' · '));
  if (s.devices.length)
    out.push(t('lxcs.n_devices', '{n, plural, one {# device} other {# devices}}', { n: s.devices.length }));
  if (s.privileged) out.push(t('lxcs.privileged', 'Privileged'));
  return out;
}

function netSummary(s, choices) {
  const nets = choices?.networks || [];
  const first = s.nics[0] || newNic('eth0', s.network);
  const title = networkWords(nets.find((n) => n.id === first.network) || { id: first.network }).title;
  return s.nics.length > 1
    ? t('lxcs.net_more', '{network} · {n, plural, one {# interface} other {# interfaces}}', {
        network: title,
        n: s.nics.length,
      })
    : title;
}

function overviewHtml(s, ct, choices) {
  const yes = t('lxcs.yes', 'Yes');
  const no = t('lxcs.no', 'No');
  const swap =
    s.swap_mb < 0
      ? t('lxcs.swap_any', 'swap: no limit')
      : t('lxcs.swap_is', 'swap: {size}', { size: mbWords(s.swap_mb) });
  const facts = [
    [t('lxcs.f_system', 'System'), systemName(ct)],
    [t('lxcs.f_state', 'State'), stateWords(ct)],
    [t('lxcs.f_size', 'Size'), `${cpuWords(s.cpus)} · ${mbWords(s.memory_mb)} · ${swap}`],
    [
      t('lxcs.f_disk', 'Disk'),
      [
        poolWords(ct),
        s.disk_gb
          ? t('lxcs.limit_is', 'up to {size}', { size: formatBytes(s.disk_gb * 1024 ** 3) })
          : t('lxcs.no_limit_mid', 'no size limit'),
        s.disks.length
          ? t('lxcs.n_extra', '{n, plural, one {# extra disk} other {# extra disks}}', { n: s.disks.length })
          : '',
      ]
        .filter(Boolean)
        .join(' · '),
    ],
    [t('lxcs.f_network', 'Network'), netSummary(s, choices)],
    [
      t('lxcs.f_shares', 'Shared folders'),
      s.shares
        .map((x) => (x.read_only ? t('lxcs.ro_mark', '{name} (read-only)', { name: x.target }) : x.target))
        .join(', ') || t('lxcs.none', 'None'),
    ],
    [
      t('lxcs.autostart', 'Start with this Kiboto'),
      s.autostart
        ? s.start_order
          ? t('lxcs.yes_order', 'Yes · number {n} in the start order', { n: s.start_order })
          : yes
        : no,
    ],
    [t('lxcs.f_protection', 'Protection'), s.protection ? t('lxcs.on', 'On') : t('lxcs.off', 'Off')],
    [t('lxcs.s_advanced', 'Advanced'), advancedOn(s).join(' · ') || t('lxcs.none', 'None')],
  ];
  return html`${head('overview')}
    <dl class="lxs-facts">${facts.map(([k, v]) => html`<div><dt>${k}</dt><dd>${v}</dd></div>`)}</dl>
    ${s.tags.length ? html`<div class="lxs-tags"><span class="vmx-label">${t('lxcs.tags', 'Tags')}</span>${s.tags.map((x) => html`<span class="lxs-chip">${x}</span>`)}</div>` : ''}`;
}

const SWAPS = [-1, 0, 256, 512, 1024, 2048, 4096, 8192];

function sizeSecHtml(s, ct, choices) {
  const threads = Math.max(1, Number(choices?.host_threads) || 1);
  const swaps = SWAPS.includes(s.swap_mb) ? SWAPS : [...SWAPS, s.swap_mb].sort((a, b) => a - b);
  const swapWords = (mb) =>
    mb < 0 ? t('lxcs.swap_none_set', 'No limit') : mb === 0 ? t('lxcs.swap_zero', 'None') : mbWords(mb);
  return html`${head('size')}${sizeHtml(s, choices)}
    <div class="lxs-grid3">
      ${field('swap_mb', t('lxcs.swap', 'Swap'), s.swap_mb, {
        type: 'number',
        options: swaps.map((mb) => [mb, swapWords(mb)]),
        hint: t('lxcs.swap_h', 'Room on disk when its memory is full.'),
      })}
      ${field('cpu_limit', t('lxcs.cpu_limit', 'CPU limit'), s.cpu_limit, {
        type: 'float',
        min: 0,
        max: threads,
        hint: t('lxcs.cpu_limit_h', 'Processors at most, in tenths. 0: as many as it has.'),
      })}
      ${field('cpu_weight', t('lxcs.cpu_weight', 'CPU weight'), s.cpu_weight, {
        type: 'number',
        min: 1,
        max: 10000,
        hint: t('lxcs.cpu_weight_h', 'Its share when the processors are busy. 100 is the usual.'),
      })}
      ${field('pids_max', t('lxcs.pids', 'Process limit'), s.pids_max, {
        type: 'number',
        min: 128,
        max: 65536,
        hint:
          ct?.state === 'running'
            ? t(
                'lxcs.pids_h_on',
                'Programs and threads at once, at most. 4096 is the usual. Applies at its next start.'
              )
            : t('lxcs.pids_h', 'Programs and threads at once, at most. 4096 is the usual.'),
      })}
    </div>`;
}

const backingWords = (b) => ({ zfs: 'ZFS', btrfs: 'Btrfs' })[b] || t('lxcs.backing_dir', 'a folder');

/** Where its own disk is: "On tank (ZFS)". */
function poolWords(ct) {
  const pool =
    String(ct?.pool || '')
      .split('/')
      .pop() || '—';
  return t('lxcs.own_on', 'On {pool} ({kind})', { pool, kind: backingWords(ct?.disk_backing) });
}

/** The line under the window's title: its state, its system and the Container badge, as on its tile. */
export function headLine(ct) {
  const tone = ct?.state === 'running' ? 'ok' : 'plain';
  return html`<p class="lxs-head"><span class="lxs-dot is-${tone}" aria-hidden="true"></span><span>${stateWords(ct)} · ${systemName(ct)}</span>
    <span class="kb-tag kb-tag--info vmlx-badge">${t('lxcs.badge', 'Container')}</span></p>`;
}

function diskRow(d, i, zfs) {
  return html`<li class="lxs-box lxs-disk" data-row="${i}">
    ${field('path', t('lxcs.disk_path', 'Place inside'), d.path, { list: 'disks', i, id: `lxs-disk-${i}-path`, mono: true, placeholder: '/srv/data' })}
    ${field('size_gb', t('lxcs.disk_size', 'Size limit (GB)'), d.size_gb, { list: 'disks', i, id: `lxs-disk-${i}-size`, type: 'number', min: 0, off: !zfs })}
    <label class="lxs-inline"><input type="checkbox" class="vmlx-switch" role="switch" data-l="disks" data-i="${i}" data-f="read_only" data-type="bool" ${d.read_only ? 'checked' : ''} />${t('lxcs.read_only', 'Read-only')}</label>
    <label class="lxs-inline"><input type="checkbox" class="vmlx-switch" role="switch" data-l="disks" data-i="${i}" data-f="backup" data-type="bool" ${d.backup ? 'checked' : ''} />${t('lxcs.in_backups', 'Include in backups')}</label>
    <button type="button" class="btn-pill-toggle is-small" data-act="remove" data-l="disks" data-i="${i}" aria-label="${t('lxcs.remove_disk', 'Remove the disk at {path}', { path: d.path || '—' })}">${t('lxcs.remove', 'Remove')}</button>
  </li>`;
}

function disksHtml(s, ct) {
  const zfs = ct?.disk_backing === 'zfs';
  const limits = [0, 8, 16, 32, 64, 128, 256, 512, 1024].filter((g) => !g || g >= (ct?.disk_gb || 0));
  if (!limits.includes(s.disk_gb)) limits.push(s.disk_gb);
  return html`${head('disks')}
    <div class="lxs-box lxs-own">
      <div class="lxs-row-t"><span class="lxs-l">${t('lxcs.own_disk', 'Its own disk')}</span>
        <span class="vmx-hint">${poolWords(ct)}</span></div>
      ${field('disk_gb', t('lxcs.limit', 'Size limit'), s.disk_gb, {
        type: 'number',
        off: !zfs,
        options: limits
          .sort((a, b) => a - b)
          .map((g) => [g, g ? formatBytes(g * 1024 ** 3) : t('lxcs.no_limit', 'No limit')]),
      })}
    </div>
    <p class="vmx-hint">${zfs ? t('lxcs.grow_only', 'A disk only grows: a limit can be raised later, never lowered.') : t('lxcs.zfs_only', 'Only a disk on a ZFS pool can have a size limit.')}</p>
    <h4 class="lxs-sub">${t('lxcs.extra_disks', 'Extra disks')}</h4>
    ${s.disks.length ? html`<ul class="lxs-list">${s.disks.map((d, i) => diskRow(d, i, zfs))}</ul>` : html`<p class="vmx-hint">${t('lxcs.no_extra', 'No extra disks yet.')}</p>`}
    <p class="vmx-hint">${t('lxcs.extra_how', 'Each is a disk of its own beside its own disk, mounted at its place inside. Size limit 0: none. Removing one erases it, and only while the machine is off.')}</p>
    <button type="button" class="btn-pill-toggle is-small lxs-add" data-act="add" data-l="disks" title="${fullWhy(s.disks)}" ${fullWhy(s.disks) ? 'disabled' : ''}>${t('lxcs.add_disk', '+ Add a disk')}</button>`;
}

const IP4 = () => [
  ['dhcp', t('lxcs.ip_dhcp', 'Address by DHCP')],
  ['static', t('lxcs.ip_static', 'Fixed address')],
  ['off', t('lxcs.ip_off', 'None')],
];
const IP6 = () => [
  ['auto', t('lxcs.ip6_auto', 'From the router (SLAAC)')],
  ['dhcp', t('lxcs.ip6_dhcp', 'DHCPv6')],
  ['static', t('lxcs.ip_static', 'Fixed address')],
  ['off', t('lxcs.ip_off', 'None')],
];

/** An interface's line when it is folded: its network and how it gets its address. */
export function nicSummary(n, nets) {
  const net = networkWords(nets.find((x) => x.id === n.network) || { id: n.network }).title;
  const ip = n.ip4 === 'static' ? n.ip4_address : (IP4().find(([v]) => v === n.ip4) || ['', ''])[1];
  return [net, n.vlan ? `VLAN ${n.vlan}` : '', ip, n.mac].filter(Boolean).join(' · ');
}

function nicBody(n, i, nets) {
  const L = { list: 'nics', i };
  const id = (f) => `lxs-nic-${i}-${f}`;
  return html`<div class="lxs-grid3">
      ${field('network', t('lxcs.network', 'Network'), n.network, { ...L, id: id('net'), options: nets.map((x) => [x.id, networkWords(x).title]) })}
      ${field('vlan', t('lxcs.vlan', 'VLAN tag'), n.vlan || '', { ...L, id: id('vlan'), type: 'number', min: 1, max: 4094, off: n.network === 'nat', placeholder: t('lxcs.vlan_none', 'None') })}
      ${field('name', t('lxcs.nic_name', 'Name inside'), n.name, { ...L, id: id('name'), mono: true })}
      ${field('ip4', 'IPv4', n.ip4, { ...L, id: id('ip4'), options: IP4() })}
      ${n.ip4 === 'static' ? field('ip4_address', t('lxcs.address', 'Address'), n.ip4_address, { ...L, id: id('a4'), mono: true, placeholder: '192.0.2.40/24' }) : ''}
      ${n.ip4 === 'static' ? field('gw4', t('lxcs.gateway', 'Gateway'), n.gw4, { ...L, id: id('g4'), mono: true, placeholder: '192.0.2.1' }) : ''}
      ${field('ip6', 'IPv6', n.ip6, { ...L, id: id('ip6'), options: IP6() })}
      ${n.ip6 === 'static' ? field('ip6_address', t('lxcs.address', 'Address'), n.ip6_address, { ...L, id: id('a6'), mono: true, placeholder: '2001:db8::40/64' }) : ''}
      ${n.ip6 === 'static' ? field('gw6', t('lxcs.gateway', 'Gateway'), n.gw6, { ...L, id: id('g6'), mono: true }) : ''}
    </div>
    <details class="lxs-more" ${n.mac || n.mtu || n.rate_mbps || !n.up ? 'open' : ''}><summary>${t('lxcs.nic_more', 'More: MAC address, MTU, rate limit')}</summary>
      <div class="lxs-grid3">
        ${field('mac', t('lxcs.mac', 'MAC address'), n.mac, { ...L, id: id('mac'), mono: true, placeholder: t('lxcs.mac_auto', 'Picked by Kiboto') })}
        ${field('mtu', 'MTU', n.mtu || '', { ...L, id: id('mtu'), type: 'number', min: 576, max: 9000, placeholder: t('lxcs.mtu_auto', 'The network’s own') })}
        ${field('rate_mbps', t('lxcs.rate', 'Rate limit (Mbit/s)'), n.rate_mbps || '', { ...L, id: id('rate'), type: 'number', min: 1, placeholder: t('lxcs.rate_none', 'No limit') })}
      </div>
      <label class="lxs-inline"><input type="checkbox" class="vmlx-switch" role="switch" data-l="nics" data-i="${i}" data-f="up" data-type="bool" ${n.up ? 'checked' : ''} />${t('lxcs.connected', 'Connected at start')}</label>
    </details>`;
}

function nicRow(n, i, nets, open) {
  return html`<li class="lxs-box lxs-nic" data-row="${i}">
    <div class="lxs-nic-head"><span class="lxs-l lxs-mono" translate="no">${n.name}</span>
      <span class="vmx-hint lxs-grow">${nicSummary(n, nets)}</span>
      <button type="button" class="btn-pill-toggle is-small" data-act="toggle" data-l="nics" data-i="${i}" aria-expanded="${open ? 'true' : 'false'}">${open ? t('lxcs.done', 'Done') : t('lxcs.edit', 'Edit')}</button>
      ${i > 0 ? html`<button type="button" class="btn-pill-toggle is-small" data-act="remove" data-l="nics" data-i="${i}" aria-label="${t('lxcs.remove_nic', 'Remove {name}', { name: n.name })}">${t('lxcs.remove', 'Remove')}</button>` : ''}
    </div>
    ${open ? nicBody(n, i, nets) : ''}
  </li>`;
}

/** The networks offered, with each interface's own when the list lacks it. */
export function netChoices(s, choices) {
  const nets =
    Array.isArray(choices?.networks) && choices.networks.length ? [...choices.networks] : [{ id: 'nat', kind: 'nat' }];
  for (const n of s.nics) if (!nets.some((x) => x.id === n.network)) nets.push({ id: n.network, kind: '' });
  return nets;
}

function networkHtml(s, ct, choices, ui) {
  const nets = netChoices(s, choices);
  return html`${head('network')}
    <ul class="lxs-list">${s.nics.map((n, i) => nicRow(n, i, nets, ui.open.has(i)))}</ul>
    <p class="vmx-hint">${t('lxcs.net_how', 'A VLAN tag needs a bridge that filters VLANs. Kiboto writes a fixed address into the machine’s own network setup when it starts.')}</p>
    ${ui.bridgeNote || ''}
    <button type="button" class="btn-pill-toggle is-small lxs-add" data-act="add" data-l="nics" title="${fullWhy(s.nics)}" ${fullWhy(s.nics) ? 'disabled' : ''}>${t('lxcs.add_nic', '+ Add an interface')}</button>`;
}

function dnsHtml(s, ct) {
  return html`${head('dns', t('lxcs.dns_how', 'Written into the machine when it starts. Empty: what its network gives it.'))}
    <div class="lxs-grid2">
      ${field('hostname', t('lxcs.hostname', 'Host name'), s.hostname, { mono: true, placeholder: ct?.name || '' })}
      ${field('search_domain', t('lxcs.search', 'Search domain'), s.search_domain, { mono: true, placeholder: 'home.example' })}
      ${field('nameservers', t('lxcs.nameservers', 'Name servers'), s.nameservers.join(' '), {
        mono: true,
        wide: true,
        placeholder: '192.0.2.53',
        hint: t('lxcs.ns_h', 'Up to 3 addresses, split by spaces.'),
      })}
    </div>`;
}

function sharesSecHtml(s, ct, choices) {
  return html`${head('shares')}${sharesHtml(shareRows(s, choices))}
    <p class="vmx-hint">${t('lxcs.share_owner', 'Files that root inside the machine makes in a shared folder belong to this Kiboto’s root. Other users inside match people here by their user number.')}</p>`;
}

function startHtml(s) {
  return html`${head('start')}
    ${switchRow('autostart', s.autostart, t('lxcs.autostart', 'Start with this Kiboto'), t('lxcs.autostart_h', 'It starts when this Kiboto starts, in its order.'))}
    <div class="lxs-grid3">
      ${field('start_order', t('lxcs.order', 'Start order'), s.start_order || '', { type: 'number', min: 1, max: 1000, placeholder: t('lxcs.order_any', 'At the end'), hint: t('lxcs.order_h', 'The lowest number starts first; empty: after those with one.') })}
      ${field('start_delay', t('lxcs.delay', 'Wait after its start (s)'), s.start_delay, { type: 'number', min: 0, max: 600, hint: t('lxcs.delay_h', 'Before the next one starts.') })}
      ${field('stop_timeout', t('lxcs.stop', 'Time to shut down (s)'), s.stop_timeout, { type: 'number', min: 10, max: 600, hint: t('lxcs.stop_h', 'Then it is turned off.') })}
    </div>
    ${switchRow('protection', s.protection, t('lxcs.f_protection', 'Protection'), t('lxcs.protection_h', 'It can’t be deleted, nor its extra disks removed, until this is off.'))}`;
}

/** The time zones offered: this Kiboto's, its own as it is, then every zone the browser knows. */
export function zoneChoices(now) {
  let zones;
  try {
    zones = /** @type {any} */ (Intl).supportedValuesOf('timeZone');
  } catch {
    zones = ['UTC'];
  }
  const out = [
    ['', t('lxcs.tz_own', 'Its own setting')],
    ['host', t('lxcs.tz_host', 'The same as this Kiboto')],
    ...zones.map((z) => [z, z]),
  ];
  if (now && !out.some(([v]) => v === now)) out.push([now, now]);
  return out;
}

function optionsHtml(s) {
  const ttys = [[-1, t('lxcs.tty_default', 'As LXC sets it')], ...[0, 1, 2, 3, 4, 5, 6].map((n) => [n, String(n)])];
  return html`${head('options')}
    <div class="lxs-grid2">
      ${field('timezone', t('lxcs.tz', 'Time zone'), s.timezone, { options: zoneChoices(s.timezone), hint: t('lxcs.tz_h', 'Written into the machine when it starts.') })}
      ${field('tty_count', t('lxcs.ttys', 'Text consoles'), s.tty_count, { type: 'number', options: ttys, hint: t('lxcs.ttys_h', 'Logins on its own text screens (tty).') })}
    </div>
    ${switchRow('console', s.console, t('lxcs.console', 'Console'), t('lxcs.console_h', 'Its system’s own console. The terminal of Machines works either way.'))}`;
}

function snapshotsHtml() {
  return html`${head('snapshots')}${infoBox(t('lxcs.snap_later', 'Snapshots of light machines come in a later update. Until then, shut it down before a big change and keep a copy of what matters.'))}`;
}

function backupsHtml(s) {
  const rows = [[t('lxcs.own_disk', 'Its own disk'), true], ...s.disks.map((d) => [d.path || '—', d.backup])];
  return html`${head('backups')}${infoBox(t('lxcs.bk_later', 'Backups of light machines come in a later update. What each one will hold is set now:'))}
    <ul class="lxs-plain">${rows.map(([p, on]) => html`<li><span class="lxs-mono" translate="no">${p}</span><span class="vmx-hint">${on ? t('lxcs.bk_in', 'In backups') : t('lxcs.bk_out', 'Left out')}</span></li>`)}</ul>
    <button type="button" class="btn-pill-toggle is-small" data-go="disks">${t('lxcs.bk_change', 'Change in Disks')}</button>`;
}

function firewallHtml(s) {
  const home = s.nics.some((n) => n.network !== 'nat');
  return html`${head('firewall')}${infoBox(t('lxcs.fw_none', 'Kiboto has no firewall of its own for light machines yet.'))}
    <p class="vmx-hint">${home ? t('lxcs.fw_home', 'On your home network it is reached like any other device there: use the firewall inside it (ufw or nftables).') : t('lxcs.fw_private', 'On the private network nothing on your home network reaches it.')}</p>`;
}

function notesHtml(s) {
  return html`${head('notes')}
    ${field('tags', t('lxcs.tags', 'Tags'), s.tags.join(' '), { mono: true, hint: t('lxcs.tags_h', 'Short words split by spaces: small letters, digits, dots and dashes.') })}
    <div class="lxs-field is-wide"><label class="vmx-label" for="lxs-notes">${t('lxcs.notes', 'Notes')}</label>
      <textarea id="lxs-notes" class="vmx-input lxs-notes" data-k="notes" maxlength="8000" rows="8">${s.notes}</textarea>
      <span class="vmx-hint">${t('lxcs.notes_h', 'Only shown here. Kept on this Kiboto, never inside the machine.')}</span></div>`;
}

const WARN_ICON = raw(
  '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 4l9 16H3z"/><path d="M12 10v4M12 17v.5"/></svg>'
);

function deviceRow(d, i, offered) {
  const L = { list: 'devices', i };
  const opts = offered.some((x) => x.path === d.path) ? offered : [...offered, { path: d.path, real: '' }];
  return html`<li class="lxs-box lxs-dev" data-row="${i}">
    ${field('path', t('lxcs.device', 'Device'), d.path, { ...L, id: `lxs-dev-${i}`, options: opts.map((x) => [x.path, x.real ? `${x.path} → ${x.real}` : x.path]) })}
    ${field('uid', t('lxcs.dev_uid', 'Owner inside'), d.uid, { ...L, id: `lxs-dev-${i}-u`, type: 'number', min: 0, max: 65535 })}
    ${field('gid', t('lxcs.dev_gid', 'Group inside'), d.gid, { ...L, id: `lxs-dev-${i}-g`, type: 'number', min: 0, max: 65535 })}
    ${field('mode', t('lxcs.dev_mode', 'Mode'), (d.mode ?? 0o660).toString(8).padStart(4, '0'), { ...L, id: `lxs-dev-${i}-m`, mono: true })}
    <label class="lxs-inline"><input type="checkbox" class="vmlx-switch" role="switch" data-l="devices" data-i="${i}" data-f="read_only" data-type="bool" ${d.read_only ? 'checked' : ''} />${t('lxcs.read_only', 'Read-only')}</label>
    <button type="button" class="btn-pill-toggle is-small" data-act="remove" data-l="devices" data-i="${i}" aria-label="${t('lxcs.remove_dev', 'Remove {device}', { device: d.path })}">${t('lxcs.remove', 'Remove')}</button>
  </li>`;
}

/** Why an add button is off: each list holds up to eight. */
function fullWhy(list) {
  return list.length >= 8 ? t('lxcs.max8', 'Up to eight.') : '';
}

function advancedHtml(s, ct, choices) {
  const pw = t('lxcs.asks_pw', 'Asks your password first');
  const running = ct?.state === 'running';
  const offered = Array.isArray(choices?.devices) ? choices.devices : [];
  const privWhy =
    choices?.privileged_ok === false
      ? t('lxcs.priv_no', 'Not here: it needs Kiboto OS with AppArmor on.')
      : running
        ? t('lxcs.priv_running', 'Shut it down first to change this.')
        : '';
  const needPriv = s.privileged ? '' : t('lxcs.needs_priv_short', 'Needs Privileged.');
  const devWhy =
    choices?.devices_ok === false
      ? t('lxcs.dev_no', 'Devices can be given on Kiboto OS only.')
      : offered.length
        ? fullWhy(s.devices)
        : t('lxcs.dev_none', 'No devices to give were found');
  return html`${head('advanced')}
    <div class="lxs-warn" role="note">${WARN_ICON}<span>${t('lxcs.warn', 'Each of these weakens the wall between this light machine and this Kiboto. Turn on only what a program inside needs, and only for software you trust.')}</span></div>
    <div class="lxs-rows">
      ${switchRow('nesting', s.nesting, t('lxcs.nesting', 'Allow Docker inside'), t('lxcs.nesting_h', 'Lets it run containers of its own (nesting). Programs inside get more of the kernel’s mount and process rights.'))}
      ${switchRow('keyctl', s.keyctl, 'keyctl', t('lxcs.keyctl_h', 'Lets programs use the kernel’s key store, which is shared with this Kiboto. Docker inside needs it.'))}
      ${switchRow('fuse', s.fuse, 'FUSE', t('lxcs.fuse_h', 'Lets it mount file systems of its own (sshfs, rclone). A faulty one can hang programs that read it.'))}
      ${switchRow('mount_nfs', s.mounts.includes('nfs'), t('lxcs.nfs', 'NFS mounts inside'), t('lxcs.nfs_h', 'Lets it mount network folders itself: its root then talks to the kernel’s NFS code directly.'), { off: !s.privileged && !s.mounts.includes('nfs'), why: needPriv })}
      ${switchRow('mount_cifs', s.mounts.includes('cifs'), t('lxcs.smb', 'SMB mounts inside'), t('lxcs.smb_h', 'The same for Windows shares (SMB/CIFS).'), { off: !s.privileged && !s.mounts.includes('cifs'), why: needPriv })}
      ${switchRow('mknod', s.mknod, t('lxcs.mknod', 'Make device nodes'), t('lxcs.mknod_h', 'Lets its root create device files, which can reach this Kiboto’s hardware.'), { off: !s.privileged && !s.mknod, why: needPriv })}
      <div class="lxs-row lxs-devs"><div class="lxs-row-t"><span class="lxs-l">${t('lxcs.devices', 'Devices')} <span class="lxs-pw">${pw}</span></span>
        <span class="vmx-hint">${t('lxcs.devices_h', 'Give it a device of this Kiboto, like a graphics card for video or a Zigbee stick. A program inside then reaches that hardware directly.')}</span>
        ${choices?.devices_ok === false ? html`<span class="vmx-hint lxs-why">${t('lxcs.dev_no', 'Devices can be given on Kiboto OS only.')}</span>` : ''}
        ${s.devices.length ? html`<ul class="lxs-list">${s.devices.map((d, i) => deviceRow(d, i, offered))}</ul>` : ''}
        <button type="button" class="btn-pill-toggle is-small lxs-add" data-act="add" data-l="devices" title="${devWhy}" ${devWhy ? 'disabled' : ''}>${offered.length ? t('lxcs.add_dev', '+ Give a device') : t('lxcs.dev_none', 'No devices to give were found')}</button></div></div>
      ${switchRow('privileged', s.privileged, t('lxcs.privileged', 'Privileged'), t('lxcs.priv_h', 'Its root becomes this Kiboto’s root: a program that breaks out of it controls this Kiboto. Kiboto moves the owner of every file on its disks, so it must be off.'), { tone: 'crit', badge: pw, off: !!privWhy && !s.privileged, why: privWhy })}
    </div>`;
}

/**
 * A section's markup.
 * @param {string} id one of SECTIONS
 * @param {any} s settingsState()
 * @param {any} ct the light machine
 * @param {any} choices GET /api/containers/choices
 * @param {{ open: Set<number>, bridgeNote?: any }} ui
 */
export function sectionHtml(id, s, ct, choices, ui = { open: new Set() }) {
  const draw = {
    overview: () => overviewHtml(s, ct, choices),
    size: () => sizeSecHtml(s, ct, choices),
    disks: () => disksHtml(s, ct),
    network: () => networkHtml(s, ct, choices, ui),
    dns: () => dnsHtml(s, ct),
    shares: () => sharesSecHtml(s, ct, choices),
    start: () => startHtml(s),
    options: () => optionsHtml(s),
    snapshots: () => snapshotsHtml(),
    backups: () => backupsHtml(s),
    firewall: () => firewallHtml(s),
    notes: () => notesHtml(s),
    advanced: () => advancedHtml(s, ct, choices),
  }[id];
  return draw ? draw() : '';
}

/** The side list (desktop) and the section picker (phones). */
export function navHtml(current) {
  return html`<nav class="lxs-nav" aria-label="${t('lxcs.nav', 'Sections')}">${SECTIONS.map(
    (id) =>
      html`<button type="button" class="lxs-nav-item" data-sec="${id}" ${id === current ? raw('aria-current="true"') : ''}><span>${sectionLabel(id)}</span>${
        sectionTerm(id) ? html`<span class="lxs-nav-term" translate="no">${sectionTerm(id)}</span>` : ''
      }</button>`
  )}</nav>
  <div class="lxs-pick"><label class="vmx-label" for="lxs-pick">${t('lxcs.section', 'Section')}</label>
    <select id="lxs-pick" class="vmx-select">${SECTIONS.map((id) => html`<option value="${id}" ${sel(id === current)}>${sectionLabel(id)}</option>`)}</select></div>`;
}

/** The value an input stands for, by its data-type. */
function valueOf(el) {
  const type = el.dataset.type;
  if (type === 'bool') return /** @type {HTMLInputElement} */ (el).checked;
  const v = String(el.value ?? '').trim();
  if (type === 'num') return v === '' ? 0 : Math.round(Number(v));
  if (type === 'float') return v === '' ? 0 : Number(v);
  return v;
}

/**
 * Puts an edited field into the state. Returns whether the section must be drawn again (a choice that
 * shows or hides other fields).
 * @param {any} s settingsState()
 * @param {HTMLElement} el the field
 */
export function takeField(s, el) {
  const k = el.dataset.k;
  if (k === 'mount_nfs' || k === 'mount_cifs') {
    const kind = k.slice(6);
    const on = valueOf(el);
    s.mounts = ['nfs', 'cifs'].filter((m) => (m === kind ? on : s.mounts.includes(m)));
    return false;
  }
  if (k === 'nameservers' || k === 'tags') {
    s[k] = String(valueOf(el))
      .split(/[\s,]+/)
      .filter(Boolean);
    return false;
  }
  if (k === 'start_order') {
    s.start_order = valueOf(el) || 0;
    return false;
  }
  if (k) {
    s[k] = valueOf(el);
    if (k === 'nesting' && s.nesting) s.keyctl = true; // Docker inside needs keyctl
    return k === 'nesting' || k === 'privileged';
  }
  const list = el.dataset.l;
  const row = s[list || '']?.[Number(el.dataset.i)];
  const f = el.dataset.f || '';
  if (!row || !f) return false;
  if (f === 'mode') {
    const m = parseInt(String(valueOf(el)), 8);
    row.mode = Number.isFinite(m) ? m : row.mode;
  } else if (['vlan', 'mtu', 'rate_mbps', 'size_gb', 'uid', 'gid'].includes(f)) {
    const v = String(/** @type {HTMLInputElement} */ (el).value || '').trim();
    row[f] = v === '' ? 0 : Math.round(Number(v));
  } else row[f] = valueOf(el);
  return f === 'ip4' || f === 'ip6' || f === 'network';
}

/** Adds or removes a disk, an interface or a device. */
export function changeList(s, list, act, i, choices) {
  if (act === 'remove') {
    s[list].splice(i, 1);
    return;
  }
  if (list === 'disks') s.disks.push({ id: '', path: '', size_gb: 0, read_only: false, backup: true });
  if (list === 'nics') {
    let n = s.nics.length;
    while (s.nics.some((x) => x.name === `eth${n}`)) n += 1;
    const home = (choices?.networks || []).find((x) => x.kind === 'home');
    s.nics.push(newNic(`eth${n}`, home?.id || 'nat'));
  }
  if (list === 'devices') {
    const free = (choices?.devices || []).find((d) => !s.devices.some((x) => x.path === d.path));
    if (free) s.devices.push({ path: free.path, uid: 0, gid: 0, mode: 0o660, read_only: false });
  }
}
