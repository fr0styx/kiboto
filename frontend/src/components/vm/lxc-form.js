/**
 * Light machines (LXC system containers, Kiboto OS only): the forms. "New machine" asks which kind
 * when light machines are on; a new light machine is then made as the new virtual machine is
 * (VMCreate): its system first, from tiles, with what Kiboto will do and the Express setup (its name,
 * size, pool and network as chips, and the checks) in the footer, so it is made in one click; or
 * Customize first: its name (checked as it is typed), the pool for its disk and the network as cards,
 * processor and memory as sliders, the shared folders and, folded away, Docker inside and starting
 * with the NAS. A light machine's settings (applied at its next start) are the second step's cards.
 * The parts are drawn by lxc-new.js; rules and markup are exported for the tests; the window
 * (lxc-cards.js) opens these only for administrators, as the routes (system:config) allow.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { formatBytes } from '../../format.js';
import { showToast } from '../../toast.js';
// the machines' helpers come through the Machines window's first module, so that their words stay in its part
import { bindBridgeLink, bridgeNoteHtml, defaultNetwork, openVmDialog, refusalText, vmState } from '../vm-manager.js';
import {
  aboutHtml,
  bindRanges,
  bindShares,
  expressChecks,
  expressHtml,
  footButtonsHtml,
  memoryOf,
  networkCardTitle,
  networksHtml,
  poolName,
  poolsHtml,
  sharesHtml,
  sizeHtml,
  stepsHtml,
  tilesHtml,
} from './lxc-new.js';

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

const chk = (on) => (on ? 'checked' : '');

/** Live words under the name: the rule, or what is wrong with the name typed. */
export function nameHintHtml(problem) {
  return problem
    ? html`<span class="vmlx-name-bad">${problem}</span>`
    : html`${t('lxcm.name_rule', 'Lowercase letters, digits and dashes, up to 40.')}`;
}

function nameHtml(f, taken = []) {
  const bad = f.name ? nameProblem(f.name, taken) : '';
  return html`<section class="vmlx-sec vmlx-name">
    <label class="vmlx-h" for="vmlx-name">${t('lxcm.name', 'Name of the light machine')}</label>
    <input id="vmlx-name" class="vmx-input" type="text" maxlength="40" value="${f.name}" autocomplete="off" spellcheck="false" aria-describedby="vmlx-name-rule" aria-invalid="${bad ? 'true' : 'false'}" />
    <p class="vmx-hint" id="vmlx-name-rule" aria-live="polite">${nameHintHtml(bad)}</p>
  </section>`;
}

/**
 * The first step: the systems as tiles and, under them, the chosen one and what Kiboto will do. The
 * list that could not be read says so instead.
 * @param {any} f formState()
 * @param {any} choices GET /api/containers/choices
 */
