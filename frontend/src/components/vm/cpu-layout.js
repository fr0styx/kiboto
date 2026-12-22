/**
 * "For experts" under a machine's processors in its settings: how the processors are laid out
 * (sockets × cores × threads, which must make the processor count, as the server checks) and the
 * NAS's cores it runs on (none ticked: any core). Both are used from its next start. The server
 * keeps them (PUT /api/vms/{id}: sockets, cores, threads, cpu_affinity); this draws, checks and
 * reads them back. Folded away unless the machine has one of them set.
 */
import { html } from '../../html.js';
import { t } from '../../i18n.js';

/** The server's limits for each (VmUpdateRequest). */
const LIMITS = { sockets: [1, 16], cores: [1, 128], threads: [1, 4] };
const PARTS = /** @type {const} */ (['sockets', 'cores', 'threads']);

/** The machine's own layout, or null when QEMU lays its processors out itself (the server uses one
 *  only with sockets and cores). @returns {{ sockets: number, cores: number, threads: number } | null} */
export function layoutOf(vm) {
  const sockets = Number(vm?.sockets) || 0;
  const cores = Number(vm?.cores) || 0;
  if (!sockets || !cores) return null;
  return { sockets, cores, threads: Number(vm?.threads) || 1 };
}

/** The cores a machine is kept to, sorted; [] for any core. @returns {number[]} */
export function pinnedOf(vm) {
  const list = Array.isArray(vm?.cpu_affinity) ? vm.cpu_affinity : [];
  return [...new Set(list.map(Number).filter((n) => Number.isInteger(n) && n >= 0))].sort((a, b) => a - b);
}

/** What is wrong with a layout for `vcpus` processors, in words, or "". */
export function layoutProblem(layout, vcpus) {
  const out = PARTS.some((k) => {
    const n = layout?.[k];
    return !Number.isInteger(n) || n < LIMITS[k][0] || n > LIMITS[k][1];
  });
  if (out) return t('vmcpu.bad_range', 'Sockets go from 1 to 16, cores from 1 to 128 and threads from 1 to 4.');
  const made = layout.sockets * layout.cores * layout.threads;
  if (made === vcpus) return '';
  return t('vmcpu.bad_made', 'Sockets × cores × threads make {made}. They must make {n}, the processors above.', {
    made,
    n: vcpus,
  });
}

/** The fold, drawn under the processors slider. `hostThreads`: the NAS's cores as the server counts
 *  them (0 when not known: no cores are offered then). */
export function cpuLayoutHtml(vm, hostThreads) {
  const own = layoutOf(vm);
  const shown = own || { sockets: 1, cores: Number(vm?.vcpus) || 2, threads: 1 };
  const pinned = pinnedOf(vm);
  const n = Number(hostThreads) || 0;
  const field = (k, label) =>
    html`<label class="vmcpu-field"><span>${label}</span><input id="vm-edit-${k}" class="vmx-input is-num" type="number" inputmode="numeric" min="${LIMITS[k][0]}" max="${LIMITS[k][1]}" step="1" value="${shown[k]}" /></label>`;
  return html`<details class="vmx-expert vmcpu" id="vm-edit-cpu-expert" ${own || pinned.length ? 'open' : ''}>
    <summary>${t('vmcpu.summary', 'For experts: processor layout and cores')}</summary>
    <p class="vmx-hint">${t('vmcpu.intro', 'Most machines need neither. Both are used from its next start.')}</p>
    <label class="vmx-check"><input type="checkbox" id="vm-edit-cpu-own" ${own ? 'checked' : ''} />
      <span>${t('vmcpu.own', 'Lay out the processors myself (sockets × cores × threads)')}</span></label>
    <div class="vmcpu-layout" id="vm-edit-cpu-layout" ${own ? '' : 'hidden'}>
      ${field('sockets', t('vmcpu.sockets', 'Sockets'))}<span class="vmcpu-times" aria-hidden="true">×</span>
      ${field('cores', t('vmcpu.cores', 'Cores per socket'))}<span class="vmcpu-times" aria-hidden="true">×</span>
      ${field('threads', t('vmcpu.threads', 'Threads per core'))}
    </div>
    <p class="vmx-hint vmcpu-problem" id="vm-edit-cpu-problem" role="alert" hidden></p>
    ${
      n > 0
        ? html`<fieldset class="vmcpu-pin">
          <legend class="vme-xs-bold-muted">${t('vmcpu.pin', 'Run on these cores')}</legend>
          <div class="vmcpu-cores">${Array.from(
            { length: n },
            (_, i) =>
              html`<label class="vmcpu-core"><input type="checkbox" name="vm-edit-pin" value="${i}" ${pinned.includes(i) ? 'checked' : ''} /><span>${i}</span></label>`
          )}</div>
          <p class="vmx-hint">${t('vmcpu.pin_hint', 'None ticked: any of this Kiboto’s {n, plural, one {# core} other {# cores}}, numbered 0 to {last}.', { n, last: n - 1 })}</p>
        </fieldset>`
        : ''
    }
  </details>`;
}

