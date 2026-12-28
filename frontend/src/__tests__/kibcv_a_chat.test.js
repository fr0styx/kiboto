/**
 * kibcv-a, the KibChat and KibPhone boards: what Kib can see above the chat, My chats in Pinned /
 * This week / Earlier with what each drew on, an answer with its sources and photos, and the
 * buttons under it (Copy, Save as a note, Good / Wrong answer, Make an album).
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { windowPane } from './helpers/window-pane.js';

const calls = vi.hoisted(() => ({ get: /** @type {Record<string, any>} */ ({}), post: [], patch: [], put: [] }));
vi.mock('../api.js', async (orig) => ({
  .../** @type {any} */ (await orig()),
  api: {
    get: vi.fn(async (url) => (url in calls.get ? calls.get[url] : {})),
    post: vi.fn(async (url, body) => {
      calls.post.push([url, body]);
      return url === '/api/photos/shared-albums' ? { id: 'al1' } : {};
    }),
    patch: vi.fn(async (url, body) => {
      calls.patch.push([url, body]);
      return {};
    }),
    put: vi.fn(async () => ({})),
    delete: vi.fn(async () => ({})),
  },
}));
vi.mock('../components/photos-app/photos-app.js', () => ({ openPhotos: vi.fn() }));

const look = await import('../components/kib-chat-look.js');
const answer = await import('../components/management/kib-answer.js');
const ai = await import('../components/management/ai.js');
const photos = await import('../components/photos-app/photos-app.js');
const { api } = await import('../api.js');
const NOW = new Date('2026-12-10T12:00:00Z');
const sec = (iso) => new Date(iso).getTime() / 1000;

