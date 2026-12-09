/**
 * setui-b: Kib's settings left Settings for a gear in Kib's own window. For me says what this person
 * may do; Household holds Kib's settings for everyone, taken out of Settings' markup with their
 * handlers, and only for those who manage Kib.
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
      if (url === '/api/ai/status') return answers.status;
      return {};
    }),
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
      <div id="mgmt-pane-ai-chat" class="mgmt-tab-pane"><input id="ai-chat-input"></div>
      <div id="mgmt-pane-ai-rag" class="mgmt-tab-pane"></div>
      <div id="mgmt-pane-ai-index" class="mgmt-tab-pane" style="display: none;"><div id="kib-who-mount"></div></div>
    </div>`;
    vi.clearAllMocks();
    answers.me = { allowed: true, search: false };
    answers.status = { enabled: false };
  });

  it('opens on Household for those who manage Kib, with its settings moved into the window', async () => {
    KibotoEventBus.emit('session:user', ADMIN);
    await openKibWindow(SETTINGS);
    const win = $('#kib-window');
    expect(win.classList.contains('is-settings')).toBe(true);
    expect($('[data-kibw="settings"]').getAttribute('aria-pressed')).toBe('true');
    expect($('.kib-window-tabs').hasAttribute('hidden')).toBe(true);
    expect($('[data-kibset="house"]').getAttribute('aria-selected')).toBe('true');
    expect($('#kib-set-house').hidden).toBe(false);
    const pane = $('#mgmt-pane-ai-index');
    expect(pane.parentElement?.id).toBe('kib-set-house');
    expect(pane.style.display).toBe('block');
    expect($('#mgmt-tab-ai-index').hasAttribute('hidden')).toBe(true);
    expect(/** @type {HTMLElement} */ ($('[data-kibset-only]')).hidden).toBe(true);
    expect(ai.initAiKnowledgeEngine).toHaveBeenCalled();
    expect(ai.fetchAndRenderAiStatus).toHaveBeenCalled();
    expect(extras).toHaveBeenCalledWith('mgmt-pane-ai-index');
    // Kib's settings that had only an API come after the pane (setui-b)
    await vi.waitFor(() => expect($('#kib-more')).not.toBeNull());
    expect($('#kib-more-mount').parentElement?.id).toBe('kib-set-house');
    expect(pane.nextElementSibling?.id).toBe('kib-more-mount');
  });

  it('opens on For me for everyone else: Kib’s state and what they may do, no household settings', async () => {
    KibotoEventBus.emit('session:user', MEMBER);
    await openKibWindow(SETTINGS);
    await flush();
    expect($('[data-kibset="me"]').getAttribute('aria-selected')).toBe('true');
    const me = $('#kib-set-me');
    expect(me.hidden).toBe(false);
    expect(me.textContent).toContain('Kib is off');
    expect(me.textContent).toContain('You can ask Kib.');
    expect(me.textContent).toContain('Searching with Kib is turned off for you.');
    expect(await showKibSettings('house')).toBe('house');
    expect($('#mgmt-pane-ai-index').parentElement?.id).toBe('mgmt-sec-ai'); // not theirs: left where it was
    expect($('#mgmt-pane-ai-index').style.display).toBe('none');
    expect(/** @type {HTMLElement} */ ($('[data-kibset-only]')).hidden).toBe(false);
  });

  it('the gear and Back go between the settings and Ask; a tab click switches the view', async () => {
    KibotoEventBus.emit('session:user', ADMIN);
    await openKibWindow('mgmt-pane-ai-chat');
    expect($('#kib-window').classList.contains('is-settings')).toBe(false);
    $('[data-kibw="settings"]').click();
    await flush();
    await flush();
    expect($('#kib-window').classList.contains('is-settings')).toBe(true);
    $('[data-kibset="me"]').click();
    await flush();
    await flush();
    expect($('#kib-set-me').hidden).toBe(false);
    expect($('#kib-set-house').hidden).toBe(true);
    $('[data-kibw="back"]').click();
    expect($('#kib-window').classList.contains('is-settings')).toBe(false);
    expect($('.kib-window-body').hasAttribute('hidden')).toBe(false);
    expect($('#mgmt-pane-ai-chat').style.display).toBe('flex');
    await showKibSettings();
    $('[data-kibw="settings"]').click(); // the gear again closes them
    expect($('#kib-window').classList.contains('is-settings')).toBe(false);
    await openKibWindow(SETTINGS);
    await openKibWindow('mgmt-pane-ai-rag'); // a link to Search leaves the settings
    expect($('#kib-window').classList.contains('is-settings')).toBe(false);
    closeKibSettings();
  });

  it('For me says when Kib is not theirs at all, and the off note points to the gear', () => {
    const box = document.createElement('div');
    box.innerHTML = forMeHtml({ allowed: false, search: false });
    expect(box.textContent).toContain('Asking Kib is turned off for you.');
    expect(box.querySelector('.kibw-set-state')).toBeNull();
    box.innerHTML = forMeHtml(null, 'Kib is ready');
    expect(box.querySelector('.kibw-set-state')?.textContent).toBe('Kib is ready');
  });
});
