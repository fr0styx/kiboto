// Which window's words each text key is (langsplit-a, owner 15 Dec 2026: "Split per window"). A language
// other than English no longer loads in one file after sign-in: the words of the shell (the desktop, the
// dock, the top bar, dialogs, shared helpers) load then, and each app window's words load when the window
// opens. English is split the same way: en-boot.js and en-late.js keep the shell's, each window carries
// its own. build-en-boot.mjs makes the parts from what this file says.
//
// How a key finds its part, read from the code (nothing is guessed from a key's name):
// - every module is followed from the pages' scripts along its imports (static and import()) to the
//   windows' first modules (PARTS); a module only one window's modules lead to is that window's, a module
//   the shell reaches or two windows share is the shell's;
// - a key belongs to a window when every module that writes it out ('fm.title', data-i18n="fm.title")
//   or builds it (t(`dh.f.${key}.title`), 'jobs.t.' + kind) is that window's; anything else, a key the
//   server sends with no module naming it included, stays with the shell.
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import * as acorn from 'acorn';
import { extractSettingsIndex } from './settings-index-build.mjs';

/** A window's words and the modules it opens with: each of them waits for the words at its top
 *  (`await loadTexts('<part>')`), so every way into the window has them before its first draw. */
export const PARTS = {
  activity: ['src/components/activity-app.js'],
  apps: ['src/components/containers-manager.js', 'src/components/container-modal.js'],
  calendar: ['src/components/calendar-app/calendar-app.js'],
  cams: ['src/components/cameras-app.js'],
  editor: ['src/components/editor-app/editor-app.js'],
  drives: [
    'src/components/drive-health.js',
    'src/components/drive-burn-in.js',
    'src/components/drive-replace-guide.js',
  ],
  files: ['src/components/file-manager.js', 'src/components/shared-links.js', 'src/components/fm-free-space.js'],
  front: ['src/components/front-screen-app.js'],
  jobs: ['src/components/jobs-app.js'],
  kib: ['src/components/kib-window.js'],
  // Kib's Paperwork view and its switch in Kib's settings (later-paperwork): words of their own
  kibpaper: ['src/components/management/kib-paperwork.js'],
  myapps: ['src/components/my-apps.js'],
  notif: ['src/components/notif-center/settings.js', 'src/components/notif-center/center.js'],
  // the ••• of a notification, its menu and the list of what is silenced (notifui-2): words of their own
  notifsil: ['src/components/notif-center/silence.js'],
  // Notification settings › Alerts (notifui-3): Kiboto's alerts and the household's own, words of their own
  notifalerts: ['src/components/notif-center/alerts.js'],
  photos: ['src/components/photos-app/photos-app.js'],
  // a photo's stars, colour, title and keywords while its edits go in a file beside it, and that setting's card
  // (later-xmp): words of their own
  phedits: ['src/components/photos-app/edits-beside.js', 'src/components/photos-app/edits-setting.js'],
  // the Settings window's markup is put in the page by management-dom.js, which waits for these words first
  settings: ['src/components/management.js', 'src/windows/management-window.html'],
  security: ['src/components/security-app/security-app.js'],
  // Security's suggested fixes from the container scan (later-security): words of their own
  secfix: ['src/components/security-app/app-fixes.js'],
  terminal: ['src/components/terminal-app/terminal-app.js'],
  contacts: ['src/components/contacts-app/contacts-app.js'],
  // Use a photo from Photos in a contact's edit form (later-contacts): opened there, with words of its own
  ctface: ['src/components/contacts-app/contact-face-photo.js'],
  monitor: ['src/components/monitor-app/monitor-app.js'],
  // Monitor's alert levels and the level lines on its History charts (later-monitor): words of their own
  monalert: ['src/components/monitor-app/alert-levels.js'],
  notes: ['src/components/notes-app/notes-app.js'],
  papers: ['src/components/papers-app/papers-app.js'],
  // Papers' From e-mail tab (later-papers): its mailbox list and form, words of their own
  pprmail: ['src/components/papers-app/papers-mail.js'],
  sync: ['src/components/sync-app/sync-app.js'],
  docs: ['src/components/docs-app/docs-app.js'],
  videos: ['src/components/videos/videos-app.js'],
  music: ['src/components/music-app/music-app.js'],
  vms: ['src/components/vm-manager.js', 'src/components/vm/remote-desktop.js'],
  // light machines (LXC containers): their tiles and form, and the Machines settings' Light machines card
  lxc: ['src/components/vm/lxc-cards.js', 'src/components/vm/lxc-settings.js'],
  // a desktop inside a light machine, its Screen and Remote Desktop, and the light terminal's password switch
  // (lightterm-1): words of their own
  lxcdesk: ['src/components/vm/lxc-desktop.js', 'src/components/vm/lxc-term-setting.js'],
  // the new light machine's tiles, cards, sliders and progress (lxcui-1), and why one failed: words of their own
  lxcnew: ['src/components/vm/lxc-new.js'],
  lxcwhy: ['src/components/vm/lxc-why.js'],
  // the start page kept by browsers: Updates' switch and the "can't be reached" page (later-sw)
  startkeep: ['src/components/start-keep.js', 'src/start-offline.js'],
  // a light machine's settings in sections (lxcset-1): opened from its tile, with words of their own
  lxcset: ['src/components/vm/lxc-edit.js'],
  // the new-machine wizard's own choices (the Windows setup, a cloud image's role): the wizard's other modules
  // share the machine windows' helpers, so only these, which import nothing of the VM windows, are its part
  vmnew: ['src/components/vm/create-choices.js', 'src/components/vm/win-setup.js', 'src/components/vm/cloud-roles.js'],
  // a machine's network adapters (vmnet): opened from the VM window, with words of their own
  vmnet: ['src/components/vm/nic-list.js'],
  // the router and firewall of New machine (vmnet-2): its own words, like the adapters'
  vmrouter: ['src/components/vm/create-router.js'],
  vmspice: ['src/components/vm/spice-view.js'],
  // SPICE's guest agent lines, USB devices and screens (spice-3, spice-4): shared by Screen with sound and Desktop app
  vmspx: ['src/components/vm/spice-extras.js'],
  // copy and paste of text in Screen with sound (spice-5): words of their own
  vmclip: ['src/components/vm/spice-clipboard.js'],
  // the Clipboard panel of a machine's screen (vmclip-1): shared by the console and Screen with sound
  vmcpan: ['src/components/vm/clip-panel.js'],
  // an encrypted shared folder's people and own passwords, and Files' lock strip (fextras-1): words of their own
  encx: ['src/components/encshare-extras.js'],
  // encrypting a shared folder that has files, by copying, and Open at start (fconv-1): opened from a share card
  encconv: ['src/components/share-encrypt.js'],
  // calendars shared with friends' boxes, a card in Calendar's Settings (Friends' Kiboto, ADR 0028 F8)
  fedcal: ['src/components/calendar-app/cal-friends.js'],
  // albums shared with friends' boxes (Friends' Kiboto, ADR 0028 F9): Photos' share panel and friends' albums
  fedalb: ['src/components/photos-app/friend-albums.js'],
  // this NAS's own remote access server (hs-2): its card and setup window, and the phone test's page
  hsetup: ['src/components/headscale-setup.js', 'src/components/hs-port-test.js'],
  // the NAS joins its own server (hs-3): the setup window's last step and Use from anywhere's choice
  hsjoin: ['src/components/headscale-join.js'],
  // people's devices on the own server's network (hs-4): My account, a person's page, Add a device
  hsdev: ['src/components/headscale-devices.js'],
  // the own server's copy in the settings backup and its pinned update (hs-5): lines in the setup window
  hskeep: ['src/components/headscale-keep.js'],
  // the names on the own server's network and its home network and home internet switches (hs-6): on its card
  hsoffer: ['src/components/headscale-offer.js'],
  // Install on a PC (pxe-1, ADR 0032): a window of its own opened from Start
  netboot: ['src/components/netboot/netboot-app.js'],
  // its catalog systems (pxe-2): opened under a PC in that window, with words of their own
  nbsys: ['src/components/netboot/netboot-systems.js'],
  // sign-in to apps with Kiboto (sso-1): the administrators' card in Settings
  ssop: ['src/components/sso-provider-card.js'],
  // its apps and My account's list of them (sso-2)
  ssoa: ['src/components/sso-apps.js'],
  // the install sheet's "Sign in with Kiboto" and an installed app's switch (sso-3)
  ssoc: ['src/components/sso-app-switch.js'],
  // moving an app from Pocket ID to Kiboto's own sign-in (sso-5): the family sign-in card's move buttons
  ssomv: ['src/components/sso-move.js'],
  // "Tell {app} who signed in" on an app's Who can open sheet (header sign-in, sso-7)
  aahdr: ['src/components/app-access-headers.js'],
  // Manage several boxes on Away from home (ADR 0030, multi-1): the switch and what other boxes may do here
  boxes: ['src/components/boxes-manage.js'],
  // pairing friends' boxes on Away from home (Friends' Kiboto, ADR 0028 F2): its own words
  friends: ['src/components/friends-kiboto.js'],
  // friends on another network through Headscale (ADR 0028 F3): the invite's way, nodes and tunnels
  fedtun: ['src/components/friends-tunnel.js'],
  // friends' backups on Away from home (ADR 0028 F4): space given, backups on friends' boxes
  fedbk: ['src/components/friends-backup.js'],
  // the friend backup code and restoring from a friend's box (ADR 0028 F5): a part of its own
  fedcode: ['src/components/friends-restore.js'],
  // folders shared live with friends' boxes (ADR 0028 F6): shares, friends' folders and who may open them
  fedfold: ['src/components/friends-folders.js'],
  // keeping a friend's folder in step here (ADR 0028 F7): where, how often, the dry run, files kept twice
  fedsync: ['src/components/friends-sync.js'],
  // Terminal sessions that keep running after their tab closes (term-1): the Sessions list and its settings
  tsess: ['src/components/terminal-app/term-sessions.js'],
  // a Terminal tab split into panes (term-5): the Split menu, a new pane's list, the phone's pane switcher
  tpanes: ['src/components/terminal-app/term-panes.js'],
  // how fast a cloud sync goes (later-sync): a running pair's graph, a run's speed, a pair's last 24 hours
  syspeed: ['src/components/sync-app/sync-speed.js'],
  // the music server's converted songs (music-4): a person's format and the administrators' cap
  musconv: ['src/components/music-conv.js'],
  // the Boxes window (ADR 0030, multi-2): the household's other boxes at a glance, opened from Start
  boxv: ['src/components/boxes/boxes-app.js'],
  // how the music library keeps up with the Music folders (music-5): the administrators' lines
  muswatch: ['src/components/music-watch.js'],
  // acting on another box (ADR 0030, multi-3): the Boxes window and Away from home both import it
  boxa: ['src/components/boxes/boxes-act.js'],
  // Music's own settings (Settings › Apps › Music): Connect a phone with its QR code
  musset: ['src/components/music-settings.js'],
  // opening another box from this one (ADR 0030, M4): the top bar's box switcher, and this box's side
  boxs: ['src/components/boxes/box-switcher.js', 'src/components/boxes/box-pass.js'],
  // the box itself from another box (ADR 0030, M5): restart, shut down, wake, Kiboto's update, checks, Update all
  boxp: ['src/components/boxes/boxes-power.js'],
  // pairing another box of the household (ADR 0030, M6): the Boxes window's Pair a box, Away from home's Unpair
  boxq: ['src/components/boxes/boxes-pair.js'],
  // a map of one folder (photos-3): opened from a folder in Photos' Folders, with words of its own
  phfmap: ['src/components/photos-app/folder-map-words.js'],
  // music keys, the library's folders and one's own Music folder (music-6)
  musmore: ['src/components/music-more.js'],
  // the old versions updates kept, as a line under their app in Installed (ui-kept-copies): words of their own
  appkept: ['src/components/apps-kept.js'],
  // shared household playlists (music-7)
  musplist: ['src/components/music-share.js'],
  // the video player's picture subtitle files and the browser's own cast pickers (video-1): loaded only when used
  vidpick: ['src/components/player/picture-subs.js', 'src/components/player/cast-pickers.js'],
  // the import from Navidrome and each person's online extras (music-8)
  musext: ['src/components/music-extras.js'],
  // an update held back by running light machines, in Settings › Updates (fixes-22a): loaded only when one is
  updheld: ['src/components/management/update-held.js'],
  // locked notebooks in Notes (later-notes): the passphrase forms, the warning, the lock's buttons
  ntlock: ['src/components/notes-app/notes-lock.js'],
  // opening a backup without Kiboto (later-backup-guide): the steps per computer and the recovery sheet
  bkguide: ['src/components/backup-guide.js'],
  // Photos' Play on TV button, a stacked burst's tile and the Bursts and rules card (photos-10): words of their own
  phlater: ['src/components/photos-app/later-words.js'],
  // a slideshow on a TV: the question and the bar (photos-10), loaded when used or while one runs
  phcast: ['src/components/photos-app/cast-slides.js'],
  // a burst's sheet (photos-10): opened from a stacked tile
  phburst: ['src/components/photos-app/bursts.js'],
  // photo rules (photos-10): Photo settings' Bursts and rules card
  phrules: ['src/components/photos-app/rules.js'],
  // what each place in Add a desktop shortcut is for (later-shortcuts): loaded when the dialog first opens
  dskdesc: ['src/components/desktop-shortcut-words.js'],
  // the full-screen page while Kiboto restarts or turns off: its words must be here before Kiboto goes away
  restartpage: ['src/components/restart-page.js'],
  // Updates' card "Restart to finish" and the setting that does it at 03:00 (osnight-1): words of their own
  nightrs: ['src/components/night-restart.js'],
  nightrw: ['src/components/night-restart-why.js'], // the reasons on it
  // first-run setup wizard (loaded on demand from setup-wizard-gate.js)
  setup: ['src/components/setup-wizard.js', 'src/components/setup-network-name.js', 'src/windows/setup-wizard.html'],
  // management / settings cards and dialogs shared across windows or loaded lazily
  mgmtha: ['src/components/management/ha-card.js'],
  bootenv: ['src/components/management/boot-copies.js'],
  svclog: ['src/components/management/services-page.js', 'src/components/management/services-log.js'],
  sysdisk: ['src/components/management/system-disk.js'],
  diskops: ['src/components/management/system-disk-actions.js'],
  kibset: ['src/components/kib-settings.js'],
  desksync: ['src/components/desktop-sync.js'],
  mediapool: ['src/components/media-pools.js'],
  poolenc: ['src/components/pool-encryption.js'],
  appacc: ['src/components/app-access.js'],
  dmgfiles: ['src/components/damaged-files.js'],
  phimp: ['src/components/photo-import.js'],
  wallpane: ['src/components/wallpaper-pane.js'],
  remacc: ['src/components/remote-access.js'],
  users: ['src/components/users.js'],
  fprev: ['src/components/file-preview-modal.js'],
  chassis: ['src/components/chassis-visualizer.js'],
  mgmtai: ['src/components/management/ai.js'],
  mgmtnet: ['src/components/management/network.js'],
  mgmtsys: ['src/components/management/system.js'],
  mgmtover: ['src/components/management/overview.js'],
  settingsm: ['src/components/settings.js'],
  snapbr: ['src/components/snapshot-browser.js'],
  cattrust: ['src/components/catalog-trust.js'],
  myact: ['src/components/my-activity.js'],
};

