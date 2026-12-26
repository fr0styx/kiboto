// Mobile 2.0 Wave 3: Files folder header + path sheet + selection bar swap + zero emoji FAB,
// Trash provenance + top summary + recovery sheet + multi-select bar,
// Apps My apps | Discover + filter chips + scrub rail + App Inspector single-back & 44px tabs,
// and Kib zero keyboard ambush + single header orbs + restored More actions.
import fs from 'node:fs';
import path from 'node:path';
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';

const readCss = (rel) => fs.readFileSync(path.resolve(process.cwd(), 'frontend/src/styles', rel), 'utf8');

const openedSheets = [];
vi.mock('../mobile-sheet.js', async (orig) => {
  const actual = await orig();
  return {
    ...actual,
    showBottomSheet: vi.fn((opts) => {
      openedSheets.push(opts);
      return actual.showBottomSheet(opts);
    }),
    openMobileSheet: vi.fn((opts) => {
      openedSheets.push(opts);
      return actual.openMobileSheet(opts);
    }),
  };
});

const aiSpies = {
  toggleAiSidebar: vi.fn(),
  createNewAiConversation: vi.fn(),
  renameAiConversation: vi.fn(),
  exportActiveAiThread: vi.fn(),
  clearAiChatHistory: vi.fn(),
  deleteAiConversation: vi.fn(),
  fetchAndRenderAiConversations: vi.fn(),
  fetchAndRenderAiStatus: vi.fn(),
  runAiVisualSearch: vi.fn(),
  sendAiChatMessage: vi.fn(),
  initAiKnowledgeEngine: vi.fn(),
  activeChat: vi.fn(() => ({ id: 'conv-42', title: 'Lasagne for 8', pinned: false })),
  shownTitle: vi.fn((t) => t || 'Chat'),
};
vi.mock('../management-dom.js', async (orig) => ({
  ...(await orig()),
  ensureManagementDom: vi.fn(async () => {}),
  ensureManagementSection: vi.fn(async () => {}),
}));
vi.mock('../components/management/ai.js', () => aiSpies);

vi.mock('../api.js', () => {
  const api = {
    get: vi.fn(async (url) => {
      if (String(url).startsWith('/api/fs/trash')) {
        return {
          items: [],
          rules: { keep_days: 30, max_percent_of_disk: 10 },
          meters: [],
          asleep: [],
        };
      }
      if (String(url).startsWith('/api/ai/access/me')) return { allowed: true, search: true };
      if (String(url).startsWith('/api/ai/conversations')) return { conversations: [] };
      return {};
    }),
    post: vi.fn(async () => ({ ok: true, path: '/mnt/user/Paperwork/Old_Taxes_2024.pdf' })),
    put: vi.fn(async () => ({ ok: true })),
    patch: vi.fn(async () => ({ ok: true })),
    delete: vi.fn(async () => ({ ok: true })),
  };
  return { api, default: api };
});

const phoneShell = await import('../components/phone-shell.js');
const { fmWindowHtml } = await import('../components/fm-window-template.js');
const { drawBin, leaveBin } = await import('../components/fm-bin-view.js');
const { showPhoneApps, resetPhoneApps } = await import('../components/start/start-phone.js');
const { openAppPage, closeAppPage, _resetAppPageForTesting } = await import('../components/app-page.js');
const { openKibWindow, openKibMoreSheet, showKibPane, syncKibPhoneHeader } =
  await import('../components/kib-window.js');
const { APPS, APP_GROUPS } = await import('../app-registry.js');
const { canOpen, hasScope } = await import('../route-access.js');
const { KibotoEventBus } = await import('../event-bus.js');

function mountPhoneDom() {
  document.body.className = '';
  document.body.innerHTML = `
    <header class="suite-navbar">
      <div class="suite-brand"><span id="suite-brand-icon"></span><span id="suite-brand-title">Kiboto</span></div>
      <div class="suite-telemetry-pills">
        <button id="topbar-user-pill" type="button"></button>
      </div>
    </header>
  `;
  phoneShell.enablePhoneShell(true);
}