const input = (root, sel) => /** @type {HTMLInputElement | null} */ (root.querySelector(sel));

/** The processor count the slider above says now. */
const vcpusIn = (root, vm) => parseInt(input(root, '#vm-edit-vcpu-slider')?.value || '', 10) || Number(vm?.vcpus) || 2;

/** The layout typed in the fold, or null when "Lay out myself" is off. */
function typedLayout(root) {
  if (!input(root, '#vm-edit-cpu-own')?.checked) return null;
  const num = (k) => Number(input(root, `#vm-edit-${k}`)?.value);
  return { sockets: num('sockets'), cores: num('cores'), threads: num('threads') };
}

/** The problem with what the fold says now, shown under the layout; "" when there is none. */
export function checkCpuLayout(root, vm) {
  const layout = typedLayout(root);
  const problem = layout ? layoutProblem(layout, vcpusIn(root, vm)) : '';
  const line = /** @type {HTMLElement | null} */ (root.querySelector('#vm-edit-cpu-problem'));
  if (line) {
    line.textContent = problem;
    line.hidden = !problem;
  }
  for (const k of PARTS) {
    const el = input(root, `#vm-edit-${k}`);
    if (el && problem) el.setAttribute('aria-invalid', 'true');
    else el?.removeAttribute('aria-invalid');
  }
  return problem;
}

/** Wires the fold: the layout shows with its switch, and is checked as it or the slider changes. */
export function bindCpuLayout(root, vm) {
  const own = input(root, '#vm-edit-cpu-own');
  const box = /** @type {HTMLElement | null} */ (root.querySelector('#vm-edit-cpu-layout'));
  own?.addEventListener('change', () => {
    if (box) box.hidden = !own.checked;
    checkCpuLayout(root, vm);
  });
  const recheck = () => checkCpuLayout(root, vm);
  for (const sel of ['#vm-edit-vcpu-slider', '#vm-edit-sockets', '#vm-edit-cores', '#vm-edit-threads'])
    input(root, sel)?.addEventListener('input', recheck);
}

/**
 * What the fold adds to the settings' PUT: the layout (or all three empty, to give it back to QEMU,
 * when it had one) and the cores when they changed. `problem` is set when the layout does not make
 * the processor count; the dialog does not save then.
 * @returns {{ problem: string, fields: Record<string, any> }}
 */
export function cpuLayoutPayload(root, vm) {
  if (!root.querySelector('#vm-edit-cpu-expert')) return { problem: '', fields: {} };
  const problem = checkCpuLayout(root, vm);
  if (problem) /** @type {HTMLDetailsElement} */ (root.querySelector('#vm-edit-cpu-expert')).open = true;
  const layout = typedLayout(root);
  /** @type {Record<string, any>} */
  const fields = {};
  if (layout) Object.assign(fields, layout);
  else if (layoutOf(vm)) Object.assign(fields, { sockets: null, cores: null, threads: null });
  const boxes = /** @type {NodeListOf<HTMLInputElement>} */ (root.querySelectorAll('input[name="vm-edit-pin"]'));
  if (boxes.length) {
    const ticked = [...boxes].filter((b) => b.checked).map((b) => Number(b.value));
    if (ticked.join(',') !== pinnedOf(vm).join(',')) fields.cpu_affinity = ticked;
  }
  return { problem, fields };
}