/** Words of one dialog the shell opens, loaded when it opens: the confirmations the server asks for
 *  (main.js waits for them before it shows one). Only keys with the prefix that only these modules use. */
export const TOPICS = {
  confirm: { prefix: 'confirm.', files: ['src/confirm-text.js'] },
  splash: { prefix: 'lcs.', files: ['src/components/lcd-splash-card.js'] },
};

/** Keys the server sends that one module shows (t(r.text_key, r.text)): they count as written out there.
 *  The server words each in the reader's language beside the key, so a page without them still reads right. */
export const SERVER_KEY_HOMES = {
  'dh.tr.': 'src/components/drive-health-summary.js', // a drive's trends (backend/drive_trends.py)
  'dh.tl.': 'src/components/drive-health-summary.js', // a drive's timeline (backend/drive_timeline.py)
};

// the pages and the script each loads
const PAGES = ['index.html', 'console-share/index.html', 'watch/index.html', 'port-test/index.html'];
const SETTINGS_INDEX = 'virtual:settings-index';
const SHARED = '*';

function readSources(rootDir) {
  const front = path.join(rootDir, 'frontend');
  const files = {};
  const walk = (dir) => {
    for (const ent of fs.readdirSync(dir, { withFileTypes: true })) {
      const p = path.join(dir, ent.name);
      if (ent.isDirectory()) {
        if (!['__tests__', 'locales', 'types'].includes(ent.name)) walk(p);
      } else if (/\.(js|html)$/.test(ent.name)) files[path.relative(front, p).split(path.sep).join('/')] = p;
    }
  };
  walk(path.join(front, 'src'));
  for (const page of PAGES) files[page] = path.join(front, page);
  const text = {};
  for (const [rel, p] of Object.entries(files)) text[rel] = fs.readFileSync(p, 'utf8');
  return text;
}

