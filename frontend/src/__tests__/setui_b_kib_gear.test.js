/**
 * Kib's own Settings (setui-b, then kibcv-a's KibSettings board): the gear shows one page with For
 * me (every person) and Household (those who manage Kib) as cards. Settings' old Kib pane is kept,
 * with its handlers, under For experts.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../management-dom.js', async (orig) => ({
  .../** @type {any} */ (await orig()),
  ensureManagementDom: vi.fn(async () => {}),
}));
vi.mock('../components/dock.js', () => ({ makeDraggable: vi.fn(), bringToFront: vi.fn() }));
const ai = vi.hoisted(() => ({
  initAiKnowledgeEngine: vi.fn(),
  fetchAndRenderAiStatus: vi.fn(),
  runAiVisualSearch: vi.fn(),
  _getActiveAiSearchQuery: vi.fn(() => ''),
  bindStartOver: vi.fn(),
  activeChat: vi.fn(() => null),
  shownTitle: (x) => x,
}));
vi.mock('../components/management/ai.js', () => ai);
const extras = vi.hoisted(() => vi.fn());
vi.mock('../components/management/kib-access.js', async (orig) => ({
  .../** @type {any} */ (await orig()),
  loadKibExtras: extras,
}));
const answers = vi.hoisted(() => ({ me: /** @type {any} */ ({ allowed: true, search: false }), status: {} }));
vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(async (url) => {
      if (url === '/api/ai/access/me') return answers.me;
      if (url === '/api/media/status') return answers.status;
      if (url === '/api/ai/conversations') return { conversations: [{ id: 'a' }, { id: 'b' }] };
      if (url === '/api/ai/sees') return { own: true, web: true, cap: 365, keep: 90, own_folders: ['Paperwork'] };
      if (url === '/api/ai/config') return { model_choice: 'auto', active_model: 'small' };
      if (url === '/api/ai/access') return { people: [{ id: 'u1', name: 'Sam', role: 'adult', on: true, web: true }] };
      return {};
    }),
    put: vi.fn(async () => ({})),
    post: vi.fn(async () => ({})),
  },
}));

const { KibotoEventBus } = await import('../event-bus.js');
const { openKibWindow, showKibSettings, closeKibSettings, forMeHtml, SETTINGS } =
  await import('../components/kib-window.js');
const flush = () => new Promise((r) => setTimeout(r, 0));
const $ = (sel) => /** @type {HTMLElement} */ (document.querySelector(sel));

const ADMIN = { username: 'sam', role_id: 'superadmin', scopes: ['*'] };
const MEMBER = { username: 'jo', role_id: 'share_user', scopes: ['shares:read', 'system:view'] };

describe('the gear in Kib’s window', () => {
  beforeEach(() => {
    document.body.innerHTML = `<div id="mgmt-sec-ai">
      <button id="mgmt-tab-ai-index"></button>
      <div id="mgmt-pane-ai-chat" class="mgmt-tab-pane"><textarea id="ai-chat-input"></textarea></div>
      <div id="mgmt-pane-ai-rag" class="mgmt-tab-pane"></div>
      <div id="mgmt-pane-ai-index" class="mgmt-tab-pane" style="display: none;"><div id="kib-who-mount"></div></div>
    </div>`;
    vi.clearAllMocks();
    answers.me = { allowed: true, search: false };
    answers.status = { enabled: false };
  });

  it('shows For me and Household on one page for those who manage Kib, with the old pane under For experts', async () => {
    KibotoEventBus.emit('session:user', ADMIN);
    await openKibWindow(SETTINGS);
    const win = $('#kib-window');
    expect(win.classList.contains('is-settings')).toBe(true);
    expect($('[data-kibw="settings"]').getAttribute('aria-pressed')).toBe('true');
    expect($('.kibw-app').hidden).toBe(true);
    expect($('[data-kibset="me"]').getAttribute('aria-selected')).toBe('true');
    expect($('#kib-set-me').textContent).toContain('Pinned chats are kept. 2 chats now.');
    expect($('#kib-set-house').textContent).toContain('How Kib thinks');
    const pane = $('#mgmt-pane-ai-index');
    expect(pane.parentElement?.classList.contains('kibs-experts-body')).toBe(true);
    expect(pane.style.display).toBe('block');
    expect($('#mgmt-tab-ai-index').hasAttribute('hidden')).toBe(true);
    expect(ai.initAiKnowledgeEngine).toHaveBeenCalled();
    expect(ai.fetchAndRenderAiStatus).toHaveBeenCalled();
    expect(extras).toHaveBeenCalledWith('mgmt-pane-ai-index');
    await vi.waitFor(() => expect($('#kib-more')).not.toBeNull());
    expect(pane.nextElementSibling?.id).toBe('kib-more-mount');
    // drawn again, the old pane keeps its place and handlers
    await showKibSettings('house');
    expect($('#mgmt-pane-ai-index').parentElement?.classList.contains('kibs-experts-body')).toBe(true);
    expect($('[data-kibset="house"]').getAttribute('aria-selected')).toBe('true');
  });

  it('shows For me only to everyone else, with what is off for them', async () => {
    KibotoEventBus.emit('session:user', MEMBER);
    await openKibWindow(SETTINGS);
    await flush();
    expect($('#kib-set-me').hidden).toBe(false);
    expect($('#kib-set-me').textContent).toContain('Searching with Kib is turned off for you.');
    expect($('#kib-set-house')).toBeNull();
    expect($('[data-kibset]')).toBeNull();
    expect(await showKibSettings('house')).toBe('me');
    expect($('#mgmt-pane-ai-index').parentElement?.id).toBe('mgmt-sec-ai'); // not theirs: left where it was
  });

  it('the gear and Back go between the settings and Ask', async () => {
    KibotoEventBus.emit('session:user', ADMIN);
    await openKibWindow('mgmt-pane-ai-chat');
    expect($('#kib-window').classList.contains('is-settings')).toBe(false);
    $('[data-kibw="settings"]').click();
    await vi.waitFor(() => expect($('[data-kibw="back"]')).not.toBeNull());
    expect($('#kib-window').classList.contains('is-settings')).toBe(true);
    $('[data-kibw="back"]').click();
    expect($('#kib-window').classList.contains('is-settings')).toBe(false);
    expect($('.kibw-app').hidden).toBe(false);
    expect($('#mgmt-pane-ai-chat').style.display).toBe('flex');
    await showKibSettings();
    $('[data-kibw="settings"]').click(); // the gear again closes them
    expect($('#kib-window').classList.contains('is-settings')).toBe(false);
    await openKibWindow(SETTINGS);
    await openKibWindow('mgmt-pane-ai-rag'); // a link to Find photos and files leaves the settings
    expect($('#kib-window').classList.contains('is-settings')).toBe(false);
    expect($('#kib-window').classList.contains('is-find')).toBe(true);
    closeKibSettings();
  });

  it('For me says when Kib is not theirs at all', () => {
    const box = document.createElement('div');
    box.innerHTML = forMeHtml({ allowed: false, search: false });
    expect(box.textContent).toContain('Asking Kib is turned off for you.');
    expect(box.querySelector('.kibw-set-state')).toBeNull();
    box.innerHTML = forMeHtml(null, 'Kib is ready');
    expect(box.querySelector('.kibw-set-state')?.textContent).toBe('Kib is ready');
  });
});
