/**
 * The new light machine's parts, drawn as the new virtual machine's board (VMCreate) draws its own:
 * the systems as tiles (letter, name, version, a note and the download's size), what Kiboto will do,
 * the Express setup's chips and checks, the pools and networks as option cards, processor and memory
 * as sliders with their value and marks, the shared folders as a list where a folder is switched on
 * first, and a light machine's progress while it is made (its tile, lxc-cards.js). Markup and small
 * readers only; lxc-form.js owns the window. Its words are a part of their own ("lxcnew").
 */
import { html, raw } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { formatBytes } from '../../format.js';
// the machines' helpers come through the Machines window's first module, so that their words stay in its part
import { osHue, osLetter } from '../vm-manager.js';
// this module's words, before anything of it draws (frontend/scripts/locale-parts.mjs "lxcnew")
await loadTexts('lxcnew');

const MB = 1024 * 1024;

/** The systems' own names (proper names, never translated) and roughly what each image downloads. */
const SYSTEMS = {
  debian: { name: 'Debian', mb: 100 },
  ubuntu: { name: 'Ubuntu', mb: 130 },
  alpine: { name: 'Alpine', mb: 3 },
  archlinux: { name: 'Arch Linux', mb: 200 },
  arch: { name: 'Arch Linux', mb: 200 },
  fedora: { name: 'Fedora', mb: 100 },
  rockylinux: { name: 'Rocky Linux', mb: 120 },
  rocky: { name: 'Rocky Linux', mb: 120 },
};

const systemOf = (distro) => {
  const d = String(distro || '').toLowerCase();
  return SYSTEMS[d] || { name: d ? d.charAt(0).toUpperCase() + d.slice(1) : '', mb: 100 };
};

/** "About 100 MB" ("about 100 MB" inside a sentence): what a system's image downloads, roughly (the
 *  signed list gives no sizes). */
export function downloadWords(distro, inside = false) {
  const size = formatBytes(systemOf(distro).mb * MB);
  return inside ? t('lxcn.about_size_in', 'about {size}', { size }) : t('lxcn.about_size', 'About {size}', { size });
}

/** A system's short note on its tile. */
function systemNote(distro) {
  const d = String(distro || '').toLowerCase();
  if (d === 'debian') return t('lxcn.note_debian', 'Steady and well known');
  if (d === 'ubuntu') return t('lxcn.note_ubuntu', 'Widely used, with long support');
  if (d === 'alpine') return t('lxcn.note_alpine', 'Tiny, starts in a blink');
  if (d === 'archlinux' || d === 'arch') return t('lxcn.note_arch', 'Always the newest programs');
  if (d === 'fedora') return t('lxcn.note_fedora', 'New Linux tools early');
  if (d === 'rockylinux' || d === 'rocky') return t('lxcn.note_rocky', 'Built like Red Hat Enterprise Linux');
  return '';
}

/**
 * A tile for each image of the signed list: its system's name, the version its label adds ("13
 * (trixie)"), a note and the download's size.
 * @param {any[]} images GET /api/containers/choices images
 */
export function imageTiles(images) {
  return (Array.isArray(images) ? images : []).map((im, i) => {
    const sys = systemOf(im.distro);
    const label = String(im.label || '');
    const release = String(im.release || '');
    let version = label.startsWith(sys.name) ? label.slice(sys.name.length).trim() : release;
    if (!version && release === 'current') version = t('lxcn.rolling', 'Rolling release');
    return { i, distro: String(im.distro || ''), name: sys.name || label, version, note: systemNote(im.distro) };
  });
}

/** The systems as tiles, as the new virtual machine's grid (buttons that say which one is chosen). */
export function tilesHtml(images, chosen) {
  const tiles = imageTiles(images);
  return html`<div class="vmcr-grid vmlx-systems" role="group" aria-label="${t('lxcn.systems', 'Systems')}">
    ${tiles.map(
      (
        x
      ) => html`<button type="button" class="vmcr-sys" data-image="${x.i}" aria-pressed="${x.i === chosen ? 'true' : 'false'}">
        <span class="vmx-os vmcr-letter" data-hue="${osHue({ name: x.name })}" aria-hidden="true">${osLetter({ name: x.name })}</span>
        <span class="vmcr-sys-t"><strong>${x.name}</strong>${x.version ? html`<span class="vmcr-ver">${x.version}</span>` : ''}
          <span class="vmcr-note">${[x.note, downloadWords(x.distro)].filter(Boolean).join(' · ')}</span></span>
      </button>`
    )}
  </div>`;
}