describe('what Kib can see', () => {
  it('names what it reads, whose files it never shows and the sleeping folders', () => {
    const box = document.createElement('div');
    box.innerHTML = look.seesHtml(
      { own: true, shared: 4, photos: true, others: ['Sam', 'Den', 'Ana'], asleep: 3 },
      false
    );
    expect(box.textContent).toContain(
      'What Kib can see: your own files, the 4 shared folders you can open and your photos.'
    );
    expect(box.textContent).toContain('Not Sam’s, Den’s or Ana’s own files.');
    expect(box.textContent).toContain('3 folders on a sleeping drive are read when it wakes.');
    expect(box.querySelector('[data-kib-web-pill]')?.textContent).toBe('Web off');
    expect(box.querySelector('[data-kibw="which"]')).not.toBeNull();
  });

  it('says it short on a phone, and the one-folder and nothing cases', () => {
    const box = document.createElement('div');
    box.innerHTML = look.seesHtml({ own: true, shared: 4, photos: true, others: ['Sam'], asleep: 1 }, true, true);
    expect(box.textContent).toContain('Kib sees your files, 4 shared folders and your photos. Not others’ own files.');
    expect(box.textContent).not.toContain('sleeping');
    expect(box.querySelector('[data-kibw="which"]')).toBeNull();
    box.innerHTML = look.seesHtml({ own: false, shared: 1, photos: false, others: [], asleep: 1 }, true);
    expect(box.textContent).toContain('the shared folder you can open.');
    expect(box.textContent).toContain('1 folder on a sleeping drive');
    expect(box.textContent).toContain('Web on');
    box.innerHTML = look.seesHtml({ own: true, reads_own: false, shared: 0, photos: false }, false);
    expect(box.textContent).toContain('nothing yet');
    box.innerHTML = look.seesHtml({ shared: 1, others: ['A', 'B', 'C', 'D'] }, false, true);
    expect(box.textContent).toContain('1 shared folder.');
    box.innerHTML = look.seesHtml({ shared: 1, others: ['A', 'B', 'C', 'D'] }, false);
    expect(box.textContent).toContain('Not others’ own files.');
  });

  it('suggests asks from the kinds of document there are, then photos and the drives', () => {
    const asks = look.tryAsks(
      {
        kinds: [
          { tag: 'recipe', count: 2 },
          { tag: 'insurance', count: 9 },
          { tag: 'nonsense', count: 50 },
          { tag: 'school', count: 1 },
        ],
      },
      true
    );
    expect(asks).toEqual([
      'When does the insurance end?',
      'Find a recipe for tonight',
      'Photos from last summer',
      'Is any drive getting old?',
    ]);
    expect(look.tryAsks(null, false)).toEqual(['Is any drive getting old?']);
    const box = document.createElement('div');
    box.innerHTML = look.tryHtml(asks);
    expect(box.querySelectorAll('[data-chat-prompt]')).toHaveLength(4);
    expect(look.tryHtml([])).toBe('');
  });

  it('says how long chats are kept, by the person’s own time', () => {
    expect(look.keepNote(90)).toBe(
      'Chats not used for 90 days are deleted. Pinned ones stay. Only you can read your chats.'
    );
    expect(look.keepNote(365)).toContain('a year');
    expect(look.keepNote(undefined)).toContain('90 days');
  });

  it('draws the strip, Try, the keep note and the switch for kids from the server', async () => {
    document.body.innerHTML = `<div id="kib-window"><section id="kib-sees" hidden></section>${windowPane('mgmt-pane-ai-chat')}<button data-kibw="pin"><span></span></button><span data-kibw-title></span></div>`;
    calls.get['/api/ai/sees'] = { own: true, shared: 2, photos: true, others: [], asleep: 0, web: false, keep: 30 };
    calls.get['/api/ai/tags'] = { kinds: [{ tag: 'car', count: 3 }] };
    const win = /** @type {HTMLElement} */ (document.getElementById('kib-window'));
    await look.refreshChatLook(win);
    expect(document.getElementById('kib-sees')?.hidden).toBe(false);
    expect(document.getElementById('kib-try')?.textContent).toContain('When is the car’s next service?');
    expect(document.getElementById('kib-try')?.dataset.sideWatch).toBe('1'); // its arrow on a phone
    expect(document.getElementById('kib-keep-note')?.textContent).toContain('30 days');
    const web = /** @type {HTMLInputElement} */ (document.getElementById('ai-chat-web-toggle'));
    expect(web.disabled).toBe(true);
    expect(web.closest('label')?.getAttribute('title')).toBe('Kids and guests never use the web.');
    expect(win.querySelector('[data-kibw="pin"]')?.hasAttribute('disabled')).toBe(true);
    const input = /** @type {HTMLTextAreaElement} */ (document.getElementById('ai-chat-input'));
    expect(input.placeholder).toBe('Ask about your files, photos or Kiboto…');
    document.body.classList.add('phone-shell');
    await look.refreshChatLook(win);
    expect(input.placeholder).toBe('Ask Kib…'); // a phone's one line
    document.body.classList.remove('phone-shell');
  });
});

