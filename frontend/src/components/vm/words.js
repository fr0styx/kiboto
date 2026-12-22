/**
 * What a virtual machine's card says, in plain words: its state, where it starts from, which network
 * it is on, its address, its load and why it stopped. Pure functions over the server's VM record, so
 * the card, the menus and the dialogs say the same thing (VM rebuild, 3 Dec).
 *
 * The record may come from an older server: every reader falls back to the older fields
 * (boot_order, network_mode, ip_address, cpu_usage_pct, autostart as a flag).
 */
import { html, raw } from '../../html.js';
import { t } from '../../i18n.js';

/** A message key in words, or `fallback` when this page does not know the key yet. */
export function keyText(key, params = null, fallback = '') {
  if (!key) return fallback;
  const said = t(String(key), '', params || null);
  return said && said !== key ? said : fallback;
}

export const isRunning = (vm) => vm?.state === 'running';
export const isPaused = (vm) => vm?.state === 'paused';
export const isWindows = (vm) => vm?.os_family === 'windows';

/** A log's last lines as text, one per line: the server sends a list of lines (vm_view.error_view);
 *  String() of that joined them with commas into one line. An older answer's one string is kept. */
export function logLines(tail) {
  if (Array.isArray(tail)) return tail.map((line) => String(line ?? '')).join('\n');
  return String(tail || '');
}

/** The last error the server kept for a machine, or null. Accepts the older plain-text field. */
export function lastError(vm) {
  const e = vm?.last_error;
  if (!e) return null;
  if (typeof e === 'string') return { text: e, log_tail: '' };
  const text = keyText(e.text_key, e.params, e.text || t('vmx.err_generic', 'It stopped with an error.'));
  return { text, log_tail: logLines(e.log_tail) };
}

/** True when the machine is off and the server kept why it stopped by itself. */
export const stoppedByItself = (vm) =>
  !!lastError(vm) && !['running', 'paused', 'shutting_down', 'starting'].includes(vm?.state);

/** The one state badge: words and a tone (ok, warn, crit or plain). No process numbers. */
export function stateBadge(vm) {
  if (vm?.template) return { text: t('vmtpl.badge', 'Template'), tone: 'plain' }; // never starts
  const s = String(vm?.state || 'stopped').toLowerCase();
  if (vm?.restarting) return { text: t('vmpg.st_restarting', 'Restarting'), tone: 'warn' };
  if (s === 'running') return { text: t('vmm.st_running', 'Running'), tone: 'ok' };
  if (s === 'paused') return { text: t('vmm.st_paused', 'Paused'), tone: 'warn' };
  if (s === 'shutting_down') return { text: t('vmp.st_shutting', 'Shutdown requested'), tone: 'warn' };
  if (s === 'starting') return { text: t('vmx.st_starting', 'Starting'), tone: 'warn' };
  if (stoppedByItself(vm)) return { text: t('vmx.st_crashed', 'Stopped by itself'), tone: 'crit' };
  return { text: t('vmcv.st_off', 'Off'), tone: 'plain' };
}

/** "iso" or "disk": what the machine starts from. */
export function bootFrom(vm) {
  const order = vm?.boot?.order || vm?.boot_order;
  // set to the installer with no disc in it, the machine starts from its disk (vm_qemu: -boot order=c)
  if (order === 'iso') return hasDisc(vm) ? 'iso' : 'disk';
  if (order === 'disk') return order;
  return vm?.iso_path ? 'iso' : 'disk';
}

/** Whether an installer disc is in the machine (the server's boot.iso_attached, else its iso_path). */
function hasDisc(vm) {
  if (vm?.boot && typeof vm.boot.iso_attached === 'boolean') return vm.boot.iso_attached;
  return vm && 'iso_path' in vm ? !!vm.iso_path : true;
}

/** "Installer disc" or "Its disk". */
export function bootPlace(vm) {
  return bootFrom(vm) === 'iso' ? t('vmx.boot_iso', 'Installer disc') : t('vmx.boot_disk', 'Its disk');
}

/** "Boots from: Installer disc" or "Boots from: Its disk". */
export function bootWords(vm) {
  return t('vmx.boot_from', 'Boots from: {place}', { place: bootPlace(vm) });
}