/** A pool's name as a person reads it: Companion's one place is Kiboto's data folder (path ''). */
export function poolName(p) {
  const path = String(p?.path || '');
  return path ? String(p.pool || path) : t('lxcm.data_folder', 'Kiboto’s data folder');
}

/** What Kiboto will do, in order: the same steps the tile shows while it is made. */
export function planSteps(im, pool) {
  return [
    t('lxcn.do_download', 'Download {system} ({size})', {
      system: String(im?.label || systemOf(im?.distro).name),
      size: downloadWords(im?.distro, true),
    }),
    t('lxcn.do_check', 'Check its signature, so only the genuine image is used'),
    t('lxcn.do_unpack', 'Unpack it onto {pool}', { pool: poolName(pool) }),
    t('lxcn.do_ready', 'Leave it off, ready to start from its tile'),
  ];
}

/** The chosen system and the steps, under the tiles (as "About" and "Kiboto will" on the board). */
export function aboutHtml(im, pool) {
  if (!im) return '';
  return html`<section class="vmcr-about vmlx-about" aria-label="${String(im.label || '')}">
    <div><h3>${String(im.label || systemOf(im.distro).name)}</h3>
      <p>${t('lxcn.about', 'A light machine shares this Kiboto’s own core: it starts in seconds and uses only the memory its programs need. Its system is downloaded from the Linux Containers image server.')}</p>
      <span class="vmx-muted">${t('lxcn.made_in', 'Being made takes a minute or two.')}</span></div>
    <div><h3>${t('lxcn.will', 'Kiboto will')}</h3>
      <ol class="vmcr-will">${planSteps(im, pool).map((p) => html`<li>${p}</li>`)}</ol></div>
  </section>`;
}

const CHECK_PATHS = {
  ok: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
  warn: '<path d="M12 4l9 16H3z"/><path d="M12 10v4M12 17v.5"/>',
  '': '<path d="M12 4v11M7 10.5l5 5 5-5M5 20h14"/>',
};

/** A check's mark: a tick, a warning sign, or an arrow for what is downloaded first. */
const checkIcon = (tone) =>
  raw(
    `<svg class="vmcr-chk" viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${CHECK_PATHS[tone] ?? CHECK_PATHS['']}</svg>`
  );

/** Under the Express setup: the free space where its disk goes, and the download. */
export function expressChecks(im, pool) {
  const out = [];
  const free = Number(pool?.space?.free);
  if (pool && pool.space && Number.isFinite(free)) {
    const words = { pool: poolName(pool), size: formatBytes(free) };
    out.push(
      free >= 2 * 1024 * MB
        ? { tone: 'ok', text: t('lxcn.pool_free', '{pool} has {size} free', words) }
        : { tone: 'warn', text: t('lxcn.pool_tight', '{pool} has only {size} free', words) }
    );
  }
  if (im)
    out.push({
      tone: '',
      text: t('lxcn.dl_first', 'Downloads {size} first and checks its signature', {
        size: downloadWords(im.distro, true),
      }),
    });
  return out;
}

/**
 * The Express setup in the footer: its name, size, pool and network as chips (each opens the
 * second step, where they are changed), and the checks.
 * @param {{ name: string, cpus: number, memory: string, pool: string, network: string }} v
 * @param {{ tone: string, text: string }[]} checks
 */
export function expressHtml(v, checks) {
  const chips = [
    [t('lxcn.c_name', 'Machine name'), v.name],
    [t('lxcm.cpu', 'Processor'), cpuWords(v.cpus)],
    [t('lxcm.memory', 'Memory'), v.memory],
    [t('lxcm.pool', 'Pool for its disk'), v.pool],
    [t('lxcm.network', 'Network'), v.network],
  ];
  return html`<div class="vmcr-express">
    <div class="vmcr-chips"><span class="vmcr-x">${t('lxcn.express', 'Express setup')}</span>
      ${chips.map(([k, val]) => html`<button type="button" class="vmcr-chip" data-lx="customize" aria-label="${t('lxcn.change_x', 'Change {what}: {value}', { what: k, value: val })}">${val}</button>`)}</div>
    <div class="vmcr-checks">${checks.map((c) => html`<span data-tone="${c.tone}">${checkIcon(c.tone)}${c.text}</span>`)}</div>
  </div>`;
}

/** The memory steps a slider offers: 256 MB, 512 MB, 1, 2, 4, 8 GB... up to the most allowed (and its
 *  last whole GB when that is above the last step), with the current value kept. */
