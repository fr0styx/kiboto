/**
 * Light machines (LXC system containers, Kiboto OS only): the forms. "New machine" asks which kind
 * when light machines are on, the new light machine's form (its name, system, pool, size, network,
 * shared folders and, folded away, Docker inside and starting with the NAS), and a light machine's
 * settings, which apply at its next start. Rules and markup are exported for the tests; the window
 * (lxc-cards.js) opens these only for administrators, as the routes (system:config) allow.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { formatBytes } from '../../format.js';
import { showToast } from '../../toast.js';
// the machines' helpers come through the Machines window's first module, so that their words stay in its part
import {
  bindBridgeLink,
  bridgeNoteHtml,
  defaultNetwork,
  networkChoiceWords,
  openVmDialog,
  refusalText,
  vmState,
} from '../vm-manager.js';

/** The server's name rule: a-z, 0-9 and dashes, 1 to 40, starting and ending with a letter or digit. */
export const NAME_RULE = /^[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?$/;
const SHARE_TARGET = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;
const MB = 1024 * 1024;

/** The systems' own names (proper names, never translated). */
const DISTROS = {
  debian: 'Debian',
  ubuntu: 'Ubuntu',
  alpine: 'Alpine',
  archlinux: 'Arch Linux',
  arch: 'Arch Linux',
  fedora: 'Fedora',
  rockylinux: 'Rocky Linux',
  rocky: 'Rocky Linux',
};

/** "Debian trixie": a light machine's system, from its distro and release. */
export function systemName(ct) {
  const d = String(ct?.distro || '').toLowerCase();
  const name = DISTROS[d] || (d ? d.charAt(0).toUpperCase() + d.slice(1) : '');
  return [name, String(ct?.release || '')].filter(Boolean).join(' ');
}

/** Memory in the reader's units: "512 MB", "1.5 GB". */
export const memoryWords = (mb) => formatBytes((Number(mb) || 0) * MB);

/** Why a name can't be used, or ''. */
export function nameProblem(name, taken = []) {
  const n = String(name || '');
  if (!NAME_RULE.test(n))
    return t(
      'lxcm.name_bad',
      'Use 1 to 40 lowercase letters, digits and dashes, starting and ending with a letter or digit.'
    );
  if (taken.includes(n)) return t('lxcm.name_taken', 'A machine with this name exists already: choose another one.');
  return '';
}

/** A free name for a new light machine: "debian-1", "debian-2", ... */
export function suggestName(distro, taken = []) {
  const base =
    String(distro || 'light')
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-+|-+$/g, '')
      .slice(0, 30) || 'light';
  for (let i = 1; i < 1000; i += 1) {
    const name = `${base}-${i}`;
    if (!taken.includes(name)) return name;
  }
  return base;
}

/** The name a shared folder gets inside (/mnt/<target>): the folder's own name, made safe. */
export function targetFor(name) {
  const safe = String(name || '')
    .replace(/[^A-Za-z0-9._-]+/g, '-')
    .replace(/^[^A-Za-z0-9]+/, '')
    .slice(0, 64);
  return safe || 'share';
}

/**
 * The form's start: a new light machine (`ct` null) or one's own values.
 * @param {any} choices GET /api/containers/choices
 * @param {any} [ct] the light machine whose settings are changed
 */
export function formState(choices, ct = null) {
  const c = choices || {};
  const nets = Array.isArray(c.networks) ? c.networks : [];
  const threads = Math.max(1, Number(c.host_threads) || 1);
  const memMax = Math.max(256, Number(c.memory_mb_max) || 1024);
  if (ct)
    return {
      cpus: Math.min(threads, Math.max(1, Number(ct.cpus) || 1)),
      memory_mb: Math.min(memMax, Math.max(256, Number(ct.memory_mb) || 1024)),
      network: String(ct.network || 'nat'),
      shares: (Array.isArray(ct.shares) ? ct.shares : []).map((s) => ({
        path: s.path,
        target: s.target,
        read_only: s.read_only !== false,
      })),
      nesting: !!ct.nesting,
      autostart: !!ct.autostart,
    };
  const images = Array.isArray(c.images) ? c.images : [];
  const pools = Array.isArray(c.pools) ? c.pools : [];
  const taken = (vmState.lxcNames || []).concat((vmState.list || []).map((v) => String(v.name || '')));
  return {
    name: suggestName(images[0]?.distro, taken),
    image: images.length ? 0 : -1,
    pool: String(pools[0]?.path || ''), // Companion's one choice is Kiboto's data folder, path ''
    cpus: Math.min(2, threads),
    memory_mb: Math.min(1024, memMax),
    network: defaultNetwork(nets, vmState.homeForNew === true),
    shares: [],
    nesting: false,
    autostart: false,
  };
}