beforeEach(() => {
  openedSheets.length = 0;
  vi.clearAllMocks();
  resetPhoneApps();
  _resetAppPageForTesting();
  globalThis.kibotoUser = { id: 'u1', role_id: 'admin', display_name: 'Alex', scopes: ['*'] };
  mountPhoneDom();
});

afterEach(() => {
  phoneShell.enablePhoneShell(false);
  document.body.className = '';
  document.body.innerHTML = '';
});

describe('Wave 3A: Files folder header, path jump, zero emoji FAB & selection bar swap', () => {
  it('supports tappable folder title and custom header orbs in phone-shell Top App Bar', () => {
    const win = document.createElement('div');
    win.id = 'file-manager-window';
    win.className = 'os-window file-manager-window open';
    win.style.display = 'flex';
    document.body.appendChild(win);

    const onBack = vi.fn();
    const onTitleClick = vi.fn();
    phoneShell.setPhoneHeader({
      pageId: 'file-manager-window',
      title: 'Holidays',
      titleAriaLabel: 'Jump to folder',
      onBack,
      onTitleClick,
    });

    const titleEl = document.getElementById('phone-page-title');
    expect(titleEl?.textContent).toBe('Holidays');
    expect(titleEl?.classList.contains('is-tappable')).toBe(true);
    expect(titleEl?.getAttribute('role')).toBe('button');
    expect(document.getElementById('phone-back')?.hidden).toBe(false);

    titleEl?.click();
    expect(onTitleClick).toHaveBeenCalledTimes(1);

    phoneShell.clearPhoneHeader('file-manager-window');
    expect(titleEl?.classList.contains('is-tappable')).toBe(false);
    expect(titleEl?.hasAttribute('role')).toBe(false);
  });

  it('re-tapping Files bottom tab from a subfolder returns cleanly to Files Home without closing the window', () => {
    const goHome = vi.fn();
    const win = document.createElement('div');
    win.id = 'file-manager-window';
    win.className = 'os-window file-manager-window open';
    win.style.display = 'flex';
    /** @type {any} */ (win)._fm = { atHome: false, goHome };
    document.body.appendChild(win);
    document.body.classList.add('phone-selection-mode');

    const filesTab = /** @type {HTMLButtonElement | null} */ (document.querySelector('[data-phone-tab="files"]'));
    filesTab?.click();

    expect(goHome).toHaveBeenCalledTimes(1);
    expect(win.style.display).toBe('flex');
    expect(document.body.classList.contains('phone-selection-mode')).toBe(false);
  });

  it('renders crisp SVG #zi-plus inside .fm-mobile-fab and short 4-action selection labels', () => {
    const markup = String(fmWindowHtml({ id: 'file-manager-window', prefix: 'fm-' }));
    const host = document.createElement('div');
    host.innerHTML = markup;
    const fab = host.querySelector('.fm-mobile-fab');
    expect(fab?.querySelector('use')?.getAttribute('href')).toBe('/zi-sprite.svg#zi-plus');
    expect(fab?.textContent?.trim()).toBe('');

    const zipShort = host.querySelector('.fm-bulk-zip-btn .fm-sel-short')?.textContent?.trim();
    const shareShort = host.querySelector('.fm-bulk-share-btn .fm-sel-short')?.textContent?.trim();
    const moveShort = host.querySelector('.fm-bulk-move-btn .fm-sel-short')?.textContent?.trim();
    const moreShort = host.querySelector('.fm-bulk-more-btn .fm-sel-short')?.textContent?.trim();
    expect([shareShort, zipShort, moveShort, moreShort]).toEqual(['Share', 'Save', 'Move', 'More']);

    const phoneCss = readCss('56-phone.css');
    const folderCss = readCss('26-file-explorer-folder.css');
    expect(phoneCss).toContain('body.phone-shell.phone-selection-mode .phone-tabs');
    expect(folderCss).toContain(
      'body.phone-shell .file-manager-window:not(.fm-at-home-win):not(.fm-bin-win) .fm-toolbar'
    );
  });
});