/** The network a machine is on: mode "bridge" or "nat", the bridge, and whether it fell back. */
export function networkOf(vm) {
  const n = vm?.network;
  if (n && typeof n === 'object') {
    return {
      mode: n.mode === 'nat' || n.fell_back ? 'nat' : 'bridge',
      bridge: n.bridge || vm.bridge || '',
      fellBack: !!n.fell_back,
      noteKey: n.note_key || '',
    };
  }
  const legacy = String(vm?.network_mode || '').toLowerCase();
  const nat =
    legacy === 'user' || legacy === 'nat' || legacy === 'slirp' || vm?.bridge === 'nat' || !!vm?.network_fell_back;
  return { mode: nat ? 'nat' : 'bridge', bridge: vm?.bridge || '', fellBack: !!vm?.network_fell_back, noteKey: '' };
}

/**
 * The network line in plain words, with a warning when the machine was set to the home network and
 * started on the private one because the bridge was not there.
 * @returns {{ text: string, warn: string }}
 */
export function networkWords(vm) {
  const net = networkOf(vm);
  const text =
    net.mode === 'nat'
      ? t('vmx.net_nat', 'Private network — reaches the internet only')
      : t('vmx.net_home', 'On your home network');
  let warn = '';
  if (net.fellBack) {
    warn = keyText(
      net.noteKey,
      { bridge: net.bridge },
      t(
        'vmx.net_fell_back',
        'Set to the home network, but its bridge was not there when it started, so nothing at home reaches it.'
      )
    );
  }
  return { text, warn };
}

/** A network choice from GET /api/vms/networks in words. */
export function networkChoiceWords(net) {
  if (!net) return '';
  if (net.id === 'nat') return t('vmx.net_nat', 'Private network — reaches the internet only');
  if (net.kind === 'home') return t('vmx.net_home_named', 'On your home network ({bridge})', { bridge: net.id });
  return t('vmx.net_bridge', 'Network bridge {bridge}', { bridge: net.id });
}

/**
 * Why a machine set to this bridge would start on the private network here ("" when it can join):
 * the server marks it (GET /api/vms/networks: usable false, why "no_tun" or "not_here").
 */
export function networkUnusableWords(net) {
  if (!net || net.usable !== false) return '';
  if (net.why === 'no_tun') {
    return t(
      'vmx.net_no_tun',
      "Kiboto can't put a machine on a bridge here: it runs without access to network cards (/dev/net/tun). A machine set to it starts on the private network."
    );
  }
  return t(
    'vmx.net_not_here',
    "{bridge} is the host's bridge, outside Kiboto's own network here, so a machine set to it starts on the private network.",
    { bridge: net.id }
  );
}

/** The network a new machine gets by default: the private network (owner's answer, 8 Dec); one that
 *  needs the home network (a catalog entry saying so, Home Assistant OS) gets the home bridge when
 *  there is one. */
export function defaultNetwork(nets, wantsHome = false) {
  const list = Array.isArray(nets) ? nets.filter(Boolean) : [];
  const home = list.find((n) => n.kind === 'home');
  if (wantsHome && home) return home.id;
  return 'nat';
}

/** The machine's address, only while it runs; "" otherwise (a stopped machine has none). */
export function shownIp(vm) {
  if (!isRunning(vm)) return '';
  return String(vm?.ip || vm?.ip_address || '');
}

const clampPct = (n) => Math.max(0, Math.min(100, Math.round(Number(n) || 0)));

/** Measured load: {cpu, ram, uptime} in percent and seconds, or null when the server sent none. */
export function liveStats(vm) {
  if (!isRunning(vm)) return null;
  const s = vm?.stats;
  const cpu = s && typeof s.cpu_pct === 'number' ? s.cpu_pct : vm?.cpu_usage_pct;
  const ram = s && typeof s.ram_pct === 'number' ? s.ram_pct : vm?.ram_usage_pct;
  if (typeof cpu !== 'number' || typeof ram !== 'number') return null;
  const up = s && typeof s.uptime_s === 'number' ? s.uptime_s : vm?.uptime_seconds;
  return { cpu: clampPct(cpu), ram: clampPct(ram), uptime: typeof up === 'number' ? up : null };
}