export function memorySteps(max, now = 0) {
  const top = Math.max(256, Number(max) || 1024);
  const out = [];
  for (let mb = 256; mb <= top; mb *= 2) out.push(mb);
  const whole = Math.floor(top / 1024) * 1024;
  if (whole > out[out.length - 1]) out.push(whole);
  const cur = Number(now) || 0;
  if (cur >= 128 && !out.includes(cur)) out.push(cur);
  return out.sort((a, b) => a - b);
}

/** The memory in the reader's units: "512 MB", "1.5 GB". */
export const mbWords = (mb) => formatBytes((Number(mb) || 0) * MB);

/** The step nearest to `mb` (its index). */
export function nearestStep(steps, mb) {
  let best = 0;
  steps.forEach((s, i) => {
    if (Math.abs(s - mb) < Math.abs(steps[best] - mb)) best = i;
  });
  return best;
}

/** Processors as words. */
export const cpuWords = (n) => t('lxcm.cpus', '{n, plural, one {# processor} other {# processors}}', { n: Number(n) });

/** Which processor counts get a mark under the slider: each one up to 8, then every second or fourth. */
function cpuMarks(threads) {
  const every = threads <= 8 ? 1 : threads <= 16 ? 2 : Math.ceil(threads / 8);
  return Array.from({ length: threads }, (_, i) => {
    const n = i + 1;
    return n === 1 || n === threads || n % every === 0 ? String(n) : '';
  });
}

/** Marks under a slider: one per step, each centred on its step (an empty one holds its place). */
const marksHtml = (marks) =>
  html`<div class="vmlx-marks" aria-hidden="true">${marks.map((m) => html`<span><span>${m}</span></span>`)}</div>`;

/**
 * Processor and memory, as sliders with their value beside the label and marks under them. Memory
 * moves in the steps of memorySteps (the slider holds a step's number, data-steps its megabytes).
 * @param {{ cpus: number, memory_mb: number }} f
 * @param {{ host_threads?: number, memory_mb_max?: number }} choices
 */
export function sizeHtml(f, choices) {
  const threads = Math.max(1, Number(choices?.host_threads) || 1);
  const steps = memorySteps(choices?.memory_mb_max, f.memory_mb);
  const at = nearestStep(steps, f.memory_mb);
  const marks = steps.map((mb, i) =>
    i === steps.length - 1 || (mb >= 512 && (mb & (mb - 1)) === 0) ? mbWords(mb) : ''
  );
  return html`<section class="vmlx-sec vmlx-size" aria-labelledby="vmlx-size-h">
    <h3 class="vmlx-h" id="vmlx-size-h">${t('lxcn.size', 'Size')}</h3>
    <div class="vmlx-ranges">
      <div class="vmlx-range">
        <div class="vmlx-range-top"><label class="vmx-label" for="vmlx-cpu">${t('lxcm.cpu', 'Processor')}</label>
          <output class="vmlx-val" id="vmlx-cpu-out" for="vmlx-cpu">${cpuWords(f.cpus)}</output></div>
        <input id="vmlx-cpu" class="vmlx-slider" type="range" min="1" max="${threads}" step="1" value="${f.cpus}" aria-valuetext="${cpuWords(f.cpus)}" />
        ${marksHtml(cpuMarks(threads))}
      </div>
      <div class="vmlx-range">
        <div class="vmlx-range-top"><label class="vmx-label" for="vmlx-mem">${t('lxcm.memory', 'Memory')}</label>
          <output class="vmlx-val" id="vmlx-mem-out" for="vmlx-mem">${mbWords(steps[at])}</output></div>
        <input id="vmlx-mem" class="vmlx-slider" type="range" min="0" max="${steps.length - 1}" step="1" value="${at}" data-steps="${steps.join(',')}" aria-valuetext="${mbWords(steps[at])}" />
        ${marksHtml(marks)}
      </div>
    </div>
    <p class="vmx-hint">${t('lxcm.size_note', 'The most it may use. A light machine takes only what its programs need.')}</p>
  </section>`;
}

/** The megabytes the memory slider stands at. */
export function memoryOf(input) {
  const steps = String(input?.dataset?.steps || '')
    .split(',')
    .map(Number)
    .filter((n) => n > 0);
  return steps[Number(input?.value)] || 0;
}

/** Live words beside the sliders (and for screen readers). */
export function bindRanges(root) {
  root.addEventListener('input', (e) => {
    const el = /** @type {HTMLInputElement} */ (e.target);
    const words = el.id === 'vmlx-cpu' ? cpuWords(el.value) : el.id === 'vmlx-mem' ? mbWords(memoryOf(el)) : '';
    if (!words) return;
    const out = root.querySelector(`#${el.id}-out`);
    if (out) out.textContent = words;
    el.setAttribute('aria-valuetext', words);
  });
}