describe('Wave 3B: Trash / Bin dedicated iOS Recently Deleted experience', () => {
  const makeFm = () => {
    const win = document.createElement('div');
    win.id = 'file-manager-window';
    win.className = 'os-window file-manager-window fm-bin-win open';
    win.innerHTML = `<div class="fm-head"><div class="fm-path-container"></div></div><div class="fm-main-pane fm-at-bin"><div class="fm-viewport"></div></div>`;
    document.body.appendChild(win);
    const now = 1_800_000_000;
    const items = [
      {
        id: 't1',
        name: 'Old_Taxes_2024.pdf',
        path: '/trash/t1',
        original_path: '/mnt/user/Paperwork/Old_Taxes_2024.pdf',
        root_path: '/mnt/user/Paperwork',
        size: 1_400_000,
        is_dir: false,
        mine: true,
        deleted_at: now - 3600,
        leaves_at: now + 2 * 86400, // 2 days left -> urgent!
      },
      {
        id: 't2',
        name: 'Holiday.jpg',
        path: '/trash/t2',
        original_path: '/mnt/user/Holidays/Holiday.jpg',
        root_path: '/mnt/user/Holidays',
        size: 4_800_000,
        is_dir: false,
        mine: false,
        deleted_by_name: 'Sam',
        deleted_at: now - 7200,
        leaves_at: now + 24 * 86400, // 24 days left -> not urgent
      },
    ];
    return {
      now,
      fm: {
        windowEl: win,
        viewport: win.querySelector('.fm-viewport'),
        _inBin: true,
        handleAction: vi.fn(),
        _bin: {
          data: {
            items,
            rules: { keep_days: 30, max_percent_of_disk: 10 },
            meters: [{ root_path: '/mnt/user/Paperwork', bytes: 1_200_000_000, cap: 10_000_000_000 }],
            asleep: [],
          },
          filter: 'all',
          from: '',
          sort: 'new',
          query: '',
          sel: new Set(),
        },
      },
    };
  };

  it('renders top summary card, 2-line provenance, urgent <=3d highlight, tap recovery sheet & selection bar swap', async () => {
    const { fm, now } = makeFm();
    drawBin(fm, now);

    const summary = fm.windowEl.querySelector('.fmbin-phone-summary');
    expect(summary).not.toBeNull();
    expect(summary?.querySelector('.fmbin-phone-empty')).not.toBeNull();
    expect(summary?.textContent).toContain('30 days');

    const urgentRow = fm.windowEl.querySelector('[data-bin-id="t1"]');
    const normalRow = fm.windowEl.querySelector('[data-bin-id="t2"]');
    expect(urgentRow?.querySelector('.fmbin-phone-prov')?.textContent).toContain('You');
    expect(urgentRow?.querySelector('.fmbin-goes')?.classList.contains('is-urgent')).toBe(true);
    expect(normalRow?.querySelector('.fmbin-phone-prov')?.textContent).toContain('Sam');
    expect(normalRow?.querySelector('.fmbin-goes')?.classList.contains('is-urgent')).toBe(false);

    // Tapping a row opens the unified mobile recovery sheet with destructive Delete for good
    /** @type {HTMLElement} */ (urgentRow).click();
    await vi.waitFor(() => expect(openedSheets.length).toBe(1));
    expect(openedSheets[0].title).toBe('Old_Taxes_2024.pdf');
    expect(openedSheets[0].items.map((i) => i.id)).toEqual(['trash-restore', 'trash-preview', 'trash-delete']);
    expect(openedSheets[0].items.find((i) => i.id === 'trash-delete')?.destructive).toBe(true);
    expect(openedSheets[0].items.every((i) => i.iconHref?.startsWith('/zi-sprite.svg#zi-'))).toBe(true);

    // Multi-select toggles body.phone-selection-mode and clears on leaveBin
    const ck = /** @type {HTMLInputElement} */ (urgentRow?.querySelector('[data-bin-check="t1"]'));
    ck.checked = true;
    ck.dispatchEvent(new Event('change', { bubbles: true }));
    expect(document.body.classList.contains('phone-selection-mode')).toBe(true);
    expect(fm.windowEl.querySelector('.fmbin-sel.has-sel .fmbin-sel-n')?.textContent).toContain('(1)');

    leaveBin(fm);
    expect(document.body.classList.contains('phone-selection-mode')).toBe(false);

    const boardCss = readCss('27-file-explorer-board.css');
    expect(boardCss).toContain('body.theme-light :where(.fm-cfg-card, .fmbin-card, .fmbin-phone-summary)');
    expect(boardCss).toContain('body.theme-oled:not(.theme-light) .fmbin');
  });
});

