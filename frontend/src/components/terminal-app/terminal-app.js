/**
 * Built-in multi-tab admin Terminal app (Wave 1 + Terminal Upgrades).
 * Supports host PTY shells (Kiboto OS + opt-in Companion, gated by admin password elevation)
 * and Docker container shells (allowlisted shell + optional user), scrollback search,
 * per-user saved command snippets (Insert vs Run), multi-line paste confirmation guard,
 * transcript (.log) export, smart selection copy & copy-on-select, persisted preferences,
 * touch special-key bar, background tab activity/bell indicators, and inline tab rename.
 * Loaded lazily on first open (0 B first-load budget).
 */
import { ApiError, api } from '../../api.js';
import { isSwrSame, readSwr, writeSwr } from '../../app-swr.js';
import { KibotoEventBus } from '../../event-bus.js';
import { html, raw } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { addLateIcons } from '../../icons/late-icons.js';
import { watchSideScroll } from '../../side-scroll.js';
import { showToast } from '../../toast.js';
import { copyText } from '../../utils.js';
import { applyWindowSnap, bringToFront, makeDraggable, restoreWindowSnap } from '../dock.js';
import { setStateHooks, peekPendingAppState, applyPendingAppState } from '../dock/app-state-registry.js';
import { canOpen, currentUser } from '../../route-access.js';
import { askElevationPassword, needsPassword } from '../elevation-password.js';
import { createTerminalView, stripAnsi } from '../terminal-view.js';
import * as sess from './term-sessions.js';
import * as panes from './term-panes.js';
import '../../styles/terminal-lazy.css';
import { attachMobileOverflowBar } from '../../ui/mobile-primitives.js';
import { openMobileSheet } from '../../mobile-sheet.js';
import { uiField } from '../../ui/primitives.js';

await loadTexts('terminal');
addLateIcons();

export const WIN_ID = 'terminal-window';
export const DOCK_ID = 'terminal';
export const ICON = '#i-terminal';

const MIN_FONT = 10;
const MAX_FONT = 20;
const IDLE_PRESETS = [300, 900, 1800, 3600];
const ALLOWED_SHELLS = ['/bin/sh', '/bin/bash', '/bin/ash', '/bin/zsh'];
const CONTAINER_USER_RE = /^(?=.{1,64}$)[a-zA-Z0-9_.][a-zA-Z0-9_.-]*(?::[a-zA-Z0-9_.][a-zA-Z0-9_.-]*)?$/;
const PREFS_KEY = 'kb_terminal_prefs_v1';
const VALID_CURSORS = new Set(['block', 'bar', 'underline']);
const VALID_THEMES = new Set(['dark-console', 'match-app']);
const VALID_TOUCH_MODES = new Set(['auto', 'on', 'off']);
const VALID_SCOPES = new Set(['both', 'host', 'container']);

/** Curated read-only diagnostic commands shown in the Snippets drawer (insert-only, never auto-run). */
export const SAFE_DIAGNOSTIC_SNIPPETS = Object.freeze([
  { id: 'safe-zpool', title: () => t('term.safe_zpool', 'ZFS pool status'), cmd: 'zpool status -x' },
  { id: 'safe-df', title: () => t('term.safe_df', 'Disk space usage'), cmd: 'df -h' },
  {
    id: 'safe-docker',
    title: () => t('term.safe_docker', 'Running containers'),
    cmd: 'docker ps --format "table {{.Names}}\t{{.Status}}"',
  },
  { id: 'safe-ss', title: () => t('term.safe_ss', 'Listening sockets'), cmd: 'ss -tulpn' },
  { id: 'safe-uptime', title: () => t('term.safe_uptime', 'System uptime & load'), cmd: 'uptime' },
]);

const MAX_TAB_LABEL_LEN = 32;
const COPY_SELECT_DEBOUNCE_MS = 160;
const OSC_RE = /\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)/g;
const REVOKE_URL_DELAY_MS = 1000;

const DEFAULT_PREFS = {
  fontSize: 13,
  cursorStyle: 'block',
  themeMode: 'dark-console',
  copyOnSelect: false,
  confirmMultiLinePaste: true,
  touchBar: 'auto',
};

const QUICK_CHECK_LABEL_KEYS = {
  uptime: () => t('term.qc_uptime', 'Uptime & load'),
  disk: () => t('term.qc_disk', 'Disk space'),
  memory: () => t('term.qc_memory', 'Memory usage'),
  network: () => t('term.qc_network', 'Network addresses'),
  top_cpu: () => t('term.qc_top_cpu', 'Top CPU processes'),
  zpool: () => t('term.qc_zpool', 'ZFS pool status'),
  uname: () => t('term.qc_uname', 'Kernel & OS'),
  docker_ps: () => t('term.qc_docker_ps', 'Running containers'),
};

const QUICK_CHECK_DESC_KEYS = {
  uptime: () => t('term.qc_desc_uptime', 'Shows how long the machine has been running and current load.'),
  disk: () => t('term.qc_desc_disk', 'Shows free and used space on each mounted volume.'),
  memory: () => t('term.qc_desc_memory', 'Shows available and used memory and swap.'),
  network: () => t('term.qc_desc_network', 'Lists active network interfaces and IP addresses.'),
  top_cpu: () => t('term.qc_desc_top_cpu', 'Lists processes using the most CPU time right now.'),
  zpool: () => t('term.qc_desc_zpool', 'Checks health and status of ZFS storage pools.'),
  uname: () => t('term.qc_desc_uname', 'Shows Linux kernel and operating system version.'),
  docker_ps: () => t('term.qc_desc_docker_ps', 'Lists running containers and how long each has been up.'),
};

const QUICK_CHECK_GROUP_MAP = {
  uptime: 'system',
  uname: 'system',
  top_cpu: 'system',
  memory: 'system',
  disk: 'storage',
  zpool: 'storage',
  network: 'network',
  docker_ps: 'docker',
};

const QUICK_GROUPS = [
  { id: 'system', label: () => t('term.qc_group_system', 'System') },
  { id: 'storage', label: () => t('term.qc_group_storage', 'Storage') },
  { id: 'network', label: () => t('term.qc_group_network', 'Network') },
  { id: 'docker', label: () => t('term.qc_group_docker', 'Docker') },
];

const TOUCH_KEYS = [
  { id: 'esc', label: () => t('term.key_esc', 'Esc'), title: () => t('term.key_esc', 'Esc'), seq: '\x1b' },
  { id: 'tab', label: () => t('term.key_tab', 'Tab'), title: () => t('term.key_tab', 'Tab'), seq: '\t' },
  {
    id: 'ctrl',
    label: () => t('term.key_ctrl', 'Ctrl'),
    title: () => t('term.key_ctrl_tip', 'Sticky Ctrl modifier'),
    stickyCtrl: true,
  },
  {
    id: 'ctrl-c',
    label: () => t('term.key_ctrl_c', 'Ctrl+C'),
    title: () => t('term.key_ctrl_c', 'Ctrl+C'),
    seq: '\x03',
  },
  {
    id: 'ctrl-d',
    label: () => t('term.key_ctrl_d', 'Ctrl+D'),
    title: () => t('term.key_ctrl_d', 'Ctrl+D'),
    seq: '\x04',
  },
  {
    id: 'ctrl-l',
    label: () => t('term.key_ctrl_l', 'Ctrl+L'),
    title: () => t('term.key_ctrl_l', 'Ctrl+L'),
    seq: '\x0c',
  },
  {
    id: 'ctrl-r',
    label: () => t('term.key_ctrl_r', 'Ctrl+R'),
    title: () => t('term.key_ctrl_r_tip', 'Reverse history search (Ctrl+R)'),
    seq: '\x12',
  },
  {
    id: 'enter',
    label: () => t('term.key_enter', 'Enter'),
    title: () => t('term.key_enter', 'Enter'),
    seq: '\r',
  },
  {
    id: 'paste',
    label: () => t('term.key_paste', 'Paste'),
    title: () => t('term.key_paste_tip', 'Paste from clipboard'),
    action: 'paste',
  },
  { id: 'up', label: () => '↑', title: () => t('term.key_up', 'Arrow up'), seq: '\x1b[A' },
  { id: 'down', label: () => '↓', title: () => t('term.key_down', 'Arrow down'), seq: '\x1b[B' },
  { id: 'left', label: () => '←', title: () => t('term.key_left', 'Arrow left'), seq: '\x1b[D' },
  { id: 'right', label: () => '→', title: () => t('term.key_right', 'Arrow right'), seq: '\x1b[C' },
  { id: 'pipe', label: () => '|', title: () => t('term.key_pipe', 'Pipe'), seq: '|' },
  { id: 'slash', label: () => '/', title: () => t('term.key_slash', 'Slash'), seq: '/' },
  { id: 'tilde', label: () => '~', title: () => t('term.key_tilde', 'Tilde'), seq: '~' },
];

/**
 * @typedef {{
 *   id: string,
 *   kind: 'host' | 'container' | 'light',
 *   label: string,
 *   containerId: string,
 *   shell: string,
 *   user: string,
 *   status: 'connecting' | 'open' | 'closed',
 *   hasConnectedBefore: boolean,
 *   needsAuth: boolean,
 *   hasActivity: boolean,
 *   hasBell: boolean,
 *   cols: number,
 *   rows: number,
 *   connectSeq: number,
 *   ws: WebSocket | null,
 *   view: any,
 *   paneEl: HTMLElement | null,
 *   boxEl?: HTMLElement | null,
 *   groupId?: string,
 *   keep?: boolean,
 *   sid?: string,
 *   resume?: string,
 *   ended?: string,
 *   idleClosed?: boolean,
 *   autoTries?: number,
 *   gotSession?: boolean,
 *   viewers?: number,
 *   fitFont?: number,
 *   baseCols?: number,
 *   restored?: boolean,
 *   cwd?: string,
 * }} TermTab
 */

/**
 * @typedef {{
 *   id: string,
 *   title: string,
 *   cmd: string,
 *   scope: string,
 * }} TermSnippet
 */

const dm = () => /** @type {any} */ (window).DockManager;
const appTitle = () => t('term.title', 'Terminal');

function loadPrefs() {
  const out = { ...DEFAULT_PREFS };
  try {
    const rawStr = globalThis.localStorage?.getItem(PREFS_KEY);
    if (!rawStr) return out;
    const parsed = JSON.parse(rawStr);
    if (!parsed || typeof parsed !== 'object') return out;
    const fs = Number(parsed.fontSize);
    if (Number.isFinite(fs)) out.fontSize = Math.max(MIN_FONT, Math.min(MAX_FONT, Math.round(fs)));
    if (VALID_CURSORS.has(parsed.cursorStyle)) out.cursorStyle = parsed.cursorStyle;
    if (VALID_THEMES.has(parsed.themeMode)) out.themeMode = parsed.themeMode;
    if (typeof parsed.copyOnSelect === 'boolean') out.copyOnSelect = parsed.copyOnSelect;
    if (typeof parsed.confirmMultiLinePaste === 'boolean') out.confirmMultiLinePaste = parsed.confirmMultiLinePaste;
    if (VALID_TOUCH_MODES.has(parsed.touchBar)) out.touchBar = parsed.touchBar;
  } catch {
    // ignore invalid or unavailable localStorage
  }
  return out;
}

function savePrefs(prefs) {
  try {
    globalThis.localStorage?.setItem(PREFS_KEY, JSON.stringify(prefs));
  } catch {
    // ignore storage quota or privacy errors
  }
}

function normalizeNewlines(text) {
  return String(text || '')
    .replace(/\r\n/g, '\n')
    .replace(/\r/g, '\n');
}

function isMultiLineText(text) {
  const norm = normalizeNewlines(text);
  return norm.replace(/\n+$/, '').includes('\n');
}

function multiLineCount(text) {
  const trimmed = normalizeNewlines(text).replace(/\n+$/, '');
  return trimmed ? trimmed.split('\n').length : 0;
}

function toSingleLine(text) {
  return normalizeNewlines(text)
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)
    .join(' ');
}

function toCtrlChar(ch) {
  if (!ch || ch.length !== 1) return null;
  const code = ch.toUpperCase().charCodeAt(0);
  if (code >= 64 && code <= 95) return String.fromCharCode(code - 64);
  return null;
}

function chunkHasBell(data) {
  let text;
  if (typeof data === 'string') {
    text = data;
  } else if (data instanceof ArrayBuffer) {
    text = new TextDecoder('utf-8', { fatal: false }).decode(new Uint8Array(data));
  } else if (data instanceof Uint8Array) {
    text = new TextDecoder('utf-8', { fatal: false }).decode(data);
  } else {
    return false;
  }
  if (!text.includes('\x07')) return false;
  return text.replace(OSC_RE, '').includes('\x07');
}

/** @type {TermTab[]} */
let _tabs = [];
let _activeId = '';
let _nextSeq = 1;
let _prefs = loadPrefs();
let _shellChoice = '/bin/sh';
let _userChoice = '';
let _launcherOpen = false;
let _settingsOpen = false;
let _quickOpen = false;
let _drawerTab = 'quick'; // 'quick' | 'snippets'
let _phoneView = 'main';
let _hostNeedsAuth = false;
let _errorMsg = '';
/** @type {any} */
let _targets = null;
let _targetsSeq = 0;
let _sessionsSeq = 0;
let _lastPanelKey = '';
let _lastEmptyKey = '';
let _lastSidebarKey = '';
/** @type {(() => void) | null} */
let _stopTabScroll = null;
/** @type {ReturnType<typeof attachMobileOverflowBar> | null} */
let _overflowBar = null;
/** @type {(() => void) | null} */
let _stopTouchScroll = null;
/** @type {MutationObserver | null} */
let _themeObserver = null;
/** @type {ReturnType<typeof setTimeout> | null} */
let _copySelectTimer = null;
let _lastCopiedSelection = '';
/** @type {Map<ReturnType<typeof setTimeout>, string>} */
const _revokeTimers = new Map();
/** @type {CanvasRenderingContext2D | null} */
let _colorCanvasCtx = null;

// Search state
let _searchOpen = false;
let _searchQuery = '';
let _searchCaseSensitive = false;
/** @type {Array<{ line: number, col: number, length: number }>} */
let _searchMatches = [];
let _searchIndex = -1;
/** @type {ReturnType<typeof setTimeout> | null} */
let _searchDebounce = null;
const SEARCH_DEBOUNCE_MS = 100;

// Snippets state
/** @type {TermSnippet[]} */
let _snippets = [];
let _snippetsLoaded = false;
let _snippetScopeFilter = 'all';
let _snippetFormOpen = false;
let _snippetEditingId = '';
let _snippetDraftTitle = '';
let _snippetDraftCmd = '';
let _snippetDraftScope = 'both';
let _snippetFormError = '';

// Paste guard state
/** @type {{ tabId: string, text: string, appendReturn: boolean } | null} */
let _pendingPaste = null;

// Sticky Ctrl modifier state
let _stickyCtrl = false;

// Tab inline rename state
let _renamingTabId = '';

// Sessions that keep running after their tab closes (term-sessions.js)
let _sessionsOpen = false;
/** @type {{ sessions: any[], ended: any[], others: any[], loading: boolean, error: string }} */
let _sessionsState = { sessions: [], ended: [], others: [], loading: false, error: '' };
let _lastSessionsKey = '';
let _sessionsRenaming = '';
let _othersOpen = false;
/** @type {(() => void) | null} */
let _sheetUndo = null;
const SID_RE = /^[A-Za-z0-9_-]{1,64}$/;

// ---- Split panes (later-terminal): a tab of the strip holds up to four panes, each its own session ----
/** Each tab of the strip, in order: its panes' layout and the pane with the focus. @type {Map<string, {tree: any, focus: string}>} */
let _groups = new Map();
/** New panes still choosing what to open: their tab, and the target of the pane they were split from. */
const _pickers = new Map();
let _splitMenuOpen = false;
let _lastDividerKey = '';
let _lastSwitchKey = '';
let _lastNarrow = '';
/** @type {ResizeObserver | null} */
let _sizeObserver = null;
let _drag = null;

// Sidebar search & Fuzzy Jump Palette (Ctrl/Cmd+K)
let _sidebarFilter = '';
let _paletteOpen = false;
let _paletteQuery = '';
let _paletteIdx = 0;

function activeUserIdentity(user = currentUser?.()) {
  if (!user) return '';
  if (user.id !== undefined && user.id !== null && String(user.id).trim() !== '') return `id:${String(user.id).trim()}`;
  return user.username ? `name:${String(user.username).trim()}` : '';
}

let _activeUserKey = activeUserIdentity();

KibotoEventBus.on?.('auth:logout', () => {
  _activeUserKey = '';
  _targets = null;
  closeTerminalApp();
});

KibotoEventBus.on?.('session:user', (user) => {
  const next = activeUserIdentity(user);
  if (_activeUserKey && next !== _activeUserKey) {
    _targets = null;
    closeTerminalApp();
  }
  _activeUserKey = next;
});

function isPhone() {
  return document.body.classList.contains('mobile-mode') || document.body.classList.contains('phone-shell');
}

/** The window has its narrow layout, one column without the targets beside it (the widths in terminal-lazy.css). */
function isNarrow() {
  const width = document.getElementById(WIN_ID)?.clientWidth || 0;
  return window.innerWidth <= 768 || (width > 0 && width <= 720);
}

/** A split tab shows one pane at a time, chosen with the buttons above it: always on a phone, and in a narrow
 *  window when panes would sit side by side. Panes only above each other still have the window's whole width. */
function onePaneAtATime(group) {
  return isPhone() || (isNarrow() && panes.hasSideBySide(group?.tree));
}

/** The window became narrow or wide again, or the page a phone's: the panes and the toolbar follow. */
function syncNarrow() {
  if (!document.getElementById(WIN_ID)?.clientWidth) return; // minimized: nothing to see
  const now = `${isPhone()}|${isNarrow()}`;
  if (now === _lastNarrow) return;
  _lastNarrow = now;
  renderToolbar();
  renderSessions();
  applyPaneLayout();
  refitActivePanes();
}

/** The strip tab a pane (a session or a new pane) is in. */
function groupOfLeaf(id) {
  const tab = _tabs.find((x) => x.id === id);
  return tab ? tab.groupId || '' : _pickers.get(id)?.gid || '';
}

function activeGroupId() {
  return groupOfLeaf(_activeId);
}

/** @param {string} gid */
function groupLeaves(gid) {
  return panes.leafIds(_groups.get(gid)?.tree || null);
}

/** The session a strip tab is named after: the pane with the focus, else its first session. */
function groupTab(gid) {
  const g = _groups.get(gid);
  if (!g) return null;
  return _tabs.find((x) => x.id === g.focus) || _tabs.find((x) => x.groupId === gid) || null;
}

/** "host", "app:<id>" or "light:<name>": what a pane opened, to offer it first in a new pane beside it. */
function targetKey(tab) {
  if (!tab) return '';
  if (tab.kind === 'host') return 'host';
  return tab.kind === 'light' ? `light:${tab.containerId}` : `app:${tab.containerId}`;
}

function activeTab() {
  if (_pickers.has(_activeId)) return null; // a new pane still choosing: no session has the focus
  return _tabs.find((x) => x.id === _activeId) || _tabs[0] || null;
}

function getColorCanvasCtx() {
  if (_colorCanvasCtx) return _colorCanvasCtx;
  if (typeof document === 'undefined') return null;
  try {
    const canvas = document.createElement('canvas');
    canvas.width = 1;
    canvas.height = 1;
    _colorCanvasCtx = canvas.getContext('2d', { willReadFrequently: true });
  } catch {
    _colorCanvasCtx = null;
  }
  return _colorCanvasCtx;
}

function toHexByte(n) {
  return Math.max(0, Math.min(255, Math.round(n)))
    .toString(16)
    .padStart(2, '0');
}

