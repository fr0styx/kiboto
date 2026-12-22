/**
 * The Start menu's entries beyond Kiboto's own (stage 3): the household's apps the person may open
 * (GET /api/apps/mine), virtual machines with console access (GET /api/vms?launcher=1)
 * and an administrator's light machines (GET /api/containers).
 *
 * The lists are read when Start opens (again after 30 seconds), one request at a time per list.
 * A failed read keeps apps and VMs but hides administrator-only LXC entries. The panel draws a list
 * that arrives late only when the pointer is not over it (start-panel.js), so nothing moves under
 * a click.
 *
 * A household app opens its own address in a new tab. A stopped one starts first when the person
 * looks after it ("Start and open": the tab opens at once, inside the click, and goes to the app
 * once it runs); otherwise Start says whom to ask. As everywhere, hiding an app here hides it from
 * Start only: the server checks who may open, start or change an app.
 *
 * The household's settings for Start come along (stage 6b): the default pins of the person's role
 * (GET /api/start/defaults, read with the apps) and the group an administrator moved an app to
 * ("group" in /api/apps/mine; "Move to group…" in the app's menu, for administrators only).
 */
import { getLanguage, t } from '../../i18n.js';
import { html } from '../../html.js';
import { api } from '../../api.js';
import { signedUrl } from '../../signed-url.js';
import { openAppMenu } from '../app-menu.js';
import { hiddenKeys, markOpened, noteSeen, pinIfRoom, setAutoFill, setHidden, setRoleDefaults } from './start-model.js';

const FRESH_MS = 30000;
const POLL_MS = 1500;
const POLL_TRIES = 40; // a minute for an app to start
const VM_READ = ['vms:read', 'system:config'];
const ADMIN = 'system:config'; // who may change an app's settings (PUT /api/docker/apps/{name}/start)

/** Whether the signed-in person holds a scope (the server checks again). */
const may = (ctx, need) => ctx.hasScope(ctx.user()?.scopes || [], need);

/** @type {(ms: number) => Promise<void>} */
let _wait = (ms) => new Promise((r) => setTimeout(r, ms));
/** Tests wait for nothing. */
export function setWaitForTests(fn) {
  _wait = fn;
}