export function systemStepHtml(f, choices) {
  const images = Array.isArray(choices?.images) ? choices.images : [];
  const err = String(choices?.images_error || '');
  const pool = (choices?.pools || []).find((p) => String(p.path || '') === f.pool);
  return html`<div class="vmcr vmlx-first">
    <div class="vmcr-bar"><h3>${t('lxcm.system', 'System')}</h3>
      <span class="vmx-muted">${t('lxcm.image_note', 'Kiboto downloads the system (about 100 MB) and checks its signature. This takes a minute or more.')}</span></div>
    ${
      err || !images.length
        ? html`<p class="vmx-note is-warn" role="alert">${t('lxcm.images_error', 'The list of systems could not be read: {error}', { error: err || '—' })}</p>`
        : html`${tilesHtml(images, f.image)}${aboutHtml(images[f.image], pool)}`
    }
  </div>`;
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

function advancedHtml(f) {
  return html`<details class="vmx-more-opts vmlx-adv" ${f.nesting ? 'open' : ''}>
    <summary>${t('lxcm.advanced', 'Advanced')}</summary>
    <label class="vmx-check"><input type="checkbox" id="vmlx-nesting" ${chk(f.nesting)} /><span>${t('lxcm.nesting', 'Allow Docker inside')}</span></label>
    <p class="vmx-hint vmlx-risk">${t('lxcm.nesting_risk', 'Docker needs more rights inside. This weakens the wall between the light machine and this Kiboto: turn it on only for software you trust.')}</p>
    <label class="vmx-check"><input type="checkbox" id="vmlx-auto" ${chk(f.autostart)} /><span>${t('lxcm.autostart', 'Start with this Kiboto')}</span></label>
  </details>`;
}

/** The networks offered, with the light machine's own when the list lacks it. */
function networkList(f, choices) {
  const nets = Array.isArray(choices?.networks) && choices.networks.length ? choices.networks : [{ id: 'nat' }];
  return nets.some((n) => n.id === f.network) ? nets : [...nets, { id: f.network, kind: '' }];
}

/**
 * The second step's markup (a new light machine's name and pool first), or a light machine's settings.
 * @param {any} f formState()
 * @param {any} choices GET /api/containers/choices
 * @param {boolean} isNew
 * @param {string[]} [taken] names in use (the name is checked as it is drawn)
 */
export function formHtml(f, choices, isNew, taken = []) {
  const nets = networkList(f, choices);
  return html`<div class="vmlx-form">
    ${isNew ? html`${nameHtml(f, taken)}${poolsHtml(choices?.pools, f.pool)}` : html`<p class="vmx-note" role="note">${t('lxcm.next_start', 'Changes apply the next time it starts.')}</p>`}
    ${sizeHtml(f, choices)}${networksHtml(nets, f.network, bridgeNoteHtml(nets))}${sharesHtml(shareRows(f, choices))}${advancedHtml(f)}
  </div>`;
}

const q = (root, s) => /** @type {HTMLInputElement | null} */ (root.querySelector(s));

/** Reads the form back into its state (what is on screen wins). */
export function readForm(root, f) {
  const name = q(root, '#vmlx-name');
  if (name) f.name = name.value.trim();
  const image = /** @type {HTMLElement | null} */ (root.querySelector('[data-image][aria-pressed="true"]'));
  if (image) f.image = Number(image.dataset.image);
  const pool = q(root, 'input[name="vmlx-pool"]:checked');
  if (pool) f.pool = pool.value;
  f.cpus = Number(q(root, '#vmlx-cpu')?.value) || f.cpus;
  f.memory_mb = memoryOf(q(root, '#vmlx-mem')) || f.memory_mb;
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

/** The Express setup's chips and checks for the form as it stands. */
function expressFor(f, choices) {
  const pool = (choices?.pools || []).find((p) => String(p.path || '') === f.pool);
  const net = networkList(f, choices).find((n) => n.id === f.network) || { id: f.network };
  const im = (choices?.images || [])[f.image];
  return expressHtml(
    {
      name: f.name,
      cpus: f.cpus,
      memory: memoryWords(f.memory_mb),
      pool: pool ? poolName(pool) : '',
      network: netWords(net),
    },
    expressChecks(im, pool)
  );
}

/** A network's name on an Express chip: "Private network", "Home network (br0)". */
const netWords = (n) => networkCardTitle(n);

/**
 * Opens the form: a new light machine (`ct` null), in two steps as the new virtual machine's, or a
 * light machine's settings.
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
  const taken = () => (vmState.lxcNames || []).filter((n) => n !== ct?.name);
  let step = 1;
  let nameTouched = false;
  const host = isNew ? hostWindow() : null;
  const { modal, close } = openVmDialog({
    id: 'modal-vm-lxc',
    title: isNew
      ? t('lxcm.new_title', 'New light machine')
      : t('lxcm.settings_title', 'Settings of {name}', { name: ct.name }),
    wide: true,
    host,
    aside: isNew && host ? stepsHtml() : '',
    body: html`${isNew && !host ? stepsHtml() : ''}<div class="vmlx-step"></div><p class="vmx-note is-warn vmx-wiz-problem" role="alert" hidden></p>`,
    footer: isNew
      ? html`<div class="vmcr-x-slot"></div>${footButtonsHtml()}`
      : html`<button type="button" class="btn-pill-toggle is-small" data-lx="cancel">${t('common.cancel', 'Cancel')}</button>
      <button type="button" class="btn-pill-toggle is-small is-primary" data-lx="go">${t('lxcm.save', 'Save changes')}</button>`,
  });
  modal.classList.add('vmlx-dlg');
  bindBridgeLink(modal);
  bindRanges(modal);
  bindShares(modal);
  const box = /** @type {HTMLElement} */ (modal.querySelector('.vmlx-step'));
  const slot = /** @type {HTMLElement | null} */ (modal.querySelector('.vmcr-x-slot'));
  const problem = /** @type {HTMLElement} */ (modal.querySelector('.vmx-wiz-problem'));
  const btn = (k) => /** @type {HTMLButtonElement | null} */ (modal.querySelector(`.vmx-dlg-foot [data-lx="${k}"]`));
  const say = (words) => {
    problem.textContent = words;
    problem.hidden = !words;
  };
  const render = () => {
    box.innerHTML = String(isNew && step === 1 ? systemStepHtml(f, choices) : formHtml(f, choices, isNew, taken()));
    modal.dataset.step = String(step);
    modal.querySelectorAll('[data-lx-step]').forEach((li) => {
      if (/** @type {HTMLElement} */ (li).dataset.lxStep === String(step)) li.setAttribute('aria-current', 'step');
      else li.removeAttribute('aria-current');
    });
    if (slot) slot.innerHTML = step === 1 && (choices.images || [])[f.image] ? String(expressFor(f, choices)) : '';
    const has = (k, on) => {
      const b = btn(k);
      if (b) b.hidden = !on;
    };
    has('back', isNew && step === 2);
    has('customize', isNew && step === 1);
    has('cancel', !isNew);
    const create = btn('go');
    if (create) create.disabled = isNew && !(choices.images || [])[f.image];
    say('');
  };
  const go = async () => {
    readForm(modal, f);
    const why = formProblem(f, choices, isNew, taken());
    if (why) {
      if (isNew && step === 1 && !(choices.images || [])[f.image]) return say(why);
      if (isNew && step === 1) {
        step = 2; // the problem is on the second step's fields: show them
        render();
      }
      return say(why);
    }
    const create = btn('go');
    if (create) create.disabled = true;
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
      if (create) create.disabled = false;
      say(refusalWords(err));
    }
  };
  modal.addEventListener('click', (e) => {
    const target = /** @type {HTMLElement} */ (e.target);
    const tile = /** @type {HTMLElement | null} */ (target.closest('[data-image]'));
    if (tile && box.contains(tile)) {
      f.image = Number(tile.dataset.image);
      const im = (choices.images || [])[f.image];
      if (!nameTouched && im)
        f.name = suggestName(im.distro, taken().concat((vmState.list || []).map((v) => String(v.name || ''))));
      render();
      /** @type {HTMLElement | null} */ (box.querySelector(`[data-image="${f.image}"]`))?.focus();
      return;
    }
    const act = /** @type {HTMLElement | null} */ (target.closest('[data-lx]'))?.dataset.lx;
    if (act === 'cancel') return close();
    if (act === 'go') return void go();
    if (act === 'customize' || act === 'back') {
      readForm(modal, f);
      step = act === 'back' ? 1 : 2;
      render();
      /** @type {HTMLElement | null} */ (
        box.querySelector(step === 1 ? '[data-image][aria-pressed="true"], [data-image]' : '#vmlx-name')
      )?.focus();
    }
  });
  modal.addEventListener('input', (e) => {
    const el = /** @type {HTMLInputElement} */ (e.target);
    if (el.id !== 'vmlx-name') return;
    nameTouched = true;
    const bad = nameProblem(el.value.trim(), taken());
    el.setAttribute('aria-invalid', bad ? 'true' : 'false');
    const rule = modal.querySelector('#vmlx-name-rule');
    if (rule) rule.innerHTML = String(nameHintHtml(bad));
  });
  render();
  /** @type {HTMLElement | null} */ (
    box.querySelector(isNew ? '[data-image][aria-pressed="true"], [data-image]' : '#vmlx-cpu')
  )?.focus();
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
    plain: true,
    body: html`<div class="vmlx-kinds" role="group" aria-label="${t('lxcm.kind', 'Which kind of machine')}" data-i18n-aria-label="lxcm.kind">
      <button type="button" class="vm-preset" data-kind="vm"><strong>${t('lxcm.vm_kind', 'Virtual machine')}</strong>
        <span>${t('lxcm.kind_vm', 'A whole computer of its own: Windows, Home Assistant or any Linux. Uses more memory.')}</span></button>
      <button type="button" class="vm-preset" data-kind="light"><strong>${t('lxcm.kind_light_title', 'Light machine (container)')}</strong>
        <span>${t('lxcm.kind_light', 'A Linux system that shares this Kiboto’s own core: starts in seconds and needs little memory.')}</span></button>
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