/** "3 min", "2 h 5 min", "4 days 3 h". */
export function uptimeWords(seconds) {
  const s = Math.max(0, Math.floor(Number(seconds) || 0));
  const days = Math.floor(s / 86400);
  const hours = Math.floor((s % 86400) / 3600);
  const mins = Math.floor((s % 3600) / 60);
  if (days) return t('vmx.up_days', '{d, plural, one {# day} other {# days}} {h} h', { d: days, h: hours });
  if (hours) return t('vmx.up_hours', '{h} h {m} min', { h: hours, m: mins });
  return t('vmx.up_mins', '{m} min', { m: mins });
}

/** The guest tools inside: {connected, version} or null when the server says nothing. */
export function agentOf(vm) {
  const a = vm?.agent;
  if (!a || typeof a !== 'object') return null;
  return { connected: !!a.connected, version: String(a.version || '') };
}

/** The Linux command that mounts a folder the NAS shares with a machine: over virtio 9p, or over
 *  virtiofs for a machine made to share folders that way (`method`, see sharingOf). */
export function mountCommand(tag, method = '9p') {
  const name = shareTag(tag);
  if (method === 'virtiofs') return `sudo mount -t virtiofs ${name} /mnt/${name}`;
  return `sudo mount -t 9p -o trans=virtio,version=9p2000.L ${name} /mnt/${name}`;
}

/** How a machine's folders reach it now: 'virtiofs' for a machine made with it whose folders did not
 *  fall back to 9p at its start (virtiofsd could not run), else '9p' (every machine made before). */
export const sharingOf = (vm) => (vm?.folder_sharing === 'virtiofs' && !vm?.shares_fell_back ? 'virtiofs' : '9p');

/** A share's mount tag as the server passes it to QEMU (letters, digits, - and _). */
export const shareTag = (tag) => String(tag || 'share').replace(/[^A-Za-z0-9_-]/g, '_');

/** Whether the console can send the clipboard: the machine's clipboard channel (older servers:
 *  while its guest tools run). */
export function clipboardOn(vm) {
  const c = vm?.clipboard;
  if (c && typeof c === 'object') return !!c.channel;
  return !!agentOf(vm)?.connected;
}

/** Start with the NAS: {on, order, delay} from the new object or the older flag. */
export function autostartOf(vm) {
  const a = vm?.autostart;
  if (a && typeof a === 'object') {
    return { on: !!a.on, order: Number(a.order) || 0, delay: Number(a.delay_s) || 0 };
  }
  return { on: !!a, order: 0, delay: 0 };
}

/** Boot details: Secure Boot (null when unknown), the security chip ("ok", "missing", "off"). */
export function bootOf(vm) {
  const b = vm?.boot || {};
  return {
    secureBoot: b.secure_boot === undefined ? null : !!b.secure_boot,
    tpm: b.tpm || (vm?.tpm_enabled ? 'ok' : 'off'),
    machine: b.machine || '',
  };
}

/** A warning when the security chip was asked for but could not start (swtpm missing). */
export function tpmWarning(vm) {
  return bootOf(vm).tpm === 'missing'
    ? t('vmx.tpm_missing', 'The security chip (TPM) did not start: swtpm is not installed on this Kiboto.')
    : '';
}

/** What a start went ahead with but says (the server's warnings: Windows 11 without the TPM it asks
 *  for, adapters left on the private network: 'vmx.start_nics_fell_back', whose words come with this
 *  window), each in words, in the server's text_key when it sent one. [] when there is none. */
export function startWarnings(res) {
  const list = Array.isArray(res?.warnings) ? res.warnings : [];
  return list
    .map((w) => (w && typeof w === 'object' ? keyText(w.text_key, w.params, String(w.text || '')) : String(w || '')))
    .filter(Boolean);
}

/** "2 running · 1 stopped · 1 need a look" for the window's header. */
export function summaryWords(vms) {
  const list = Array.isArray(vms) ? vms : [];
  if (!list.length) return '';
  const running = list.filter(isRunning).length;
  const look = list.filter(stoppedByItself).length;
  const busy = list.filter((v) => isPaused(v) || v?.state === 'shutting_down' || v?.state === 'starting').length;
  const stopped = list.length - running - look - busy;
  const parts = [t('vmx.sum_running', '{n} running', { n: running })];
  if (stopped > 0) parts.push(t('vmx.sum_stopped', '{n} stopped', { n: stopped }));
  if (look > 0)
    parts.push(
      look === 1 ? t('vmcv.sum_look_one', '1 needs a look') : t('vmx.sum_look', '{n} need a look', { n: look })
    );
  return parts.join(' · ');
}