/** The app's address with this page's host in place of [HOST] (as my-apps.js). */
export function appAddress(app, host = location.hostname) {
  const h = host.includes(':') && !host.startsWith('[') ? `[${host}]` : host;
  const near = String(app?.url || '').replace('[HOST]', h);
  if (/^https?:\/\//i.test(near)) return near;
  return /^https:\/\//i.test(app?.public_url || '') ? app.public_url : '';
}

/** The state as a shape and a word: run (filled), start (half), stop (hollow), bad (triangle). */
export function appState(state) {
  if (state === 'running') return { shape: 'run', text: t('myapps.running', 'Running') };
  if (state === 'restarting' || state === 'starting') return { shape: 'start', text: t('stm.st_starting', 'Starting') };
  if (state === 'dead' || state === 'error' || state === 'crashed')
    return { shape: 'bad', text: t('stm.st_problem', 'Stopped with a problem') };
  return { shape: 'stop', text: t('myapps.stopped', 'Not running') };
}

function stateHtml(s) {
  return html`<span class="kb-start-state" data-shape="${s.shape}"
    ><span class="kb-start-shape" aria-hidden="true"></span>${s.text}</span
  >`;
}

/** The word a household app carries after its name, telling it apart from Kiboto's own apps. */
export const dockerWord = () => t('stm.docker_app', 'Docker app');

/**
 * An entry's name with its type badge when it has one (Docker app, VM or LXC). Name and
 * chip share a line where they can: a long name is cut, never the chip. Rows name the entry in their
 * own aria-label (label()), which says the chip's word too, once.
 * @param {{name: string, chip?: () => string}} item
 */
export function nameHtml(item) {
  const chip = item.chip ? item.chip() : '';
  if (!chip) return html`<span class="kb-start-name">${item.name}</span>`;
  return html`<span class="kb-start-nl"
    ><span class="kb-start-name">${item.name}</span><span class="kb-start-chip">${chip}</span></span
  >`;
}

/* ---------- the household's apps ---------- */

const _apps = { list: /** @type {any[] | null} */ (null), at: 0, busy: /** @type {Promise<boolean> | null} */ (null) };
const _vms = { list: /** @type {any[] | null} */ (null), at: 0, busy: /** @type {Promise<boolean> | null} */ (null) };
const _lxc = { list: /** @type {any[] | null} */ (null), at: 0, busy: /** @type {Promise<boolean> | null} */ (null) };
const _defs = { list: /** @type {any} */ (null), at: 0, busy: /** @type {Promise<boolean> | null} */ (null) };
let _fresh = new Set();
/** Counts the changes of person: an answer read for the person before is dropped, never shown. */
let _gen = 0;

/** Forgets the lists (a change of person; tests). An answer still on its way is dropped. */
export function resetSources() {
  _gen++;
  for (const s of [_apps, _vms, _lxc, _defs]) {
    s.list = null;
    s.at = 0;
    s.busy = null;
  }
  _fresh = new Set();
  setAutoFill([]);
  setRoleDefaults(null);
}

const appKey = (app) => `docker:${app.name}`; // the container's name: pins and hidden marks keep matching
/** The name Start shows: the catalog app's ("Immich"), else the stack's or its own in title case. */
const shown = (app) => (typeof app.label === 'string' && app.label) || app.name;
const sharedKeys = (list) =>
  list.filter((a) => a.level !== 'admin' && a.in_start !== false && !hiddenKeys().has(appKey(a))).map(appKey);

/**
 * Reads a list once at a time and keeps the last good one. Resolves true when the list changed.
 * @param {{list: any, at: number, busy: Promise<boolean> | null}} box
 * @param {() => Promise<any>} read
 */
function reread(box, read) {
  if (box.busy) return box.busy;
  if (box.list && Date.now() - box.at < FRESH_MS) return Promise.resolve(false);
  const gen = _gen;
  const busy = read()
    .then((list) => {
      if (gen !== _gen) return false; // read for the person before: the next one never sees it
      const changed = JSON.stringify(list) !== JSON.stringify(box.list);
      box.list = list;
      box.at = Date.now();
      return changed;
    })
    .catch(() => false) // the last good list stays
    .finally(() => {
      if (box.busy === busy) box.busy = null; // not the next person's read
    });
  box.busy = busy;
  return busy;
}

/** The household's default pins for the person's role; pins null: Kiboto's own. */
async function readDefaults() {
  const res = await api.get('/api/start/defaults');
  return { pins: Array.isArray(res?.pins) ? res.pins.filter((/** @type {any} */ p) => typeof p === 'string') : null };
}

async function readApps() {
  const res = await api.get('/api/apps/mine');
  return Array.isArray(res?.apps) ? res.apps.filter((a) => a && typeof a.name === 'string' && a.name) : [];
}

function logoHtml(app) {
  const letter = (shown(app).match(/[\p{L}\p{N}]/u)?.[0] || '?').toUpperCase();
  const src = /^\/api\/apps\/[^/]+\/logo(\?|$)/.test(app.logo || '') ? signedUrl(app.logo) : '';
  // a logo that does not load is taken away by the panel's error listener: the letter shows
  return html`<span class="kb-start-ico kb-start-logo" aria-hidden="true"
    ><span class="kb-start-letter">${letter}</span>${
      src ? html`<img src="${src}" alt="" loading="lazy" decoding="async" />` : ''
    }</span
  >`;
}

/** Whom to ask to start a stopped app, in a sentence. */
function askText(app) {
  const people = (app.ask || []).filter((p) => typeof p === 'string' && p);
  if (!people.length)
    return t('stm.ask_admin', '{name} is not running. Ask the person who runs this Kiboto to start it.', {
      name: shown(app),
    });
  const list = new Intl.ListFormat(getLanguage(), { type: 'disjunction' }).format(people);
  return t('stm.ask', '{name} is not running. Ask {people} to start it.', { name: shown(app), people: list });
}

const mayStart = (app) => (app.can || []).includes('restart');
const stopped = (app) => appState(app.state).shape === 'stop' || appState(app.state).shape === 'bad';

/** Waits for the app to run; stops (null) when another person signs in or the person signs out. */
async function untilRunning(name, gen = _gen) {
  for (let i = 0; i < POLL_TRIES; i++) {
    await _wait(POLL_MS);
    if (gen !== _gen) return null;
    const list = await readApps().catch(() => []);
    if (gen !== _gen) return null;
    const now = list.find((a) => a.name === name);
    if (now?.state === 'running') {
      if (_apps.list) _apps.list = _apps.list.map((a) => (a.name === name ? now : a));
      return now;
    }
  }
  return null;
}

/**
 * Starts a stopped app and opens it. The tab opens now, while the click still counts (a browser
 * blocks a tab opened later), says "Starting…", and goes to the app once it runs.
 */
export async function startAndOpen(app, ctx) {
  const gen = _gen;
  const tab = window.open('', '_blank');
  if (tab) {
    try {
      tab.opener = null;
      tab.document.title = shown(app);
      tab.document.body.textContent = t('stm.starting_tab', 'Starting {name}…', { name: shown(app) });
    } catch {
      // a browser that keeps the new tab apart: it stays blank until the app runs
    }
  }
  try {
    const res = await api.post(`/api/apps/${encodeURIComponent(app.name)}/restart`, {});
    const now = res?.failed?.length ? null : await untilRunning(app.name, gen);
    if (gen !== _gen) {
      tab?.close(); // the person changed: nothing of theirs is marked, nothing is said
      return false;
    }
    const url = now && appAddress(now);
    if (!url) throw new Error('not started');
    markOpened(appKey(app));
    _fresh.delete(appKey(app));
    if (tab) tab.location.href = url;
    else
      ctx.toast?.(
        t('stm.started', '{name} is running now. Choose it again to open it.', { name: shown(app) }),
        'success'
      );
    return true;
  } catch {
    tab?.close();
    ctx.toast?.(t('stm.start_failed', '{name} did not start. Try again in a moment.', { name: shown(app) }), 'error');
    return false;
  }
}

/** Opens a household app: its page in a new tab, after starting it, or a word on whom to ask. */
export function openApp(app, ctx) {
  if (stopped(app)) {
    if (mayStart(app)) return startAndOpen(app, ctx);
    ctx.toast?.(askText(app), 'info');
    return false;
  }
  const url = appAddress(app);
  if (!url) {
    ctx.toast?.(t('stm.no_page', '{name} has no web page to open.', { name: shown(app) }), 'info');
    return false;
  }
  window.open(url, '_blank', 'noopener,noreferrer');
  markOpened(appKey(app));
  _fresh.delete(appKey(app));
  return true;
}

async function showForAll(app, show, ui, ctx) {
  try {
    await api.put(`/api/docker/apps/${encodeURIComponent(app.name)}/start`, { show });
    app.in_start = show;
    ui.rerender();
    ui.announce(
      show
        ? t('stm.shown_all_one', '{name}: shown in Start for everyone', { name: shown(app) })
        : t('stm.hid_all_one', '{name}: hidden from Start for everyone', { name: shown(app) })
    );
  } catch {
    ctx.toast?.(t('stm.change_failed', 'That did not save. Try again.'), 'error');
  }
}

function appMenu(app, key, mine, ctx, ui) {
  const out = [
    {
      label: stopped(app) && mayStart(app) ? t('stm.start_open', 'Start and open') : t('dock.open_app', 'Open'),
      onClick: ui.activate,
    },
    ui.pinItem(),
    {
      label: mine ? t('stm.show_mine', 'Show in my Start') : t('stm.hide_mine', 'Hide from my Start'),
      onClick: () => {
        setHidden(key, !mine);
        ui.rerender();
        ui.announce(
          mine
            ? t('stm.shown_one', '{name}: shown in your Start', { name: shown(app) })
            : t('stm.hid_one', '{name}: hidden from your Start', { name: shown(app) })
        );
      },
    },
  ];
  if (may(ctx, ADMIN)) {
    const off = app.in_start === false;
    out.push({
      label: off ? t('stm.show_all', 'Show in everyone’s Start') : t('stm.hide_all', 'Hide from everyone’s Start'),
      onClick: () => showForAll(app, off, ui, ctx),
    });
    out.push({ label: t('stm.move_group', 'Move to group…'), onClick: () => groupMenu(app, ctx, ui) });
  }
  return out;
}

/* ---------- the group an administrator moved an app to (stage 6b) ---------- */

/** The app's group in Start: the one an administrator picked, else Installed apps. */
const groupOf = (app, ctx) => ((ctx.groups || []).includes(app.group) ? app.group : 'installed');

function groupLabel(g) {
  const names = {
    files: () => t('stm.grp_files', 'Files & media'),
    installed: () => t('stm.grp_installed', 'Installed apps'),
    vms: () => t('stm.grp_vms', 'Machines'),
    tools: () => t('stm.grp_tools', 'Tools'),
    storage: () => t('stm.grp_storage', 'Storage & backup'),
    system: () => t('stm.grp_system', 'System'),
  };
  return (names[/** @type {keyof typeof names} */ (g)] || (() => g))();
}

async function moveTo(app, group, ui, ctx) {
  try {
    await api.put(`/api/docker/apps/${encodeURIComponent(app.name)}/start/group`, { group });
    app.group = group;
    ui.rerender();
    ui.announce(t('stm.moved_one', '{name}: moved to {group}', { name: shown(app), group: groupLabel(group) }));
  } catch {
    ctx.toast?.(t('stm.change_failed', 'That did not save. Try again.'), 'error');
  }
}

/** A second menu with Start's groups; the app's group now is marked. Focus goes back to the app. */
function groupMenu(app, ctx, ui) {
  const now = groupOf(app, ctx);
  const back = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  return openAppMenu(back, {
    title: t('stm.move_title', 'Move {name} to', { name: shown(app) }),
    items: (ctx.groups || []).map((/** @type {string} */ g) => ({
      label: g === now ? t('stm.grp_now', '{group} (current)', { group: groupLabel(g) }) : groupLabel(g),
      onClick: () => (g === now ? back?.focus?.() : moveTo(app, g, ui, ctx)),
    })),
    onCancel: () => back?.focus?.(),
  });
}

function appItem(app, ctx, hidden) {
  const key = appKey(app);
  const mine = hidden.has(key);
  const off = app.in_start === false;
  const isNew = _fresh.has(key);
  const st = appState(app.state);
  const mark = off
    ? t('stm.hidden_all', 'Hidden from Start for everyone')
    : mine
      ? t('stm.hidden_mine', 'Hidden from your Start')
      : '';
  return {
    key,
    kind: 'household',
    name: shown(app),
    // found by its container's name too ("immich_server"), the name Apps lists it by
    keys: [app.category, ...(Array.isArray(app.tags) ? app.tags : []), app.stack, app.name].filter(
      (w) => typeof w === 'string' && w
    ),
    group: groupOf(app, ctx),
    listed: !mine && !off, // still found by search, with a mark saying why it is not listed
    iconHtml: () => logoHtml(app),
    chip: dockerWord, // every household app is a Docker app; Kiboto's own entries carry none
    extraHtml: () =>
      html`<span class="kb-start-sub">${stateHtml(st)}${isNew ? html`<span class="kb-start-new">${t('stm.new', 'New')}</span>` : ''}${mark ? html`<span class="kb-start-mark">${mark}</span>` : ''}</span>`,
    label: () =>
      [
        shown(app),
        dockerWord(),
        st.text,
        isNew ? t('stm.new', 'New') : '',
        mark,
        t('stm.new_tab', 'opens in a new tab'),
      ]
        .filter(Boolean)
        .join(', '),
    open: () => openApp(app, ctx),
    menu: (/** @type {any} */ ui) => appMenu(app, key, mine, ctx, ui),
  };
}

export const householdSource = {
  /** The entries now (none until the first list arrives). Apps an administrator took out of Start
   *  are left out for everyone else; for administrators, and for apps the person hid, they stay
   *  searchable. */
  items({ ctx }) {
    if (!_apps.list) return [];
    const admin = may(ctx, ADMIN);
    const hidden = hiddenKeys();
    return _apps.list.filter((a) => admin || a.in_start !== false).map((a) => appItem(a, ctx, hidden));
  },
  /** Reads the list. New apps are marked New until opened; one shared with the person goes into
   *  Pinned's first row when it has room. */
  async refresh({ user, visibleKeys }) {
    const gen = _gen;
    const [changed, ownChanged] = await Promise.all([reread(_apps, readApps), reread(_defs, readDefaults)]);
    if (gen !== _gen) return false; // the person changed meanwhile: nothing goes in the next one's seen list or pins
    if (_defs.list) setRoleDefaults(_defs.list.pins); // before the shared apps fill the role's first row
    if (!_apps.list) return ownChanged;
    setAutoFill(sharedKeys(_apps.list));
    const seen = noteSeen(_apps.list.map(appKey));
    _fresh = seen.fresh;
    const shared = new Set(sharedKeys(_apps.list));
    for (const key of seen.added) if (shared.has(key)) pinIfRoom(key, user.role_id, visibleKeys());
    return changed || ownChanged || seen.added.length > 0;
  },
};

/* ---------- virtual machines ---------- */

async function readVms() {
  const res = await api.get('/api/vms?launcher=1');
  return Array.isArray(res) ? res.filter((v) => v && v.console === true && v.id) : [];
}

/** Opens the machine's screen in Kiboto's console window. */
export async function openVm(vm) {
  const m = await import('../vm-manager.js');
  m.initVmManager();
  m.openVmConsole(vm.id, vm.name || vm.id, 'gui');
}

export const vmSource = {
  items() {
    return (_vms.list || []).map((vm) => {
      const st = appState(vm.state);
      const type = t('stm.vm_type', 'Virtual machine (VM)');
      return {
        key: `vm:${vm.id}`,
        kind: 'vm',
        name: String(vm.name || vm.id),
        keys: [vm.os_family, 'vm', type].filter(Boolean),
        chip: () => 'VM',
        icon: '#i-vm',
        group: 'vms',
        extraHtml: () => html`<span class="kb-start-sub">${stateHtml(st)}</span>`,
        label: () => `${vm.name || vm.id}, ${type}, ${st.text}`,
        open: () => openVm(vm),
        menu: (/** @type {any} */ ui) => [
          { label: t('stm.console', 'Open console'), onClick: ui.activate },
          ui.pinItem(),
        ],
      };
    });
  },
  /** Only for people who may see machines; the server lists only those whose screen they may open. */
  refresh({ ctx }) {
    if (!VM_READ.some((s) => may(ctx, s))) return Promise.resolve(false);
    return reread(_vms, readVms);
  },
};

/* ---------- light machines (LXC) ---------- */

// Keep only launcher fields. A missing, disabled or unreadable LXC list must not hide VM consoles.
async function readLightMachines() {
  const res = await api.get('/api/containers').catch(() => null);
  if (!res?.here || !res.on || !Array.isArray(res.containers)) return [];
  return res.containers
    .filter((ct) => typeof ct?.name === 'string' && ct.name)
    .map(({ name, state, distro }) => ({ name, state, distro }));
}

function lightState(state) {
  if (state === 'creating') return { shape: 'start', text: t('stm.lxc_creating', 'Being made') };
  if (state === 'failed') return { shape: 'bad', text: t('stm.lxc_failed', 'Could not be made') };
  if (!['running', 'stopped', 'starting'].includes(state))
    return { shape: 'stop', text: t('stm.lxc_unknown', 'State not known') };
  return appState(state);
}

async function openLight(name) {
  const m = await import('../vm-manager.js');
  m.initVmManager();
  window.openVmManager?.(undefined, name);
}

export const lxcSource = {
  items({ ctx }) {
    if (!may(ctx, ADMIN)) return [];
    const type = t('stm.lxc_type', 'Linux container (LXC)');
    return (_lxc.list || []).map(({ name, state, distro }) => {
      const st = lightState(state);
      return {
        key: `lxc:${name}`,
        kind: 'lxc',
        name,
        keys: [distro, 'lxc', type].filter(Boolean),
        icon: '#i-vm',
        group: 'vms',
        chip: () => t('stm.lxc_chip', 'Light machine'), // the Machines app's word ("Box" is another Kiboto)
        extraHtml: () => html`<span class="kb-start-sub">${stateHtml(st)}</span>`,
        label: () => `${name}, ${type}, ${st.text}`,
        open: () => openLight(name),
        menu: (/** @type {any} */ ui) => [{ label: t('dock.open_app', 'Open'), onClick: ui.activate }, ui.pinItem()],
      };
    });
  },
  refresh({ ctx }) {
    return may(ctx, ADMIN) ? reread(_lxc, readLightMachines) : Promise.resolve(false);
  },
};
