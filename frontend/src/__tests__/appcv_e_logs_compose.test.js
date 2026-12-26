/** appcv-e: the Logs and Compose tabs of an app's page (boards AppsInspector, AppsInspectorPhone). */
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn() }));
const shownCalls = [];
let shownAnswer = null;
vi.mock('../components/container-modal.js', () => ({
  shownSecrets: async (url) => {
    shownCalls.push(url);
    return shownAnswer;
  },
}));

const { api } = await import('../api.js');
const logs = await import('../components/app-page-logs.js');
const compose = await import('../components/app-page-compose.js');
const flush = () => new Promise((r) => setTimeout(r, 0));
const NOW = Date.parse('2026-12-02T12:00:00Z');

describe('the Logs tab', () => {
  it('reads levels from the words, keeps the range, merges parts by time', () => {
    expect(logs.levelOf('ERROR could not connect')).toBe('error');
    expect(logs.levelOf('warning: slow disk')).toBe('warn');
    expect(logs.levelOf('ready')).toBe('');
    expect(logs.inRange({ ts: '2026-12-02T11:30:00Z' }, 'hour', NOW)).toBe(true);
    expect(logs.inRange({ ts: '2026-12-02T10:30:00Z' }, 'hour', NOW)).toBe(false);
    expect(logs.inRange({ ts: '2026-12-02T10:30:00Z' }, 'day', NOW)).toBe(true);
    expect(logs.inRange({ ts: '2020-01-01T00:00:00Z' }, '200', NOW)).toBe(true);
    expect(logs.inRange({ ts: '' }, 'hour', NOW)).toBe(true);
    const merged = logs.mergeLines([
      { part: 'web', lines: [{ ts: '2026-12-02T11:00:02Z', msg: 'b' }] },
      { part: 'db', lines: [{ ts: '2026-12-02T11:00:01Z', msg: 'a' }] },
    ]);
    expect(merged.map((l) => `${l.part}:${l.msg}`)).toEqual(['db:a', 'web:b']);
    expect(logs.logText(merged, true)).toBe('2026-12-02T11:00:01Z [db] a\n2026-12-02T11:00:02Z [web] b');
  });

  it('shows every part, finds, follows live without a doubled line, and stops on leaving', async () => {
    document.body.innerHTML = '<div id="p"></div>';
    const panel = /** @type {HTMLElement} */ (document.getElementById('p'));
    const parts = [
      { id: 'c1', name: 'app-web-1', service: 'web' },
      { id: 'c2', name: 'app-db-1', service: 'db' },
    ];
    const read = vi.fn(async (p) => ({
      lines:
        p.id === 'c1'
          ? [{ ts: '2026-12-02T11:50:00Z', msg: 'GET / 200' }]
          : [{ ts: '2026-12-02T11:51:00Z', msg: 'WARNING checkpoint slow' }],
    }));
    const sources = [];
    const open = (url) => {
      const s = { url, onmessage: null, close: vi.fn() };
      sources.push(s);
      return s;
    };
    const view = logs.mountLogs(panel, parts, { fetchLines: read, source: open, now: () => NOW });
    await flush();
    await flush();
    const entries = () => [...panel.querySelectorAll('.apl-entry')];
    expect(entries().map((e) => e.querySelector('.apl-part').textContent)).toEqual(['web', 'db']);
    expect(entries()[1].dataset.level).toBe('warn');
    expect(panel.querySelector('[data-apl-count]').textContent).toBe('Newest at the bottom · Lines: 2');
    const find = /** @type {HTMLInputElement} */ (panel.querySelector('[data-apl-find]'));
    find.value = 'checkpoint';
    find.dispatchEvent(new Event('input', { bubbles: true }));
    await vi.waitFor(() => expect(entries()).toHaveLength(1));
    find.value = '';
    find.dispatchEvent(new Event('input', { bubbles: true }));
    const live = /** @type {HTMLInputElement} */ (panel.querySelector('[data-apl-live]'));
    live.checked = true;
    live.dispatchEvent(new Event('change', { bubbles: true }));
    expect(sources.map((s) => s.url)).toEqual([
      '/api/docker/containers/c1/logs/stream?tail=1&follow=1',
      '/api/docker/containers/c2/logs/stream?tail=1&follow=1',
    ]);
    sources[0].onmessage({ data: JSON.stringify({ ts: '2026-12-02T11:50:00Z', msg: 'GET / 200' }) }); // the tail line again
    sources[0].onmessage({ data: JSON.stringify({ ts: '2026-12-02T11:52:00Z', msg: 'ERROR upstream' }) });
    expect(entries()).toHaveLength(3);
    expect(entries()[2].dataset.level).toBe('error');
    view.dispose();
    expect(sources.every((s) => s.close.mock.calls.length === 1)).toBe(true);
  });

  it('one part: no part chips, and the time range asks for more lines', async () => {
    document.body.innerHTML = '<div id="p"></div>';
    const panel = /** @type {HTMLElement} */ (document.getElementById('p'));
    const read = vi.fn(async () => ({ lines: [{ ts: '2026-12-02T11:59:00Z', msg: 'ok' }] }));
    logs.mountLogs(panel, [{ id: 'c1', name: 'one' }], { fetchLines: read, source: vi.fn(), now: () => NOW });
    await flush();
    expect(panel.querySelector('.apl-part')).toBeNull();
    expect(read).toHaveBeenLastCalledWith({ id: 'c1', name: 'one' }, 2000);
    const range = /** @type {HTMLSelectElement} */ (panel.querySelector('[data-apl-range]'));
    range.value = '200';
    range.dispatchEvent(new Event('change', { bubbles: true }));
    expect(read).toHaveBeenLastCalledWith({ id: 'c1', name: 'one' }, 200);
  });
});