function resolveImport(text, from, spec) {
  if (spec.startsWith('virtual:mgmt-')) return 'src/windows/management-window.html';
  if (spec === SETTINGS_INDEX) return SETTINGS_INDEX;
  if (!spec.startsWith('.') && !spec.startsWith('/')) return null; // a package, or a part made at build time
  const bare = spec.replace(/\?.*$/, '');
  if (!/\.(js|html)$/.test(bare)) return null; // a stylesheet
  const rel = bare.startsWith('/') ? bare.slice(1) : path.posix.join(path.posix.dirname(from), bare);
  // the words themselves are not modules that write keys out
  if (!rel.startsWith('src/') || rel.startsWith('src/locales/')) return null; // and third-party code kept as released (frontend/vendor)
  if (text[rel] === undefined) throw new Error(`${from}: cannot find ${spec}`);
  return rel;
}

/** The trailing key-shaped piece of a text a key is built from ('dh.f.' of `dh.f.${key}.title`). */
function fragmentOf(s) {
  const m = /[A-Za-z][\w.-]*$/.exec(s || '');
  return m && m[0].includes('.') ? m[0] : '';
}

/** A key built from a known start and end ('dh.f.' … '.title'), as [start, end]; '' when it is not one. */
function builtKey(before, after = '') {
  const start = fragmentOf(before);
  return start ? [start, (/^[\w.-]*/.exec(after) || [''])[0]] : '';
}