function resolveOpaqueHex(rawColor, baseColor = '') {
  const val = String(rawColor || '').trim();
  if (!val) return '';
  if (/^#(?:[0-9a-f]{3}|[0-9a-f]{6})$/i.test(val)) return val;
  const ctx = getColorCanvasCtx();
  if (!ctx) return '';
  if (typeof CSS !== 'undefined' && typeof CSS.supports === 'function' && !CSS.supports('color', val)) {
    return '';
  }
  ctx.clearRect(0, 0, 1, 1);
  if (baseColor) {
    ctx.fillStyle = baseColor;
    ctx.fillRect(0, 0, 1, 1);
  }
  ctx.fillStyle = val;
  ctx.fillRect(0, 0, 1, 1);
  const data = ctx.getImageData(0, 0, 1, 1).data;
  if (data[3] === 0 && !baseColor) return '';
  return `#${toHexByte(data[0])}${toHexByte(data[1])}${toHexByte(data[2])}`;
}

function buildTerminalTheme() {
  if (_prefs.themeMode !== 'match-app') return {};
  const rootStyle = getComputedStyle(document.documentElement);
  const bodyStyle = document.body ? getComputedStyle(document.body) : rootStyle;
  const isLight = Boolean(document.body?.classList?.contains('theme-light'));
  const tok = (name) => bodyStyle.getPropertyValue(name).trim() || rootStyle.getPropertyValue(name).trim();

  const baseRaw = isLight
    ? tok('--role-n0') || tok('--kb-surface')
    : tok('--bg') || tok('--c-bg') || tok('--card') || tok('--kb-glass-tint');
  const baseHex = resolveOpaqueHex(baseRaw);
  const bgRaw = isLight ? tok('--role-n0') || tok('--kb-surface') : tok('--kb-surface') || baseRaw;
  const bg = resolveOpaqueHex(bgRaw, baseHex) || baseHex;
  const pick = (...names) => {
    for (const n of names) {
      const hex = resolveOpaqueHex(tok(n), bg);
      if (hex) return hex;
    }
    return '';
  };

  const fg = pick('--kb-text-strong', '--kb-text', '--fg', '--c-text');
  const soft = pick('--kb-text-soft', '--kb-text', '--kb-text-strong');
  const muted = pick('--kb-text-muted', '--c-muted');
  const accent = pick('--kb-text-accent', '--role-primary-strong', '--brand');
  const accentStrong = pick('--role-primary-strong', '--kb-text-accent', '--c-info-text', '--brand');
  const ok = pick('--kb-text-ok', '--c-success');
  const warn = pick('--kb-text-warn', '--c-accent');
  const crit = pick('--kb-text-crit');
  const ai = pick('--kb-text-ai', '--kb-text-accent', '--brand');
  const selBg = isLight
    ? pick('--role-primary-selected', '--role-primary-soft', '--role-n3')
    : pick('--accent-glow', '--c-neutral-soft', '--card-hi');

  /** @type {Record<string, string>} */
  const theme = {};
  if (bg) {
    theme.background = bg;
    theme.cursorAccent = bg;
  }
  if (fg) theme.foreground = fg;
  if (accent) theme.cursor = accent;
  if (selBg) theme.selectionBackground = selBg;

  if (isLight) {
    // Full high-contrast Light Mode ANSI palette so no xterm default light-on-light survives
    if (fg) {
      theme.black = fg;
      theme.brightWhite = fg;
    }
    if (soft || fg) theme.white = soft || fg;
    if (muted || soft) theme.brightBlack = muted || soft;
    if (crit) {
      theme.red = crit;
      theme.brightRed = crit;
    }
    if (ok) {
      theme.green = ok;
      theme.brightGreen = ok;
    }
    if (warn) {
      theme.yellow = warn;
      theme.brightYellow = warn;
    }
    if (accentStrong || accent) {
      theme.blue = accentStrong || accent;
      theme.brightBlue = accent || accentStrong;
      theme.cyan = accentStrong || accent;
      theme.brightCyan = accent || accentStrong;
    }
    if (ai || accent) {
      theme.magenta = ai || accent;
      theme.brightMagenta = ai || accent;
    }
  } else {
    if (crit) {
      theme.red = crit;
      theme.brightRed = crit;
    }
    if (ok) {
      theme.green = ok;
      theme.brightGreen = ok;
    }
    if (warn) {
      theme.yellow = warn;
      theme.brightYellow = warn;
    }
    if (accent) {
      theme.blue = accent;
      theme.brightBlue = accent;
      theme.cyan = accent;
      theme.brightCyan = accent;
    }
    if (ai) {
      theme.magenta = ai;
      theme.brightMagenta = ai;
    }
    if (muted) theme.brightBlack = muted;
    if (soft) theme.white = soft;
    if (fg) theme.brightWhite = fg;
  }
  return theme;
}

function applyThemeToTabs() {
  const win = document.getElementById(WIN_ID);
  if (win) win.dataset.tmTheme = _prefs.themeMode;
  const theme = buildTerminalTheme();
  for (const tab of _tabs) {
    tab.view?.setTheme?.(theme);
  }
}

function applyCursorToTabs() {
  for (const tab of _tabs) {
    tab.view?.setCursorStyle?.(_prefs.cursorStyle);
  }
}

function clearCopySelectTimer() {
  if (_copySelectTimer !== null) {
    clearTimeout(_copySelectTimer);
    _copySelectTimer = null;
  }
}

function detachSocket(tab) {
  const ws = tab.ws;
  if (!ws) return;
  tab.ws = null;
  try {
    ws.onopen = null;
    ws.onmessage = null;
    ws.onerror = null;
    ws.onclose = null;
    if (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING) {
      ws.close(1000);
    }
  } catch {
    // ignore socket teardown errors
  }
}

function hideWindow(win, how) {
  /** @type {any} */ (window).kibotoPhoneShell?.clearHeader?.(WIN_ID);
  win.classList.add('window-minimized');
  win.classList.remove('open');
  win.style.setProperty('display', 'none', 'important');
  const d = dm();
  if (!d) return;
  if (how === 'close') d.unregister?.(DOCK_ID);
  else d.minimize?.(DOCK_ID);
}

function disposeTab(tab) {
  tab.connectSeq += 1;
  detachSocket(tab);
  tab.view?.dispose?.();
  tab.view = null;
  tab.paneEl?.remove();
  tab.paneEl = null;
  tab.boxEl?.remove();
  tab.boxEl = null;
}

export function closeTerminalApp() {
  /** @type {any} */ (window).kibotoPhoneShell?.clearHeader?.(WIN_ID);
  const win = document.getElementById(WIN_ID);
  for (const tab of _tabs) disposeTab(tab);
  _tabs = [];
  _activeId = '';
  _groups = new Map();
  _pickers.clear();
  _splitMenuOpen = false;
  _lastDividerKey = '';
  _lastSwitchKey = '';
  _drag = null;
  _launcherOpen = false;
  _settingsOpen = false;
  _quickOpen = false;
  _drawerTab = 'quick';
  _phoneView = 'main';
  _hostNeedsAuth = false;
  _errorMsg = '';
  _lastPanelKey = '';
  _lastEmptyKey = '';
  _lastSidebarKey = '';
  _searchOpen = false;
  _searchQuery = '';
  _searchCaseSensitive = false;
  _searchMatches = [];
  _searchIndex = -1;
  _snippets = [];
  _snippetsLoaded = false;
  _snippetScopeFilter = 'all';
  _snippetFormOpen = false;
  _snippetEditingId = '';
  _snippetDraftTitle = '';
  _snippetDraftCmd = '';
  _snippetDraftScope = 'both';
  _snippetFormError = '';
  _pendingPaste = null;
  _stickyCtrl = false;
  _renamingTabId = '';
  _lastCopiedSelection = '';
  _userChoice = '';
  _sessionsOpen = false;
  _sessionsState = { sessions: [], ended: [], others: [], loading: false, error: '' };
  _lastSessionsKey = '';
  _sessionsRenaming = '';
  _othersOpen = false;
  _sidebarFilter = '';
  _paletteOpen = false;
  _paletteQuery = '';
  _paletteIdx = 0;
  _sheetUndo?.();
  _sheetUndo = null;
  clearCopySelectTimer();
  for (const [timerId, url] of _revokeTimers.entries()) {
    clearTimeout(timerId);
    try {
      URL.revokeObjectURL(url);
    } catch {
      // ignore revoke errors
    }
  }
  _revokeTimers.clear();
  _stopTabScroll?.();
  _stopTabScroll = null;
  _overflowBar?.destroy();
  _overflowBar = null;
  _stopTouchScroll?.();
  _stopTouchScroll = null;
  _themeObserver?.disconnect();
  _themeObserver = null;
  _sizeObserver?.disconnect();
  _sizeObserver = null;
  _lastNarrow = '';
  if (!win) return;
  hideWindow(win, 'close');
  win.remove();
}

function ensureWindow() {
  let win = document.getElementById(WIN_ID);
  if (win) return win;
  _prefs = loadPrefs();
  const ctl = (act, cls, key, words) =>
    html`<button type="button" class="win-btn ${cls}" data-tmw="${act}" title="${t(key, words)}" data-i18n-title="${key}" aria-label="${t(key, words)}" data-i18n-aria-label="${key}"></button>`;
  document.body.insertAdjacentHTML(
    'beforeend',
    html`<div id="${WIN_ID}" class="os-window terminal-window terminal-app-window" role="dialog" aria-labelledby="tm-win-title" data-phone-head="1" data-phone-view="main" data-tm-theme="${_prefs.themeMode}" data-touch-bar="${_prefs.touchBar}">
      <div class="os-window-header">
        <div class="os-window-title">
          <svg class="ic tm-ic" aria-hidden="true"><use href="${ICON}"/></svg>
          <span id="tm-win-title" data-i18n="term.title">${appTitle()}</span>
        </div>
        <div class="os-window-controls">
          ${ctl('min', 'min-btn', 'window.minimize', 'Minimize')}
          ${ctl('max', 'max-btn', 'ui.maximize', 'Maximize')}
          ${ctl('close', 'close-btn', 'diagnostics.close_btn', 'Close')}
        </div>
      </div>
      <div id="tm-palette-slot"></div>
      <div class="tm-shell" id="tm-shell">
        <aside class="tm-sidebar" id="tm-sidebar" aria-label="${t('term.targets_nav', 'Shell targets')}"></aside>
        <div class="tm-main-col" id="tm-main-col">
          <header class="tm-top-strip" id="tm-top-strip">
            <button type="button" class="tm-btn is-ghost tm-phone-back" data-tm-act="show-targets" aria-label="${t('term.back_targets', 'Targets')}">
              <span aria-hidden="true">‹</span>
              <span>${t('term.back_targets', 'Targets')}</span>
            </button>
            <div class="tm-tabs" id="tm-tabs" role="tablist" aria-label="${t('term.open_tabs', 'Open terminal sessions')}" data-side-scroll></div>
            <div class="tm-toolbar" id="tm-toolbar"></div>
          </header>
          <div id="tm-banner-slot"></div>
          <div id="tm-panel-slot"></div>
          <div id="tm-sessions-slot"></div>
          <div class="tm-workspace">
            <div class="tm-viewport-wrap">
              <div class="tm-viewport" id="tm-viewport">
                <div class="tm-search-bar" id="tm-search-bar" role="search" aria-label="${t('term.search_label', 'Search terminal output')}" hidden>
                  <input type="search" id="tm-search-input" class="tm-input tm-search-input" placeholder="${t('term.search_ph', 'Find in scrollback…')}" aria-label="${t('term.search_label', 'Search terminal output')}" />
                  <button type="button" class="tm-btn is-ghost tm-search-case" id="tm-search-case" data-tm-act="search-case" aria-pressed="false" title="${t('term.search_case', 'Match case')}">${t('term.search_case_short', 'Aa')}</button>
                  <span class="tm-search-count" id="tm-search-count" aria-live="polite"></span>
                  <button type="button" class="tm-btn is-ghost tm-search-nav" id="tm-search-prev" data-tm-act="search-prev" title="${t('term.search_prev', 'Previous match')}" aria-label="${t('term.search_prev', 'Previous match')}" disabled>‹</button>
                  <button type="button" class="tm-btn is-ghost tm-search-nav" id="tm-search-next" data-tm-act="search-next" title="${t('term.search_next', 'Next match')}" aria-label="${t('term.search_next', 'Next match')}" disabled>›</button>
                  <button type="button" class="tm-icon-btn" data-tm-act="close-search" title="${t('term.close_panel', 'Close')}" aria-label="${t('term.close_panel', 'Close')}">×</button>
                </div>
                <div id="tm-paste-guard-slot"></div>
                <div class="tm-pane-switch" id="tm-pane-switch" role="tablist" aria-label="${panes.switcherLabel()}" hidden></div>
                <div class="tm-stage" id="tm-stage"></div>
                <div class="tm-touch-keys" id="tm-touch-keys" role="toolbar" aria-label="${t('term.touch_keys_nav', 'Touch terminal keys')}" data-side-scroll></div>
                <div class="tm-statusbar" id="tm-statusbar"></div>
              </div>
            </div>
            <aside class="tm-drawer" id="tm-drawer" hidden aria-label="${t('term.quick_checks', 'Quick checks')}"></aside>
          </div>
        </div>
      </div>
    </div>`
  );
  win = /** @type {HTMLElement} */ (document.getElementById(WIN_ID));
  const hdr = /** @type {HTMLElement | null} */ (win.querySelector('.os-window-header'));
  if (hdr) makeDraggable?.(win, hdr, DOCK_ID);
  const tabsEl = /** @type {HTMLElement | null} */ (win.querySelector('#tm-tabs'));
  if (tabsEl) _stopTabScroll = watchSideScroll(tabsEl);
  const toolbarEl = /** @type {HTMLElement | null} */ (win.querySelector('#tm-toolbar'));
  _overflowBar = toolbarEl ? attachMobileOverflowBar(toolbarEl) : null;
  const touchEl = /** @type {HTMLElement | null} */ (win.querySelector('#tm-touch-keys'));
  if (touchEl) {
    _stopTouchScroll = watchSideScroll(touchEl);
    const keepFocus = (e) => {
      if (e.target instanceof Element && e.target.closest('.tm-touch-key')) e.preventDefault();
    };
    touchEl.addEventListener('pointerdown', keepFocus);
    touchEl.addEventListener('mousedown', keepFocus);
  }
  if (typeof MutationObserver !== 'undefined' && document.body) {
    _themeObserver = new MutationObserver(() => {
      if (_prefs.themeMode === 'match-app') applyThemeToTabs();
      syncNarrow();
    });
    _themeObserver.observe(document.body, { attributes: true, attributeFilter: ['class'] });
  }
  if (typeof ResizeObserver !== 'undefined') {
    _sizeObserver = new ResizeObserver(syncNarrow);
    _sizeObserver.observe(win);
  }
  /** @type {any} */ (win).pageBack = () => {
    if (_paletteOpen) {
      closeJumpPalette(false);
      return true;
    }
    if (_searchOpen) {
      closeSearchBar();
      return true;
    }
    if (_sessionsOpen) {
      _sessionsOpen = false;
      renderSessions();
      renderToolbar();
      return true;
    }
    if (_quickOpen) {
      _quickOpen = false;
      renderQuickDrawer();
      renderToolbar();
      return true;
    }
    return false;
  };
  wireEvents(win);
  return win;
}

function openTargetsSheet() {
  const items = [];
  if (_targets?.host_shell_enabled) {
    items.push({
      label: t('term.host_shell', 'Host · bash'),
      subtitle: t('term.palette_host', 'Host'),
      iconHref: '/zi-sprite.svg#zi-terminal',
      onClick: () => openSessionTab({ kind: 'host' }),
    });
  }
  const containers = Array.isArray(_targets?.containers) ? _targets.containers : [];
  for (const c of containers) {
    items.push({
      label: String(c.name || c.id || ''),
      subtitle: c.image ? String(c.image) : t('term.container_shell', 'Container'),
      iconHref: '/zi-sprite.svg#zi-terminal',
      onClick: () => openSessionTab({ kind: 'container', containerId: c.id, name: c.name || c.id }),
    });
  }
  for (const m of lightMachines()) {
    items.push({
      label: String(m.name || ''),
      subtitle: String(m.distro || 'LXC'),
      iconHref: '/zi-sprite.svg#zi-terminal',
      onClick: () => openSessionTab({ kind: 'light', containerId: m.name, name: m.name }),
    });
  }
  if (!items.length) {
    items.push({
      label: t('term.host_shell', 'Host · bash'),
      iconHref: '/zi-sprite.svg#zi-terminal',
      onClick: () => openSessionTab({ kind: 'host' }),
    });
  }
  openMobileSheet({
    title: t('term.targets_nav', 'Shell targets'),
    items,
  });
}

function syncPhoneHeader() {
  if (!document.body?.classList.contains('phone-shell')) return;
  const win = document.getElementById(WIN_ID);
  if (!win || win.hidden || !win.classList.contains('open') || win.classList.contains('window-minimized')) return;
  const shell = /** @type {any} */ (window).kibotoPhoneShell;
  if (!shell?.setHeader) return;
  const tab = activeTab();
  const baseTitle = tab
    ? tab.kind === 'host'
      ? t('term.host_shell', 'Host · bash')
      : String(tab.label || tab.containerId || appTitle())
    : appTitle();
  shell.setHeader({
    pageId: WIN_ID,
    title: baseTitle,
    onTitleClick: () => openTargetsSheet(),
    actions: [
      {
        id: 'term-targets',
        iconHref: '/zi-sprite.svg#zi-plus',
        ariaLabel: t('term.targets_nav', 'Shell targets'),
        onClick: () => openTargetsSheet(),
      },
      {
        id: 'term-search',
        iconHref: '/zi-sprite.svg#zi-search',
        ariaLabel: t('term.search_label', 'Search terminal output'),
        onClick: () => (_searchOpen ? closeSearchBar() : openSearchBar()),
      },
    ],
  });
}

function showWindow() {
  const win = ensureWindow();
  win.classList.remove('window-minimized');
  win.classList.add('open');
  win.style.removeProperty('display');
  const d = dm();
  if (d) {
    if (!d.windows?.[DOCK_ID]?.el) d.register?.(DOCK_ID, win, ICON, appTitle(), false);
    if (d.windows?.[DOCK_ID]) d.windows[DOCK_ID].onClose = () => closeTerminalApp();
    d.restore?.(DOCK_ID);
  }
  bringToFront?.(win);
  syncPhoneHeader();
  return win;
}

function setPhoneView(view) {
  _phoneView = view === 'targets' ? 'targets' : 'main';
  const win = document.getElementById(WIN_ID);
  if (win) win.dataset.phoneView = _phoneView;
}

/** Draws everything once the press that is held now has ended, and its click has landed. */
function renderAfterPress() {
  const ends = ['pointerup', 'pointercancel', 'contextmenu', 'blur'];
  const end = (e) => {
    if (e.type === 'blur' && e.target !== window) return; // the focus moving inside the page
    for (const name of ends) window.removeEventListener(name, end, true);
    setTimeout(renderChrome, e.pointerType === 'touch' ? 300 : 0); // a finger's click comes a moment after it lifts
  };
  for (const name of ends) window.addEventListener(name, end, true);
}

/** A pane (a session, or a new pane choosing what to open) takes the focus; its strip tab shows. `pressed`: by a
 *  press inside the pane that is still held. The toolbar can need another row for the pane's own buttons, which
 *  would move the pane away from under the pointer, so only the pane's frame changes until the press ends. */
function setActiveTab(tabId, { pressed = false } = {}) {
  if (!tabId) return;
  const prev = activeTab();
  if (prev && prev.id !== tabId) {
    prev.view?.clearSearch?.();
  }
  _activeId = tabId;
  _stickyCtrl = false;
  _searchIndex = -1;
  const gid = groupOfLeaf(tabId);
  const group = _groups.get(gid);
  if (group) group.focus = tabId;
  for (const member of _tabs) {
    if (member.groupId !== gid) continue;
    member.hasActivity = false;
    member.hasBell = false;
  }
  if (_pendingPaste && _pendingPaste.tabId !== _activeId) {
    _pendingPaste = null;
  }
  sendTabFocus(activeTab());
  if (pressed) {
    applyPaneLayout();
    renderAfterPress();
  } else {
    renderChrome();
  }
  syncPhoneHeader();
  if (_searchOpen) {
    if (_searchQuery) runSearch(0);
    else {
      _searchMatches = [];
      renderSearchBar();
    }
  }
}

/** A tab of the strip is chosen: the pane in it that had the focus takes it again. */
function selectStripTab(gid) {
  const group = _groups.get(gid);
  setActiveTab(group ? group.focus : gid);
}

async function fetchTargets({ skipSessions = false, keepCachedOnError = false } = {}) {
  const seq = ++_targetsSeq;
  const prevTargets = _targets;
  const prevErr = _errorMsg;
  let changed = true;
  try {
    const res = await api.get('/api/terminal/targets');
    if (seq !== _targetsSeq) return;
    writeSwr('terminal:targets', res);
    changed = !prevTargets || Boolean(prevErr) || !isSwrSame(prevTargets, res);
    _targets = res;
    _errorMsg = '';
  } catch (err) {
    if (seq !== _targetsSeq) return;
    const status = Number(/** @type {any} */ (err)?.status || 0);
    if (status === 401 || status === 403) {
      _targets = null;
      _errorMsg = (err && err.message) || t('term.targets_failed', 'Could not load available shells.');
    } else if (keepCachedOnError && prevTargets) {
      changed = false;
    } else {
      _errorMsg = (err && err.message) || t('term.targets_failed', 'Could not load available shells.');
    }
  }
  if (changed) renderChrome();
  if (!skipSessions && _targets?.keep_sessions) await refreshSessions();
}

/** The administrator's kept sessions, for the Sessions list and the toolbar's count. */
async function refreshSessions({ keepCachedOnError = false } = {}) {
  const seq = ++_sessionsSeq;
  const prevSessions = {
    sessions: _sessionsState.sessions,
    ended: _sessionsState.ended,
    others: _sessionsState.others,
  };
  const hadSessions = Boolean(prevSessions.sessions.length || prevSessions.ended.length || prevSessions.others.length);
  const hadError = Boolean(_sessionsState.error);
  _sessionsState = { ..._sessionsState, loading: !hadSessions, error: '' };
  if (!hadSessions) renderSessions();
  let changed = true;
  try {
    const res = await sess.fetchSessions();
    if (seq !== _sessionsSeq) return;
    writeSwr('terminal:sessions', res);
    const list = (v) => (Array.isArray(v) ? v : []);
    const nextData = {
      sessions: list(res?.sessions),
      ended: list(res?.ended),
      others: list(res?.others),
    };
    changed = !keepCachedOnError || !hadSessions || hadError || !isSwrSame(prevSessions, nextData);
    _sessionsState = {
      ...nextData,
      loading: false,
      error: '',
    };
  } catch (err) {
    if (seq !== _sessionsSeq) return;
    const status = Number(/** @type {any} */ (err)?.status || 0);
    if (status === 401 || status === 403) {
      _sessionsState = { sessions: [], ended: [], others: [], loading: false, error: (err && err.message) || '' };
    } else if (keepCachedOnError && hadSessions) {
      _sessionsState = { ..._sessionsState, loading: false };
      changed = false;
    } else {
      _sessionsState = { ..._sessionsState, loading: false, error: (err && err.message) || '' };
    }
  }
  if (changed) {
    renderSessions();
    renderToolbar();
    syncStageVisibility();
  }
}

/** After the settings changed: the list again while keeping is on (sessions may have ended), else empty. */
async function afterKeepChange() {
  if (_targets?.keep_sessions) {
    await refreshSessions();
    return;
  }
  _sessionsOpen = false;
  _sessionsState = { sessions: [], ended: [], others: [], loading: false, error: '' };
  renderSessions();
  renderToolbar();
  syncStageVisibility();
}

/** Sessions that would end with keeping or the host shell turned off: own and other administrators'. */
function runningCount(kind = '') {
  const all = [..._sessionsState.sessions, ..._sessionsState.others];
  return kind ? all.filter((row) => row.kind === kind).length : all.length;
}

function closeSessionsList() {
  _sessionsOpen = false;
  _sessionsRenaming = '';
  renderSessions();
  renderToolbar();
}

/** Saves a session's new name from the list's form (or a kept tab's rename): its tabs take it too. */
async function renameKeptSession(sid, name) {
  const clean = String(name || '').trim();
  if (!sid || !clean) return;
  const row = await sess.renameSession(sid, clean);
  if (!row) return;
  for (const tab of _tabs) if (tab.sid === sid) tab.label = String(row.name || clean).slice(0, MAX_TAB_LABEL_LEN);
  _sessionsRenaming = '';
  renderTabs();
  renderStatusBar();
  await refreshSessions();
}

/** Another screen with more columns typed last: this one makes its text smaller to show the session's width. */
function followSize(tab, cols) {
  const term = tab.view?.term;
  if (!term?.options || !cols) return;
  const own = tab.fitFont ? tab.baseCols || tab.cols : tab.cols;
  const next = sess.fitFontSize(_prefs.fontSize, own, cols);
  if (next === (tab.fitFont || _prefs.fontSize)) return;
  if (!tab.fitFont) tab.baseCols = tab.cols;
  tab.fitFont = next === _prefs.fontSize ? 0 : next;
  term.options.fontSize = next;
  tab.view.refit?.();
  if (tab.id === _activeId) renderStatusBar();
}

/** Typing here makes this screen the one whose size counts again: its usual text size comes back. */
function unfitFont(tab) {
  if (!tab.fitFont) return;
  tab.fitFont = 0;
  if (tab.view?.term?.options) {
    tab.view.term.options.fontSize = _prefs.fontSize;
    tab.view.refit?.();
  }
}

function backgroundCount() {
  return _sessionsState.sessions.filter((row) => !row.viewers && !_tabs.some((x) => x.sid === row.id)).length;
}

function renderSessions() {
  const slot = document.getElementById('tm-sessions-slot');
  if (!slot) return;
  const sheet = document.body.classList.contains('mobile-mode') || document.body.classList.contains('phone-shell');
  const state = { ..._sessionsState, renaming: _sessionsRenaming, othersOpen: _othersOpen, sheet };
  const key = _sessionsOpen ? JSON.stringify(state) : '';
  if (key === _lastSessionsKey) return;
  _lastSessionsKey = key;
  _sheetUndo?.();
  _sheetUndo = null;
  slot.innerHTML = _sessionsOpen ? sess.sessionsPanelHtml(state) : '';
  if (!_sessionsOpen) return;
  slot.querySelector('[data-tsess-others]')?.addEventListener('toggle', (e) => {
    _othersOpen = Boolean(/** @type {HTMLDetailsElement} */ (e.currentTarget).open);
  });
  if (sheet) _sheetUndo = sess.wireSessionsSheet(slot, closeSessionsList);
  const input = /** @type {HTMLInputElement | null} */ (slot.querySelector('#tsess-rename-input'));
  if (input) {
    input.focus();
    input.select();
  }
}

/** Opens a kept session from the list: its tab when this window has one, else a new tab that attaches to it. */
async function openKeptSession(sid) {
  const open = _tabs.find((x) => x.sid === sid);
  if (open) {
    setActiveTab(open.id);
    if (open.status === 'closed') await connectTab(open);
    return;
  }
  const row = _sessionsState.sessions.find((x) => x.id === sid);
  if (!row) return;
  _sessionsOpen = false;
  renderSessions();
  await openSessionTab({ kind: row.kind, sid: row.id, name: row.name, containerId: row.container_id || '' });
}

async function endKeptSession(sid) {
  const done = await sess.endSession(sid);
  if (done) {
    for (const tab of _tabs) if (tab.sid === sid) tab.ended = 'ended_by_owner';
  }
  await refreshSessions();
}

async function fetchSnippets() {
  try {
    const res = await api.get('/api/terminal/snippets');
    _snippets = Array.isArray(res?.snippets) ? res.snippets : [];
    _snippetsLoaded = true;
  } catch (err) {
    _snippetsLoaded = true;
    _errorMsg = (err && err.message) || t('term.snippet_load_failed', 'Could not load snippets.');
    renderBanner();
  }
  renderQuickDrawer();
}

async function fetchWsTicket() {
  try {
    const res = await api.post('/api/auth/ticket');
    return (res && res.ticket) || '';
  } catch {
    return '';
  }
}

async function requestHostPermit() {
  try {
    const res = await api.post('/api/terminal/host/permit', {});
    _hostNeedsAuth = false;
    return res?.permit || '';
  } catch (err) {
    if (!needsPassword(err)) {
      _hostNeedsAuth = true;
      _errorMsg = (err && err.message) || t('term.permit_failed', 'Could not authorize host shell.');
      renderChrome();
      return '';
    }
    const body = err instanceof ApiError ? err.body : err;
    try {
      const ans = await askElevationPassword(body, (creds) => api.post('/api/terminal/host/permit', creds), {
        title: t('term.elev_host_title', 'Open host shell?'),
        body: t('term.elev_host_body', 'Enter your administrator password to open a shell on this machine.'),
        allow: t('term.elev_host_allow', 'Open shell'),
      });
      _hostNeedsAuth = !ans?.permit;
      return ans?.permit || '';
    } catch (elevErr) {
      _hostNeedsAuth = true;
      _errorMsg = (elevErr && elevErr.message) || t('term.permit_failed', 'Could not authorize host shell.');
      renderChrome();
      return '';
    }
  }
}

/** How long a light machine's password is remembered in this browser session (post_light_permit). */
const LIGHT_REMEMBER = [
  { value: 900, label: () => t('term.lt_rem_15', '15 minutes') },
  { value: 3600, label: () => t('term.lt_rem_60', '1 hour') },
  { value: 0, label: () => t('term.lt_rem_out', 'Until I sign out') },
];

/** A light machine's permit: asked with the password unless it is remembered here or the asking is off. */
async function requestLightPermit(name) {
  const url = `/api/terminal/light/${encodeURIComponent(name)}/permit`;
  try {
    const res = await api.post(url, {});
    return res?.permit || '';
  } catch (err) {
    if (!needsPassword(err)) {
      _errorMsg = (err && err.message) || t('term.permit_failed', 'Could not authorize terminal session.');
      renderChrome();
      return '';
    }
    const body = err instanceof ApiError ? err.body : err;
    try {
      const ans = await askElevationPassword(body, (creds) => api.post(url, creds), {
        title: t('term.lt_title', 'Open a terminal in {name}?', { name }),
        body: t('term.lt_body', 'Enter your password to open a root shell inside {name}.', { name }),
        password: t('term.lt_password', "Your password (an admin's)"),
        allow: t('term.lt_allow', 'Open terminal'),
        primary: true,
        remember: {
          label: t('term.lt_remember', 'Remember for'),
          hint: t('term.lt_remember_hint', 'Only in this browser. Asked again after that.'),
          value: 900,
          choices: LIGHT_REMEMBER.map((c) => ({ value: c.value, label: c.label() })),
        },
      });
      return ans?.permit || '';
    } catch (elevErr) {
      _errorMsg = (elevErr && elevErr.message) || t('term.permit_failed', 'Could not authorize terminal session.');
      renderChrome();
      return '';
    }
  }
}

async function requestContainerPermit(cid, name) {
  const url = `/api/docker/containers/${encodeURIComponent(cid)}/terminal/permit`;
  try {
    const res = await api.post(url, {});
    return res?.permit || '';
  } catch (err) {
    if (!needsPassword(err)) {
      _errorMsg = (err && err.message) || t('term.permit_failed', 'Could not authorize terminal session.');
      renderChrome();
      return '';
    }
    const body = err instanceof ApiError ? err.body : err;
    try {
      const ans = await askElevationPassword(body, (creds) => api.post(url, creds), {
        title: t('term.elev_container_title', 'Open shell in {name}?', { name }),
        serverBody: true,
        allow: t('term.elev_host_allow', 'Open shell'),
      });
      return ans?.permit || '';
    } catch (elevErr) {
      _errorMsg = (elevErr && elevErr.message) || t('term.permit_failed', 'Could not authorize terminal session.');
      renderChrome();
      return '';
    }
  }
}

function sendTabResize(tab, cols, rows) {
  tab.cols = Number(cols) || tab.cols || 0;
  tab.rows = Number(rows) || tab.rows || 0;
  if (tab.id === _activeId) renderStatusBar();
  if (tab.ws && tab.ws.readyState === WebSocket.OPEN) {
    try {
      tab.ws.send(JSON.stringify({ type: 'resize', cols, rows }));
    } catch {
      // ignore closed socket resize
    }
  }
}

function sendTabFocus(tab) {
  if (tab?.ws && tab.ws.readyState === WebSocket.OPEN) {
    try {
      tab.ws.send(JSON.stringify({ type: 'focus' }));
    } catch {
      // ignore closed socket focus
    }
  }
}

function sendTabInput(tab, text) {
  if (!tab?.ws || tab.ws.readyState !== WebSocket.OPEN) return false;
  tab.ws.send(new TextEncoder().encode(text));
  return true;
}

async function pasteFromClipboard(tab) {
  if (!tab || tab.status !== 'open') return false;
  try {
    const clip = (await navigator.clipboard?.readText?.()) || '';
    if (!clip) return false;
    return requestPasteOrSend(tab, clip, { appendReturn: false });
  } catch {
    showToast(t('term.paste_denied', 'Clipboard access was blocked by the browser.'), 'warning');
    return false;
  }
}

function handleTerminalData(tab, data) {
  unfitFont(tab);
  if (_stickyCtrl && typeof data === 'string' && data.length === 1) {
    const ctrl = toCtrlChar(data);
    _stickyCtrl = false;
    renderTouchKeys();
    if (ctrl) {
      sendTabInput(tab, ctrl);
      return;
    }
  }
  sendTabInput(tab, data);
}

function handleSelectionChange(tab, sel) {
  if (!_prefs.copyOnSelect || tab.id !== _activeId) return;
  const text = String(sel || '');
  if (!text) {
    clearCopySelectTimer();
    _lastCopiedSelection = '';
    return;
  }
  if (text === _lastCopiedSelection) return;
  clearCopySelectTimer();
  _copySelectTimer = setTimeout(async () => {
    _copySelectTimer = null;
    if (!_prefs.copyOnSelect || tab.id !== _activeId) return;
    const latest = tab.view?.selection?.() || '';
    if (!latest || latest === _lastCopiedSelection) return;
    _lastCopiedSelection = latest;
    await copyText(latest);
    showToast(t('term.copied_selection', 'Selection copied'), 'success');
  }, COPY_SELECT_DEBOUNCE_MS);
}

function handleTabBell(tab) {
  if (tab.groupId === activeGroupId()) return;
  if (!tab.hasBell) {
    tab.hasBell = true;
    renderTabs();
  }
}

async function connectTab(tab) {
  const seq = ++tab.connectSeq;
  detachSocket(tab);
  tab.status = 'connecting';
  tab.needsAuth = false;
  renderChrome();
  tab.view?.writeln(`\x1b[90m${t('term.connecting_line', 'Connecting to {name}…', { name: tab.label })}\x1b[0m`);

  if (tab.ended) {
    // the kept session it showed has ended: Reconnect starts a new one
    tab.sid = '';
    tab.ended = '';
    tab.resume = '';
  }
  tab.idleClosed = false;
  tab.gotSession = false;
  const resume = tab.sid ? tab.resume || '' : '';
  tab.resume = '';
  if (tab.restored && tab.sid && !resume) {
    tab.restored = false;
    try {
      const res = await sess.fetchSessions();
      if (tab.connectSeq !== seq || !_tabs.includes(tab)) return;
      const alive = Array.isArray(res?.sessions) && res.sessions.some((row) => row.id === tab.sid);
      if (!alive) {
        tab.sid = '';
        tab.keep = Boolean(_targets?.keep_sessions);
        tab.view?.writeln?.(
          `\x1b[90m${t('term.kept_gone_fresh', 'Previous kept session ended. Starting a new session…')}\x1b[0m`
        );
      }
    } catch {
      // If listing fails, proceed with normal attach attempt
    }
  }
  let permit = '';
  if (!resume)
    permit =
      tab.kind === 'host'
        ? await requestHostPermit()
        : tab.kind === 'light'
          ? await requestLightPermit(tab.containerId)
          : await requestContainerPermit(tab.containerId, tab.label);
  if (tab.connectSeq !== seq || !_tabs.includes(tab)) return;
  if (!permit && !resume) {
    tab.status = 'closed';
    tab.needsAuth = tab.kind === 'host';
    tab.view?.writeln(`\x1b[90m${t('term.not_opened', '[Session not opened]')}\x1b[0m`);
    renderChrome();
    return;
  }
  const ticket = await fetchWsTicket();
  if (tab.connectSeq !== seq || !_tabs.includes(tab)) return;

  const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  const host = window.location.host || '127.0.0.1:8082';
  const qs = new URLSearchParams();
  if (permit) qs.set('permit', permit);
  if (resume) qs.set('resume', resume);
  if (ticket) qs.set('ticket', ticket);
  tab.keep = Boolean(tab.sid || _targets?.keep_sessions);
  if (tab.keep && !tab.sid) qs.set('keep', '1');
  let wsPath;
  if (tab.sid) {
    wsPath = `/api/terminal/sessions/${encodeURIComponent(tab.sid)}/ws?${qs.toString()}`;
  } else if (tab.kind === 'host') {
    if (tab.cwd) qs.set('cwd', tab.cwd);
    wsPath = `/api/terminal/host/ws?${qs.toString()}`;
  } else if (tab.kind === 'light') {
    wsPath = `/api/terminal/light/${encodeURIComponent(tab.containerId)}/ws?${qs.toString()}`;
  } else {
    qs.set('shell', tab.shell || '/bin/sh');
    if (tab.user) qs.set('user', tab.user);
    wsPath = `/api/docker/containers/${encodeURIComponent(tab.containerId)}/terminal/ws?${qs.toString()}`;
  }

  try {
    const ws = new WebSocket(`${proto}//${host}${wsPath}`);
    ws.binaryType = 'arraybuffer';
    tab.ws = ws;
    ws.onopen = () => {
      if (tab.ws !== ws) return;
      tab.status = 'open';
      tab.hasConnectedBefore = true;
      tab.needsAuth = false;
      if (tab.kind === 'host') _hostNeedsAuth = false;
      const sz = tab.view?.size?.();
      if (sz) sendTabResize(tab, sz.cols, sz.rows);
      tab.view?.focus?.();
      renderChrome();
    };
    ws.onmessage = (ev) => {
      if (tab.ws !== ws) return;
      const frame = tab.keep ? sess.parseFrame(ev.data) : null;
      if (frame) {
        handleSessionFrame(tab, frame);
        return;
      }
      tab.view?.write?.(ev.data);
      if (tab.groupId !== activeGroupId()) {
        let changed = false;
        if (!tab.hasActivity) {
          tab.hasActivity = true;
          changed = true;
        }
        if (!tab.hasBell && chunkHasBell(ev.data)) {
          tab.hasBell = true;
          changed = true;
        }
        if (changed) renderTabs();
      }
    };
    ws.onerror = () => {
      if (tab.ws !== ws) return;
      tab.view?.writeln(`\r\n\x1b[31m${t('term.conn_error', '[Connection error]')}\x1b[0m`);
    };
    ws.onclose = (ev) => {
      if (tab.ws !== ws) return;
      tab.status = 'closed';
      tab.ws = null;
      if (_pendingPaste?.tabId === tab.id) _pendingPaste = null;
      if (tab.keep && keptReconnect(tab, ev, Boolean(resume))) return;
      const reason = ev?.reason ? ` (${ev.reason})` : '';
      tab.view?.writeln(`\r\n\x1b[90m${t('term.disconnected_line', '[Session closed]')}${reason}\x1b[0m`);
      renderChrome();
    };
  } catch (err) {
    if (tab.connectSeq !== seq) return;
    tab.status = 'closed';
    tab.view?.writeln(`\r\n\x1b[31m${(err && err.message) || t('term.conn_error', '[Connection error]')}\x1b[0m`);
    renderChrome();
  }
}

/** A note from a kept session (its name and id, the replay starting, the resume token, why it ended...). */
function handleSessionFrame(tab, frame) {
  if (frame.type === 'session') {
    tab.sid = String(frame.id || '');
    tab.gotSession = true;
    if (frame.name) tab.label = String(frame.name).slice(0, MAX_TAB_LABEL_LEN);
    renderTabs();
    renderToolbar(); // "End session" comes with the session, not with the next press
    renderStatusBar();
  } else if (frame.type === 'replay') {
    tab.view?.clear?.(); // what the session printed comes again, whole
  } else if (frame.type === 'resume') {
    tab.resume = String(frame.token || '');
    tab.autoTries = 0;
  } else if (frame.type === 'viewers') {
    tab.viewers = Number(frame.n) || 0;
    if (tab.id === _activeId) renderStatusBar();
  } else if (frame.type === 'size') {
    followSize(tab, Number(frame.cols) || 0);
  } else {
    if (frame.type === 'ended') tab.ended = String(frame.reason || 'exited');
    if (frame.type === 'idle') tab.idleClosed = true;
    const line = sess.frameLine(frame);
    if (line) tab.view?.writeln?.(`\r\n\x1b[33m${line}\x1b[0m`);
  }
}

/** After a kept session's screen lost its connection: the same tab opens it again by itself, without the password,
 *  with its resume token (a network blip, a phone waking). True when it is reconnecting. A resume that was refused
 *  (too late, or Kiboto restarted) asks for the password once. */
function keptReconnect(tab, ev, usedResume) {
  if (ev?.reason === 'No such session') tab.ended = tab.ended || 'gone';
  if (tab.ended || tab.idleClosed) return false;
  if (usedResume && !tab.gotSession) {
    if (!_tabs.includes(tab)) return false;
    tab.resume = '';
    connectTab(tab);
    return true;
  }
  const code = Number(ev?.code) || 0;
  if (!tab.resume || code === 1000 || (tab.autoTries || 0) >= 3) return false;
  tab.autoTries = (tab.autoTries || 0) + 1;
  tab.status = 'connecting';
  renderChrome();
  setTimeout(() => {
    if (_tabs.includes(tab) && tab.status === 'connecting' && !tab.ws) connectTab(tab);
  }, 1000);
  return true;
}

/** Opens a session in a new tab of the strip, or in a new pane still choosing what to open (`opts.leaf`, or the
 *  focused new pane when one has the focus): the same checks either way. */
export async function openSessionTab(spec, opts = {}) {
  const maxTabs = Number(_targets?.max_tabs || 8);
  if (_tabs.length >= maxTabs) {
    showToast(t('term.max_tabs', 'Close an open tab before starting another.'), 'warning');
    return null;
  }
  const stage = document.getElementById('tm-stage');
  if (!stage) return null;
  const leafWanted = opts?.leaf ? String(opts.leaf) : '';
  const into = _pickers.has(leafWanted) ? leafWanted : !leafWanted && _pickers.has(_activeId) ? _activeId : '';
  const isHost = spec.kind === 'host';
  const isLight = spec.kind === 'light';
  const rawUser = isHost || isLight ? '' : String(spec.user ?? _userChoice ?? '').trim();
  if (rawUser && !CONTAINER_USER_RE.test(rawUser)) {
    _errorMsg = t('term.invalid_user', 'User may only contain letters, numbers, and . _ : -');
    renderBanner();
    return null;
  }
  const rawShell = isHost || isLight ? '' : String(spec.shell || _shellChoice || '/bin/sh');
  const safeShell = isHost || isLight ? '' : ALLOWED_SHELLS.includes(rawShell) ? rawShell : '/bin/sh';

  const id = `tm-tab-${_nextSeq++}`;
  const label = spec.sid
    ? String(spec.name || '').slice(0, MAX_TAB_LABEL_LEN) || t('term.host_shell', 'Host shell')
    : isHost
      ? t('term.host_shell', 'Host shell')
      : spec.name || spec.containerId;
  const box = document.createElement('div');
  box.className = 'tm-pane-box';
  box.dataset.tmBox = id;
  const head = document.createElement('div');
  head.className = 'tm-pane-head';
  head.hidden = true;
  const pane = document.createElement('div');
  pane.className = 'tm-pane';
  pane.dataset.tmPane = id;
  box.append(head, pane);
  stage.appendChild(box);

  /** @type {TermTab} */
  const tab = {
    id,
    kind: isHost ? 'host' : isLight ? 'light' : 'container',
    label,
    containerId: isHost ? '' : String(spec.containerId || ''),
    shell: safeShell,
    user: rawUser,
    status: 'connecting',
    hasConnectedBefore: false,
    needsAuth: false,
    hasActivity: false,
    hasBell: false,
    cols: 0,
    rows: 0,
    connectSeq: 0,
    ws: null,
    view: null,
    paneEl: pane,
    boxEl: box,
    groupId: id,
    keep: Boolean(spec.sid),
    sid: String(spec.sid || ''),
    restored: Boolean(opts?.restored),
    cwd: isHost && spec.cwd ? String(spec.cwd) : '',
  };
  tab.view = createTerminalView(pane, {
    fontSize: _prefs.fontSize,
    cursorStyle: _prefs.cursorStyle,
    theme: buildTerminalTheme(),
    onData: (d) => handleTerminalData(tab, d),
    onResize: (cols, rows) => sendTabResize(tab, cols, rows),
    onSelectionChange: (sel) => handleSelectionChange(tab, sel),
    onBell: () => handleTabBell(tab),
    onCopy: (sel) => {
      void copyText(sel).then(() => showToast(t('term.copied_selection', 'Selection copied'), 'success'));
    },
    onPaste: () => {
      void pasteFromClipboard(tab);
    },
  });
  const initSz = tab.view?.size?.();
  if (initSz) {
    tab.cols = Number(initSz.cols) || 0;
    tab.rows = Number(initSz.rows) || 0;
  }
  _tabs.push(tab);
  if (into) {
    // the new pane is this session's place now
    const gid = _pickers.get(into).gid;
    _pickers.delete(into);
    stage.querySelector(`[data-tm-box="${into}"]`)?.remove();
    const group = _groups.get(gid);
    if (group) {
      group.tree = panes.renamePane(group.tree, into, id);
      group.focus = id;
      tab.groupId = gid;
    }
  }
  if (tab.groupId === id) _groups.set(id, { tree: panes.paneLeaf(id), focus: id });
  _activeId = id;
  _launcherOpen = false;
  setPhoneView('main');
  if (opts && opts.connect === false) {
    tab.status = 'closed';
    tab.view?.writeln?.(
      `\x1b[90m${t('term.restored_disconnected', 'Disconnected — click Reconnect to resume.')}\x1b[0m`
    );
    renderChrome();
    return tab;
  }
  renderChrome();
  await connectTab(tab);
  return tab;
}

/** Closes a tab of the strip with every pane in it (`id` a strip tab), or one pane (`id` a pane). */
function closeSessionTab(id) {
  if (_groups.has(id) && groupLeaves(id).length > 1) {
    for (const leaf of groupLeaves(id).reverse()) closePane(leaf);
    return;
  }
  closePane(_groups.has(id) ? groupLeaves(id)[0] || id : id);
}

/** Takes a pane out of its tab's layout; a tab left with no session goes, with any new pane still in it. */
function dropLeaf(gid, leafId) {
  const group = _groups.get(gid);
  if (!group) return;
  group.tree = panes.removePane(group.tree, leafId);
  const left = panes.leafIds(group.tree);
  if (!left.some((leaf) => _tabs.some((x) => x.id === leaf))) {
    for (const leaf of left) {
      _pickers.delete(leaf);
      document.querySelector(`#${WIN_ID} [data-tm-box="${leaf}"]`)?.remove();
    }
    _groups.delete(gid);
    return;
  }
  if (!left.includes(group.focus)) group.focus = left[0];
}

/** Closes one pane: a new pane still choosing, or a session (a kept one runs on, as when its tab closes). */
function closePane(leafId) {
  const gid = groupOfLeaf(leafId);
  const order = [..._groups.keys()];
  const gIdx = Math.max(0, order.indexOf(gid));
  const picker = _pickers.has(leafId);
  if (picker) {
    _pickers.delete(leafId);
    document.querySelector(`#${WIN_ID} [data-tm-box="${leafId}"]`)?.remove();
  } else {
    const idx = _tabs.findIndex((x) => x.id === leafId);
    if (idx === -1) return;
    const [tab] = _tabs.splice(idx, 1);
    disposeTab(tab);
    if (tab.keep && tab.sid && !tab.ended) {
      // the shell runs on: say where it is, and offer to end it
      const sid = tab.sid;
      sess.stillRunningToast(() => endKeptSession(sid));
      if (_targets?.keep_sessions) refreshSessions();
    }
    _stickyCtrl = false;
    if (_pendingPaste?.tabId === leafId) _pendingPaste = null;
  }
  dropLeaf(gid, leafId);
  if (_renamingTabId && !_groups.has(_renamingTabId)) _renamingTabId = '';
  if (_activeId === leafId || !groupOfLeaf(_activeId)) {
    const group = _groups.get(gid);
    const rest = [..._groups.keys()];
    const nextGid = group ? gid : rest[Math.min(gIdx, rest.length - 1)];
    _activeId = nextGid ? _groups.get(nextGid)?.focus || '' : '';
    for (const member of _tabs) {
      if (member.groupId !== nextGid) continue;
      member.hasActivity = false;
      member.hasBell = false;
    }
  }
  if (!_tabs.length) {
    _searchOpen = false;
    _searchMatches = [];
    _searchIndex = -1;
    renderChrome();
    return;
  }
  renderChrome();
  if (_searchOpen) {
    _searchIndex = -1;
    if (_searchQuery) runSearch(0);
    else {
      _searchMatches = [];
      renderSearchBar();
    }
  }
}

/** Splits the focused pane: a new pane to its right or below it, choosing what to open (desktop only). */
function splitActive(how) {
  if (isPhone()) return;
  const gid = activeGroupId();
  const group = _groups.get(gid);
  if (!group) return;
  _splitMenuOpen = false;
  const maxTabs = Number(_targets?.max_tabs || 8);
  if (_tabs.length + _pickers.size >= maxTabs) {
    showToast(t('term.max_tabs', 'Close an open tab before starting another.'), 'warning');
    renderToolbar();
    return;
  }
  if (panes.leafIds(group.tree).length >= panes.MAX_PANES) {
    showToast(panes.fullText(), 'warning');
    renderToolbar();
    return;
  }
  const pick = `tm-pick-${_nextSeq++}`;
  const prefer = targetKey(activeTab()) || _pickers.get(_activeId)?.prefer || '';
  group.tree = panes.splitPane(group.tree, _activeId, pick, how);
  _pickers.set(pick, { gid, prefer });
  const stage = document.getElementById('tm-stage');
  if (stage) {
    const box = document.createElement('div');
    box.className = 'tm-pane-box is-picker';
    box.dataset.tmBox = pick;
    box.innerHTML = '<div class="tm-pane-head"></div><div class="tm-pick-slot"></div>';
    stage.appendChild(box);
  }
  setActiveTab(pick);
  const box = document.querySelector(`[data-tm-box="${pick}"]`);
  const first = /** @type {HTMLElement | null} */ (
    box?.querySelector('.tm-pick-row.is-preferred') || box?.querySelector('.tm-pick-row')
  );
  first?.focus();
}

/** The next (or previous) pane of the focused tab takes the focus. */
function movePane(step) {
  const leaves = groupLeaves(activeGroupId());
  if (leaves.length < 2) return;
  const at = leaves.indexOf(_activeId);
  setActiveTab(leaves[(at + step + leaves.length) % leaves.length]);
  if (_pickers.has(_activeId)) {
    /** @type {HTMLElement | null} */ (document.querySelector(`[data-tm-box="${_activeId}"] .tm-pick-row`))?.focus();
  }
}

/** Opens what a new pane's row names, in that pane. */
async function openPicked(row) {
  const pick = row.getAttribute('data-tm-pick') || '';
  const kind = row.getAttribute('data-tm-pick-kind') || '';
  const id = row.getAttribute('data-tm-pick-id') || '';
  if (!_pickers.has(pick)) return;
  if (kind === 'host') await openSessionTab({ kind: 'host' }, { leaf: pick });
  else if (kind === 'light') await openSessionTab({ kind: 'light', containerId: id, name: id }, { leaf: pick });
  else if (kind === 'container')
    await openSessionTab(
      {
        kind: 'container',
        containerId: id,
        name: row.getAttribute('data-tm-pick-name') || id,
        shell: _shellChoice,
        user: _userChoice,
      },
      { leaf: pick }
    );
}

// ---- Scrollback Search ----

function openSearchBar() {
  if (!activeTab()) return;
  _searchOpen = true;
  renderSearchBar();
  renderToolbar();
  const input = /** @type {HTMLInputElement | null} */ (document.getElementById('tm-search-input'));
  if (input) {
    input.value = _searchQuery;
    input.focus();
    input.select();
  }
  if (_searchQuery) runSearch(0);
}

function closeSearchBar() {
  if (_searchDebounce) {
    clearTimeout(_searchDebounce);
    _searchDebounce = null;
  }
  _searchOpen = false;
  _searchMatches = [];
  _searchIndex = -1;
  activeTab()?.view?.clearSearch?.();
  renderSearchBar();
  renderToolbar();
  activeTab()?.view?.focus?.();
}

function runSearch(step = 0) {
  if (_searchDebounce) {
    clearTimeout(_searchDebounce);
    _searchDebounce = null;
  }
  const tab = activeTab();
  if (!tab || !_searchQuery) {
    _searchMatches = [];
    _searchIndex = -1;
    tab?.view?.clearSearch?.();
    renderSearchBar();
    return;
  }
  const matches = tab.view?.findMatches?.(_searchQuery, { caseSensitive: _searchCaseSensitive }) || [];
  _searchMatches = matches;
  if (!matches.length) {
    _searchIndex = -1;
    tab.view?.clearSearch?.();
    renderSearchBar();
    return;
  }
  if (step === 0) {
    _searchIndex = _searchIndex >= 0 && _searchIndex < matches.length ? _searchIndex : 0;
  } else {
    const base = _searchIndex < 0 ? (step > 0 ? -1 : 0) : _searchIndex;
    _searchIndex = (base + step + matches.length) % matches.length;
  }
  tab.view?.highlightMatch?.(matches[_searchIndex]);
  renderSearchBar();
}

function renderSearchBar() {
  const bar = document.getElementById('tm-search-bar');
  if (!bar) return;
  const tab = activeTab();
  const visible = Boolean(_searchOpen && tab);
  bar.hidden = !visible;
  if (!visible) return;
  const caseBtn = document.getElementById('tm-search-case');
  if (caseBtn) caseBtn.setAttribute('aria-pressed', _searchCaseSensitive ? 'true' : 'false');
  const countEl = document.getElementById('tm-search-count');
  if (countEl) {
    if (!_searchQuery) {
      countEl.textContent = '';
    } else if (!_searchMatches.length) {
      countEl.textContent = t('term.search_none', 'No matches');
    } else {
      countEl.textContent = `${_searchIndex + 1} / ${_searchMatches.length}`;
    }
  }
  const hasMatches = _searchMatches.length > 0;
  const prevBtn = /** @type {HTMLButtonElement | null} */ (document.getElementById('tm-search-prev'));
  const nextBtn = /** @type {HTMLButtonElement | null} */ (document.getElementById('tm-search-next'));
  if (prevBtn) prevBtn.disabled = !hasMatches;
  if (nextBtn) nextBtn.disabled = !hasMatches;
}

// ---- Multi-line Paste Guard ----

function deliverPasteOrCommand(tab, normText, appendReturn) {
  if (!appendReturn && isMultiLineText(normText) && tab.view?.paste?.(normText)) {
    tab.view?.focus?.();
    return true;
  }
  let out = normText.replace(/\n/g, '\r');
  if (appendReturn && !out.endsWith('\r')) out += '\r';
  const ok = sendTabInput(tab, out);
  if (ok) tab.view?.focus?.();
  return ok;
}

function requestPasteOrSend(tab, text, { appendReturn = false } = {}) {
  if (!tab || tab.status !== 'open') return false;
  const norm = normalizeNewlines(text);
  if (_prefs.confirmMultiLinePaste && isMultiLineText(norm)) {
    _pendingPaste = { tabId: tab.id, text: norm, appendReturn };
    renderPasteGuard();
    return true;
  }
  return deliverPasteOrCommand(tab, norm, appendReturn);
}

function resolvePasteGuard(mode) {
  const pending = _pendingPaste;
  _pendingPaste = null;
  renderPasteGuard();
  if (!pending || mode === 'cancel') {
    activeTab()?.view?.focus?.();
    return;
  }
  const tab = _tabs.find((x) => x.id === pending.tabId);
  if (!tab || tab.status !== 'open') return;
  if (mode === 'single') {
    const single = toSingleLine(pending.text);
    if (single) sendTabInput(tab, single);
    tab.view?.focus?.();
  } else {
    deliverPasteOrCommand(tab, pending.text, pending.appendReturn);
  }
}

function renderPasteGuard() {
  const slot = document.getElementById('tm-paste-guard-slot');
  if (!slot) return;
  if (!_pendingPaste) {
    slot.innerHTML = '';
    return;
  }
  const count = multiLineCount(_pendingPaste.text);
  const rawLines = _pendingPaste.text.split('\n');
  const previewLines = rawLines.slice(0, 6).join('\n');
  const preview = previewLines.length > 420 || rawLines.length > 6 ? `${previewLines.slice(0, 420)}…` : previewLines;
  slot.innerHTML = html`<div class="tm-paste-guard" id="tm-paste-guard" role="alertdialog" aria-labelledby="tm-pg-title" aria-describedby="tm-pg-preview">
    <div class="tm-pg-head">
      <svg class="ic tm-ic-sm tm-pg-icon" aria-hidden="true"><use href="#i-shield"/></svg>
      <strong class="tm-pg-title" id="tm-pg-title">${t('term.paste_guard_title', '{count, plural, one {Paste # line into terminal?} other {Paste # lines into terminal?}}', { count })}</strong>
    </div>
    <pre class="tm-paste-preview" id="tm-pg-preview">${preview}</pre>
    <div class="tm-pg-actions">
      <button type="button" class="tm-btn is-danger" data-tm-act="paste-as-is">${t('term.paste_as_is', 'Paste as-is')}</button>
      <button type="button" class="tm-btn" data-tm-act="paste-single">${t('term.paste_single', 'Paste as single line')}</button>
      <button type="button" class="tm-btn is-ghost" data-tm-act="paste-cancel">${t('term.paste_cancel', 'Cancel')}</button>
    </div>
  </div>`;
}

// ---- Transcript Export ----

function exportSessionLog(tab) {
  if (!tab) return;
  const stamp = new Date().toISOString();
  const targetLine =
    tab.kind === 'host'
      ? 'Host shell'
      : tab.kind === 'light'
        ? `Light machine ${tab.containerId}`
        : `${tab.label} (${tab.containerId})`;
  const headerLines = ['# Kiboto Terminal Session Log', `# Target: ${targetLine}`];
  if (tab.kind === 'container') {
    const userPart = tab.user ? ` (user: ${tab.user})` : '';
    headerLines.push(`# Shell: ${tab.shell || '/bin/sh'}${userPart}`);
  }
  headerLines.push(`# Exported: ${stamp}`, '');
  const body = stripAnsi(tab.view?.text?.() || '');
  const content = `${headerLines.join('\n')}\n${body}\n`;
  const blob = new Blob([content], { type: 'text/plain;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const safeStem =
    String(tab.label || 'terminal')
      .toLowerCase()
      .replace(/[^a-z0-9._-]+/g, '-')
      .replace(/^-+|-+$/g, '') || 'terminal';
  const safeStamp = stamp.replace(/[:.]/g, '-').slice(0, 19);
  const a = document.createElement('a');
  a.href = url;
  a.download = `kiboto-${safeStem}-${safeStamp}.log`;
  document.body.appendChild(a);
  try {
    a.click();
  } finally {
    a.remove();
    const timerId = setTimeout(() => {
      _revokeTimers.delete(timerId);
      URL.revokeObjectURL(url);
    }, REVOKE_URL_DELAY_MS);
    _revokeTimers.set(timerId, url);
  }
  showToast(t('term.exported', 'Session log downloaded'), 'success');
}

// ---- Sidebar ----

function sidebarStateKey() {
  const hostOn = Boolean(_targets?.host_shell_enabled);
  const containers = Array.isArray(_targets?.containers) ? _targets.containers : [];
  const active = activeTab();
  const activeKey = active ? `${active.kind}:${active.containerId}:${active.status}` : 'none';
  const counts = {};
  for (const tb of _tabs) {
    const k = tb.kind === 'host' ? 'host' : tb.kind === 'light' ? `light:${tb.containerId}` : tb.containerId;
    counts[k] = (counts[k] || 0) + 1;
  }
  const cKey = containers.map((c) => `${c.id}:${c.name}:${c.state || ''}:${counts[c.id] || 0}`).join(',');
  const lKey = lightMachines()
    .map((m) => `${m.name}:${m.distro}:${m.release}:${counts[`light:${m.name}`] || 0}`)
    .join(',');
  return `${_sidebarFilter}|${lKey}|${_launcherOpen ? 1 : 0}|${hostOn ? 1 : 0}|${_hostNeedsAuth ? 1 : 0}|${_shellChoice}|${_tabs.length}|${counts.host || 0}|${activeKey}|${cKey}`;
}

/** The running light machines this administrator may open (none for anyone else: the server sends none). */
function lightMachines() {
  return Array.isArray(_targets?.light_machines) ? _targets.light_machines : [];
}

const DISTRO_NAMES = {
  debian: 'Debian',
  ubuntu: 'Ubuntu',
  alpine: 'Alpine',
  fedora: 'Fedora',
  archlinux: 'Arch Linux',
};

/** "Debian 13 · Running" */
function lightLine(m) {
  const distro = DISTRO_NAMES[m.distro] || m.distro || '';
  const os = [distro, m.release].filter(Boolean).join(' ');
  return [os, t('term.lt_running', 'Running')].filter(Boolean).join(' · ');
}

function lightGroupHtml(active, filterQ = '') {
  const allLights = lightMachines();
  const lights = filterQ
    ? allLights.filter((m) =>
        String(m.name || '')
          .toLowerCase()
          .includes(filterQ)
      )
    : allLights;
  if (!lights.length) return raw('');
  const rows = lights
    .map((m) => {
      const isSelected = active?.kind === 'light' && active.containerId === m.name;
      const count = _tabs.filter((x) => x.kind === 'light' && x.containerId === m.name).length;
      return html`<button type="button" class="tm-target-row tm-light-row${isSelected ? ' is-active' : ''}" data-tm-open-light="${m.name}">
        <span class="tm-status-dot is-ok" aria-hidden="true"></span>
        <span class="tm-light-text"><span class="tm-target-name">${m.name}</span><span class="tm-light-sub">${lightLine(m)}</span></span>
        ${count > 0 ? html`<span class="tm-count-badge">${count}</span>` : raw('')}
      </button>`;
    })
    .join('');
  return html`<div class="tm-side-group">
    <div class="tm-side-heading-row">
      <span class="tm-side-heading">${t('term.lt_group', 'Light machines')}</span>
      <span class="tm-side-count">${lights.length}</span>
    </div>
    <div class="tm-target-list">${raw(rows)}</div>
  </div>`;
}

function renderSidebar() {
  const el = document.getElementById('tm-sidebar');
  if (!el) return;
  const key = sidebarStateKey();
  if (key === _lastSidebarKey) return;
  _lastSidebarKey = key;

  const hostOn = Boolean(_targets?.host_shell_enabled);
  const filterQ = _sidebarFilter.trim().toLowerCase();
  const allContainers = Array.isArray(_targets?.containers) ? _targets.containers : [];
  const containers = filterQ
    ? allContainers.filter(
        (c) =>
          String(c.name || '')
            .toLowerCase()
            .includes(filterQ) ||
          String(c.image || '')
            .toLowerCase()
            .includes(filterQ)
      )
    : allContainers;
  const active = activeTab();
  const hostActive = active?.kind === 'host';
  const hostTabs = _tabs.filter((x) => x.kind === 'host').length;

  let hostDotCls = 'is-ok';
  let hostStatusWord = t('term.status_ready', 'Ready');
  if (!hostOn) {
    hostDotCls = 'is-warn';
    hostStatusWord = t('term.status_off', 'Turned off in settings');
  } else if (_hostNeedsAuth || (active?.kind === 'host' && active.needsAuth)) {
    hostDotCls = 'is-warn';
    hostStatusWord = t('term.status_password', 'Password needed');
  }

  const shellOpts = ALLOWED_SHELLS.map(
    (sh) => html`<option value="${sh}" ${_shellChoice === sh ? raw('selected') : raw('')}>${sh}</option>`
  ).join('');

  const launcherOpts = _launcherOpen
    ? html`<div class="tm-launcher-opts">
        <div class="tm-launcher-head">
          <span class="tm-launcher-title">${t('term.start_session', 'Start a new shell')}</span>
          <button type="button" class="tm-icon-btn" data-tm-act="refresh-targets" title="${t('term.refresh', 'Refresh')}" aria-label="${t('term.refresh', 'Refresh')}">
            <svg class="ic tm-ic-sm" aria-hidden="true"><use href="#i-refresh"/></svg>
          </button>
        </div>
        <div class="tm-launcher-row">
          <label for="tm-shell-select" class="tm-field-label">${t('term.container_shell', 'Container shell:')}</label>
          <select id="tm-shell-select" class="tm-select">${raw(shellOpts)}</select>
        </div>
        <div class="tm-launcher-row">
          <label for="tm-user-input" class="tm-field-label">${t('term.container_user', 'Container user (optional):')}</label>
          <input id="tm-user-input" type="text" class="tm-input" maxlength="64" value="${_userChoice}" placeholder="${t('term.container_user_ph', 'e.g. root or 1000:1000')}" />
        </div>
      </div>`
    : raw('');

  const containerRows = containers.length
    ? containers
        .map((c) => {
          const isSelected = active?.kind === 'container' && active.containerId === c.id;
          const count = _tabs.filter((x) => x.kind === 'container' && x.containerId === c.id).length;
          const running = !c.state || c.state === 'running';
          return html`<button type="button" class="tm-target-row${isSelected ? ' is-active' : ''}" data-tm-open-cid="${c.id}" data-tm-open-name="${c.name}" title="${c.image || c.name}">
            <span class="tm-status-dot ${running ? 'is-ok' : 'is-muted'}" aria-hidden="true"></span>
            <span class="tm-target-name">${c.name}</span>
            ${count > 0 ? html`<span class="tm-count-badge">${count}</span>` : raw('')}
          </button>`;
        })
        .join('')
    : html`<p class="tm-side-empty">${t('term.no_containers', 'No running containers found.')}</p>`;

  const backBtnHtml =
    _tabs.length > 0
      ? String(
          html`<button type="button" class="tm-btn is-ghost tm-phone-close-targets" data-tm-act="show-main"><span aria-hidden="true">‹</span><span>${t('term.back_session', 'Back to session')}</span></button>`
        )
      : '';
  const scrollHtml = String(html`
      <div class="tm-side-group">
        <div class="tm-side-heading-row">
          <span class="tm-side-heading">${t('term.this_machine', 'This machine')}</span>
        </div>
        <button type="button" class="tm-host-card${hostActive ? ' is-active' : ''}" data-tm-act="open-host" title="${hostOn ? t('term.open_host', 'Open host shell') : t('term.host_off_tip', 'Enable host shell in Terminal settings')}" ${hostOn ? raw('') : raw('disabled')}>
          <span class="tm-host-head">
            <svg class="ic tm-ic-sm" aria-hidden="true"><use href="${ICON}"/></svg>
            <span class="tm-host-title">${t('term.host_shell', 'Host shell')}</span>
            ${hostTabs > 0 ? html`<span class="tm-count-badge">${hostTabs}</span>` : raw('')}
          </span>
          <span class="tm-host-status">
            <span class="tm-status-dot ${hostDotCls}" aria-hidden="true"></span>
            <span class="tm-host-status-text">${hostStatusWord}</span>
          </span>
        </button>
      </div>
      <div class="tm-side-group">
        <div class="tm-side-heading-row">
          <span class="tm-side-heading">${t('term.running_apps', 'Running apps')}</span>
          <span class="tm-side-count">${containers.length}</span>
          <button type="button" class="tm-icon-btn" data-tm-act="refresh-targets" title="${t('term.refresh', 'Refresh')}" aria-label="${t('term.refresh', 'Refresh')}">
            <svg class="ic tm-ic-sm" aria-hidden="true"><use href="#i-refresh"/></svg>
          </button>
        </div>
        <div class="tm-target-list">${raw(containerRows)}</div>
      </div>
      ${lightGroupHtml(active, filterQ)}
  `);

  const hasBackStr = String(_tabs.length > 0);
  const backKey = `${hasBackStr}:${_tabs.length > 0 ? t('term.back_session', 'Back to session') : ''}`;
  const newSessionLabel = t('term.new_session', 'New session');
  const filterPh = t('term.filter_targets_ph', 'Filter targets…');
  const paletteTip = t('term.jump_palette_tip', 'Quick jump (Ctrl+K)');
  const auditNote = t('term.audit_note', 'Sessions are recorded in History.');

  const existingFilter = /** @type {HTMLInputElement | null} */ (el.querySelector('#tm-side-filter'));
  const existingScroll = /** @type {HTMLElement | null} */ (el.querySelector('.tm-side-scroll'));
  if (!existingFilter || !existingScroll) {
    el.innerHTML = html`
      <div class="tm-side-top">
        <div class="tm-side-back-slot" data-has-back="${backKey}">${raw(backBtnHtml)}</div>
        <button type="button" class="tm-btn is-primary is-block tm-new-btn" data-tm-act="toggle-launcher" aria-pressed="${_launcherOpen ? 'true' : 'false'}">
          <svg class="ic tm-ic-sm" aria-hidden="true"><use href="#i-plus"/></svg>
          <span>${newSessionLabel}</span>
        </button>
        <div class="tm-side-search">
          <input id="tm-side-filter" type="search" class="tm-input tm-side-search-input" value="${_sidebarFilter}" placeholder="${filterPh}" aria-label="${filterPh}" />
          <button type="button" class="tm-icon-btn tm-palette-trigger" data-tm-act="open-palette" title="${paletteTip}" aria-label="${paletteTip}">
            <svg class="ic tm-ic-sm" aria-hidden="true"><use href="#i-search"/></svg>
          </button>
        </div>
        <div class="tm-launcher-slot">${launcherOpts}</div>
      </div>
      <div class="tm-side-scroll">${raw(scrollHtml)}</div>
      <div class="tm-side-foot">
        <svg class="ic tm-ic-sm" aria-hidden="true"><use href="#i-shield"/></svg>
        <span>${auditNote}</span>
      </div>
    `;
    return;
  }

  // Keep #tm-side-filter mounted in place so typing never destroys focus, selection, or IME state
  const backSlot = /** @type {HTMLElement | null} */ (el.querySelector('.tm-side-back-slot'));
  if (backSlot && backSlot.dataset.hasBack !== backKey) {
    backSlot.dataset.hasBack = backKey;
    backSlot.innerHTML = backBtnHtml;
  }
  const toggleBtn = el.querySelector('[data-tm-act="toggle-launcher"]');
  if (toggleBtn) {
    toggleBtn.setAttribute('aria-pressed', _launcherOpen ? 'true' : 'false');
    const toggleSpan = toggleBtn.querySelector('span');
    if (toggleSpan && toggleSpan.textContent !== newSessionLabel) toggleSpan.textContent = newSessionLabel;
  }
  if (existingFilter.placeholder !== filterPh) existingFilter.placeholder = filterPh;
  if (existingFilter.getAttribute('aria-label') !== filterPh) existingFilter.setAttribute('aria-label', filterPh);
  const paletteBtn = el.querySelector('.tm-palette-trigger');
  if (paletteBtn) {
    if (paletteBtn.getAttribute('title') !== paletteTip) paletteBtn.setAttribute('title', paletteTip);
    if (paletteBtn.getAttribute('aria-label') !== paletteTip) paletteBtn.setAttribute('aria-label', paletteTip);
  }
  const footSpan = el.querySelector('.tm-side-foot span');
  if (footSpan && footSpan.textContent !== auditNote) footSpan.textContent = auditNote;

  const launcherSlot = /** @type {HTMLElement | null} */ (el.querySelector('.tm-launcher-slot'));
  if (launcherSlot) {
    const launcherKey = `${_launcherOpen ? 1 : 0}:${_shellChoice}:${_userChoice}:${t('term.start_session', 'Start a new shell')}`;
    const userFocused = document.activeElement?.id === 'tm-user-input';
    if (!userFocused && launcherSlot.dataset.key !== launcherKey) {
      launcherSlot.dataset.key = launcherKey;
      launcherSlot.innerHTML = String(launcherOpts);
    }
  }
  if (document.activeElement !== existingFilter && existingFilter.value !== _sidebarFilter) {
    existingFilter.value = _sidebarFilter;
  }
  existingScroll.innerHTML = scrollHtml;
}

function syncStageVisibility() {
  const stage = document.getElementById('tm-stage');
  if (!stage) return;
  const empty = stage.querySelector('#tm-empty-state');
  if (!_tabs.length) {
    const hostOn = Boolean(_targets?.host_shell_enabled);
    const hasContainers = Array.isArray(_targets?.containers) && _targets.containers.length > 0;
    const background = _targets?.keep_sessions ? _sessionsState.sessions : [];
    const emptyKey = `empty:${hostOn ? 1 : 0}:${hasContainers ? 1 : 0}:${background.map((r) => `${r.id}/${r.name}/${r.viewers}`).join(',')}`;
    if (!empty || _lastEmptyKey !== emptyKey) {
      empty?.remove();
      _lastEmptyKey = emptyKey;
      const wrap = document.createElement('div');
      wrap.id = 'tm-empty-state';
      wrap.className = 'tm-empty';
      wrap.innerHTML = hostOn
        ? html`<div class="tm-empty-card">
            <span class="tm-empty-icon" aria-hidden="true">
              <svg class="ic tm-empty-svg"><use href="${ICON}"/></svg>
            </span>
            <h3 class="tm-empty-title">${t('term.empty_title', 'No active terminal tabs')}</h3>
            <p class="tm-empty-sub">${t('term.gate_ready_body', 'Pick a running app from the sidebar, or unlock a shell on this machine. Host sessions ask for your administrator password and are recorded in History.')}</p>
            ${sess.emptySessionsHtml(background)}
            <div class="tm-empty-actions">
              <button type="button" class="tm-btn is-primary" data-tm-act="open-host">${t('term.unlock_host', 'Unlock host shell')}</button>
              <button type="button" class="tm-btn is-ghost tm-phone-pick" data-tm-act="show-targets">${t('term.choose_container', 'Choose a container…')}</button>
            </div>
          </div>`
        : html`<div class="tm-empty-card">
            <span class="tm-empty-icon is-warn" aria-hidden="true">
              <svg class="ic tm-empty-svg"><use href="#i-shield"/></svg>
            </span>
            <h3 class="tm-empty-title">${t('term.gate_off_title', 'Host shell is turned off')}</h3>
            <p class="tm-empty-sub">${t('term.gate_off_body', 'Host shell access starts off in Companion mode. Turn it on with your administrator password, or pick a running app from the sidebar.')}</p>
            ${sess.emptySessionsHtml(background)}
            <div class="tm-empty-actions">
              <button type="button" class="tm-btn is-primary" data-tm-act="toggle-host-setting">${t('term.enable_host', 'Enable host shell')}</button>
              <button type="button" class="tm-btn is-ghost" data-tm-act="toggle-settings">${t('term.settings', 'Settings')}</button>
              <button type="button" class="tm-btn is-ghost tm-phone-pick" data-tm-act="show-targets">${t('term.choose_container', 'Choose a container…')}</button>
            </div>
          </div>`;
      stage.appendChild(wrap);
    }
  } else if (empty) {
    empty.remove();
    _lastEmptyKey = '';
  }
  applyPaneLayout();
  for (const tab of _tabs) {
    if (!tab.paneEl || tab.boxEl?.hidden) continue;
    tab.view?.refit?.();
    if (tab.id === _activeId && !_searchOpen && !_renamingTabId && !_pendingPaste && !_splitMenuOpen) {
      tab.view?.focus?.();
    }
  }
}

/** "Debian 13" for a new pane's list. */
function lightOs(m) {
  return [DISTRO_NAMES[m.distro] || m.distro || '', m.release].filter(Boolean).join(' ');
}

/** Shows the focused tab's panes where its layout puts them (or one at a time), their heads, the dividers between
 *  them, the new panes' lists and the pane switcher. */
function applyPaneLayout() {
  const stage = document.getElementById('tm-stage');
  if (!stage) return;
  const gid = activeGroupId();
  const group = _groups.get(gid);
  const leaves = group ? panes.leafIds(group.tree) : [];
  const onlyOne = onePaneAtATime(group);
  const split = !onlyOne && leaves.length > 1;
  stage.classList.toggle('is-split', split);
  const places = split && group ? panes.layoutBoxes(group.tree) : null;
  const shownAlone = leaves.includes(_activeId) ? _activeId : leaves[0] || '';
  for (const box of /** @type {NodeListOf<HTMLElement>} */ (stage.querySelectorAll('[data-tm-box]'))) {
    const id = box.dataset.tmBox || '';
    const shown = leaves.includes(id) && (split || leaves.length === 1 || id === shownAlone);
    box.hidden = !shown;
    box.classList.toggle('is-focused', split && id === _activeId);
    const place = places?.panes[id];
    if (place) {
      box.style.setProperty('--tm-pane-x', `${place.x}%`);
      box.style.setProperty('--tm-pane-y', `${place.y}%`);
      box.style.setProperty('--tm-pane-w', `${place.w}%`);
      box.style.setProperty('--tm-pane-h', `${place.h}%`);
    }
    const head = /** @type {HTMLElement | null} */ (box.querySelector('.tm-pane-head'));
    const picker = _pickers.get(id);
    const tab = picker ? null : _tabs.find((x) => x.id === id);
    const kind = picker ? 'picker' : tab?.kind || '';
    if (box.dataset.tmKind !== kind) box.dataset.tmKind = kind;
    if (head) {
      head.hidden = !split;
      if (head.dataset.tmKind !== kind) head.dataset.tmKind = kind;
      const words = String(
        panes.paneHeadHtml({
          id,
          label: tab?.label || '',
          status: tab?.status || '',
          kind,
          picker: Boolean(picker),
        })
      );
      if (split && head.dataset.key !== words) {
        head.dataset.key = words;
        head.innerHTML = words;
      }
    }
    const slot = picker ? box.querySelector('.tm-pick-slot') : null;
    if (slot && shown) {
      const list = String(
        panes.pickerHtml({
          pick: id,
          hostOn: Boolean(_targets?.host_shell_enabled),
          apps: Array.isArray(_targets?.containers) ? _targets.containers : [],
          lights: lightMachines(),
          prefer: picker.prefer,
          lightLine: lightOs,
        })
      );
      if (/** @type {HTMLElement} */ (slot).dataset.key !== list) {
        /** @type {HTMLElement} */ (slot).dataset.key = list;
        slot.innerHTML = list;
      }
    }
  }
  renderDividers(stage, split && places ? places.dividers : []);
  renderPaneSwitch(onlyOne && leaves.length > 1 ? leaves : [], shownAlone);
}

/** The dividers between the focused tab's panes: dragged, or moved with the arrow keys. */
function renderDividers(stage, dividers) {
  const key = dividers.map((d) => `${d.path}:${d.dir}`).join(',');
  if (key !== _lastDividerKey || stage.querySelectorAll('.tm-divider').length !== dividers.length) {
    _lastDividerKey = key;
    for (const old of stage.querySelectorAll('.tm-divider')) old.remove();
    for (const d of dividers) {
      const el = document.createElement('div');
      el.className = `tm-divider is-${d.dir}`;
      el.setAttribute('role', 'separator');
      el.setAttribute('tabindex', '0');
      el.setAttribute('aria-orientation', d.dir === 'row' ? 'vertical' : 'horizontal');
      el.setAttribute('aria-label', panes.dividerLabel());
      el.setAttribute('aria-valuemin', '15');
      el.setAttribute('aria-valuemax', '85');
      el.dataset.tmDivider = d.path;
      stage.appendChild(el);
    }
  }
  for (const d of dividers) {
    const el = /** @type {HTMLElement | null} */ (stage.querySelector(`.tm-divider[data-tm-divider="${d.path}"]`));
    if (!el) continue;
    el.setAttribute('aria-valuenow', String(Math.round(d.ratio * 100)));
    el.style.setProperty('--tm-div-x', `${d.x}%`);
    el.style.setProperty('--tm-div-y', `${d.y}%`);
    el.style.setProperty('--tm-div-w', `${d.w}%`);
    el.style.setProperty('--tm-div-h', `${d.h}%`);
  }
}

/** While a split tab shows one pane at a time, these buttons choose which. */
function renderPaneSwitch(leaves, current) {
  const el = document.getElementById('tm-pane-switch');
  if (!el) return;
  const list = leaves.map((id) => {
    const tab = _tabs.find((x) => x.id === id);
    return { id, label: tab?.label || '', status: tab?.status || '', picker: _pickers.has(id) };
  });
  const key = list.length ? `${current}|${JSON.stringify(list)}` : '';
  el.hidden = !list.length;
  if (key === _lastSwitchKey) return;
  _lastSwitchKey = key;
  el.innerHTML = list.length ? String(panes.switcherHtml(list, current)) : '';
}

function refitActivePanes() {
  for (const tab of _tabs) if (tab.groupId === activeGroupId() && !tab.boxEl?.hidden) tab.view?.refit?.();
}

/** A divider moved to `ratio` of its split: the panes follow at once. */
function moveDivider(path, ratio, { refit = true } = {}) {
  const group = _groups.get(activeGroupId());
  if (!group) return;
  group.tree = panes.setRatio(group.tree, path, ratio);
  applyPaneLayout();
  if (refit) refitActivePanes();
}

/** Dragging a divider: where the pointer is, as a share of the split the divider belongs to. */
function wireDividerDrag(stage) {
  const flushDrag = (refitNow = false) => {
    if (!_drag) return;
    _drag.rafId = 0;
    if (_drag.pendingRatio !== null) {
      const ratio = _drag.pendingRatio;
      _drag.pendingRatio = null;
      moveDivider(_drag.path, ratio, { refit: false });
      const now = Date.now();
      if (refitNow || (now - _drag.startAt >= 120 && now - _drag.lastRefitAt >= 120)) {
        _drag.lastRefitAt = now;
        refitActivePanes();
      }
    } else if (refitNow) {
      refitActivePanes();
    }
  };
  const stop = (e) => {
    if (!_drag) return;
    const d = _drag;
    if (d.rafId && typeof cancelAnimationFrame === 'function') {
      cancelAnimationFrame(d.rafId);
      d.rafId = 0;
    }
    if (d.pendingRatio !== null) {
      moveDivider(d.path, d.pendingRatio, { refit: false });
      d.pendingRatio = null;
    }
    d.el.classList.remove('is-dragging');
    d.el.removeEventListener('lostpointercapture', stop);
    window.removeEventListener('blur', stop);
    const pid = e && e.pointerId !== undefined ? e.pointerId : d.pointerId;
    try {
      if (pid !== undefined && pid !== null) d.el.releasePointerCapture?.(pid);
    } catch (_) {}
    _drag = null;
    refitActivePanes();
  };
  stage.addEventListener('pointerdown', (e) => {
    const target = /** @type {HTMLElement | null} */ (e.target);
    const div = /** @type {HTMLElement | null} */ (target?.closest?.('.tm-divider'));
    if (div) {
      const group = _groups.get(activeGroupId());
      const place = group ? panes.layoutBoxes(group.tree).dividers.find((d) => d.path === div.dataset.tmDivider) : null;
      if (!place) return;
      e.preventDefault();
      const now = Date.now();
      _drag = {
        path: place.path,
        dir: place.dir,
        area: place.area,
        el: div,
        rect: stage.getBoundingClientRect(),
        pointerId: e.pointerId,
        pendingRatio: /** @type {number | null} */ (null),
        rafId: 0,
        startAt: now,
        lastRefitAt: now,
      };
      try {
        div.setPointerCapture?.(e.pointerId);
      } catch (_) {}
      div.addEventListener('lostpointercapture', stop);
      window.addEventListener('blur', stop);
      div.classList.add('is-dragging');
      return;
    }
    const box = /** @type {HTMLElement | null} */ (target?.closest?.('[data-tm-box]'));
    const leaf = box?.dataset.tmBox || '';
    if (leaf && !target?.closest?.('[data-tm-pane-close]')) {
      if (leaf !== _activeId) setActiveTab(leaf, { pressed: true });
      else sendTabFocus(activeTab());
    }
  });
  stage.addEventListener('mousedown', (e) => {
    // a pane's × closes its pane without giving it the focus first
    if (/** @type {HTMLElement | null} */ (e.target)?.closest?.('[data-tm-pane-close]')) e.preventDefault();
  });
  stage.addEventListener('pointermove', (e) => {
    if (!_drag) return;
    const rect = _drag.rect && _drag.rect.width && _drag.rect.height ? _drag.rect : stage.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const a = _drag.area;
    _drag.pendingRatio =
      _drag.dir === 'row'
        ? ((e.clientX - rect.left) / rect.width - a.x / 100) / (a.w / 100)
        : ((e.clientY - rect.top) / rect.height - a.y / 100) / (a.h / 100);
    if (_drag.rafId) return;
    if (typeof requestAnimationFrame === 'function') {
      _drag.rafId = requestAnimationFrame(() => flushDrag(false));
    } else {
      flushDrag(false);
    }
  });
  stage.addEventListener('pointerup', stop);
  stage.addEventListener('pointercancel', stop);
  stage.addEventListener('keydown', (e) => {
    const div = /** @type {HTMLElement | null} */ (
      /** @type {HTMLElement | null} */ (e.target)?.closest?.('.tm-divider')
    );
    if (!div) return;
    const group = _groups.get(activeGroupId());
    const split = group ? panes.splitAt(group.tree, div.dataset.tmDivider || '') : null;
    if (!split) return;
    const back = split.dir === 'row' ? 'ArrowLeft' : 'ArrowUp';
    const fwd = split.dir === 'row' ? 'ArrowRight' : 'ArrowDown';
    if (e.key !== back && e.key !== fwd) return;
    e.preventDefault();
    moveDivider(div.dataset.tmDivider || '', split.ratio + (e.key === fwd ? panes.RATIO_STEP : -panes.RATIO_STEP));
    /** @type {HTMLElement | null} */ (
      stage.querySelector(`.tm-divider[data-tm-divider="${div.dataset.tmDivider}"]`)
    )?.focus();
  });
  stage.addEventListener('focusin', (e) => {
    const box = /** @type {HTMLElement | null} */ (
      /** @type {HTMLElement | null} */ (e.target)?.closest?.('[data-tm-box]')
    );
    const leaf = box?.dataset.tmBox || '';
    if (leaf && leaf !== _activeId && _groups.has(groupOfLeaf(leaf))) setActiveTab(leaf);
  });
}

function renderTabs() {
  const el = document.getElementById('tm-tabs');
  if (!el) return;
  const activeGid = activeGroupId();
  const flags = (gid) => {
    const members = _tabs.filter((x) => x.groupId === gid);
    const selected = gid === activeGid;
    return {
      selected,
      bell: !selected && members.some((x) => x.hasBell),
      activity: !selected && members.some((x) => x.hasActivity),
    };
  };
  const activeRename = _renamingTabId
    ? el.querySelector(`[data-tm-tab-editing="${_renamingTabId}"] #tm-tab-rename-input`)
    : null;
  if (activeRename) {
    for (const gid of _groups.keys()) {
      if (gid === _renamingTabId) continue;
      const btn = el.querySelector(`[data-tm-tab="${gid}"]`);
      if (!btn) continue;
      const f = flags(gid);
      btn.classList.toggle('has-bell', f.bell);
      btn.classList.toggle('has-activity', f.activity);
    }
    return;
  }
  el.innerHTML = [..._groups.entries()]
    .map(([gid, group]) => {
      const tab = groupTab(gid);
      const label = tab?.label || panes.newPaneText();
      const status = tab?.status || 'closed';
      const { selected, bell, activity } = flags(gid);
      const count = panes.leafIds(group.tree).length;
      const dotCls = status === 'open' ? ' is-ok' : status === 'connecting' ? ' is-warn' : ' is-muted';
      if (_renamingTabId === gid) {
        return html`<div class="tm-tab is-active is-renaming" role="presentation" data-tm-tab-editing="${gid}">
          <span class="tm-status-dot${dotCls}" aria-hidden="true"></span>
          <input type="text" class="tm-tab-rename-input" id="tm-tab-rename-input" maxlength="${MAX_TAB_LABEL_LEN}" value="${label}" aria-label="${t('term.tab_rename_label', 'Rename session tab')}" />
        </div>`;
      }
      const badge = bell
        ? html`<svg class="ic tm-ic-xs tm-tab-bell" aria-hidden="true"><use href="#i-bell"/></svg>`
        : activity
          ? html`<span class="tm-tab-activity" aria-hidden="true"></span>`
          : raw('');
      const tip = bell
        ? t('term.tab_bell_tip', 'Bell alert in {name}', { name: label })
        : activity
          ? t('term.tab_activity_tip', 'New output in {name}', { name: label })
          : `${label} — ${t('term.tab_rename_hint', 'Double-click to rename')}`;
      const kind = tab?.kind || 'picker';
      return html`<button type="button" class="tm-tab${selected ? ' is-active' : ''}${bell ? ' has-bell' : ''}${activity ? ' has-activity' : ''}" role="tab" aria-selected="${selected ? 'true' : 'false'}" aria-current="${selected ? 'page' : 'false'}" tabindex="${selected ? '0' : '-1'}" data-tm-tab="${gid}" data-tm-kind="${kind}" title="${tip}">
        <span class="tm-status-dot${dotCls}" aria-hidden="true"></span>
        <span class="tm-tab-name">${label}</span>
        ${panes.countBadgeHtml(count)}
        ${badge}
        <span class="tm-tab-close" data-tm-close="${gid}" title="${t('term.close_tab', 'Close {name}', { name: label })}" aria-hidden="true">×</span>
      </button>`;
    })
    .join('');
  if (_renamingTabId) {
    const renameInput = /** @type {HTMLInputElement | null} */ (document.getElementById('tm-tab-rename-input'));
    if (renameInput) {
      renameInput.focus();
      renameInput.select();
    }
  }
}

function commitTabRename(save) {
  if (!_renamingTabId) return;
  const tabId = _renamingTabId;
  const input = /** @type {HTMLInputElement | null} */ (document.getElementById('tm-tab-rename-input'));
  _renamingTabId = '';
  if (save && input) {
    const nextLabel = input.value.trim().slice(0, MAX_TAB_LABEL_LEN);
    const tab = groupTab(tabId) || _tabs.find((x) => x.id === tabId);
    if (tab && nextLabel) {
      tab.label = nextLabel;
      if (tab.keep && tab.sid && !tab.ended) renameKeptSession(tab.sid, nextLabel);
    }
  }
  renderTabs();
  renderStatusBar();
  activeTab()?.view?.focus?.();
}

function renderToolbar() {
  const el = document.getElementById('tm-toolbar');
  if (!el) return;
  const tab = activeTab();
  let statusText = t('term.idle', 'No session');
  let statusCls = ' is-muted';
  if (tab) {
    if (tab.status === 'open') {
      statusText = t('term.connected', 'Connected');
      statusCls = ' is-open';
    } else if (tab.status === 'connecting') {
      statusText = tab.hasConnectedBefore
        ? t('term.status_reconnecting', 'Reconnecting')
        : t('term.connecting', 'Connecting…');
      statusCls = ' is-warn';
    } else {
      statusText = t('term.status_closed', 'Closed');
      statusCls = ' is-closed';
    }
  }
  const hasTab = Boolean(tab);
  const primaryAct =
    tab?.status === 'closed'
      ? html`<button type="button" class="tm-btn is-primary" data-tm-act="reconnect">${tab.kind === 'host' && tab.needsAuth ? t('term.unlock_host', 'Unlock host shell') : t('term.reconnect', 'Reconnect')}</button>`
      : raw('');

  el.innerHTML = html`
    <span class="tm-status-pill${statusCls}">
      <span class="tm-status-dot${tab?.status === 'open' ? ' is-ok' : tab?.status === 'connecting' ? ' is-warn' : ' is-muted'}" aria-hidden="true"></span>
      <span>${statusText}</span>
    </span>
    <div class="tm-tool-group">
      <button type="button" class="tm-btn is-ghost" data-tm-act="toggle-search" data-mobile-overflow="1" aria-pressed="${_searchOpen ? 'true' : 'false'}" title="${hasTab ? t('term.find_tip', 'Find in output (Ctrl+Shift+F)') : t('term.idle', 'No session')}" ${hasTab ? raw('') : raw('disabled')}>
        <svg class="ic tm-ic-sm" aria-hidden="true"><use href="#i-search"/></svg>
        <span>${t('term.find', 'Find')}</span>
      </button>
      <button type="button" class="tm-btn is-ghost" data-tm-act="clear" data-mobile-overflow="1" title="${hasTab ? t('term.clear', 'Clear') : t('term.idle', 'No session')}" ${hasTab ? raw('') : raw('disabled')}>${t('term.clear', 'Clear')}</button>
      <button type="button" class="tm-btn is-ghost" data-tm-act="copy" data-mobile-overflow="1" title="${hasTab ? t('term.copy_output', 'Copy output') : t('term.idle', 'No session')}" ${hasTab ? raw('') : raw('disabled')}>${t('term.copy', 'Copy')}</button>
      <button type="button" class="tm-btn is-ghost" data-tm-act="export-log" data-mobile-overflow="1" title="${hasTab ? t('term.export_log_tip', 'Download session transcript (.log)') : t('term.idle', 'No session')}" ${hasTab ? raw('') : raw('disabled')}>
        <svg class="ic tm-ic-sm" aria-hidden="true"><use href="#i-save"/></svg>
        <span>${t('term.export_log', 'Export log')}</span>
      </button>
      ${splitControl()}
      <div class="tm-font-group" role="group" aria-label="${t('term.font_size', 'Text size')}">
        <button type="button" class="tm-btn is-ghost tm-font-btn" data-tm-act="font-down" data-mobile-overflow="1" title="${t('term.font_smaller', 'Smaller text')}" ${_prefs.fontSize <= MIN_FONT ? raw('disabled') : raw('')}>${t('term.font_down', 'A-')}</button>
        <span class="tm-font-val" aria-hidden="true">${_prefs.fontSize}</span>
        <button type="button" class="tm-btn is-ghost tm-font-btn" data-tm-act="font-up" data-mobile-overflow="1" title="${t('term.font_larger', 'Larger text')}" ${_prefs.fontSize >= MAX_FONT ? raw('disabled') : raw('')}>${t('term.font_up', 'A+')}</button>
      </div>
      <button type="button" class="tm-btn is-ghost" data-tm-act="toggle-quick" data-mobile-overflow="1" aria-pressed="${_quickOpen ? 'true' : 'false'}">${t('term.quick_checks', 'Quick checks')}</button>
      ${_targets?.keep_sessions ? raw(sess.sessionsButtonHtml(backgroundCount(), _sessionsOpen)) : raw('')}
      ${tab?.keep && tab.sid && !tab.ended ? raw(sess.endTabButtonHtml()) : raw('')}
      <button type="button" class="tm-btn is-ghost" data-tm-act="toggle-settings" data-mobile-overflow="1" aria-pressed="${_settingsOpen ? 'true' : 'false'}">${t('term.settings', 'Settings')}</button>
    </div>
    ${primaryAct}
  `;
  _overflowBar?.sync();
}

/** The Split button and, while it is open, its menu (not on phones: a split tab shows one pane there). */
function splitControl() {
  if (isPhone()) return raw('');
  const gid = activeGroupId();
  const open = _splitMenuOpen && Boolean(gid);
  return html`<span class="tm-split-wrap">
    ${panes.splitButtonHtml({ open, disabled: !gid })}
    ${open ? panes.splitMenuHtml({ count: groupLeaves(gid).length }) : raw('')}
  </span>`;
}

function renderTouchKeys() {
  const win = document.getElementById(WIN_ID);
  if (win) win.dataset.touchBar = _prefs.touchBar;
  const el = document.getElementById('tm-touch-keys');
  if (!el) return;
  const tab = activeTab();
  const ready = Boolean(tab && tab.status === 'open');
  const disTitle = t('term.connect_first', 'Connect a terminal tab first');
  el.innerHTML = TOUCH_KEYS.map((k) => {
    if (k.stickyCtrl) {
      return html`<button type="button" class="tm-touch-key" data-tm-act="toggle-sticky-ctrl" aria-pressed="${_stickyCtrl ? 'true' : 'false'}" title="${ready ? k.title() : disTitle}" ${ready ? raw('') : raw('disabled')}>${k.label()}</button>`;
    }
    if (k.action === 'paste') {
      return html`<button type="button" class="tm-touch-key" data-tm-act="touch-paste" title="${ready ? k.title() : disTitle}" aria-label="${k.title()}" ${ready ? raw('') : raw('disabled')}>${k.label()}</button>`;
    }
    return html`<button type="button" class="tm-touch-key" data-tm-key="${k.id}" title="${ready ? k.title() : disTitle}" aria-label="${k.title()}" ${ready ? raw('') : raw('disabled')}>${k.label()}</button>`;
  }).join('');
}

function renderStatusBar() {
  const el = document.getElementById('tm-statusbar');
  if (!el) return;
  const tab = activeTab();
  const idleMin = Math.max(1, Math.round(Number(_targets?.idle_timeout_seconds || 900) / 60));
  const leaves = groupLeaves(activeGroupId());
  const paneOf = leaves.length > 1 ? panes.paneOfText(leaves.indexOf(_activeId) + 1, leaves.length) : '';
  const targetLabel = _pickers.has(_activeId)
    ? panes.newPaneText()
    : !tab
      ? t('term.idle', 'No session')
      : tab.kind === 'host'
        ? tab.label || t('term.host_shell', 'Host shell')
        : tab.kind === 'light'
          ? t('term.lt_status', 'Light machine · {name}', { name: tab.containerId })
          : `${tab.label} · ${tab.shell || '/bin/sh'}${tab.user ? ` · ${tab.user}` : ''}`;
  const dims = tab && tab.cols > 0 && tab.rows > 0 ? `${tab.cols} × ${tab.rows}` : '';
  const screens = tab?.keep && tab.status === 'open' ? sess.screensText(tab.viewers) : '';
  el.innerHTML = html`
    <div class="tm-status-left">
      <span class="tm-status-target">${targetLabel}</span>
      ${dims ? html`<span class="tm-status-sep" aria-hidden="true">·</span><span class="tm-status-dims">${dims}</span>` : raw('')}
      ${screens ? html`<span class="tm-status-sep" aria-hidden="true">·</span><span class="tsess-screens" role="status">${screens}</span>` : raw('')}
      ${paneOf ? html`<span class="tm-status-sep" aria-hidden="true">·</span><span class="tm-status-pane">${paneOf}</span>` : raw('')}
    </div>
    <div class="tm-status-right">
      <span class="tm-status-idle">${t('term.idle_status', 'Idle timeout: {min}m', { min: idleMin })}</span>
      <span class="tm-status-sep" aria-hidden="true">·</span>
      <span class="tm-status-audit">
        <span class="tm-status-dot is-ok" aria-hidden="true"></span>
        <span>${t('term.audit_short', 'Recorded in History')}</span>
      </span>
    </div>
  `;
}

function renderBanner() {
  const slot = document.getElementById('tm-banner-slot');
  if (!slot) return;
  if (!_errorMsg) {
    slot.innerHTML = '';
    return;
  }
  slot.innerHTML = html`<div class="tm-banner" role="alert">
    <span class="tm-banner-msg">${_errorMsg}</span>
    <button type="button" class="tm-btn is-ghost" data-tm-act="dismiss-error">${t('term.dismiss', 'Dismiss')}</button>
  </div>`;
}

function panelStateKey() {
  const hostOn = Boolean(_targets?.host_shell_enabled);
  const idle = Number(_targets?.idle_timeout_seconds || 900);
  const keep = `${_targets?.keep_sessions ? 1 : 0}:${_targets?.background_limit_seconds || 0}`;
  return `${_settingsOpen ? 1 : 0}|${hostOn ? 1 : 0}|${idle}|${keep}|${_prefs.cursorStyle}|${_prefs.themeMode}|${_prefs.touchBar}|${_prefs.copyOnSelect ? 1 : 0}|${_prefs.confirmMultiLinePaste ? 1 : 0}`;
}

function renderPanel() {
  const slot = document.getElementById('tm-panel-slot');
  if (!slot) return;
  const key = panelStateKey();
  if (key === _lastPanelKey) return;
  _lastPanelKey = key;
  if (!_settingsOpen) {
    slot.innerHTML = '';
    return;
  }
  const hostOn = Boolean(_targets?.host_shell_enabled);
  const idle = Number(_targets?.idle_timeout_seconds || 900);
  const opt = (secs, label) =>
    html`<option value="${secs}" ${idle === secs ? raw('selected') : raw('')}>${label}</option>`;
  const customOpt = IDLE_PRESETS.includes(idle)
    ? raw('')
    : opt(idle, t('term.idle_custom', '{min} minutes', { min: Math.max(1, Math.round(idle / 60)) }));
  const sel = (id, label, options) =>
    html`<div class="tm-set-row">
      ${raw(uiField({ id, label, control: String(html`<select id="${id}" class="tz-select-input tm-set-select">${options}</select>`) }))}
    </div>`;
  const opts = (current, pairs) =>
    pairs.map(
      ([value, label]) =>
        html`<option value="${value}" ${current === value ? raw('selected') : raw('')}>${label}</option>`
    );
  slot.innerHTML = html`<div class="tm-settings-wrap">
    <div class="tm-settings-card">
      <div class="tm-settings-head">
        <strong class="tm-panel-title">${t('term.settings_title', 'Terminal settings')}</strong>
        <button type="button" class="tm-icon-btn" data-tm-act="toggle-settings" title="${t('term.close_panel', 'Close')}" aria-label="${t('term.close_panel', 'Close')}">×</button>
      </div>
      <div class="tm-set-grid">
        <div class="tm-set-col">
          ${raw(sess.switchRowHtml('tm-set-host', t('term.host_shell', 'Host shell'), 'toggle-host-setting', hostOn))}
          ${sel(
            'tm-idle-select',
            t('term.idle_timeout', 'Auto-close idle host sessions'),
            html`${customOpt}${opt(300, t('term.idle_5m', '5 minutes'))}${opt(900, t('term.idle_15m', '15 minutes'))}${opt(1800, t('term.idle_30m', '30 minutes'))}${opt(3600, t('term.idle_60m', '60 minutes'))}`
          )}
          ${raw(sess.keepSettingsHtml(_targets?.keep_sessions, _targets?.background_limit_seconds))}
        </div>
        <div class="tm-set-col">
          ${sel(
            'tm-cursor-select',
            t('term.pref_cursor', 'Cursor'),
            opts(_prefs.cursorStyle, [
              ['block', t('term.cursor_block', 'Block')],
              ['bar', t('term.cursor_bar', 'Bar')],
              ['underline', t('term.cursor_underline', 'Underline')],
            ])
          )}
          ${sel(
            'tm-theme-select',
            t('term.pref_theme', 'Console theme'),
            opts(_prefs.themeMode, [
              ['dark-console', t('term.theme_dark', 'Dark console')],
              ['match-app', t('term.theme_match', 'Match app')],
            ])
          )}
          ${sel(
            'tm-touchbar-select',
            t('term.pref_touch_bar', 'Touch keys'),
            opts(_prefs.touchBar, [
              ['auto', t('term.touch_auto', 'Auto')],
              ['on', t('term.touch_on', 'Always on')],
              ['off', t('term.touch_off', 'Off')],
            ])
          )}
          ${raw(sess.switchRowHtml('tm-set-paste', t('term.pref_paste_guard', 'Confirm multi-line paste'), 'toggle-paste-guard', _prefs.confirmMultiLinePaste))}
          ${raw(sess.switchRowHtml('tm-set-copy', t('term.pref_copy_select', 'Copy on select'), 'toggle-copy-select', _prefs.copyOnSelect))}
        </div>
      </div>
      <p class="tm-panel-sub tm-set-foot">${t('term.settings_note', 'Host shells always ask for your administrator password and are logged in History.')}</p>
    </div>
  </div>`;
}

// ---- Quick Checks & Saved Snippets Drawer ----

function quickCheckLabel(item) {
  const fn = QUICK_CHECK_LABEL_KEYS[item.id];
  return fn ? fn() : item.label;
}

function quickCheckDesc(item) {
  const fn = QUICK_CHECK_DESC_KEYS[item.id];
  return fn ? fn() : item.description || '';
}

function quickCheckGroup(item) {
  if (item.group) return item.group;
  if (QUICK_CHECK_GROUP_MAP[item.id]) return QUICK_CHECK_GROUP_MAP[item.id];
  const cmd = String(item.cmd || '').toLowerCase();
  if (cmd.startsWith('docker')) return 'docker';
  if (cmd.startsWith('ip ') || cmd.startsWith('ss ') || cmd.startsWith('netstat')) return 'network';
  if (cmd.startsWith('df ') || cmd.startsWith('zpool') || cmd.startsWith('lsblk')) return 'storage';
  return 'system';
}

function scopeLabel(scope) {
  if (scope === 'host') return t('term.scope_host', 'Host only');
  if (scope === 'container') return t('term.scope_container', 'Containers only');
  return t('term.scope_both', 'Host & containers');
}

function renderSnippetsBody(ready) {
  const filtered = _snippets.filter((s) => _snippetScopeFilter === 'all' || s.scope === _snippetScopeFilter);
  const disTitle = t('term.connect_first', 'Connect a terminal tab first');

  const formHtml = _snippetFormOpen
    ? html`<form class="tm-snippet-form" id="tm-snippet-form">
        <div class="tm-snippet-field">
          <label for="tm-snip-title" class="tm-field-label">${t('term.snippet_title', 'Title')}</label>
          <input id="tm-snip-title" type="text" class="tm-input" maxlength="80" value="${_snippetDraftTitle}" placeholder="${t('term.snippet_title_ph', 'e.g. Tail system logs')}" required />
        </div>
        <div class="tm-snippet-field">
          <label for="tm-snip-cmd" class="tm-field-label">${t('term.snippet_cmd', 'Command')}</label>
          <textarea id="tm-snip-cmd" class="tm-textarea" maxlength="1000" rows="3" placeholder="${t('term.snippet_cmd_ph', 'Enter command to insert or run')}" required>${_snippetDraftCmd}</textarea>
        </div>
        <div class="tm-snippet-field">
          <label for="tm-snip-scope" class="tm-field-label">${t('term.snippet_scope', 'Scope')}</label>
          <select id="tm-snip-scope" class="tm-select">
            <option value="both" ${_snippetDraftScope === 'both' ? raw('selected') : raw('')}>${t('term.scope_both', 'Host & containers')}</option>
            <option value="host" ${_snippetDraftScope === 'host' ? raw('selected') : raw('')}>${t('term.scope_host', 'Host only')}</option>
            <option value="container" ${_snippetDraftScope === 'container' ? raw('selected') : raw('')}>${t('term.scope_container', 'Containers only')}</option>
          </select>
        </div>
        ${_snippetFormError ? html`<p class="tm-form-error" role="alert">${_snippetFormError}</p>` : raw('')}
        <div class="tm-snippet-form-actions">
          <button type="submit" class="tm-btn is-primary">${t('term.snippet_save', 'Save')}</button>
          <button type="button" class="tm-btn is-ghost" data-tm-act="snippet-cancel">${t('term.snippet_cancel', 'Cancel')}</button>
        </div>
      </form>`
    : raw('');

  const listHtml = filtered.length
    ? filtered
        .map(
          (s) => html`<div class="tm-snippet-card" data-tm-snippet-id="${s.id}">
            <div class="tm-snippet-head">
              <span class="tm-snippet-title">${s.title}</span>
              <span class="tm-scope-badge">${scopeLabel(s.scope)}</span>
            </div>
            <pre class="tm-snippet-cmd">${s.cmd}</pre>
            <div class="tm-snippet-actions">
              <button type="button" class="tm-btn is-sm" data-tm-snippet-insert="${s.id}" title="${ready ? t('term.snippet_insert', 'Insert') : disTitle}" ${ready ? raw('') : raw('disabled')}>${t('term.snippet_insert', 'Insert')}</button>
              <button type="button" class="tm-btn is-primary is-sm" data-tm-snippet-run="${s.id}" title="${ready ? t('term.snippet_run', 'Run') : disTitle}" ${ready ? raw('') : raw('disabled')}>${t('term.snippet_run', 'Run')}</button>
              <button type="button" class="tm-btn is-ghost is-sm" data-tm-snippet-edit="${s.id}" title="${t('term.edit_snippet', 'Edit snippet')}" aria-label="${t('term.edit_snippet', 'Edit snippet')}">${t('term.edit_snippet', 'Edit snippet')}</button>
              <button type="button" class="tm-icon-btn" data-tm-snippet-del="${s.id}" title="${t('term.delete_snippet', 'Delete snippet')}" aria-label="${t('term.delete_snippet', 'Delete snippet')}">
                <svg class="ic tm-ic-sm" aria-hidden="true"><use href="#i-trash"/></svg>
              </button>
            </div>
          </div>`
        )
        .join('')
    : html`<p class="tm-panel-sub">${t('term.snippet_empty', 'No saved snippets yet.')}</p>`;

  return html`<div class="tm-snippet-toolbar">
      <button type="button" class="tm-btn is-primary is-sm" data-tm-act="snippet-new">
        <svg class="ic tm-ic-sm" aria-hidden="true"><use href="#i-plus"/></svg>
        <span>${t('term.new_snippet', 'New snippet')}</span>
      </button>
      <select id="tm-snippet-scope-filter" class="tm-select tm-select-sm" aria-label="${t('term.snippet_scope', 'Scope')}">
        <option value="all" ${_snippetScopeFilter === 'all' ? raw('selected') : raw('')}>${t('term.scope_all', 'All scopes')}</option>
        <option value="both" ${_snippetScopeFilter === 'both' ? raw('selected') : raw('')}>${t('term.scope_both', 'Host & containers')}</option>
        <option value="host" ${_snippetScopeFilter === 'host' ? raw('selected') : raw('')}>${t('term.scope_host', 'Host only')}</option>
        <option value="container" ${_snippetScopeFilter === 'container' ? raw('selected') : raw('')}>${t('term.scope_container', 'Containers only')}</option>
      </select>
    </div>
    ${formHtml}
    <div class="tm-snippet-list">${raw(listHtml)}</div>
    <section class="tm-safe-pack" aria-label="${t('term.safe_pack_title', 'Safe diagnostics (read-only)')}">
      <div class="tm-safe-pack-head">
        <span class="tm-safe-pack-title">${t('term.safe_pack_title', 'Safe diagnostics (read-only)')}</span>
        <span class="tm-safe-pack-sub">${t('term.safe_pack_sub', 'Inserts without running')}</span>
      </div>
      <div class="tm-snippet-list">
        ${SAFE_DIAGNOSTIC_SNIPPETS.map(
          (s) => html`<div class="tm-snippet-card tm-safe-card" data-tm-safe-id="${s.id}">
            <div class="tm-snippet-head">
              <span class="tm-snippet-title">${s.title()}</span>
              <span class="tm-snippet-scope">${t('term.safe_readonly_badge', 'Read-only')}</span>
            </div>
            <pre class="tm-snippet-cmd">${s.cmd}</pre>
            <div class="tm-snippet-actions">
              <button
                type="button"
                class="tm-btn is-sm"
                data-tm-safe-insert="${s.id}"
                title="${ready ? t('term.snippet_insert', 'Insert') : disTitle}"
                ${ready ? raw('') : raw('disabled')}
              >${t('term.snippet_insert', 'Insert')}</button>
            </div>
          </div>`
        )}
      </div>
    </section>`;
}

function renderQuickDrawer() {
  const drawer = document.getElementById('tm-drawer');
  if (!drawer) return;
  drawer.hidden = !_quickOpen;
  if (!_quickOpen) return;
  const tab = activeTab();
  const ready = Boolean(tab && tab.status === 'open');
  const isContainer = tab?.kind === 'container' || tab?.kind === 'light';

  let bodyHtml;
  let subText;
  if (_drawerTab === 'snippets') {
    subText = t('term.snippets_sub', 'Personal reusable commands saved for your account.');
    bodyHtml = renderSnippetsBody(ready);
  } else {
    subText = t('term.quick_sub', 'Read-only diagnostic commands sent to the active tab.');
    const baseChecks = Array.isArray(_targets?.quick_checks) ? [..._targets.quick_checks] : [];
    if (
      !isContainer &&
      baseChecks.length > 0 &&
      !baseChecks.some((c) => quickCheckGroup(c) === 'docker') &&
      Array.isArray(_targets?.containers) &&
      _targets.containers.length > 0
    ) {
      baseChecks.push({
        id: 'docker_ps',
        label: t('term.qc_docker_ps', 'Running containers'),
        cmd: 'docker ps --format "table {{.Names}}\\t{{.Status}}"',
        scope: 'host',
        group: 'docker',
      });
    }
    const checks = isContainer ? baseChecks.filter((c) => c.scope !== 'host') : baseChecks;
    const groupedHtml = QUICK_GROUPS.map((grp) => {
      const items = checks.filter((c) => quickCheckGroup(c) === grp.id);
      if (!items.length) return '';
      return html`<section class="tm-qc-group" data-qc-group="${grp.id}">
        <h4 class="tm-qc-group-title">${grp.label()}</h4>
        <div class="tm-qc-list">
          ${raw(
            items
              .map((c) => {
                const desc = quickCheckDesc(c);
                return html`<button type="button" class="tm-quick-chip" data-tm-cmd="${c.cmd}" title="${ready ? c.cmd : t('term.connect_first', 'Connect a terminal tab first')}" ${ready ? raw('') : raw('disabled')}>
                  <span class="tm-quick-label">${quickCheckLabel(c)}</span>
                  ${desc ? html`<span class="tm-quick-desc">${desc}</span>` : raw('')}
                  <span class="tm-quick-cmd">${c.cmd}</span>
                </button>`;
              })
              .join('')
          )}
        </div>
      </section>`;
    }).join('');
    bodyHtml = checks.length
      ? raw(groupedHtml)
      : html`<p class="tm-panel-sub">${t('term.no_checks', 'No quick checks available for this session.')}</p>`;
  }

  drawer.innerHTML = html`
    <div class="tm-drawer-head">
      <div class="tm-drawer-titles">
        <div class="tm-drawer-tabs" role="tablist" aria-label="${t('term.drawer_tabs', 'Command drawer sections')}">
          <button type="button" class="tm-drawer-tab${_drawerTab === 'quick' ? ' is-active' : ''}" role="tab" aria-selected="${_drawerTab === 'quick' ? 'true' : 'false'}" data-tm-drawer-tab="quick">${t('term.quick_checks', 'Quick checks')}</button>
          <button type="button" class="tm-drawer-tab${_drawerTab === 'snippets' ? ' is-active' : ''}" role="tab" aria-selected="${_drawerTab === 'snippets' ? 'true' : 'false'}" data-tm-drawer-tab="snippets">${t('term.my_snippets', 'My snippets')}</button>
        </div>
        <p class="tm-panel-sub">${subText}</p>
      </div>
      <button type="button" class="tm-icon-btn" data-tm-act="toggle-quick" title="${t('term.close_panel', 'Close')}" aria-label="${t('term.close_panel', 'Close')}">×</button>
    </div>
    <div class="tm-drawer-body">${bodyHtml}</div>
  `;
}

async function saveSnippetFromForm() {
  const titleEl = /** @type {HTMLInputElement | null} */ (document.getElementById('tm-snip-title'));
  const cmdEl = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('tm-snip-cmd'));
  const scopeEl = /** @type {HTMLSelectElement | null} */ (document.getElementById('tm-snip-scope'));
  const title = (titleEl?.value || '').trim();
  const cmd = cmdEl?.value || '';
  const scope = VALID_SCOPES.has(scopeEl?.value || '') ? String(scopeEl?.value) : 'both';
  _snippetDraftTitle = title;
  _snippetDraftCmd = cmd;
  _snippetDraftScope = scope;
  if (!title || !cmd.trim()) {
    _snippetFormError = t('term.snippet_invalid', 'Enter both a title and a command.');
    renderQuickDrawer();
    return;
  }
  _snippetFormError = '';
  try {
    if (_snippetEditingId) {
      const updated = await api.put(`/api/terminal/snippets/${encodeURIComponent(_snippetEditingId)}`, {
        title,
        cmd,
        scope,
      });
      _snippets = _snippets.map((s) => (s.id === _snippetEditingId ? updated : s));
    } else {
      const created = await api.post('/api/terminal/snippets', { title, cmd, scope });
      _snippets = [..._snippets, created];
    }
    _snippetFormOpen = false;
    _snippetEditingId = '';
    _snippetDraftTitle = '';
    _snippetDraftCmd = '';
    _snippetDraftScope = 'both';
    showToast(t('term.snippet_saved', 'Snippet saved'), 'success');
    renderQuickDrawer();
  } catch (err) {
    _snippetFormError = (err && err.message) || t('term.snippet_failed', 'Could not save snippet.');
    renderQuickDrawer();
  }
}

async function deleteSnippetById(id) {
  if (!id) return;
  try {
    await api.delete(`/api/terminal/snippets/${encodeURIComponent(id)}`);
    _snippets = _snippets.filter((s) => s.id !== id);
    if (_snippetEditingId === id) {
      _snippetFormOpen = false;
      _snippetEditingId = '';
    }
    showToast(t('term.snippet_deleted', 'Snippet deleted'), 'success');
    renderQuickDrawer();
  } catch (err) {
    _errorMsg = (err && err.message) || t('term.snippet_failed', 'Could not save snippet.');
    renderBanner();
  }
}

function fuzzyScore(needle, haystack) {
  if (!needle) return 1;
  const n = needle.toLowerCase();
  const h = haystack.toLowerCase();
  const idx = h.indexOf(n);
  if (idx !== -1) return 100 - Math.min(idx, 50) - Math.min(h.length - n.length, 40);
  let ni = 0;
  let score = 0;
  for (let hi = 0; hi < h.length && ni < n.length; hi += 1) {
    if (h[hi] === n[ni]) {
      score += 2;
      ni += 1;
    }
  }
  return ni === n.length ? score : 0;
}

function buildPaletteItems() {
  /** @type {Array<{ id: string, kind: string, badge: string, title: string, sub: string, search: string, payload: any }>} */
  const items = [];
  if (_targets?.host_shell_enabled) {
    items.push({
      id: 'host',
      kind: 'host',
      badge: t('term.palette_host', 'Host'),
      title: t('term.host_shell', 'Host shell'),
      sub: t('term.this_machine', 'This machine'),
      search: `host shell ${t('term.host_shell', 'Host shell')} this machine`,
      payload: {},
    });
  }
  for (const row of _sessionsState.sessions || []) {
    items.push({
      id: `sess:${row.id}`,
      kind: 'session',
      badge: t('term.palette_session', 'Session'),
      title: String(row.name || row.id),
      sub:
        row.kind === 'host'
          ? t('term.host_shell', 'Host shell')
          : String(row.container_name || row.container_id || row.kind),
      search: `${row.name || ''} ${row.container_name || ''} ${row.kind || ''} session kept`,
      payload: { sid: row.id },
    });
  }
  for (const c of Array.isArray(_targets?.containers) ? _targets.containers : []) {
    items.push({
      id: `app:${c.id}`,
      kind: 'container',
      badge: t('term.palette_app', 'App'),
      title: String(c.name || c.id),
      sub: String(c.image || c.status || ''),
      search: `${c.name || ''} ${c.image || ''} ${c.id || ''} container app docker`,
      payload: { containerId: c.id, name: c.name || c.id },
    });
  }
  for (const m of lightMachines()) {
    items.push({
      id: `light:${m.name}`,
      kind: 'light',
      badge: t('term.palette_light', 'Light'),
      title: String(m.name),
      sub: lightLine(m),
      search: `${m.name || ''} ${m.distro || ''} ${m.release || ''} light lxc`,
      payload: { name: m.name },
    });
  }
  const hasOpenTab = Boolean(activeTab() && activeTab().status === 'open');
  if (hasOpenTab) {
    for (const snip of _snippets) {
      items.push({
        id: `snip:${snip.id}`,
        kind: 'snippet',
        badge: t('term.palette_snippet', 'Snippet'),
        title: String(snip.title || ''),
        sub: String(snip.cmd || ''),
        search: `${snip.title || ''} ${snip.cmd || ''} snippet`,
        payload: { cmd: snip.cmd },
      });
    }
  }
  const q = _paletteQuery.trim();
  if (!q) return items;
  return items
    .map((item) => ({ item, score: fuzzyScore(q, `${item.title} ${item.sub} ${item.search}`) }))
    .filter((x) => x.score > 0)
    .sort((a, b) => b.score - a.score)
    .map((x) => x.item);
}

function openJumpPalette() {
  _paletteOpen = true;
  _paletteQuery = '';
  _paletteIdx = 0;
  if (!_snippetsLoaded && activeTab())
    void fetchSnippets().then(() => {
      if (_paletteOpen) renderPalette();
    });
  renderPalette();
  const inp = /** @type {HTMLInputElement | null} */ (document.getElementById('tm-palette-input'));
  if (inp) {
    inp.focus();
    inp.select();
  }
}

function closeJumpPalette(restoreFocus = true) {
  if (!_paletteOpen) return;
  _paletteOpen = false;
  _paletteQuery = '';
  _paletteIdx = 0;
  renderPalette();
  if (restoreFocus) activeTab()?.view?.focus?.();
}

async function runPaletteItem(item) {
  if (!item) return;
  closeJumpPalette(false);
  if (item.kind === 'host') {
    await openSessionTab({ kind: 'host' });
  } else if (item.kind === 'session') {
    await openKeptSession(item.payload.sid);
  } else if (item.kind === 'container') {
    await openSessionTab({
      kind: 'container',
      containerId: item.payload.containerId,
      name: item.payload.name,
      shell: _shellChoice,
      user: _userChoice,
    });
  } else if (item.kind === 'light') {
    await openSessionTab({ kind: 'light', containerId: item.payload.name, name: item.payload.name });
  } else if (item.kind === 'snippet') {
    const tab = activeTab();
    if (tab && tab.status === 'open') requestPasteOrSend(tab, item.payload.cmd, { appendReturn: false });
  }
}

function renderPalette() {
  const slot = document.getElementById('tm-palette-slot');
  if (!slot) return;
  if (!_paletteOpen) {
    slot.innerHTML = '';
    return;
  }
  const items = buildPaletteItems();
  if (_paletteIdx >= items.length) _paletteIdx = Math.max(0, items.length - 1);
  const existingInput = /** @type {HTMLInputElement | null} */ (slot.querySelector('#tm-palette-input'));
  const listHtml = items.length
    ? items
        .map(
          (
            item,
            idx
          ) => html`<button type="button" class="tm-palette-row${idx === _paletteIdx ? ' is-active' : ''}" role="option" aria-selected="${idx === _paletteIdx ? 'true' : 'false'}" data-tm-palette-idx="${idx}">
            <span class="tm-palette-kind">${item.badge}</span>
            <span class="tm-palette-main">
              <span class="tm-palette-title">${item.title}</span>
              ${item.sub ? html`<span class="tm-palette-sub">${item.sub}</span>` : raw('')}
            </span>
          </button>`
        )
        .join('')
    : html`<p class="tm-palette-empty">${t('term.palette_empty', 'No matching shells, sessions, or snippets.')}</p>`;
  if (existingInput) {
    const listEl = slot.querySelector('#tm-palette-list');
    if (listEl) listEl.innerHTML = listHtml;
    return;
  }
  slot.innerHTML = html`<div class="tm-palette-backdrop" data-tm-act="close-palette">
    <div class="tm-palette" role="dialog" aria-modal="true" aria-label="${t('term.jump_palette_title', 'Quick jump')}">
      <input id="tm-palette-input" type="search" class="tm-input tm-palette-input" value="${_paletteQuery}" placeholder="${t('term.jump_palette_ph', 'Jump to host, container, light machine, session, or snippet…')}" aria-label="${t('term.jump_palette_title', 'Quick jump')}" autocomplete="off" />
      <div class="tm-palette-list" id="tm-palette-list" role="listbox">${raw(listHtml)}</div>
      <div class="tm-palette-foot">
        <span>${t('term.palette_hint', '↑↓ navigate · Enter open · Esc close')}</span>
      </div>
    </div>
  </div>`;
}

function renderChrome() {
  renderSidebar();
  renderTabs();
  renderToolbar();
  renderSearchBar();
  renderPasteGuard();
  renderTouchKeys();
  renderStatusBar();
  renderBanner();
  renderPanel();
  renderSessions();
  renderQuickDrawer();
  renderPalette();
  syncStageVisibility();
}

async function saveTerminalSettings(patch) {
  const keepTexts = patch.keep_sessions ? sess.keepElevationTexts() : null;
  try {
    const updated = await api.put('/api/terminal/settings', patch);
    _targets = { ...(_targets || {}), ...updated };
    if (updated?.host_shell_enabled) _hostNeedsAuth = false;
    showToast(t('term.settings_saved', 'Terminal settings saved'), 'success');
    renderChrome();
    await afterKeepChange();
  } catch (err) {
    if (!needsPassword(err)) {
      _errorMsg = (err && err.message) || t('term.settings_failed', 'Could not update Terminal settings.');
      renderChrome();
      return;
    }
    const body = err instanceof ApiError ? err.body : err;
    try {
      const ans = await askElevationPassword(
        body,
        (creds) => api.put('/api/terminal/settings', { ...patch, ...creds }),
        keepTexts || {
          title: t('term.elev_enable_title', 'Enable host shell?'),
          body: t(
            'term.elev_enable_body',
            'Enter your administrator password to allow host shell access on this machine.'
          ),
          allow: t('term.elev_enable_allow', 'Enable'),
        }
      );
      if (ans) {
        _targets = { ...(_targets || {}), ...ans };
        if (ans.host_shell_enabled) _hostNeedsAuth = false;
        showToast(t('term.settings_saved', 'Terminal settings saved'), 'success');
        renderChrome();
        await afterKeepChange();
      }
    } catch (elevErr) {
      _errorMsg = (elevErr && elevErr.message) || t('term.settings_failed', 'Could not update Terminal settings.');
      renderChrome();
    }
  }
}

function updateFontSize(delta) {
  _prefs.fontSize = Math.max(MIN_FONT, Math.min(MAX_FONT, _prefs.fontSize + delta));
  savePrefs(_prefs);
  for (const tab of _tabs) {
    tab.fitFont = 0;
    if (tab.view?.term?.options) {
      tab.view.term.options.fontSize = _prefs.fontSize;
      tab.view.refit?.();
    }
  }
  renderToolbar();
}

/** Ctrl+Shift+D splits right, Ctrl+Shift+E splits down, Ctrl+Shift+→/← moves between panes (also with ⌘). The shell
 *  never sees these; Ctrl+D without Shift still reaches it. True when the key was one of them. */
function splitShortcut(e) {
  if (!(e.ctrlKey || e.metaKey) || !e.shiftKey || e.altKey) return false;
  const key = String(e.key || '').toLowerCase();
  const gid = activeGroupId();
  if (!gid || isPhone()) return false;
  if (key === 'd' || key === 'e') {
    splitActive(key === 'd' ? 'right' : 'down');
    return true;
  }
  if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return false;
  const el = /** @type {HTMLElement | null} */ (e.target);
  const typing = el?.matches?.('input, select, textarea:not(.xterm-helper-textarea)');
  if (typing || groupLeaves(gid).length < 2) return false;
  movePane(e.key === 'ArrowRight' ? 1 : -1);
  return true;
}

function wireEvents(win) {
  // Capture-phase Ctrl/Cmd+K (Fuzzy Jump Palette) & Ctrl/Cmd+Shift+F (Scrollback search)
  win.addEventListener(
    'keydown',
    (e) => {
      if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && String(e.key || '').toLowerCase() === 'k') {
        e.preventDefault();
        e.stopPropagation();
        if (_paletteOpen) closeJumpPalette();
        else openJumpPalette();
        return;
      }
      if (_paletteOpen) {
        if (e.key === 'Escape') {
          e.preventDefault();
          e.stopPropagation();
          closeJumpPalette();
          return;
        }
        if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
          e.preventDefault();
          e.stopPropagation();
          const items = buildPaletteItems();
          if (items.length) {
            _paletteIdx = (_paletteIdx + (e.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length;
            renderPalette();
          }
          return;
        }
        if (e.key === 'Enter') {
          e.preventDefault();
          e.stopPropagation();
          const items = buildPaletteItems();
          if (items[_paletteIdx]) void runPaletteItem(items[_paletteIdx]);
          return;
        }
      }
      if ((e.ctrlKey || e.metaKey) && e.shiftKey && String(e.key || '').toLowerCase() === 'f') {
        if (!activeTab()) return;
        e.preventDefault();
        e.stopPropagation();
        openSearchBar();
        return;
      }
      if (splitShortcut(e)) {
        e.preventDefault();
        e.stopPropagation();
        return;
      }
      if (e.key === 'Escape' && _splitMenuOpen) {
        e.preventDefault();
        e.stopPropagation();
        _splitMenuOpen = false;
        renderToolbar();
        /** @type {HTMLElement | null} */ (win.querySelector('.tm-split-btn'))?.focus();
        return;
      }
      if (
        e.key === 'Escape' &&
        _pickers.has(_activeId) &&
        /** @type {HTMLElement} */ (e.target)?.closest?.('.tm-pick')
      ) {
        e.preventDefault();
        e.stopPropagation();
        closePane(_activeId);
        return;
      }
      if (e.key === 'Escape' && _pendingPaste) {
        e.preventDefault();
        e.stopPropagation();
        resolvePasteGuard('cancel');
      }
    },
    true
  );

  // Capture-phase paste guard on #tm-stage
  const stage = win.querySelector('#tm-stage');
  if (stage) wireDividerDrag(/** @type {HTMLElement} */ (stage));
  stage?.addEventListener(
    'paste',
    (e) => {
      const tab = activeTab();
      if (!_prefs.confirmMultiLinePaste || !tab || tab.status !== 'open') return;
      const clip = /** @type {ClipboardEvent} */ (e).clipboardData?.getData('text') || '';
      if (!isMultiLineText(clip)) return;
      e.preventDefault();
      e.stopPropagation();
      _pendingPaste = { tabId: tab.id, text: normalizeNewlines(clip), appendReturn: false };
      renderPasteGuard();
    },
    true
  );

  // Search bar input & keyboard navigation (Esc works from any control inside #tm-search-bar)
  const searchBar = win.querySelector('#tm-search-bar');
  searchBar?.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      closeSearchBar();
    }
  });
  const searchInput = /** @type {HTMLInputElement | null} */ (win.querySelector('#tm-search-input'));
  searchInput?.addEventListener('input', () => {
    _searchQuery = searchInput.value;
    _searchIndex = -1;
    if (_searchDebounce) {
      clearTimeout(_searchDebounce);
      _searchDebounce = null;
    }
    if (!_searchQuery) {
      runSearch(0);
      return;
    }
    _searchDebounce = setTimeout(() => {
      _searchDebounce = null;
      if (_searchOpen) runSearch(0);
    }, SEARCH_DEBOUNCE_MS);
  });
  searchInput?.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      if (_searchDebounce) {
        clearTimeout(_searchDebounce);
        _searchDebounce = null;
        runSearch(0);
      } else {
        runSearch(e.shiftKey ? -1 : 1);
      }
    }
  });

  win.addEventListener('click', async (e) => {
    const target = /** @type {HTMLElement | null} */ (e.target);
    if (!target) return;
    if (_splitMenuOpen && !target.closest('.tm-split-wrap')) {
      _splitMenuOpen = false;
      renderToolbar();
    }
    const paneClose = target.closest('[data-tm-pane-close]');
    if (paneClose) {
      e.stopPropagation();
      closePane(paneClose.getAttribute('data-tm-pane-close') || '');
      return;
    }
    const pickRow = target.closest('[data-tm-pick]');
    if (pickRow) {
      await openPicked(pickRow);
      return;
    }
    const paneGo = target.closest('[data-tm-pane-go]');
    if (paneGo) {
      setActiveTab(paneGo.getAttribute('data-tm-pane-go') || '');
      return;
    }
    const winBtn = target.closest('[data-tmw]');
    if (winBtn) {
      const act = winBtn.getAttribute('data-tmw');
      if (act === 'min') hideWindow(win, 'min');
      else if (act === 'max') {
        if (win.dataset.snapped === 'maximize') restoreWindowSnap?.(win, DOCK_ID);
        else applyWindowSnap?.(win, 'maximize', DOCK_ID);
      } else if (act === 'close') closeTerminalApp();
      return;
    }
    const closeBtn = target.closest('[data-tm-close]');
    if (closeBtn) {
      e.stopPropagation();
      closeSessionTab(closeBtn.getAttribute('data-tm-close') || '');
      return;
    }
    const tabEl = target.closest('[data-tm-tab]');
    if (tabEl) {
      setPhoneView('main');
      selectStripTab(tabEl.getAttribute('data-tm-tab') || '');
      return;
    }
    const drawerTabEl = target.closest('[data-tm-drawer-tab]');
    if (drawerTabEl) {
      const nextTab = drawerTabEl.getAttribute('data-tm-drawer-tab') === 'snippets' ? 'snippets' : 'quick';
      _drawerTab = nextTab;
      renderQuickDrawer();
      if (nextTab === 'snippets' && !_snippetsLoaded) await fetchSnippets();
      return;
    }
    const lightBtn = target.closest('[data-tm-open-light]');
    if (lightBtn) {
      const name = lightBtn.getAttribute('data-tm-open-light') || '';
      await openSessionTab({ kind: 'light', containerId: name, name });
      return;
    }
    const cidBtn = target.closest('[data-tm-open-cid]');
    if (cidBtn) {
      await openSessionTab({
        kind: 'container',
        containerId: cidBtn.getAttribute('data-tm-open-cid') || '',
        name: cidBtn.getAttribute('data-tm-open-name') || '',
        shell: _shellChoice,
        user: _userChoice,
      });
      return;
    }
    const cmdBtn = target.closest('[data-tm-cmd]');
    if (cmdBtn) {
      const tab = activeTab();
      const cmd = cmdBtn.getAttribute('data-tm-cmd') || '';
      if (tab && cmd && sendTabInput(tab, `${cmd}\r`)) {
        tab.view?.focus?.();
      }
      return;
    }
    const safeInsert = target.closest('[data-tm-safe-insert]');
    if (safeInsert) {
      const tab = activeTab();
      const item = SAFE_DIAGNOSTIC_SNIPPETS.find((s) => s.id === safeInsert.getAttribute('data-tm-safe-insert'));
      if (tab && item) {
        requestPasteOrSend(tab, item.cmd, { appendReturn: false });
      }
      return;
    }
    const snipInsert = target.closest('[data-tm-snippet-insert]');
    if (snipInsert) {
      const tab = activeTab();
      const snip = _snippets.find((s) => s.id === snipInsert.getAttribute('data-tm-snippet-insert'));
      if (tab && snip) {
        requestPasteOrSend(tab, snip.cmd, { appendReturn: false });
      }
      return;
    }
    const snipRun = target.closest('[data-tm-snippet-run]');
    if (snipRun) {
      const tab = activeTab();
      const snip = _snippets.find((s) => s.id === snipRun.getAttribute('data-tm-snippet-run'));
      if (tab && snip) {
        requestPasteOrSend(tab, snip.cmd, { appendReturn: true });
      }
      return;
    }
    const snipEdit = target.closest('[data-tm-snippet-edit]');
    if (snipEdit) {
      const snip = _snippets.find((s) => s.id === snipEdit.getAttribute('data-tm-snippet-edit'));
      if (snip) {
        _snippetFormOpen = true;
        _snippetEditingId = snip.id;
        _snippetDraftTitle = snip.title;
        _snippetDraftCmd = snip.cmd;
        _snippetDraftScope = snip.scope || 'both';
        _snippetFormError = '';
        renderQuickDrawer();
      }
      return;
    }
    const snipDel = target.closest('[data-tm-snippet-del]');
    if (snipDel) {
      await deleteSnippetById(snipDel.getAttribute('data-tm-snippet-del') || '');
      return;
    }
    const touchKeyEl = target.closest('[data-tm-key]');
    if (touchKeyEl) {
      const keyDef = TOUCH_KEYS.find((k) => k.id === touchKeyEl.getAttribute('data-tm-key'));
      const tab = activeTab();
      if (_stickyCtrl) {
        _stickyCtrl = false;
        renderTouchKeys();
      }
      if (tab && keyDef?.seq && sendTabInput(tab, keyDef.seq)) {
        tab.view?.focus?.();
      }
      return;
    }
    const palRow = target.closest('[data-tm-palette-idx]');
    if (palRow) {
      const idx = Number(palRow.getAttribute('data-tm-palette-idx'));
      const items = buildPaletteItems();
      if (Number.isInteger(idx) && items[idx]) await runPaletteItem(items[idx]);
      return;
    }
    const actEl = target.closest('[data-tm-act]');
    if (!actEl) return;
    const act = actEl.getAttribute('data-tm-act');
    const tab = activeTab();
    if (act === 'close-palette') {
      if (target === actEl) closeJumpPalette();
      return;
    }
    if (act === 'open-palette') {
      openJumpPalette();
      return;
    }
    if (act === 'touch-paste') {
      if (tab) await pasteFromClipboard(tab);
      return;
    }
    if (act === 'toggle-split-menu') {
      _splitMenuOpen = !_splitMenuOpen;
      renderToolbar();
      if (_splitMenuOpen)
        /** @type {HTMLElement | null} */ (win.querySelector('.tm-split-item:not([disabled])'))?.focus();
    } else if (act === 'split-right' || act === 'split-down') {
      splitActive(act === 'split-right' ? 'right' : 'down');
    } else if (act === 'next-pane') {
      _splitMenuOpen = false;
      movePane(1);
    } else if (act === 'close-pane') {
      _splitMenuOpen = false;
      closePane(_activeId);
    } else if (act === 'toggle-launcher') {
      _launcherOpen = !_launcherOpen;
      if (_launcherOpen) _settingsOpen = false;
      renderChrome();
    } else if (act === 'toggle-settings') {
      _settingsOpen = !_settingsOpen;
      if (_settingsOpen) _launcherOpen = false;
      renderChrome();
    } else if (act === 'toggle-quick') {
      _quickOpen = !_quickOpen;
      renderChrome();
      activeTab()?.view?.refit?.();
    } else if (act === 'toggle-search') {
      if (_searchOpen) closeSearchBar();
      else openSearchBar();
    } else if (act === 'close-search') {
      closeSearchBar();
    } else if (act === 'search-case') {
      _searchCaseSensitive = !_searchCaseSensitive;
      _searchIndex = -1;
      runSearch(0);
    } else if (act === 'search-prev') {
      runSearch(-1);
    } else if (act === 'search-next') {
      runSearch(1);
    } else if (act === 'paste-as-is') {
      resolvePasteGuard('as-is');
    } else if (act === 'paste-single') {
      resolvePasteGuard('single');
    } else if (act === 'paste-cancel') {
      resolvePasteGuard('cancel');
    } else if (act === 'toggle-sticky-ctrl') {
      _stickyCtrl = !_stickyCtrl;
      renderTouchKeys();
      tab?.view?.focus?.();
    } else if (act === 'snippet-new') {
      _snippetFormOpen = true;
      _snippetEditingId = '';
      _snippetDraftTitle = '';
      _snippetDraftCmd = '';
      _snippetDraftScope = 'both';
      _snippetFormError = '';
      renderQuickDrawer();
    } else if (act === 'snippet-cancel') {
      _snippetFormOpen = false;
      _snippetEditingId = '';
      _snippetFormError = '';
      renderQuickDrawer();
    } else if (act === 'show-targets') {
      setPhoneView('targets');
      renderSidebar();
    } else if (act === 'show-main') {
      setPhoneView('main');
      activeTab()?.view?.refit?.();
    } else if (act === 'refresh-targets') {
      await fetchTargets();
    } else if (act === 'open-host') {
      await openSessionTab({ kind: 'host' });
    } else if (act === 'reconnect' && tab) {
      await connectTab(tab);
    } else if (act === 'clear' && tab) {
      tab.view?.clear?.();
      if (_searchOpen && _searchQuery) runSearch(0);
      tab.view?.focus?.();
    } else if (act === 'copy' && tab) {
      const sel = tab.view?.selection?.() || '';
      if (sel) {
        await copyText(sel);
        showToast(t('term.copied_selection', 'Selection copied'), 'success');
      } else {
        const txt = tab.view?.text?.() || '';
        await copyText(txt);
        showToast(t('term.copied', 'Terminal output copied'), 'success');
      }
    } else if (act === 'export-log' && tab) {
      exportSessionLog(tab);
    } else if (act === 'font-down') {
      updateFontSize(-1);
    } else if (act === 'font-up') {
      updateFontSize(1);
    } else if (act === 'toggle-host-setting') {
      const hostRunning = runningCount('host');
      if (_targets?.host_shell_enabled && _targets?.keep_sessions && hostRunning)
        sess.confirmHostOff(hostRunning, () => saveTerminalSettings({ host_shell_enabled: false }));
      else await saveTerminalSettings({ host_shell_enabled: !_targets?.host_shell_enabled });
    } else if (act === 'toggle-keep') {
      const running = runningCount();
      if (_targets?.keep_sessions && running)
        sess.confirmKeepingOff(running, () => saveTerminalSettings({ keep_sessions: false }));
      else await saveTerminalSettings({ keep_sessions: !_targets?.keep_sessions });
    } else if (act === 'toggle-sessions') {
      _sessionsOpen = !_sessionsOpen;
      renderSessions();
      renderToolbar();
      if (_sessionsOpen) await refreshSessions();
    } else if (act === 'sess-open') {
      await openKeptSession(actEl.getAttribute('data-sid') || '');
    } else if (act === 'sess-end') {
      await endKeptSession(actEl.getAttribute('data-sid') || '');
    } else if (act === 'sess-end-other') {
      const sid = actEl.getAttribute('data-sid') || '';
      sess.confirmEndOther(actEl.getAttribute('data-owner') || '', () => endKeptSession(sid));
    } else if (act === 'sess-end-tab') {
      const sid = activeTab()?.sid || '';
      if (sid) await endKeptSession(sid);
    } else if (act === 'sess-rename') {
      _sessionsRenaming = actEl.getAttribute('data-sid') || '';
      renderSessions();
    } else if (act === 'sess-rename-cancel') {
      _sessionsRenaming = '';
      renderSessions();
    } else if (act === 'toggle-paste-guard') {
      _prefs.confirmMultiLinePaste = !_prefs.confirmMultiLinePaste;
      savePrefs(_prefs);
      renderPanel();
    } else if (act === 'toggle-copy-select') {
      _prefs.copyOnSelect = !_prefs.copyOnSelect;
      savePrefs(_prefs);
      renderPanel();
    } else if (act === 'dismiss-error') {
      _errorMsg = '';
      renderBanner();
    }
  });

  win.addEventListener('dblclick', (e) => {
    const target = /** @type {HTMLElement | null} */ (e.target);
    if (!target || target.closest('[data-tm-close]')) return;
    const tabEl = target.closest('[data-tm-tab]');
    if (!tabEl) return;
    const tabId = tabEl.getAttribute('data-tm-tab') || '';
    if (!tabId) return;
    _renamingTabId = tabId;
    renderTabs();
  });

  win.addEventListener('submit', async (e) => {
    const form = /** @type {HTMLFormElement | null} */ (e.target);
    if (form?.id === 'tm-snippet-form') {
      e.preventDefault();
      await saveSnippetFromForm();
    }
  });

  win.addEventListener('input', (e) => {
    const el = /** @type {HTMLInputElement | null} */ (e.target);
    if (!el) return;
    if (el.id === 'tm-user-input') {
      _userChoice = el.value;
    } else if (el.id === 'tm-side-filter') {
      _sidebarFilter = el.value;
      renderSidebar();
    } else if (el.id === 'tm-palette-input') {
      _paletteQuery = el.value;
      _paletteIdx = 0;
      renderPalette();
    }
  });

  win.addEventListener('focusout', (e) => {
    const el = /** @type {HTMLElement | null} */ (e.target);
    if (el?.id === 'tm-tab-rename-input' && _renamingTabId) {
      commitTabRename(true);
    }
  });

  win.addEventListener('auxclick', (e) => {
    if (e.button !== 1) return;
    const tabEl = /** @type {HTMLElement | null} */ (e.target)?.closest?.('[data-tm-tab]');
    if (!tabEl) return;
    e.preventDefault();
    closeSessionTab(tabEl.getAttribute('data-tm-tab') || '');
  });

  win.addEventListener('change', async (e) => {
    const el = /** @type {HTMLSelectElement | null} */ (e.target);
    if (!el) return;
    if (el.id === 'tm-shell-select') {
      _shellChoice = ALLOWED_SHELLS.includes(el.value) ? el.value : '/bin/sh';
      _lastSidebarKey = '';
    } else if (el.id === 'tm-idle-select') {
      await saveTerminalSettings({ idle_timeout_seconds: Number(el.value) || 900 });
    } else if (el.id === 'tm-bg-select') {
      const secs = Number(el.value);
      if (sess.BG_CHOICES.includes(secs)) await saveTerminalSettings({ background_limit_seconds: secs });
    } else if (el.id === 'tm-cursor-select') {
      _prefs.cursorStyle = VALID_CURSORS.has(el.value) ? el.value : 'block';
      savePrefs(_prefs);
      applyCursorToTabs();
      renderPanel();
    } else if (el.id === 'tm-theme-select') {
      _prefs.themeMode = VALID_THEMES.has(el.value) ? el.value : 'dark-console';
      savePrefs(_prefs);
      applyThemeToTabs();
      renderPanel();
    } else if (el.id === 'tm-touchbar-select') {
      _prefs.touchBar = VALID_TOUCH_MODES.has(el.value) ? el.value : 'auto';
      savePrefs(_prefs);
      renderTouchKeys();
      renderPanel();
    } else if (el.id === 'tm-snippet-scope-filter') {
      _snippetScopeFilter = el.value || 'all';
      renderQuickDrawer();
    }
  });

  win.addEventListener('submit', (e) => {
    const form = e.target instanceof HTMLFormElement && e.target.matches('.tsess-rename') ? e.target : null;
    if (!form) return;
    e.preventDefault();
    const input = /** @type {HTMLInputElement | null} */ (form.querySelector('#tsess-rename-input'));
    renameKeptSession(form.getAttribute('data-sid') || '', input?.value || '');
  });
  win.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape' || !_sessionsOpen) return;
    const inList = e.target instanceof Element && e.target.closest('#tm-sessions-slot');
    if (!inList) return;
    e.stopPropagation();
    if (_sessionsRenaming) {
      _sessionsRenaming = '';
      renderSessions();
    } else closeSessionsList();
  });
  win.addEventListener('keydown', (e) => {
    const target = /** @type {HTMLElement | null} */ (e.target);
    if (target?.id === 'tm-tab-rename-input') {
      if (e.key === 'Enter') {
        e.preventDefault();
        commitTabRename(true);
      } else if (e.key === 'Escape') {
        e.preventDefault();
        commitTabRename(false);
      }
      return;
    }
    const tabEl = target?.closest?.('[data-tm-tab]');
    if (!tabEl) return;
    if (e.key === 'Delete' || e.key === 'Backspace') {
      e.preventDefault();
      closeSessionTab(tabEl.getAttribute('data-tm-tab') || '');
      return;
    }
    const btns = Array.from(win.querySelectorAll('[data-tm-tab]'));
    const idx = btns.indexOf(tabEl);
    if (idx === -1) return;
    let next = -1;
    if (e.key === 'ArrowRight') next = (idx + 1) % btns.length;
    else if (e.key === 'ArrowLeft') next = (idx - 1 + btns.length) % btns.length;
    else if (e.key === 'Home') next = 0;
    else if (e.key === 'End') next = btns.length - 1;
    if (next === -1) return;
    e.preventDefault();
    const targetBtn = /** @type {HTMLElement} */ (btns[next]);
    const nextId = targetBtn.getAttribute('data-tm-tab') || '';
    selectStripTab(nextId);
    /** @type {HTMLElement | null} */ (win.querySelector(`[data-tm-tab="${nextId}"]`))?.focus();
  });
}