const STACK = {
  compose_yaml:
    'services:\n  web:\n    image: paperless:2.14\n    environment:\n      - PAPERLESS_SECRET_KEY=••••••••\n',
  env_content: 'DB_PASS=••••••••\n',
  has_real_file: true,
  containers: [{ id: 'c1', service: 'web', name: 'paperless-web-1', state: 'running', image: 'paperless:2.14' }],
  secrets_shown: false,
};

describe('the Compose tab', () => {
  let post;
  beforeEach(() => {
    vi.restoreAllMocks();
    shownCalls.length = 0;
    shownAnswer = null;
    document.body.innerHTML = '<div id="p"></div>';
    vi.spyOn(api, 'get').mockImplementation(async () => ({ ...STACK }));
    post = vi.spyOn(api, 'post').mockResolvedValue({
      steps: [{ service: 'web', action: 'replace', image: 'paperless:2.15', why: ['image'] }],
      elevated: [],
    });
  });
  const panel = () => /** @type {HTMLElement} */ (document.getElementById('p'));

  it('counts changed lines, marks them, and undoes them', async () => {
    const view = await compose.mountCompose(panel(), { name: 'paperless', stack: 'paperless' }, {});
    const text = /** @type {HTMLTextAreaElement} */ (panel().querySelector('[data-apc-text]'));
    expect(text.readOnly).toBe(false);
    expect(view.dirty()).toBe(false);
    expect(panel().querySelector('[data-apc-dirty]').hidden).toBe(true);
    expect(panel().querySelector('[data-apc-check]').textContent).toContain('The file reads well.');
    text.value = text.value.replace('2.14', '2.15');
    text.dispatchEvent(new Event('input'));
    expect(view.dirty()).toBe(true);
    expect(panel().querySelector('[data-apc-dirty]').textContent).toBe('Not saved · Lines changed: 1');
    expect(panel().querySelectorAll('.apc-ln.is-changed')).toHaveLength(1);
    /** @type {HTMLElement} */ (panel().querySelector('[data-apc-undo]')).click();
    expect(view.dirty()).toBe(false);
    expect(text.value).toContain('2.14');
    view.dispose();
  });

  it('Show passwords asks through the administrator’s password route, for this view only', async () => {
    shownAnswer = {
      compose_yaml: STACK.compose_yaml.replace('••••••••', 'k3y'),
      env_content: 'DB_PASS=pw\n',
      secrets_shown: true,
    };
    const view = await compose.mountCompose(panel(), { name: 'paperless', stack: 'paperless' }, {});
    expect(panel().querySelector('[data-apc-secrets]').textContent).toContain('Passwords are hidden');
    /** @type {HTMLElement} */ (panel().querySelector('[data-apc-show]')).click();
    await flush();
    await flush();
    expect(shownCalls).toEqual(['/api/docker/stacks/paperless/shown']);
    const text = /** @type {HTMLTextAreaElement} */ (panel().querySelector('[data-apc-text]'));
    expect(text.value).toContain('PAPERLESS_SECRET_KEY=k3y');
    expect(panel().querySelector('[data-apc-secrets]').textContent).toContain('Passwords are shown');
    // a GET is never asked to unmask
    expect(api.get.mock.calls.every(([u]) => !String(u).includes('unmask'))).toBe(true);
    /** @type {HTMLElement} */ (panel().querySelector('[data-apc-hide]')).click();
    await flush();
    expect(text.value).toContain('••••••••');
    view.dispose();
  });

  it('is read-only on a phone: no Apply, Save or Undo', async () => {
    await compose.mountCompose(panel(), { name: 'paperless', stack: 'paperless' }, { phone: true });
    const text = /** @type {HTMLTextAreaElement} */ (panel().querySelector('[data-apc-text]'));
    expect(text.readOnly).toBe(true);
    expect(panel().querySelector('[data-apc-apply]')).toBeNull();
    expect(panel().querySelector('[data-apc-save]')).toBeNull();
    expect(panel().textContent).toContain('Edit on a computer');
  });

  it('a file that follows a repository is read-only here; its card opens the Git sheet', async () => {
    api.get.mockImplementation(async () => ({ ...STACK, git: { url: 'https://example.org/apps', ref: '' } }));
    const openGit = vi.fn();
    await compose.mountCompose(panel(), { name: 'paperless', stack: 'paperless' }, { openGit });
    expect(/** @type {HTMLTextAreaElement} */ (panel().querySelector('[data-apc-text]')).readOnly).toBe(true);
    /** @type {HTMLElement} */ (panel().querySelector('[data-apc-git-open]')).click();
    expect(openGit).toHaveBeenCalledWith('paperless');
  });

  it('says what Apply will do from the server’s preview', async () => {
    vi.useFakeTimers();
    await compose.mountCompose(panel(), { name: 'paperless', stack: 'paperless' }, {});
    const text = /** @type {HTMLTextAreaElement} */ (panel().querySelector('[data-apc-text]'));
    text.value = text.value.replace('2.14', '2.15');
    text.dispatchEvent(new Event('input'));
    await vi.advanceTimersByTimeAsync(800);
    vi.useRealTimers();
    expect(post).toHaveBeenCalledWith(
      '/api/docker/stacks/paperless/preview',
      expect.objectContaining({ env_content: STACK.env_content })
    );
    expect(panel().querySelector('[data-apc-will]').textContent).toContain('Replaced: web (image)');
  });

  it('one container without a file of its own: Kiboto’s file, read-only, and its own Show route', async () => {
    api.get.mockImplementation(async () => ({ compose_yaml: 'services:\n  one:\n    image: x\n' }));
    shownAnswer = { compose_yaml: 'services:\n  one:\n    image: x\n    environment: [K=v]\n' };
    await compose.mountCompose(panel(), { id: 'c9', name: 'one' }, { part: { id: 'c9', name: 'one' } });
    expect(/** @type {HTMLTextAreaElement} */ (panel().querySelector('.apc-text')).readOnly).toBe(true);
    /** @type {HTMLElement} */ (panel().querySelector('[data-apc-show]')).click();
    await flush();
    expect(shownCalls).toEqual(['/api/docker/containers/c9/compose/shown']);
    expect(panel().querySelector('.apc-text').value).toContain('K=v');
  });

  it('counts lines one by one', () => {
    expect(compose.changedLines('a\nb\nc', 'a\nx\nc')).toBe(1);
    expect(compose.changedLines('a\nb', 'a\nb\nc')).toBe(1);
    expect(
      compose.applyLines({
        steps: [{ service: 'db', action: 'keep' }],
        elevated: [{ service: 'db', reasons: ['privileged'] }],
      })
    ).toEqual(['Kept as it is: db', 'db gets access to the host: privileged']);
  });
});
