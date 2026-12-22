/**
 * Light machines (LXC system containers, Kiboto OS and Companion) in the Machines library: a tile for each,
 * drawn like a virtual machine's with a "Container" badge, after the virtual machines. Its state,
 * size and network; one main button (Start, Open terminal, or Delete when making it failed); the "⋯"
 * menu with Restart, Turn off now, Settings and Delete ("Keep its disk"). A light machine being made
 * shows its steps (download, signature check, unpack: lxc-new.js), and the list is read again every
 * few seconds until it is ready. One whose making failed, or that did not start, has a red line in
 * plain words; it and the tile open the details (lxc-why.js) with Try again and Delete. No
 * screen, snapshots or backups (not in this version). Only administrators get here: the window
 * imports this module when GET /api/containers answered them (vm-manager.js).
 */
import { api } from '../../api.js';
import { KibotoEventBus } from '../../event-bus.js';
import { formatBytes, formatNumber } from '../../format.js';
import { html, raw } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { showConfirmToast, showToast } from '../../toast.js';
// the machines' helpers come through the Machines window's first module, so that their words stay in its part
import {
  askPower,
  bindMenu,
  menuHtml,
  networkChoiceWords,
  osHue,
  osLetter,
  syncLightMachines,
  vmState,
} from '../vm-manager.js';
import { codeOf, memoryWords, openLightForm, openNewChoice, refusalWords, systemName } from './lxc-form.js';
import {
  copyRdp,
  desktopHtml,
  desktopItems,
  desktopOf,
  hasScreen,
  openAddDesktop,
  openScreen,
  removeDesktop,
  screenButtonsHtml,
} from './lxc-desktop.js';
import { progressHtml } from './lxc-new.js';
import { makeAgain, openWhy, technicalOf, whyLineHtml } from './lxc-why.js';

await loadTexts('lxc');

export { openNewChoice, openLightForm };

const POLL_MS = 4000;
let pollTimer = 0;
/** @type {any[]} */
let shown = [];
let answerOn = false;
/** Why a light machine did not start, by name, until it runs (root's words from the refused start). */
const startFailed = new Map();

const MORE_ICON = raw(
  '<svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="2"/><circle cx="12" cy="12" r="2"/><circle cx="19" cy="12" r="2"/></svg>'
);

const grid = () => /** @type {HTMLElement | null} */ (document.getElementById('vm-ct-grid'));

/** The state as words and a tone, as a virtual machine's pill. */
export function lightBadge(ct) {
  const s = String(ct?.state || 'unknown');
  if (s === 'running') return { text: t('lxcm.st_running', 'Running'), tone: 'ok' };
  if (s === 'frozen') return { text: t('lxcm.paused', 'Paused'), tone: 'warn' };
  if (s === 'stopped') return { text: t('lxcm.st_off', 'Off'), tone: 'plain' };
  if (s === 'creating') return { text: t('lxcm.st_creating', 'Being made'), tone: 'warn' };
  if (s === 'failed') return { text: t('lxcm.st_failed', 'Could not be made'), tone: 'crit' };
  return { text: t('lxcm.st_unknown', 'State not known'), tone: 'warn' };
}

/** "192.0.2.12 · private network" while it runs; the network alone otherwise. */
export function lightLine(ct) {
  const view = ct?.network_view || {};
  const nat = (view.mode || (ct?.network === 'nat' ? 'nat' : 'bridge')) === 'nat';
  const net = nat
    ? t('lxcm.net_private', 'private network')
    : networkChoiceWords({ id: view.bridge || view.chosen || ct?.network, kind: 'home' });
  const ip = ct?.state === 'running' && Array.isArray(ct.ips) ? String(ct.ips[0] || '') : '';
  return [ip, net].filter(Boolean).join(' · ');
}

/**
 * The "⋯" items for a light machine's state (the main button's action is not repeated).
 * @returns {import('./menu.js').MenuItem[]}
 */