describe('Wave 3C: Apps My apps | Discover, filter chips, scrub rail & App Inspector', () => {
  it('renders My apps | Discover switch with update badge, sr-only heading, filter chips & scrub rail', () => {
    const opened = [];
    const launcher = document.getElementById('phone-launcher');
    const user = { id: 'u1', role_id: 'share_user', display_name: 'Alex', scopes: ['*'], ai: { chat: true } };
    const manyApps = [
      ...APPS,
      ...Array.from({ length: 16 }, (_, i) => ({
        id: `extra-${i}`,
        route: 'files',
        icon: '#i-grid',
        group: 'tools',
        title: () => `${String.fromCharCode(65 + (i % 26))} Extra Tool ${i}`,
      })),
    ];

    Object.defineProperty(window, 'innerWidth', { value: 390, configurable: true });
    showPhoneApps(launcher, {
      apps: manyApps,
      views: [],
      aliases: [],
      groups: APP_GROUPS,
      user: () => user,
      canOpen,
      hasScope,
      hasLcd: () => false,
      open: (id, view) => opened.push([id, view]),
    });

    expect(document.getElementById('phone-all-h')?.classList.contains('sr-only')).toBe(true);
    expect(document.querySelector('[data-phone-apps-seg="my"]')).not.toBeNull();
    expect(document.querySelector('[data-phone-apps-seg="discover"]')).not.toBeNull();
    expect(document.querySelector('.phone-all-scrub')).not.toBeNull();

    // Update badge renders when apps:updates-count fires
    KibotoEventBus.emit('apps:updates-count', 3);
    expect(document.querySelector('.phone-all-seg-badge')?.textContent).toBe('3');

    // Tapping Discover opens containers with discover view
    /** @type {HTMLElement} */ (document.querySelector('[data-phone-apps-seg="discover"]')).click();
    expect(opened).toEqual([['containers', 'discover']]);

    // Filter chips work cleanly (All vs Pinned vs Built-in)
    expect(document.querySelector('[data-nav="pinned"]')).toBeNull();
    /** @type {HTMLElement} */ (document.querySelector('[data-phone-apps-filter="pinned"]')).click();
    expect(document.querySelector('[data-nav="pinned"]')).not.toBeNull();
  });

  it('syncs App Inspector single-back header and enforces 44px tab cue + tokenized mobile sheets', async () => {
    const win = document.createElement('div');
    win.id = 'containers-manager-window';
    win.className = 'os-window open';
    win.style.display = 'flex';
    win.innerHTML = `<div id="aps-installed"><div id="aps-inspect" hidden></div></div>`;
    document.body.appendChild(win);

    await openAppPage(
      win,
      { name: 'Paperless-ngx', state: 'running', __app: true, parts: [{ state: 'running' }] },
      { canManage: true, overview: () => {}, word: 'Running', look: 'run' }
    );

    expect(document.getElementById('phone-page-title')?.textContent).toBe('Paperless-ngx');
    expect(document.getElementById('phone-back')?.hidden).toBe(false);

    closeAppPage(true);
    expect(document.getElementById('phone-page-title')?.textContent).not.toBe('Paperless-ngx');

    const apgCss = readCss('app-page-lazy.css');
    const apsCss = readCss('apps-store-lazy.css');
    const dkdCss = readCss('66-docker-dialogs.css');
    const fansCss = readCss('11-fans-smart.css');
    expect(apgCss).toContain('body.phone-shell [data-apg-back]');
    expect(apgCss).toContain('min-width: 44px; min-height: 44px;');
    expect(apsCss).toContain('body.phone-shell :is([data-aps-back]');
    expect(dkdCss).toContain('body.phone-shell :is(#app-deploy-modal-overlay');
    expect(fansCss).not.toContain('#0e1b1d) !important');
    expect(fansCss).toContain('body.phone-shell #stack-inspector-overlay');
  });
});