const POOL_ICON = raw(
  '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><ellipse cx="12" cy="6" rx="8" ry="3"/><path d="M4 6v6c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6"/></svg>'
);
const NET_ICONS = {
  nat: '<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
  home: '<path d="M3 11l9-7 9 7"/><path d="M5 10v10h14V10"/>',
};
const netIcon = (kind) =>
  raw(
    `<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${NET_ICONS[kind] || NET_ICONS.home}</svg>`
  );

/** A pool's free space, from the last reading: "1.6 TB free of 3.6 TB", and when its drives sleep. */
export function poolSpaceWords(p) {
  const s = p?.space;
  const words = [];
  if (s && Number.isFinite(Number(s.free)))
    words.push(
      Number(s.total) > 0
        ? t('lxcn.free_of', '{free} free of {total}', { free: formatBytes(s.free), total: formatBytes(s.total) })
        : t('lxcm.free', '{size} free', { size: formatBytes(s.free) })
    );
  else words.push(t('lxcn.free_unknown', 'Free space not read yet'));
  if (s?.asleep) words.push(t('lxcn.asleep', 'Its drives are asleep'));
  return words.join(' · ');
}

/** One choice as a card: a radio, an icon, a title and a line under it. */
const optHtml = (name, value, on, icon, title, sub) =>
  html`<label class="vmlx-opt"><input type="radio" name="${name}" value="${value}" ${on ? 'checked' : ''} />
    <span class="vmlx-opt-i">${icon}</span>
    <span class="vmlx-opt-t"><strong>${title}</strong>${sub ? html`<span>${sub}</span>` : ''}</span></label>`;

/** The pools for its disk, as cards with their free space (as Where machines live does). */
export function poolsHtml(pools, chosen) {
  const list = Array.isArray(pools) ? pools : [];
  return html`<fieldset class="vmlx-sec vmlx-opts"><legend class="vmlx-h">${t('lxcm.pool', 'Pool for its disk')}</legend>
    <div class="vmlx-cards">${list.map((p) => optHtml('vmlx-pool', String(p.path || ''), String(p.path || '') === chosen, POOL_ICON, poolName(p), poolSpaceWords(p)))}</div>
  </fieldset>`;
}

/** A network as a title and a line under it. */
export function networkWords(n) {
  if (n.id === 'nat')
    return {
      kind: 'nat',
      title: t('lxcn.net_private', 'Private network'),
      sub: t('lxcn.net_private_d', 'Reaches the internet. Nothing on your home network reaches it.'),
    };
  if (n.kind === 'home')
    return {
      kind: 'home',
      title: t('lxcn.net_home', 'Home network ({bridge})', { bridge: n.id }),
      sub: t('lxcn.net_home_d', 'Gets its own address from your router, like any other device.'),
    };
  return { kind: 'home', title: t('lxcn.net_bridge', 'Bridge {bridge}', { bridge: n.id }), sub: '' };
}

/** A network's title alone (an Express chip). */
export const networkCardTitle = (n) => networkWords(n).title;

/** The two steps, as the new virtual machine's (in the window's head row). */
export function stepsHtml() {
  const names = [t('lxcn.step_system', 'Choose a system'), t('lxcn.step_setup', 'Check and create')];
  return html`<ol class="vm-steps vmcr-steps" aria-label="${t('lxcn.steps', 'Steps')}">${names.map(
    (n, i) =>
      html`<li data-lx-step="${i + 1}"><span class="vm-step-n" aria-hidden="true">${i + 1}</span> <span class="vmlx-step-t">${n}</span></li>`
  )}</ol>`;
}

/** The new light machine's buttons: Back (second step), Customize first (first step) and Create. */
export function footButtonsHtml() {
  return html`<button type="button" class="btn-pill-toggle is-small" data-lx="back">${t('lxcn.back', 'Back')}</button>
    <button type="button" class="btn-pill-toggle is-small" data-lx="customize">${t('lxcn.customize', 'Customize first')}</button>
    <button type="button" class="btn-pill-toggle is-small is-primary" data-lx="go">${t('lxcm.create', 'Create')}</button>`;
}

/**
 * The networks as cards; `note` (the "Create a bridge…" line) goes under them, as on the new virtual
 * machine's page.
 */
export function networksHtml(nets, chosen, note = '') {
  return html`<fieldset class="vmlx-sec vmlx-opts"><legend class="vmlx-h">${t('lxcm.network', 'Network')}</legend>
    <div class="vmlx-cards">${nets.map((n) => {
      const w = networkWords(n);
      return optHtml('vmlx-net', n.id, n.id === chosen, netIcon(w.kind), w.title, w.sub);
    })}</div>
    ${note}
  </fieldset>`;
}