/** Imports, key-building fragments and t() calls that run when the module loads, of one module. */
function readModule(rel, src) {
  const out = { stat: [], dyn: [], frags: [], topLevelT: [], awaits: [] };
  const ast = acorn.parse(src, { ecmaVersion: 'latest', sourceType: 'module', locations: true });
  for (const node of ast.body) {
    const call =
      node.type === 'ExpressionStatement' && node.expression.type === 'AwaitExpression'
        ? node.expression.argument
        : null;
    if (call && call.type === 'CallExpression' && call.callee.type === 'Identifier' && call.callee.name === 'loadTexts')
      out.awaits.push(call.arguments[0] && call.arguments[0].type === 'Literal' ? String(call.arguments[0].value) : '');
  }
  const visit = (n, inFunction) => {
    if (!n || typeof n.type !== 'string') return;
    if (n.source && n.source.type === 'Literal' && /^(Import|Export(All|Named))Declaration$/.test(n.type))
      out.stat.push(n.source.value);
    else if (n.type === 'ImportExpression' && n.source.type === 'Literal') out.dyn.push(n.source.value);
    else if (n.type === 'TemplateLiteral') {
      n.quasis.forEach(
        // the end is known only after the last ${…}: `dh.f.${key}.${part}` ends in anything
        (q, i) =>
          i < n.expressions.length &&
          out.frags.push(builtKey(q.value.cooked, i + 1 === n.expressions.length ? n.quasis[i + 1].value.cooked : ''))
      );
    } else if (n.type === 'BinaryExpression' && n.operator === '+' && n.left.type === 'Literal')
      out.frags.push(builtKey(String(n.left.value)));
    else if (!inFunction && n.type === 'CallExpression' && n.callee.type === 'Identifier' && n.callee.name === 't')
      out.topLevelT.push(`${rel}:${n.loc.start.line}`);
    const fn = inFunction || /Function/.test(n.type) || n.type === 'ClassBody';
    for (const key of Object.keys(n)) {
      const v = n[key];
      if (Array.isArray(v)) v.forEach((c) => visit(c, fn));
      else if (v && typeof v.type === 'string') visit(v, fn);
    }
  };
  visit(ast, false);
  out.frags = out.frags.filter(Boolean);
  return out;
}