/** The library head's counts, each with its tone: running (ok), paused and off (plain), and the
 *  machines that need a look (warn): those that stopped by themselves, and those that are off and
 *  cannot start for lack of memory (`short`, card.js roomProblem). A machine short of memory is off
 *  too, so it counts in both, as the VMLibrary board does. Groups with no machine are left out.
 *  @param {any[]} vms
 *  @param {(vm: any) => boolean} [short] */
export function summaryParts(vms, short = () => false) {
  const list = Array.isArray(vms) ? vms : [];
  const running = list.filter(isRunning).length;
  const crashed = list.filter(stoppedByItself).length;
  const look = crashed + list.filter((v) => !stoppedByItself(v) && short(v)).length;
  const paused = list.filter(isPaused).length;
  const off = list.length - running - crashed - paused;
  const parts = [{ tone: 'ok', text: t('vmx.sum_running', '{n} running', { n: running }) }];
  const rest = [];
  if (paused) rest.push(t('vmcv.sum_paused', '{n} paused', { n: paused }));
  if (off) rest.push(t('vmcv.sum_off', '{n} off', { n: off }));
  if (rest.length) parts.push({ tone: 'plain', text: rest.join(' · ') });
  if (look)
    parts.push({
      tone: 'warn',
      text: look === 1 ? t('vmcv.sum_look_one', '1 needs a look') : t('vmx.sum_look', '{n} need a look', { n: look }),
    });
  return parts;
}

/** The refusal or error a start ended with, in words: the server's text_key when it sent one. */
export function refusalText(err) {
  const body = err?.body;
  const d = body && typeof body.detail === 'object' && body.detail ? body.detail : body;
  if (d && d.text_key) return keyText(d.text_key, d.params, err?.message || '');
  return err?.detail || err?.message || t('vmx.err_generic', 'It stopped with an error.');
}

/** The NAS's real installer folder, as the server says (VM_ISO_DIR or <pool>/vms/isos), or words
 *  for it while that is not known (audit problem 6: the windows named one fixed Unraid path).
 *  @param {any} tel the host's numbers (GET /api/vms/telemetry) */
export function isoDir(tel) {
  return tel?.iso_dir || t('viso.the_folder', 'the installer folder');
}

/** The server's machine-name rule (vm_names.checked): 2 to 64 characters once trimmed, spaces
 *  welcome, no slash, backslash, angle brackets, quote, backtick or control character. Files and
 *  services are named by the machine's id, never by this name. */
export function nameOk(name) {
  const n = String(name || '').trim();
  return n.length >= 2 && n.length <= 64 && !/[\x00-\x1f\x7f/\\<>"`]/.test(n);
}

/** The name rule under a name field (the field's aria-describedby points at it): hidden until a
 *  name breaks it, unless `shown`. The server's own sentence (vm_names.RULE_KEY). */
export function nameRuleHtml(id, shown = false) {
  return html`<p class="vmx-hint vmx-name-rule" id="${id}"${shown ? '' : raw(' hidden')}>${t(
    'srv.vmx_name_bad',
    'A name has 2 to 64 characters. Spaces are fine; / \\ < > " and ` are not.'
  )}</p>`;
}

function markName(input, rule, ok) {
  if (ok) input.removeAttribute('aria-invalid');
  else input.setAttribute('aria-invalid', 'true');
  if (!rule) return;
  if (!ok) rule.hidden = false;
  rule.classList.toggle('is-bad', !ok);
}

/** True when the field's name keeps the rule. Else the field turns red, the rule under it is said
 *  in words and the field gets the focus; the red goes as soon as the name is fixed. */
export function nameFieldOk(input, rule) {
  const ok = nameOk(input.value);
  markName(input, rule, ok);
  if (!ok) {
    input.focus();
    if (!input.dataset.nameWatch) {
      input.dataset.nameWatch = '1';
      input.addEventListener('input', () => markName(input, rule, nameOk(input.value)));
    }
  }
  return ok;
}