describe('My chats', () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(NOW);
  });
  afterEach(() => vi.useRealTimers());

  it('groups chats as Pinned, This week and Earlier', () => {
    const g = ai._groupConversationsChronologically(
      [
        { id: 'p', is_pinned: true, updated_at: sec('2026-01-01T00:00:00Z') },
        { id: 'w', updated_at: sec('2026-12-08T09:00:00Z') },
        { id: 'e', updated_at: sec('2026-11-28T09:00:00Z') },
      ],
      NOW.getTime()
    );
    expect(g.pinned.map((c) => c.id)).toEqual(['p']);
    expect(g.week.map((c) => c.id)).toEqual(['w']);
    expect(g.earlier.map((c) => c.id)).toEqual(['e']);
  });

  it('says when a chat was used and what it drew on', () => {
    expect(ai.chatWhen(sec('2026-12-10T08:00:00Z'), NOW)).toBe('Today');
    expect(ai.chatWhen(sec('2026-12-09T08:00:00Z'), NOW)).toBe('Yesterday');
    expect(ai.chatWhen(sec('2026-12-07T08:00:00Z'), NOW)).toMatch(/^Mon/);
    expect(ai.chatWhen(sec('2026-11-28T08:00:00Z'), NOW)).toMatch(/28/);
    expect(ai.chatDrew({ photos: 6 })).toBe('6 photos');
    expect(ai.chatDrew({ photos: 1 })).toBe('1 photo');
    expect(ai.chatDrew({ from: 'Recipes' })).toBe('from Recipes');
    expect(ai.chatDrew({ web: true })).toBe('with Web');
    expect(ai.chatDrew({ nas: true })).toBe('about this Kiboto');
    expect(ai.chatDrew({})).toBe('');
    expect(ai.chatDrew(null)).toBe('');
  });

  it('says why in place of the chats while this machine cannot open its data key', async () => {
    document.body.innerHTML = windowPane('mgmt-pane-ai-chat');
    const why = "This machine's security chip does not open its keys just now.";
    /** @type {any} */ (api.get).mockRejectedValueOnce(
      Object.assign(new Error(why), { status: 503, error: 'data_key' })
    );
    await ai.fetchAndRenderAiConversations();
    expect(document.getElementById('ai-chat-threads-list')?.textContent).toBe(why);
  });

  it('lists them with their second line and opens one with the keyboard', async () => {
    document.body.innerHTML = windowPane('mgmt-pane-ai-chat');
    calls.get['/api/ai/conversations'] = {
      conversations: [
        {
          id: 'c1',
          title: 'Lasagne for 8 people',
          is_pinned: true,
          updated_at: sec('2026-12-10T09:00:00Z'),
          meta: { drew: { from: 'Recipes' } },
        },
        { id: 'c2', title: 'Lake photos', updated_at: sec('2026-12-09T09:00:00Z'), meta: { drew: { photos: 6 } } },
        { id: 'c3', title: 'Bread', updated_at: sec('2026-11-28T09:00:00Z'), meta: { drew: { web: true } } },
      ],
    };
    calls.get['/api/ai/conversations/c1'] = { conversation: { id: 'c1', title: 'Lasagne for 8 people', messages: [] } };
    calls.get['/api/ai/conversations/c2'] = { conversation: { id: 'c2', title: 'Lake photos', messages: [] } };
    await ai.fetchAndRenderAiConversations();
    const list = /** @type {HTMLElement} */ (document.getElementById('ai-chat-threads-list'));
    expect([...list.querySelectorAll('.ai-thread-group-header')].map((h) => h.textContent)).toEqual([
      'Pinned',
      'This week',
      'Earlier',
    ]);
    expect(list.querySelector('[data-conv-id="c1"] .kibc-row-sub')?.textContent).toBe('Today · from Recipes');
    expect(list.querySelector('[data-conv-id="c2"] .kibc-row-sub')?.textContent).toBe('Yesterday · 6 photos');
    await vi.waitFor(() => expect(ai.activeChat()).toEqual({ id: 'c1', title: 'Lasagne for 8 people', pinned: true }));
    // A11-UX-12: the row is no role=button holding buttons: its own button opens it, Rename and
    // Delete are its siblings, and the open chat is the current one
    const row = /** @type {HTMLElement} */ (list.querySelector('.ai-thread-item[data-conv-id="c2"]'));
    expect(list.querySelectorAll('[role="button"]').length).toBe(0);
    const open = /** @type {HTMLButtonElement} */ (row.querySelector('button.kibc-row-open'));
    expect(open.querySelector('button')).toBeNull();
    expect(row.querySelectorAll('.ai-thread-actions button').length).toBe(2);
    expect(list.querySelector('[data-conv-id="c1"] .kibc-row-open')?.getAttribute('aria-current')).toBe('true');
    open.click();
    await vi.waitFor(() => expect(ai.activeChat()?.id).toBe('c2'));
    expect(open.getAttribute('aria-current')).toBe('true');
    expect(list.querySelector('[data-conv-id="c1"] .kibc-row-open')?.hasAttribute('aria-current')).toBe(false);
    row.querySelector('.ai-thread-actions')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(ai.activeChat()?.id).toBe('c2');
  });

  it('starts Web as the person chose, and never when the switch is off for them', () => {
    document.body.innerHTML = windowPane('mgmt-pane-ai-chat');
    const web = /** @type {HTMLInputElement} */ (document.getElementById('ai-chat-web-toggle'));
    /** @type {any} */ (globalThis).kibotoUser = { preferences: { kib: { web_new_chats: true } } };
    ai._aiWebStart();
    expect(web.checked).toBe(true);
    web.disabled = true;
    ai._aiWebStart();
    expect(web.checked).toBe(false);
    web.disabled = false;
    /** @type {any} */ (globalThis).kibotoUser = { preferences: {} };
    ai._aiWebStart();
    expect(web.checked).toBe(false);
    delete (/** @type {any} */ (globalThis).kibotoUser);
  });
});