export function lightItems(ct) {
  const s = String(ct?.state || 'unknown');
  if (s === 'creating') return [];
  if (s === 'failed') return [{ cmd: 'delete', label: t('vm.delete', 'Delete'), danger: true }];
  const items = [];
  if (ct.terminal && s === 'running') items.push({ cmd: 'stop', label: t('lxcm.shutdown', 'Shut down') });
  if (s === 'running') items.push({ cmd: 'restart', label: t('vmm.restart', 'Restart') });
  if (s === 'unknown') items.push({ cmd: 'start', label: t('vm.start', 'Start') });
  if (s === 'running' || s === 'unknown' || s === 'frozen') {
    if (s === 'unknown') items.push({ cmd: 'stop', label: t('lxcm.shutdown', 'Shut down') });
    items.push({ cmd: 'force_off', label: t('lxcm.force_off', 'Turn off now'), danger: true });
  }
  items.push(...desktopItems(ct));
  items.push({ cmd: 'settings', label: t('lxcm.settings', 'Settings…') });
  items.push(
    s === 'stopped'
      ? { cmd: 'delete', label: t('vm.delete', 'Delete'), danger: true }
      : {
          cmd: 'delete-why',
          label: t('vm.delete', 'Delete'),
          hint: t('lxcm.delete_off', 'Shut it down first.'),
          disabled: true,
        }
  );
  return items;
}

/** The live quota may differ from Settings until the next start. */
function usage(ct) {
  const stats = ct.stats || {};
  const cpu = Number.isFinite(stats.cpu_pct) ? `${formatNumber(stats.cpu_pct)}%` : '—';
  const used = Number.isFinite(stats.memory_bytes) ? formatBytes(stats.memory_bytes) : '—';
  const limit = Number.isFinite(stats.limit_bytes) ? formatBytes(stats.limit_bytes) : '—';
  return t('lxcm.usage', 'CPU {cpu} · RAM {used} of {limit}', { cpu, used, limit });
}

/** The one main button. Older servers have only power controls. */
export function lightMain(ct) {
  const s = String(ct?.state || '');
  if (s === 'stopped')
    return html`<button type="button" class="btn-pill-toggle is-small is-primary vmx-act vmx-main" data-ct-act="start">${t('vm.start', 'Start')}</button>`;
  if (s === 'running' && ct.terminal && hasScreen(ct)) return screenButtonsHtml();
  if (s === 'running' && ct.terminal)
    return html`<button type="button" class="btn-pill-toggle is-small is-primary vmx-act vmx-main" data-ct-act="terminal">${t('lxcm.terminal', 'Open terminal')}</button>`;
  if (s === 'running')
    return html`<button type="button" class="btn-pill-toggle is-small is-soft vmx-act vmx-main" data-ct-act="stop">${t('lxcm.shutdown', 'Shut down')}</button>`;
  if (s === 'failed')
    return html`<button type="button" class="btn-pill-toggle is-small is-danger vmx-act vmx-main" data-ct-act="delete">${t('vm.delete', 'Delete')}</button>`;
  return '';
}

/** Under the name: being made (a bar that moves and its steps), why making it failed or why it did
 *  not start (a red line that opens the details), or that the feature is off. */
function noteHtml(ct, on) {
  if (ct.state === 'creating') return progressHtml(ct);
  if (ct.state === 'failed') return whyLineHtml(ct, ct.error || '', 'create');
  if (!on)
    return html`<p class="vmx-note is-warn" role="note">${t('lxcm.off', 'Light machines are turned off in Machines settings.')}</p>`;
  if (startFailed.has(ct.name) && ct.state !== 'running') return whyLineHtml(ct, startFailed.get(ct.name), 'start');
  return '';
}

/**
 * A light machine's tile, as a virtual machine's (VMLibrary board) with a "Container" badge.
 * @param {any} ct
 * @param {boolean} [on] light machines are turned on (off: shown, but nothing to do)
 */