const sel = (on) => (on ? 'selected' : '');
const chk = (on) => (on ? 'checked' : '');

function nameHtml(f) {
  return html`<label class="vmx-label" for="vmlx-name">${t('lxcm.name', 'Name of the light machine')}</label>
    <input id="vmlx-name" class="vmx-input" type="text" maxlength="40" value="${f.name}" autocomplete="off" spellcheck="false" aria-describedby="vmlx-name-rule" />
    <p class="vmx-hint" id="vmlx-name-rule">${t('lxcm.name_rule', 'Lowercase letters, digits and dashes, up to 40.')}</p>`;
}

function imageHtml(f, choices) {
  const images = Array.isArray(choices?.images) ? choices.images : [];
  const err = String(choices?.images_error || '');
  return html`<label class="vmx-label" for="vmlx-image">${t('lxcm.system', 'System')}</label>
    <select id="vmlx-image" class="tz-select vmx-select" ${images.length ? '' : 'disabled'}>
      ${images.map((im, i) => html`<option value="${i}" ${sel(i === f.image)}>${im.label || systemName(im)}</option>`)}
    </select>
    ${
      err
        ? html`<p class="vmx-note is-warn" role="alert">${t('lxcm.images_error', 'The list of systems could not be read: {error}', { error: err })}</p>`
        : html`<p class="vmx-hint">${t('lxcm.image_note', 'Kiboto downloads the system (about 100 MB) and checks its signature. This takes a minute or more.')}</p>`
    }`;
}

function poolHtml(f, choices) {
  const pools = Array.isArray(choices?.pools) ? choices.pools : [];
  return html`<label class="vmx-label" for="vmlx-pool">${t('lxcm.pool', 'Pool for its disk')}</label>
    <select id="vmlx-pool" class="tz-select vmx-select">
      ${pools.map((p) => {
        const free = p.space?.free ? t('lxcm.free', '{size} free', { size: formatBytes(p.space.free) }) : '';
        const path = String(p.path || '');
        const name = path ? p.pool || path : t('lxcm.data_folder', 'Kiboto’s data folder');
        return html`<option value="${path}" ${sel(path === f.pool)}>${[name, free].filter(Boolean).join(' · ')}</option>`;
      })}
    </select>`;
}

function sizeHtml(f, choices) {
  const threads = Math.max(1, Number(choices?.host_threads) || 1);
  const memMax = Math.max(256, Number(choices?.memory_mb_max) || 1024);
  return html`<div class="vmx-size-grid">
    <label class="vmx-label" for="vmlx-cpu">${t('lxcm.cpu', 'Processor')}: <output id="vmlx-cpu-out">${t('lxcm.cpus', '{n, plural, one {# processor} other {# processors}}', { n: f.cpus })}</output></label>
    <input id="vmlx-cpu" type="range" min="1" max="${threads}" step="1" value="${f.cpus}" />
    <label class="vmx-label" for="vmlx-mem">${t('lxcm.memory', 'Memory')}: <output id="vmlx-mem-out">${memoryWords(f.memory_mb)}</output></label>
    <input id="vmlx-mem" type="range" min="256" max="${memMax}" step="256" value="${f.memory_mb}" />
    <p class="vmx-hint">${t('lxcm.size_note', 'The most it may use. A light machine takes only what its programs need.')}</p>
  </div>`;
}

function networkHtml(f, choices) {
  const nets = Array.isArray(choices?.networks) && choices.networks.length ? choices.networks : [{ id: 'nat' }];
  const list = nets.some((n) => n.id === f.network) ? nets : [...nets, { id: f.network, kind: '' }];
  return html`<fieldset class="vmx-choices"><legend>${t('lxcm.network', 'Network')}</legend>
    ${list.map(
      (
        n
      ) => html`<label class="vmx-radio"><input type="radio" name="vmlx-net" value="${n.id}" ${chk(f.network === n.id)} />
        <span>${networkChoiceWords(n)}</span></label>`
    )}
    ${bridgeNoteHtml(list)}
  </fieldset>`;
}