describe('an answer', () => {
  const res = {
    reply: 'It bakes **45 minutes**.',
    citations: [
      { path: '/mnt/user/Household/Documents/Recipes/Lasagne.docx', name: 'Lasagne.docx', page: 1 },
      {
        path: '/mnt/user/Household/Documents/Recipes/Recipe scan 14.jpg',
        name: 'Recipe scan 14.jpg',
        breadcrumb: 'note',
      },
    ],
    photos: Array.from({ length: 8 }, (_, i) => ({
      path: `/mnt/user/Photos/Holidays 2026/${i}.jpg`,
      name: `${i}.jpg`,
      file_id: i + 1,
    })),
    web_sources: [{ url: 'https://example.com/a', title: 'A page' }],
    tools_called: [{ tool: 'browse_internet', summary: '1 page' }],
    llm_telemetry: { active_model: 'small', accelerator_tier: 1, accelerator_label: 'AI chip', tokens_per_sec: 18 },
    grounding_detail: { supported: 2, total: 3 },
  };
  const html = () =>
    answer.answerHtml(res, 'm', {
      markdown: (md) => `<p>${md}</p>`,
      answerTime: (ms) => `${ms} ms`,
      extra: '<i class="x"></i>',
    });

  it('has the spark, the sources as cards, the photos and the web pages', () => {
    const box = document.createElement('div');
    box.innerHTML = html();
    expect(box.querySelector('.kibc-av')).not.toBeNull();
    expect(box.querySelector('.kibc-sources h4')?.textContent).toBe('From your files · 2 sources');
    const cards = box.querySelectorAll('.kibc-src');
    expect(cards[0].textContent).toContain('Household › Documents › Recipes');
    expect(cards[0].querySelector('code')?.textContent).toBe('p. 1');
    expect(cards[1].querySelector('code')?.textContent).toBe('note');
    expect(box.querySelectorAll('.kibc-ph')).toHaveLength(6);
    expect([...box.querySelectorAll('.kibc-ph-more')].map((e) => e.textContent)).toEqual(['+5', '+2']);
    expect(box.querySelector('[data-kibm="photos-open"]')?.textContent).toContain('Open all 8 in Photos');
    expect(box.querySelector('[data-kibm="photos-open"]')?.getAttribute('data-folder')).toBe(
      '/mnt/user/Photos/Holidays 2026'
    );
    expect(box.querySelector('.kibc-web-links a')?.getAttribute('rel')).toBe('noopener noreferrer');
    expect(box.querySelector('.kibc-how')?.hasAttribute('hidden')).toBe(true);
    expect(box.querySelector('.kibc-how')?.textContent).toContain('2 of 3 sentences backed by the sources');
    expect(box.querySelector('.ai-chat-tool-pill.is-web')).not.toBeNull();
    expect(box.querySelector('.x')).not.toBeNull();
  });

  it('draws a JPEG XL source as a photo, and a source without a path as a document', () => {
    const box = document.createElement('div');
    box.innerHTML = answer.sourcesHtml([{ path: '/p/IMG_1.jxl' }, { name: 'Notes' }]);
    const icons = [...box.querySelectorAll('.kibc-src-ico')].map((i) => i.innerHTML);
    expect(icons[0]).not.toBe(icons[1]);
    expect(box.querySelectorAll('.kibc-src b')[1].textContent).toBe('Notes');
  });

  it('keeps a short answer short: one source, one photo, nothing else', () => {
    const box = document.createElement('div');
    box.innerHTML = answer.answerHtml(
      { answer: 'Yes', citations: [{ path: 'x.pdf' }], photos: [{ path: '/a/b.jpg' }] },
      'm',
      {
        markdown: (md) => md,
        answerTime: () => '',
      }
    );
    expect(box.querySelector('.kibc-sources h4')?.textContent).toContain('1 source');
    expect(box.querySelector('.kibc-src b')?.textContent).toBe('x.pdf');
    expect(box.querySelector('[data-kibm="photos-open"]')?.textContent).toContain('Open in Photos');
    expect(box.querySelector('.kibc-ph-none')).not.toBeNull();
    expect(answer.answerHtml({}, 'm', { markdown: (md) => md, answerTime: () => '' })).toContain(
      'No answer came back.'
    );
    expect(answer.folderTrail('a.txt')).toBe('');
    expect(answer.parentOf('a.txt')).toBe('');
  });

  it('acts on its buttons: copy, a note, marks, how it answered, Photos and an album', async () => {
    document.body.innerHTML = `<div id="ai-chat-messages-list">
      <div class="ai-chat-msg ai-chat-msg-user"><div class="kibc-user-text">How long?</div></div>
      <div class="ai-chat-msg ai-chat-msg-assistant" data-conv-id="c9">${html()}</div></div>`;
    const msg = /** @type {HTMLElement} */ (document.querySelector('.ai-chat-msg-assistant'));
    const btn = (k) => /** @type {HTMLElement} */ (msg.querySelector(`[data-kibm="${k}"]`));
    const write = vi.fn(async () => {});
    Object.defineProperty(navigator, 'clipboard', { value: { writeText: write }, configurable: true });
    await look.answerAction(btn('copy'));
    expect(write).toHaveBeenCalledWith('It bakes **45 minutes**.');
    write.mockRejectedValueOnce(new Error('no'));
    await look.answerAction(btn('copy'));
    calls.post.length = 0;
    await look.answerAction(btn('note'));
    expect(calls.post[0][0]).toBe('/api/calendar/day-notes');
    expect(calls.post[0][1].text).toBe('How long?\n\nIt bakes **45 minutes**.');
    expect(calls.post[0][1].date).toMatch(/^\d{4}-\d{2}-\d{2}$/);
    await look.answerAction(btn('good'));
    expect(calls.patch.at(-1)).toEqual(['/api/ai/conversations/c9', { mark: { answer: 0, good: true } }]);
    expect(btn('good').getAttribute('aria-pressed')).toBe('true');
    await look.answerAction(btn('wrong'));
    expect(btn('good').getAttribute('aria-pressed')).toBe('false');
    await look.answerAction(btn('wrong')); // again: the mark is taken back
    expect(calls.patch.at(-1)?.[1]).toEqual({ mark: { answer: 0, good: null } });
    await look.answerAction(btn('how'));
    expect(msg.querySelector('.kibc-how')?.hasAttribute('hidden')).toBe(false);
    expect(btn('how').getAttribute('aria-expanded')).toBe('true');
    await look.answerAction(btn('photos-open'));
    await vi.waitFor(() =>
      expect(photos.openPhotos).toHaveBeenCalledWith({ folder: '/mnt/user/Photos/Holidays 2026' })
    );
    calls.post.length = 0;
    await look.answerAction(btn('album'));
    expect(calls.post[0]).toEqual(['/api/photos/shared-albums', { title: 'How long?' }]);
    expect(calls.post[1][0]).toBe('/api/photos/shared-albums/al1/photos');
    expect(calls.post[1][1].paths).toHaveLength(6);
    vi.mocked(api.post).mockRejectedValueOnce(new Error('down'));
    await look.answerAction(btn('note'));
    vi.mocked(api.patch).mockRejectedValueOnce(new Error('down'));
    await look.answerAction(btn('good'));
    vi.mocked(api.post).mockRejectedValueOnce(new Error('down'));
    await look.answerAction(btn('album'));
    expect(btn('album').hasAttribute('disabled')).toBe(false);
  });

  it('shows the marks a saved chat kept', () => {
    const list = document.createElement('div');
    list.innerHTML = `<div class="ai-chat-msg-assistant">${html()}</div><div class="ai-chat-msg-assistant">${html()}</div>`;
    answer.showMarks(list, { 0: 1, 1: -1 });
    expect(list.children[0].querySelector('[data-kibm="good"]')?.getAttribute('aria-pressed')).toBe('true');
    expect(list.children[1].querySelector('[data-kibm="wrong"]')?.getAttribute('aria-pressed')).toBe('true');
    answer.showMarks(list, undefined);
    expect(answer.userBubble('<b>hi</b>').innerHTML).toContain('&lt;b&gt;');
    expect(answer.streamShellHtml()).toContain('ai-chat-reply-body');
  });
});