describe('Wave 3D: Kib zero keyboard ambush, single header & restored chat actions', () => {
  it('does not auto-focus chat input on phone-shell, syncs unified header orbs & restores More actions', async () => {
    const chatPane = document.createElement('div');
    chatPane.id = 'mgmt-pane-ai-chat';
    chatPane.innerHTML = `<textarea id="ai-chat-input"></textarea><button id="btn-ai-chat-send"></button>`;
    const ragPane = document.createElement('div');
    ragPane.id = 'mgmt-pane-ai-rag';
    ragPane.innerHTML = `<input id="ai-rag-query-input" /><button id="btn-ai-rag-ask"></button>`;
    document.body.append(chatPane, ragPane);

    const chatInput = /** @type {HTMLTextAreaElement} */ (document.getElementById('ai-chat-input'));
    const focusSpy = vi.spyOn(chatInput, 'focus');

    await openKibWindow('mgmt-pane-ai-chat');
    expect(focusSpy).not.toHaveBeenCalled();

    // Unified single Top App Bar has Chats, New chat, More orbs and NO Back button on root Ask view
    expect(document.getElementById('phone-back')?.hidden).toBe(true);
    const orbs = Array.from(document.querySelectorAll('#phone-header-actions .phone-header-orb'), (b) =>
      b.getAttribute('data-phone-hdr-id')
    );
    expect(orbs).toEqual(['kib-chats', 'kib-new', 'kib-more']);
    expect(document.body.classList.contains('phone-has-custom-actions')).toBe(true);

    // Clicking More orb opens unified bottom sheet with all restored chat actions
    await openKibMoreSheet();
    expect(openedSheets.length).toBe(1);
    const ids = openedSheets[0].items.map((i) => i.id);
    expect(ids).toEqual([
      'kib-more-find',
      'kib-more-pin',
      'kib-more-rename',
      'kib-more-md',
      'kib-more-json',
      'kib-more-settings',
      'kib-more-clear',
      'kib-more-delete',
    ]);
    expect(openedSheets[0].items.find((i) => i.id === 'kib-more-clear')?.destructive).toBe(true);
    expect(openedSheets[0].items.find((i) => i.id === 'kib-more-delete')?.destructive).toBe(true);
    expect(openedSheets[0].items.every((i) => i.iconHref?.startsWith('/zi-sprite.svg#zi-'))).toBe(true);

    // Switching to Find photos and files shows Back button in Top App Bar
    await showKibPane('mgmt-pane-ai-rag');
    syncKibPhoneHeader();
    expect(document.getElementById('phone-back')?.hidden).toBe(false);

    // Desktop mode still focuses chat input normally
    phoneShell.enablePhoneShell(false);
    focusSpy.mockClear();
    await showKibPane('mgmt-pane-ai-chat');
    expect(focusSpy).toHaveBeenCalledTimes(1);

    const kibCss = readCss('kib-window.css');
    expect(kibCss).toContain('body.phone-shell .kibw-phone-top { display: none; }');
    expect(kibCss).toContain('body.theme-oled:not(.theme-light).phone-shell .kib-window');
    expect(kibCss).toContain('body.theme-light.phone-shell .kib-window');
  });
});