/** The folders this administrator may give, and any the light machine has that the list lacks. */
export function shareRows(f, choices) {
  const offered = Array.isArray(choices?.shares) ? choices.shares : [];
  const rows = offered.map((s) => {
    const had = f.shares.find((x) => x.path === s.path);
    return {
      path: s.path,
      name: s.name,
      on: !!had,
      target: had?.target || targetFor(s.name),
      ro: had ? had.read_only : true,
    };
  });
  for (const had of f.shares)
    if (!rows.some((r) => r.path === had.path))
      rows.push({
        path: had.path,
        name: String(had.path).split('/').pop() || had.path,
        on: true,
        target: had.target,
        ro: had.read_only,
      });
  return rows;
}

function sharesHtml(f, choices) {
  const rows = shareRows(f, choices);
  return html`<fieldset class="vmx-choices vmlx-shares"><legend>${t('lxcm.share_title', 'Share a NAS folder')}</legend>
    ${
      rows.length
        ? rows.map(
            (r, i) => html`<div class="vmlx-share" data-share-row="${i}" data-path="${r.path}">
              <label class="vmx-check"><input type="checkbox" data-share-on ${chk(r.on)} />
                <span>${r.name} <span class="vmx-muted" translate="no">${r.path}</span></span></label>
              <label class="vmlx-share-target"><span class="vmx-hint">${t('lxcm.share_target', 'Inside at /mnt/')}</span>
                <input type="text" class="vmx-input" data-share-target value="${r.target}" maxlength="64" spellcheck="false"
                  aria-label="${t('lxcm.share_target_for', 'Name inside for {folder}', { folder: r.name })}" /></label>
              <label class="vmx-check"><input type="checkbox" data-share-ro ${chk(r.ro)} /><span>${t('lxcm.read_only', 'Read-only')}</span></label>
            </div>`
          )
        : html`<p class="vmx-hint">${t('lxcm.share_none', 'No shared folders found on this NAS.')}</p>`
    }
    ${rows.length ? html`<p class="vmx-hint">${t('lxcm.share_note', 'Read-only is safest: programs inside can read the files but not change or delete them.')}</p>` : ''}
  </fieldset>`;
}

function advancedHtml(f) {
  return html`<details class="vmx-more-opts vmlx-adv" ${f.nesting ? 'open' : ''}>
    <summary>${t('lxcm.advanced', 'Advanced')}</summary>
    <label class="vmx-check"><input type="checkbox" id="vmlx-nesting" ${chk(f.nesting)} /><span>${t('lxcm.nesting', 'Allow Docker inside')}</span></label>
    <p class="vmx-hint vmlx-risk">${t('lxcm.nesting_risk', 'Docker needs more rights inside. This weakens the wall between the light machine and the NAS: turn it on only for software you trust.')}</p>
    <label class="vmx-check"><input type="checkbox" id="vmlx-auto" ${chk(f.autostart)} /><span>${t('lxcm.autostart', 'Start with the NAS')}</span></label>
  </details>`;
}

/**
 * The form's markup: a new light machine's (with its name, system and pool) or one's settings.
 * @param {any} f formState()
 * @param {any} choices GET /api/containers/choices
 * @param {boolean} isNew
 */
export function formHtml(f, choices, isNew) {
  return html`<div class="vmlx-form">
    ${isNew ? html`${nameHtml(f)}${imageHtml(f, choices)}${poolHtml(f, choices)}` : html`<p class="vmx-note" role="note">${t('lxcm.next_start', 'Changes apply the next time it starts.')}</p>`}
    ${sizeHtml(f, choices)}${networkHtml(f, choices)}${sharesHtml(f, choices)}${advancedHtml(f)}
  </div>`;
}

const q = (root, s) => /** @type {HTMLInputElement | null} */ (root.querySelector(s));