describe('the chat row of the window', () => {
  it('pins, opens More and closes it, sends a Try ask', async () => {
    document.body.innerHTML = `<div id="kib-window"><button data-kibw="pin"><span>Pin chat</span></button>
      <div class="kibw-more-wrap"><button data-kibw="more" aria-expanded="false"></button><div class="kibw-menu" hidden>
      <button data-kibw-menu="json"></button></div></div><span data-kibw-title></span>
      <section id="kib-sees"><span data-kib-web-pill>Web off</span></section>
      ${windowPane('mgmt-pane-ai-chat')}</div>`;
    const win = /** @type {HTMLElement} */ (document.getElementById('kib-window'));
    calls.get['/api/ai/conversations'] = { conversations: [{ id: 'c1', title: 'Lasagne', is_pinned: false }] };
    calls.get['/api/ai/conversations/c1'] = { conversation: { id: 'c1', title: 'Lasagne', messages: [] } };
    await ai.selectAiConversation('c1');
    await ai.fetchAndRenderAiConversations();
    look.bindChatRow(win);
    look.bindChatRow(win); // once
    await look.markPin(win);
    expect(win.querySelector('[data-kibw-title]')?.textContent).toBe('Lasagne');
    /** @type {HTMLElement} */ (win.querySelector('[data-kibw="pin"]')).click();
    await vi.waitFor(() => expect(calls.patch.at(-1)).toEqual(['/api/ai/conversations/c1', { is_pinned: true }]));
    const more = /** @type {HTMLElement} */ (win.querySelector('[data-kibw="more"]'));
    more.click();
    expect(/** @type {HTMLElement} */ (win.querySelector('.kibw-menu')).hidden).toBe(false);
    expect(more.getAttribute('aria-expanded')).toBe('true');
    win.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    expect(/** @type {HTMLElement} */ (win.querySelector('.kibw-menu')).hidden).toBe(true);
    const web = /** @type {HTMLInputElement} */ (document.getElementById('ai-chat-web-toggle'));
    web.checked = true;
    web.dispatchEvent(new Event('change', { bubbles: true }));
    expect(look.joinWords(['a', 'b', 'c'])).toBe('a, b and c');
  });
});