// A module's reading depends only on its path and text, so each is kept by their hash: in this process, and in
// node_modules/.cache for the next one. Parsing the whole tree takes ~0.5 s on an idle machine and over 10 s on a
// busy one (the i18n tests ran out of time); an unchanged module is parsed once. The readers' own code is in the
// stamp, so a change to them reads everything again.
const READER = crypto
  .createHash('sha1')
  .update(`${acorn.version}\0${readModule}\0${builtKey}\0${fragmentOf}`)
  .digest('hex');
const readings = new Map();
let readingsFrom = '';

function loadReadings(rootDir) {
  const file = path.join(rootDir, 'node_modules', '.cache', 'kiboto-locale-parts.json');
  if (readingsFrom === file) return file;
  readingsFrom = file;
  try {
    const kept = JSON.parse(fs.readFileSync(file, 'utf8'));
    if (kept.reader === READER) for (const [id, r] of Object.entries(kept.readings)) readings.set(id, r);
  } catch {
    // none kept yet, or unreadable: every module is read
  }
  return file;
}

/** Keeps the readings of one tree (not every tree ever seen); written whole and renamed, so a reader never
 *  sees half a file. A cache that can't be written only costs time. */
function saveReadings(file, used) {
  try {
    fs.mkdirSync(path.dirname(file), { recursive: true });
    const tmp = `${file}.${process.pid}.tmp`;
    fs.writeFileSync(tmp, JSON.stringify({ reader: READER, readings: used }));
    fs.renameSync(tmp, file);
  } catch {
    // read-only or full: the next run parses again
  }
}