/** Reads the form back into its state (what is on screen wins). */
export function readForm(root, f) {
  const name = q(root, '#vmlx-name');
  if (name) f.name = name.value.trim();
  const image = q(root, '#vmlx-image');
  if (image && image.value !== '') f.image = Number(image.value);
  const pool = q(root, '#vmlx-pool');
  if (pool) f.pool = pool.value;
  f.cpus = Number(q(root, '#vmlx-cpu')?.value) || f.cpus;
  f.memory_mb = Number(q(root, '#vmlx-mem')?.value) || f.memory_mb;
  f.network = q(root, 'input[name="vmlx-net"]:checked')?.value || f.network;
  f.shares = [...root.querySelectorAll('[data-share-row]')]
    .filter((row) => /** @type {HTMLInputElement} */ (row.querySelector('[data-share-on]'))?.checked)
    .map((row) => ({
      path: /** @type {HTMLElement} */ (row).dataset.path || '',
      target: String(/** @type {HTMLInputElement} */ (row.querySelector('[data-share-target]'))?.value || '').trim(),
      read_only: !!(/** @type {HTMLInputElement} */ (row.querySelector('[data-share-ro]'))?.checked),
    }));
  f.nesting = !!q(root, '#vmlx-nesting')?.checked;
  f.autostart = !!q(root, '#vmlx-auto')?.checked;
  return f;
}

/** Why the form can't be sent yet, or ''. */
export function formProblem(f, choices, isNew, taken = []) {
  if (isNew) {
    const bad = nameProblem(f.name, taken);
    if (bad) return bad;
    if (!(choices?.images || [])[f.image]) return t('lxcm.pick_system', 'Choose a system first.');
    if (!(choices?.pools || []).some((p) => String(p.path || '') === f.pool))
      return t('lxcm.pick_pool', 'Choose a pool for its disk first.');
  }
  const targets = f.shares.map((s) => s.target);
  if (targets.some((x) => !SHARE_TARGET.test(x)))
    return t('lxcm.target_bad', 'Give each shared folder a name inside: letters, digits, dots, dashes or underscores.');
  if (new Set(targets).size !== targets.length)
    return t('lxcm.target_twice', 'Two shared folders have the same name inside: give each its own.');
  return '';
}

/** What the server is sent: POST /api/containers for a new one, else PATCH /api/containers/{name}. */
export function bodyOf(f, choices, isNew) {
  const body = {
    cpus: f.cpus,
    memory_mb: f.memory_mb,
    network: f.network,
    shares: f.shares.map((s) => ({ path: s.path, target: s.target, read_only: s.read_only })),
    nesting: f.nesting,
    autostart: f.autostart,
  };
  if (!isNew) return body;
  const im = (choices?.images || [])[f.image] || {};
  return { name: f.name, distro: im.distro, release: im.release, serial: im.serial, pool: f.pool, ...body };
}

/** The server's error slug (lxc_refused, lxc_name_taken, lxc_off, lxc_not_here, lxc_unavailable):
 *  Kiboto's error body is {error: <slug>, detail: <English>, code: <HTTP status>}. */
export const codeOf = (err) => String(err?.body?.error || '');

/** The refusal in words: the name taken, else what the server said. */
export function refusalWords(err) {
  if (codeOf(err) === 'lxc_name_taken')
    return t('lxcm.name_taken', 'A machine with this name exists already: choose another one.');
  if (codeOf(err) === 'lxc_off') return t('lxcm.off', 'Light machines are turned off in Machines settings.');
  return refusalText(err);
}

/** The window to fill when it is open (as the new virtual machine's flow), else null. */
function hostWindow() {
  const win = /** @type {HTMLElement | null} */ (document.getElementById('vm-manager-window'));
  return win && win.style.display !== 'none' ? win : null;
}

/** Live words beside the sliders. */
function bindSliders(modal) {
  modal.addEventListener('input', (e) => {
    const el = /** @type {HTMLInputElement} */ (e.target);
    if (el.id === 'vmlx-cpu')
      q(modal, '#vmlx-cpu-out').textContent = t('lxcm.cpus', '{n, plural, one {# processor} other {# processors}}', {
        n: Number(el.value),
      });
    if (el.id === 'vmlx-mem') q(modal, '#vmlx-mem-out').textContent = memoryWords(el.value);
  });
}

/**
 * Opens the form: a new light machine (`ct` null) or a light machine's settings.
 * @param {{ ct?: any, onDone?: (ct: any) => void }} [o]
 */