export function lightCardHtml(ct, on = true) {
  const badge = lightBadge(ct);
  const look = { description: systemName(ct), name: ct.name };
  const items = on ? lightItems(ct) : [];
  const line = lightLine(ct);
  const off = on && ct.state === 'stopped'; // double-click or Enter opens its settings
  return html`<article class="vmx-card glassmorphic-card kb-box vmlx-card" data-ct="${ct.name}" data-tone="${badge.tone}" data-desktop="${desktopOf(ct).state}" data-search="${`${ct.name} ${systemName(ct)}`.toLowerCase()}"${off ? html` data-off="1" tabindex="0" aria-keyshortcuts="Enter" title="${t('lxcm.open_settings', 'Double-click or press Enter for its settings')}"` : ''}>
    <div class="vmx-screen" data-live-screen="0" data-dim="${ct.state === 'running' ? '0' : '1'}">
      <span class="vmx-screen-mark" data-hue="${osHue(look)}" aria-hidden="true">${osLetter(look)}</span>
      <span class="vmx-pill" data-tone="${badge.tone}"><span class="vmx-dot" aria-hidden="true"></span><span class="vmx-state">${badge.text}</span></span>
    </div>
    <div class="vmx-card-body">
      <header class="vmx-card-head">
        <span class="vmx-os" data-hue="${osHue(look)}" aria-hidden="true">${osLetter(look)}</span>
        <h3 class="vmx-name">${ct.name}</h3>
        <span class="kb-tag kb-tag--info vmlx-badge">${t('lxcm.badge', 'Container')}</span>
        ${items.length ? menuHtml({ id: `vmlx-more-${ct.name}`, label: MORE_ICON, icon: true, items, aria: t('lxcm.more_for', 'More for {name}', { name: ct.name }) }) : ''}
      </header>
      <p class="vmx-ph-line" data-tone="${badge.tone}"><i class="vmx-dot" aria-hidden="true"></i><span>${badge.text}</span></p>
      <p class="vmx-sub"><span class="vmx-desc">${systemName(ct) || t('lxcm.badge', 'Container')}</span><span class="vmx-size">${t('lxcm.size', '{cpus} CPU · {memory}', { cpus: Number(ct.cpus) || 1, memory: memoryWords(ct.memory_mb) })}</span></p>
      ${['running', 'frozen'].includes(ct.state) ? html`<p class="vmlx-usage">${usage(ct)}</p>` : ''}
      ${noteHtml(ct, on)}
      ${ct.state === 'creating' || ct.state === 'failed' ? '' : html`<p class="vmx-line">${line}</p>`}
      ${on && ct.state === 'running' ? desktopHtml(ct) : ''}
      <div class="vmx-actions vm-card-actions">${on ? lightMain(ct) : ''}</div>
    </div>
  </article>`;
}

/** The key that says a tile must be drawn again. */
const keyOf = (ct, on) =>
  [
    ct.state,
    ct.error,
    ct.stage,
    ct.terminal,
    startFailed.get(ct.name) || '',
    ct.cpus,
    ct.memory_mb,
    ct.network,
    (ct.ips || []).join(','),
    ct.distro,
    ct.release,
    JSON.stringify(desktopOf(ct)),
    on,
  ].join('|');

/**
 * Draws the light machines after the virtual machines (none: the grid is emptied and hidden), and
 * keeps reading the list while one is being made.
 * @param {{ here?: boolean, on?: boolean, containers?: any[] } | null} answer GET /api/containers
 */
export function drawContainers(answer) {
  const box = grid();
  const list = answer?.here && Array.isArray(answer.containers) ? answer.containers : [];
  const on = !!answer?.on;
  shown = list;
  answerOn = on;
  vmState.lxcNames = list.map((c) => String(c.name));
  for (const c of list) if (c.state === 'running') startFailed.delete(c.name); // it runs now
  if (!box) return;
  bindGrid(box);
  const keep = new Map(
    [...box.querySelectorAll('[data-ct]')].map((el) => [/** @type {HTMLElement} */ (el).dataset.ct, el])
  );
  const nodes = list.map((ct) => {
    const key = keyOf(ct, on);
    const old = /** @type {HTMLElement | undefined} */ (keep.get(ct.name));
    const menuOpen = !!old?.querySelector('.vmx-menu-btn[aria-expanded="true"]');
    if (old && (old.dataset.key === key || menuOpen)) {
      const reading = old.querySelector('.vmlx-usage');
      if (reading) reading.textContent = usage(ct);
      return old;
    }
    const tpl = document.createElement('template');
    tpl.innerHTML = String(lightCardHtml(ct, on)).trim();
    const card = /** @type {HTMLElement} */ (tpl.content.firstElementChild);
    card.dataset.key = key;
    card
      .querySelectorAll('.vmx-menu-wrap')
      .forEach((wrap) => bindMenu(/** @type {HTMLElement} */ (wrap), (cmd) => runLight(ct.name, cmd)));
    return card;
  });
  // the same tiles in the same order stay put (the focus inside one survives the reading)
  if (nodes.length !== box.children.length || nodes.some((n, i) => box.children[i] !== n))
    box.replaceChildren(...nodes);
  box.hidden = !nodes.length;
  syncLightMachines(list);
  clearTimeout(pollTimer);
  pollTimer = 0;
  if (list.some((c) => c.state === 'creating' || ['adding', 'removing'].includes(desktopOf(c).state)))
    pollTimer = Number(setTimeout(pollAgain, POLL_MS));
}