/**
 * The shared folders: a switch for each; only a folder switched on shows its name inside (/mnt/…)
 * and Read-only. A folder's path never breaks inside a word: it is cut with "…" and said in full on
 * hover and to screen readers.
 * @param {{ path: string, name: string, on: boolean, target: string, ro: boolean }[]} rows shareRows()
 */
export function sharesHtml(rows) {
  return html`<fieldset class="vmlx-sec vmlx-shares"><legend class="vmlx-h">${t('lxcm.share_title', 'Share a Kiboto folder')}</legend>
    ${
      rows.length
        ? html`<p class="vmx-hint">${t('lxcn.share_how', 'Switch a folder on to give it to the light machine.')}</p>
      <ul class="vmlx-share-list">${rows.map(
        (r, i) => html`<li class="vmlx-share${r.on ? ' is-on' : ''}" data-share-row="${i}" data-path="${r.path}">
          <label class="vmlx-share-head"><input type="checkbox" class="vmlx-switch" role="switch" data-share-on ${r.on ? 'checked' : ''} />
            <span class="vmlx-share-t"><strong>${r.name}</strong><span class="vmlx-path" translate="no" title="${r.path}">${r.path}</span></span></label>
          <div class="vmlx-share-more" ${r.on ? '' : 'hidden'}>
            <label class="vmlx-target"><span class="vmlx-target-at">${t('lxcn.inside_at', 'Inside at')}</span>
              <span class="vmlx-target-box"><span class="vmlx-mnt" translate="no" aria-hidden="true">/mnt/</span><input type="text" class="vmx-input" data-share-target value="${r.target}" maxlength="64" spellcheck="false" autocomplete="off"
                aria-label="${t('lxcm.share_target_for', 'Name inside for {folder}', { folder: r.name })}" /></span></label>
            <label class="vmx-check vmlx-ro"><input type="checkbox" data-share-ro ${r.ro ? 'checked' : ''} /><span>${t('lxcm.read_only', 'Read-only')}</span></label>
          </div>
        </li>`
      )}</ul>
      <p class="vmx-hint">${t('lxcm.share_note', 'Read-only is safest: programs inside can read the files but not change or delete them.')}</p>`
        : html`<p class="vmx-hint">${t('lxcm.share_none', 'No shared folders found on this Kiboto.')}</p>`
    }
  </fieldset>`;
}

/** A folder switched on shows its name inside and Read-only; switched off, they fold away. */
export function bindShares(root) {
  root.addEventListener('change', (e) => {
    const box = /** @type {HTMLInputElement} */ (e.target);
    if (!box.matches?.('[data-share-on]')) return;
    const row = box.closest('[data-share-row]');
    row?.classList.toggle('is-on', box.checked);
    const more = /** @type {HTMLElement | null} */ (row?.querySelector('.vmlx-share-more') || null);
    if (more) more.hidden = !box.checked;
    if (box.checked) /** @type {HTMLElement | null} */ (row?.querySelector('[data-share-target]'))?.focus();
  });
}

/**
 * A light machine being made, on its tile: a bar that moves and the steps, each done, under way or
 * still to come. The server says how far it is (stage "download", then "unpack"); the download and
 * its signature checks run together, each part checked as it arrives.
 * @param {any} ct
 */
export function progressHtml(ct) {
  const unpacking = ct?.stage === 'unpack';
  const steps = [
    {
      done: unpacking,
      text: t('lxcn.p_download', 'Download {size}', { size: downloadWords(ct?.distro, true) }),
    },
    { done: unpacking, text: t('lxcn.p_check', 'Check its signature') },
    { done: false, text: t('lxcn.p_unpack', 'Unpack and set it up') },
  ];
  const now = unpacking ? 2 : 0;
  return html`<div class="vmx-progress vmlx-progress" role="status">
    <progress class="vmx-progress-bar" aria-label="${unpacking ? t('lxcn.p_unpacking', 'Unpacking and setting it up') : t('lxcn.p_downloading', 'Downloading and checking its system')}"></progress>
    <ol class="vmlx-psteps">${steps.map((s, i) => {
      const state = s.done ? 'done' : i === now || (i === 1 && !unpacking) ? 'now' : 'next';
      return html`<li data-state="${state}"><span class="vmlx-pdot" aria-hidden="true">${s.done ? checkIcon('ok') : ''}</span>${s.text}${
        state === 'now' ? html`<span class="vmx-sr">${t('lxcn.p_now', '(under way)')}</span>` : ''
      }</li>`;
    })}</ol>
  </div>`;
}