export async function openLightForm(o = {}) {
  const ct = o.ct || null;
  const isNew = !ct;
  const choices = await api.get('/api/containers/choices').catch((err) => {
    showToast(
      t('lxcm.choices_failed', 'The choices for light machines could not be read: {error}', {
        error: refusalWords(err),
      }),
      'error'
    );
    return null;
  });
  if (!choices) return null;
  const f = formState(choices, ct);
  const { modal, close } = openVmDialog({
    id: 'modal-vm-lxc',
    title: isNew
      ? t('lxcm.new_title', 'New light machine')
      : t('lxcm.settings_title', 'Settings of {name}', { name: ct.name }),
    wide: true,
    host: isNew ? hostWindow() : null,
    body: html`${formHtml(f, choices, isNew)}<p class="vmx-note is-warn vmx-wiz-problem" role="alert" hidden></p>`,
    footer: html`<button type="button" class="btn-pill-toggle is-small" data-lx="cancel">${t('common.cancel', 'Cancel')}</button>
      <button type="button" class="btn-pill-toggle is-small is-primary" data-lx="go">${isNew ? t('lxcm.create', 'Create') : t('lxcm.save', 'Save changes')}</button>`,
  });
  bindBridgeLink(modal);
  bindSliders(modal);
  const problem = /** @type {HTMLElement} */ (modal.querySelector('.vmx-wiz-problem'));
  const go = /** @type {HTMLButtonElement} */ (modal.querySelector('[data-lx="go"]'));
  modal.querySelector('[data-lx="cancel"]')?.addEventListener('click', close);
  const say = (words) => {
    problem.textContent = words;
    problem.hidden = !words;
  };
  go.addEventListener('click', async () => {
    readForm(modal, f);
    const taken = (vmState.lxcNames || []).filter((n) => n !== ct?.name);
    const why = formProblem(f, choices, isNew, taken);
    if (why) return say(why);
    go.disabled = true;
    try {
      const body = bodyOf(f, choices, isNew);
      const got = isNew
        ? await api.post('/api/containers', body)
        : await api.patch(`/api/containers/${encodeURIComponent(ct.name)}`, body);
      showToast(
        isNew
          ? t('lxcm.making', '{name} is being made. It is ready in a minute or two.', { name: f.name })
          : t('lxcm.saved', 'Saved. The changes apply the next time {name} starts.', { name: ct.name }),
        'success'
      );
      close();
      o.onDone?.(got);
    } catch (err) {
      go.disabled = false;
      say(refusalWords(err));
    }
  });
  /** @type {HTMLElement | null} */ (modal.querySelector(isNew ? '#vmlx-name' : '#vmlx-cpu'))?.focus();
  return modal;
}

/**
 * "New machine" with light machines on: a virtual machine or a light machine.
 * @param {{ vm: () => unknown, light: () => unknown }} open
 */
export function openNewChoice(open) {
  const { modal, close } = openVmDialog({
    id: 'modal-vm-kind',
    title: t('lxcm.new_machine', 'New machine'),
    body: html`<div class="vmlx-kinds" role="group" aria-label="${t('lxcm.kind', 'Which kind of machine')}" data-i18n-aria-label="lxcm.kind">
      <button type="button" class="vm-preset" data-kind="vm"><strong>${t('lxcm.vm_kind', 'Virtual machine')}</strong>
        <span>${t('lxcm.kind_vm', 'A whole computer of its own: Windows, Home Assistant or any Linux. Uses more memory.')}</span></button>
      <button type="button" class="vm-preset" data-kind="light"><strong>${t('lxcm.kind_light_title', 'Light machine (container)')}</strong>
        <span>${t('lxcm.kind_light', 'A Linux system that shares the NAS’s own core: starts in seconds and needs little memory.')}</span></button>
    </div>`,
  });
  modal.addEventListener('click', (e) => {
    const kind = /** @type {HTMLElement | null} */ (/** @type {HTMLElement} */ (e.target).closest('[data-kind]'))
      ?.dataset.kind;
    if (!kind) return;
    close();
    if (kind === 'vm') open.vm();
    else open.light();
  });
  /** @type {HTMLElement | null} */ (modal.querySelector('[data-kind="vm"]'))?.focus();
  return modal;
}