/** Reads the list again while the window is open; a closed window stops the reading. */
function pollAgain() {
  pollTimer = 0;
  const win = document.getElementById('vm-manager-window');
  if (!grid()?.isConnected || !win || win.style.display === 'none') return;
  refreshContainers();
}

/** Reads GET /api/containers and draws it; a refused or failed read leaves the tiles as they were. */
export async function refreshContainers() {
  const answer = await api.get('/api/containers').catch(() => null);
  if (!answer || typeof answer !== 'object') return null;
  vmState.lxc = { here: !!answer.here, on: !!answer.on };
  drawContainers(answer);
  return answer;
}

function bindGrid(box) {
  if (box.dataset.bound) return;
  box.dataset.bound = '1';
  box.addEventListener('dblclick', (e) => {
    const target = /** @type {HTMLElement} */ (e.target);
    if (target.closest('button, a, input, [role="menu"], .vmx-menu-wrap')) return;
    const card = /** @type {HTMLElement | null} */ (target.closest('[data-ct]'));
    if (card?.querySelector('[data-ct-act="terminal"]:enabled')) runLight(card.dataset.ct || '', 'terminal');
    else if (card?.dataset.off === '1') runLight(card.dataset.ct || '', 'settings'); // a machine that is off: its settings
  });
  box.addEventListener('keydown', (e) => {
    const card = /** @type {HTMLElement} */ (e.target);
    if (e.key === 'Enter' && card.dataset?.off === '1' && card.matches('[data-ct]')) {
      e.preventDefault();
      runLight(card.dataset.ct || '', 'settings');
    }
  });
  box.addEventListener('click', (e) => {
    const target = /** @type {HTMLElement} */ (e.target);
    const btn = /** @type {HTMLElement | null} */ (target.closest('button[data-ct-act]'));
    const card = /** @type {HTMLElement | null} */ (target.closest('[data-ct]'));
    if (!card) return;
    if (btn) {
      e.stopPropagation();
      return runLight(card.dataset.ct || '', btn.dataset.ctAct || '');
    }
    // a click elsewhere on a tile that says why (not on its menu): the details, as its red line opens them
    if (card.querySelector('.vmlx-why') && !target.closest('button, a, input, [role="menu"]'))
      runLight(card.dataset.ct || '', 'why');
  });
}

/** Turns a light machine's buttons off while its action is on its way (a second press sends nothing). */
function busy(name, on) {
  const card = grid()?.querySelector(`[data-ct="${CSS.escape(name)}"]`);
  card?.querySelectorAll('.vmx-act').forEach((b) => (/** @type {HTMLButtonElement} */ (b).disabled = on));
}

const POWER_URL = { start: 'start', restart: 'restart', stop: 'stop', force_off: 'stop' };

async function power(ct, act) {
  busy(ct.name, true);
  let failed = '';
  try {
    const url = `/api/containers/${encodeURIComponent(ct.name)}/${POWER_URL[act]}`;
    await api.post(url, act === 'stop' || act === 'force_off' ? { force: act === 'force_off' } : {});
    if (act === 'start' || act === 'restart') startFailed.delete(ct.name);
  } catch (err) {
    // a start that root tried and failed says why in plain words, with root's own below (and its tile
    // keeps a red line); a refusal before it (turned off, still being made...) stays a toast
    if ((act === 'start' || act === 'restart') && codeOf(err) === 'lxc_failed' && technicalOf(err))
      failed = technicalOf(err);
    else showToast(t('lxcm.act_failed', 'Action failed: {errorDetail}', { errorDetail: refusalWords(err) }), 'error');
  } finally {
    busy(ct.name, false);
  }
  if (failed) startFailed.set(ct.name, failed);
  await refreshContainers();
  if (failed) showWhy(ct.name);
}