/**
 * The module graph and who owns each module.
 * @returns {{ text: Record<string,string>, mods: Record<string, any>, ownerOf: (rel: string) => string,
 *   shell: Set<string>, problems: string[] }}
 */
export function moduleOwners(rootDir = process.cwd(), text = readSources(rootDir)) {
  text[SETTINGS_INDEX] = JSON.stringify(extractSettingsIndex(text['src/windows/management-window.html']));
  const mods = {};
  const file = loadReadings(rootDir);
  const used = {};
  let parsed = 0;
  for (const [rel, src] of Object.entries(text)) {
    const m = { stat: [], dyn: [], frags: [], topLevelT: [], awaits: [] };
    if (rel.endsWith('.js')) {
      const id = crypto.createHash('sha1').update(`${rel}\0${src}`).digest('hex');
      let r = readings.get(id);
      if (!r) {
        r = readModule(rel, src);
        readings.set(id, r);
        parsed++;
      }
      used[id] = r;
      // stat and dyn are mapped to new lists below; the kept reading is never changed
      Object.assign(m, r);
    } else if (rel.endsWith('.html'))
      for (const s of src.matchAll(/<script\b[^>]*\bsrc="([^"]+\.js)"/g)) m.stat.push(s[1]);
    m.stat = m.stat.map((s) => resolveImport(text, rel, s)).filter(Boolean);
    m.dyn = m.dyn.map((s) => resolveImport(text, rel, s)).filter(Boolean);
    mods[rel] = m;
  }
  if (parsed) saveReadings(file, used);
  mods['src/components/settings-search/settings-index.js']?.stat.push(SETTINGS_INDEX);
  const rootOf = {};
  for (const [part, roots] of Object.entries(PARTS)) for (const r of roots) rootOf[r] = part;
  const reach = (starts, part) => {
    const seen = new Set();
    const todo = [...starts];
    while (todo.length) {
      const f = todo.pop();
      if (seen.has(f)) continue;
      seen.add(f);
      for (const n of [...mods[f].stat, ...mods[f].dyn]) if (!rootOf[n] || rootOf[n] === part) todo.push(n);
    }
    return seen;
  };
  const shell = reach(PAGES, null);
  /** @type {Record<string, Set<string>>} */
  const owners = {};
  for (const f of shell) owners[f] = new Set([SHARED]);
  for (const [part, roots] of Object.entries(PARTS))
    for (const f of reach(roots, part)) (owners[f] ||= new Set()).add(part);
  const ownerOf = (rel) => (owners[rel] && owners[rel].size === 1 ? [...owners[rel]][0] : SHARED);

  const problems = [];
  for (const [part, roots] of Object.entries(PARTS))
    for (const r of roots) {
      if (!mods[r]) problems.push(`${r}: the first module of ${part} is missing`);
      else if (r.endsWith('.js') && !mods[r].awaits.includes(part))
        problems.push(`${r}: does not wait for its words at its top (await loadTexts('${part}'))`);
    }
  // a module the first load runs must never wait for a window's words
  for (const f of shell)
    for (const n of mods[f].stat) if (rootOf[n]) problems.push(`${f}: imports ${n} without import()`);
  for (const m of Object.values(mods))
    for (const at of m.topLevelT) problems.push(`${at}: t() runs before any words are in`);
  return { text, mods, ownerOf, shell, problems };
}