const LIGHT_NAME_RE = /^[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?$/;

/** After a reload: the reopened sessions go back into the tabs and panes they had (each session once; one that could
 *  not be reopened leaves its room to its neighbour). Sessions in no saved layout keep a tab of their own. */
function regroupRestored(saved, byPlace, created) {
  const used = new Set();
  const reopened = new Set(created.map((tab) => tab.id));
  /** @type {Map<string, {tree: any, focus: string}>} tabs that were open before stay as they are */
  const next = new Map([..._groups].filter(([gid]) => !reopened.has(gid)));
  for (const raw of saved.slice(0, 8)) {
    const tree = panes.loadLayout(raw, (place) => {
      const tab = byPlace.get(place);
      if (!tab || used.has(tab.id)) return null;
      used.add(tab.id);
      return tab.id;
    });
    const ids = panes.leafIds(tree);
    if (!tree || !ids.length) continue;
    next.set(ids[0], { tree, focus: ids[0] });
    for (const id of ids) {
      const tab = created.find((x) => x.id === id);
      if (tab) tab.groupId = ids[0];
    }
  }
  for (const tab of created) {
    if (used.has(tab.id)) continue;
    next.set(tab.id, { tree: panes.paneLeaf(tab.id), focus: tab.id });
    tab.groupId = tab.id;
  }
  _groups = next;
}

export async function openTerminalApp(opts = {}) {
  const user = currentUser();
  if (user && !canOpen('terminal', user)) return;
  let hasCachedTargets = false;
  if (!_targets) {
    const cachedTargets = readSwr('terminal:targets')?.data;
    if (cachedTargets && typeof cachedTargets === 'object') {
      _targets = cachedTargets;
      hasCachedTargets = true;
    }
  }
  let hasCachedSessions = false;
  if (
    _targets?.keep_sessions !== false &&
    !_sessionsState.sessions.length &&
    !_sessionsState.ended.length &&
    !_sessionsState.others.length
  ) {
    const cachedSessions = readSwr('terminal:sessions')?.data;
    if (cachedSessions && typeof cachedSessions === 'object') {
      const list = (v) => (Array.isArray(v) ? v : []);
      _sessionsState = {
        sessions: list(cachedSessions.sessions),
        ended: list(cachedSessions.ended),
        others: list(cachedSessions.others),
        loading: false,
        error: '',
      };
      hasCachedSessions = true;
    }
  }
  showWindow();
  if (_targets || hasCachedSessions) {
    renderChrome();
    renderSessions();
    renderToolbar();
    syncStageVisibility();
  }
  // Parallelize targets & kept sessions fetch only when keep_sessions is already known enabled.
  if (_targets?.keep_sessions === true) {
    await Promise.all([
      fetchTargets({ skipSessions: true, keepCachedOnError: hasCachedTargets }),
      refreshSessions({ keepCachedOnError: hasCachedSessions }),
    ]);
  } else {
    await fetchTargets({ skipSessions: false, keepCachedOnError: hasCachedTargets });
  }
  if (_targets && !_targets.keep_sessions && (_sessionsState.sessions.length || _sessionsState.error)) {
    _sessionsState = { sessions: [], ended: [], others: [], loading: false, error: '' };
    renderSessions();
    renderToolbar();
  }
  if (opts?.light && LIGHT_NAME_RE.test(String(opts.light))) {
    await openSessionTab({ kind: 'light', containerId: String(opts.light), name: String(opts.light) });
  } else if (opts?.containerId) {
    await openSessionTab({
      kind: 'container',
      containerId: opts.containerId,
      name: opts.name || opts.containerId,
      shell: opts.shell || _shellChoice,
      user: opts.user || _userChoice,
    });
  } else if (opts?.host || opts?.cwd) {
    await openSessionTab({ kind: 'host', cwd: opts?.cwd ? String(opts.cwd) : '' });
  } else if (peekPendingAppState(DOCK_ID)) {
    await applyPendingAppState(DOCK_ID);
  }
}

export default { openTerminalApp, closeTerminalApp, openSessionTab };

setStateHooks(DOCK_ID, {
  serializeState: () => {
    // the sessions tab by tab, each tab's panes in layout order; `panes` keeps each tab's layout by their places
    const ordered = [..._groups.values()]
      .flatMap((g) => panes.leafIds(g.tree))
      .map((id) => _tabs.find((x) => x.id === id))
      .filter(Boolean)
      .slice(0, 8);
    for (const tb of _tabs) if (ordered.length < 8 && !ordered.includes(tb)) ordered.push(tb);
    const tabs = ordered.map((tb) => ({
      kind: tb.kind === 'container' || tb.kind === 'light' ? tb.kind : 'host',
      cid: tb.kind === 'container' || tb.kind === 'light' ? String(tb.containerId || '') : '',
      name: String(tb.label || '').slice(0, 80),
      label: String(tb.label || '').slice(0, 80),
      shell: tb.kind === 'container' ? String(tb.shell || '') : '',
      user: tb.kind === 'container' ? String(tb.user || '') : '',
      ...(tb.keep && tb.sid && !tb.ended ? { sid: String(tb.sid) } : {}),
    }));
    const focusId = _tabs.some((tb) => tb.id === _activeId) ? _activeId : groupTab(activeGroupId())?.id || '';
    const activeIdx = Math.max(
      0,
      ordered.findIndex((tb) => tb.id === focusId)
    );
    const saved = [..._groups.values()]
      .map((g) => panes.saveLayout(g.tree, (id) => ordered.findIndex((tb) => tb.id === id)))
      .filter((x) => x !== null);
    return saved.some((x) => typeof x === 'object')
      ? { v: 1, tabs, activeIdx, panes: saved }
      : { v: 1, tabs, activeIdx };
  },
  restoreState: async (snap) => {
    if (!snap || typeof snap !== 'object' || !Array.isArray(snap.tabs) || !snap.tabs.length) return;
    showWindow();
    const created = [];
    /** @type {Map<number, TermTab>} */
    const byPlace = new Map();
    for (const [place, desc] of snap.tabs.slice(0, 8).entries()) {
      if (!desc || typeof desc !== 'object') continue;
      const isLight = desc.kind === 'light';
      const isHost = desc.kind !== 'container' && !isLight;
      if (isLight && !LIGHT_NAME_RE.test(String(desc.cid || ''))) continue;
      const sid = typeof desc.sid === 'string' && SID_RE.test(desc.sid) ? desc.sid : '';
      if (!isHost && !desc.cid && !sid) continue;
      const tab = await openSessionTab(
        sid
          ? {
              kind: isHost ? 'host' : isLight ? 'light' : 'container',
              sid,
              name: String(desc.label || desc.name || ''),
              containerId: String(desc.cid || ''),
              shell: !isHost && !isLight ? String(desc.shell || '') : '',
              user: !isHost && !isLight ? String(desc.user || '') : '',
            }
          : isHost
            ? { kind: 'host' }
            : isLight
              ? { kind: 'light', containerId: String(desc.cid), name: String(desc.cid) }
              : {
                  kind: 'container',
                  containerId: String(desc.cid),
                  name: String(desc.name || desc.label || desc.cid),
                  shell: String(desc.shell || ''),
                  user: String(desc.user || ''),
                },
        { connect: false, restored: Boolean(sid) }
      );
      if (tab) {
        if (desc.label) tab.label = String(desc.label).slice(0, MAX_TAB_LABEL_LEN);
        created.push(tab);
        byPlace.set(place, tab);
      }
    }
    if (Array.isArray(snap.panes)) regroupRestored(snap.panes, byPlace, created);
    if (created.length) {
      const targetTab = (Number.isInteger(snap.activeIdx) ? byPlace.get(snap.activeIdx) : null) || created[0];
      _activeId = targetTab.id;
      const group = _groups.get(targetTab.groupId || '');
      if (group) group.focus = _activeId;
      renderChrome();
    }
  },
});