/** The details of why a light machine could not be made, or did not start: Try again and Delete. */
function showWhy(name) {
  const ct = shown.find((c) => c.name === name);
  if (!ct) return;
  const may = answerOn; // while light machines are off, the details alone
  if (ct.state === 'failed')
    return void openWhy(ct, {
      text: ct.error || '',
      when: 'create',
      retry: !may
        ? undefined
        : async () => {
            await makeAgain(ct);
            showToast(
              t('lxcm.making', '{name} is being made. It is ready in a minute or two.', { name: ct.name }),
              'success'
            );
            await refreshContainers();
          },
      remove: may ? () => deleteLight(ct) : undefined,
    });
  const text = startFailed.get(name);
  if (!text) return;
  openWhy(ct, {
    text,
    when: 'start',
    retry: !may
      ? undefined
      : async () => {
          try {
            await api.post(`/api/containers/${encodeURIComponent(name)}/start`, {});
          } catch (err) {
            startFailed.set(name, technicalOf(err) || text);
            await refreshContainers();
            throw new Error(refusalWords(err), { cause: err });
          }
          startFailed.delete(name);
          await refreshContainers();
        },
    remove: may && ct.state === 'stopped' ? () => deleteLight(ct) : undefined,
  });
}

/** Where a deleted light machine's disk stays, when it was kept. */
export function keptWords(kept) {
  return kept
    ? t('lxcm.kept_in', 'Its disk stays in {folder}.', { folder: kept })
    : t('lxcm.kept', 'Its disk stays on its pool.');
}

function deleteLight(ct) {
  showConfirmToast(
    t('vm.delete', 'Delete'),
    t('lxcm.delete_ask', 'Delete {name}? Its disk is erased unless you keep it.', { name: ct.name }),
    async (/** @type {{ ticked?: boolean } | undefined} */ answer) => {
      const keep = !!answer?.ticked;
      try {
        const got = await api.delete(
          `/api/containers/${encodeURIComponent(ct.name)}?keep_disk=${keep ? 'true' : 'false'}`
        );
        const said = t('lxcm.deleted', '{name} was deleted.', { name: ct.name });
        showToast(keep ? `${said} ${keptWords(got?.kept)}` : said, 'success');
      } catch (err) {
        showToast(t('toast.delete_failed', 'Delete failed: {error}', { error: refusalWords(err) }), 'error');
      }
      await refreshContainers();
    },
    null,
    {
      okText: t('vm.delete', 'Delete'),
      destructive: true,
      typeToConfirm: ct.name,
      tick: { label: t('lxcm.keep', 'Keep its disk'), note: (on) => (on ? keptWords('') : ''), calm: true },
    }
  );
}

/**
 * Runs a tile's button or menu item.
 * @param {string} name
 * @param {string} act
 */
export function runLight(name, act) {
  const ct = shown.find((c) => c.name === name);
  if (!ct) return;
  if (act === 'why') return showWhy(name); // the details also while light machines are off (nothing to do then)
  if (!answerOn) return;
  // a light machine's terminal opens in the Terminal app, as a tab of its own (kept, with its key bar)
  if (act === 'terminal' && ct.terminal && ct.state === 'running')
    return void KibotoEventBus.emit('app:open', { id: 'terminal', arg: { light: name } });
  if (act === 'screen' && hasScreen(ct)) return openScreen(ct);
  if (act === 'desktop-add' && ct.state === 'running') return openAddDesktop(ct, () => void refreshContainers());
  if (act === 'desktop-remove') return removeDesktop(ct, () => void refreshContainers());
  if (act === 'desktop-copy') return void copyRdp(ct);
  if (act === 'settings')
    return void import('./lxc-edit.js')
      .then((m) => m.openLightSettings({ ct, onDone: () => refreshContainers() }))
      .catch(() => showToast(t('lxcm.settings_error', 'The settings could not be opened. Try again.'), 'error'));
  if (act === 'delete') return deleteLight(ct);
  if (act === 'start') return void power(ct, 'start');
  if (act === 'stop' || act === 'force_off') return askPower(act, name, () => void power(ct, act));
  if (act === 'restart')
    showConfirmToast(
      t('lxcm.restart_title', 'Restart {name}?', { name }),
      t('lxcm.restart_msg', 'Its programs are stopped and started again. Changed settings apply now.'),
      () => void power(ct, 'restart'),
      null,
      { okText: t('vmm.restart', 'Restart'), destructive: false }
    );
}

/** "New machine" with light machines on: which kind, then that one's flow. */
export function openNewMachine(openVm) {
  return openNewChoice({
    vm: openVm,
    light: () => openLightForm({ onDone: () => refreshContainers() }),
  });
}