/** The key-shaped texts of the server's code and data (backend, without its copies of the words): the names it
 *  writes out ('jobs.t.scrub', "outside.send_title") and the starts of the keys it builds (f"dh.tr.{key}",
 *  "jobs.t." + kind). A key the server names may reach a page by its key (t(r.text_key, r.text)). */
function serverNames(rootDir) {
  const names = new Set();
  const starts = [];
  const walk = (dir) => {
    for (const ent of fs.readdirSync(dir, { withFileTypes: true })) {
      const p = path.join(dir, ent.name);
      if (ent.isDirectory()) {
        if (!['locales', '__pycache__'].includes(ent.name)) walk(p);
      } else if (/\.(py|json)$/.test(ent.name)) {
        const src = fs.readFileSync(p, 'utf8');
        for (const m of src.matchAll(/(['"])([A-Za-z][\w.-]*)(?=\1)/g)) names.add(m[2]);
        for (const m of src.matchAll(/(['"])([A-Za-z][\w-]*\.[\w.-]*)(?=\{|\1\s*[+%])/g)) starts.push(m[2]);
      }
    }
  };
  walk(path.join(rootDir, 'backend'));
  return { names, starts: [...new Set(starts)] };
}

let _cache = null;

/** Where each key of en.js goes: a part's name, or '*' for the shell's words. */
export async function assignKeys(rootDir = process.cwd()) {
  const front = path.join(rootDir, 'frontend');
  const enPath = path.join(front, 'src/locales/en.js');
  const sources = readSources(rootDir);
  const hash = crypto.createHash('sha1').update(fs.readFileSync(enPath));
  for (const [rel, src] of Object.entries(sources)) hash.update(`\0${rel}\0${src}`);
  const stamp = `${rootDir}\n${hash.digest('hex')}`;
  if (_cache && _cache.stamp === stamp) return _cache.result;
  const { text, mods, ownerOf, problems } = moduleOwners(rootDir, sources);
  const { default: en } = await import(pathToFileURL(enPath).href);
  /** @type {Record<string, Set<string>>} */
  const seen = {};
  const add = (k, who) => (seen[k] ||= new Set()).add(who);
  const topicOf = (rel, k) => {
    for (const [name, topic] of Object.entries(TOPICS))
      if (k.startsWith(topic.prefix) && topic.files.includes(rel)) return name;
    return ownerOf(rel);
  };
  const frags = [];
  for (const [rel, src] of Object.entries(text)) {
    for (const m of src.matchAll(/(['"`])([\w.-]+)(?=\1)/g)) if (en[m[2]] !== undefined) add(m[2], topicOf(rel, m[2]));
    for (const f of mods[rel].frags) frags.push([f, rel]);
  }
  for (const [prefix, rel] of Object.entries(SERVER_KEY_HOMES)) frags.push([[prefix, ''], rel]);
  const keys = Object.keys(en);
  /** @type {Record<string, string[]>} */
  const byHead = {};
  for (const k of keys) (byHead[k.split('.')[0]] ||= []).push(k);
  for (const [[start, end], rel] of frags)
    for (const k of byHead[start.split('.')[0]] || [])
      if (k.startsWith(start) && k.endsWith(end) && k.length > start.length + end.length) add(k, topicOf(rel, k));
  // keys nothing names: no module of the page writes them out or builds them, and the server does not either
  const server = serverNames(rootDir);
  const named = new Set(Object.keys(seen));
  for (const k of keys) if (server.names.has(k)) named.add(k);
  for (const start of server.starts)
    for (const k of byHead[start.split('.')[0]] || []) if (k.startsWith(start)) named.add(k);
  const nameless = new Set(keys.filter((k) => !named.has(k)));
  /** @type {Record<string, string>} */
  const assign = {};
  for (const k of keys) {
    const who = seen[k] ? [...seen[k]] : [];
    assign[k] = who.length === 1 ? who[0] : SHARED;
  }
  const result = { assign, seen, nameless, problems };
  _cache = { stamp, result };
  return result;
}
