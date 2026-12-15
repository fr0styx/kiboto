// The Apps rebuild (3 Dec), the details window: why it stopped for each kind of stop and exit code,
// the block's buttons (log, dismiss, count again), the container as the details window knows it,
// and the overview's row of versions, the way back, restore and access.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api } from '../api.js';
import { showToast, showConfirmToast, showBottomSheet } from '../toast.js';
import {
  restartWords,
  exitCodeWords,
  whyFacts,
  whyStoppedHtml,
  renderWhyStopped,
  detailsAsContainer,
  renderInspectorExtras,
} from '../components/app-why-stopped.js';

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
  showDangerConfirm: vi.fn(),
}));

const cond = (kind, more = {}) => ({ kind, params: {}, exit_code: null, dismissed: false, ...more });
const box = (name, kind, more = {}) => ({
  id: `${name}-id`,
  name,
  state: ['running', 'unhealthy', 'restarting'].includes(kind) ? 'running' : 'exited',
  condition: cond(kind),
  ...more,
});
const facts = (f) => Object.fromEntries(f.facts);

beforeEach(() => {
  vi.clearAllMocks();
  document.body.innerHTML = '';
});
afterEach(() => {
  vi.restoreAllMocks();
  delete window.openAppAccess;
});

describe('the facts in words', () => {
  it('whether it starts again, the server’s answer first', () => {
    expect(restartWords('always')).toBe('It always starts again by itself.');
    expect(restartWords('on-failure')).toBe('It starts again by itself after an error.');
    expect(restartWords('always', false)).toBe("It won't restart by itself.");
    expect(restartWords('')).toBe("It won't restart by itself.");
    expect(restartWords(null)).toBe("It won't restart by itself.");
  });

  it('what each exit code usually means', () => {
    expect(exitCodeWords(0)).toBe('it ended normally');
    expect(exitCodeWords(143)).toBe('asked to stop');
    expect(exitCodeWords(126)).toBe('its start command could not run');
    expect(exitCodeWords(127)).toBe('its start command could not run');
    expect(exitCodeWords(1)).toBe('the app reported an error');
    expect(exitCodeWords(3, true)).toBe('ended from outside, often for using too much memory');
    expect(exitCodeWords(42)).toBe('');
  });

  it('a one-shot that finished: why it is not running, with an unusual code as a number', () => {
    const f = whyFacts(
      box('backup', 'finished', { condition: cond('finished', { exit_code: 42, restart_policy: 'on-failure' }) })
    );
    expect(f.title).toBe('Why it is not running');
    expect(facts(f)).toEqual({ 'Exit code': '42', 'Starts again': 'It starts again by itself after an error.' });
    expect(f.canDismiss).toBe(false);
    expect(f.health).toBeNull();
  });

  it('a restart loop needs a look; the policy can come from the container itself', () => {
    const f = whyFacts({
      ...box('loop', 'restarting'),
      condition: { kind: 'restarting', restart_count: 1 },
      restart_policy: 'always',
    });
    expect(f.title).toBe('Why it needs a look');
    expect(facts(f)).toEqual({ Restarts: '1 time', 'Starts again': 'It always starts again by itself.' });
    expect(f.canDismiss).toBe(true);
  });

  it('an old server: a stop with a code is explained, one without is not; nothing for one never started', () => {
    const old = whyFacts({ id: 'o', name: 'old', state: 'exited', exit_code: 143, condition: 'stopped' });
    expect(old.title).toBe('Why it stopped');
    expect(facts(old)).toEqual({ 'Exit code': '143 (asked to stop)' });
    expect(old.canDismiss).toBe(false);
    expect(whyFacts({ id: 'o', name: 'old', state: 'exited', condition: 'stopped' })).toBeNull();
    expect(whyFacts(box('new', 'never_started'))).toBeNull();
    const oom = whyFacts({ id: 'o', name: 'old', state: 'exited', reason: 'out_of_memory', condition: 'crashed' });
    expect(facts(oom)['Out of memory']).toBe('Yes: it used more memory than it may.');
  });
});

describe('the block', () => {
  it('a dismissed stop is marked Seen and offers "Count this stop again"; a check without output says so', () => {
    const f = whyFacts(
      box('db', 'unhealthy', {
        condition: cond('unhealthy', {
          dismissed: true,
          health: { log: [{ at: '2026-12-03T10:00:00Z', output: '   ' }] },
        }),
      })
    );
    const div = document.createElement('div');
    div.innerHTML = whyStoppedHtml(f);
    expect(div.querySelector('.cw-seen-tag')?.textContent).toBe('Seen');
    expect(div.querySelector('[data-why="undismiss"]')).not.toBeNull();
    expect(div.querySelector('[data-why="dismiss"]')).toBeNull();
    expect(div.querySelector('summary')?.textContent).toBe('Last health checks (?)');
    expect(div.querySelector('.ci-why-check-meta')?.textContent).toContain('Exit code ?');
    expect(div.querySelector('.ci-why-out')?.textContent).toBe('(no output)');
    expect(div.querySelector('dl')).toBeNull(); // no facts
    expect(whyStoppedHtml(null)).toBe('');
  });

  it('only the last five checks, newest first', () => {
    const log = Array.from({ length: 7 }, (_, i) => ({ at: '', exit_code: i, output: `check ${i}` }));
    const f = whyFacts(
      box('db', 'unhealthy', { condition: cond('unhealthy', { health: { status: 'unhealthy', log } }) })
    );
    const div = document.createElement('div');
    div.innerHTML = whyStoppedHtml(f);
    expect([...div.querySelectorAll('.ci-why-out')].map((p) => p.textContent)).toEqual([
      'check 6',
      'check 5',
      'check 4',
      'check 3',
      'check 2',
    ]);
  });

  it('is hidden when there is nothing to explain', () => {
    renderWhyStopped(null, box('a', 'crashed'), { showLog: vi.fn() });
    const el = document.createElement('div');
    renderWhyStopped(el, null, { showLog: vi.fn() });
    expect(el.hidden).toBe(true);
    renderWhyStopped(el, box('a', 'running'), { showLog: vi.fn() });
    expect(el.hidden).toBe(true);
    expect(el.innerHTML).toBe('');
  });

  it('its buttons show the log, dismiss the stop and count it again', async () => {
    const el = document.createElement('div');
    document.body.append(el);
    const ctx = { showLog: vi.fn(), reload: vi.fn() };
    const post = vi.spyOn(api, 'post').mockResolvedValue({});
    const dead = box('dead', 'crashed', { condition: cond('crashed', { exit_code: 1 }) });
    renderWhyStopped(el, dead, ctx);
    expect(el.hidden).toBe(false);
    expect(el.dataset.look).toBe('crit');
    expect(el.getAttribute('aria-labelledby')).toBe('ci-why-title');
    /** @type {HTMLElement} */ (el.querySelector('[data-why="log"]')).click();
    expect(ctx.showLog).toHaveBeenCalled();
    /** @type {HTMLElement} */ (el.querySelector('.ci-why-lead')).click(); // not a button
    /** @type {HTMLElement} */ (el.querySelector('[data-why="dismiss"]')).click();
    await vi.waitFor(() => expect(ctx.reload).toHaveBeenCalledTimes(1));
    expect(post).toHaveBeenCalledWith('/api/docker/containers/dead-id/condition/dismiss');
    renderWhyStopped(el, box('dead', 'crashed', { condition: cond('crashed', { exit_code: 1, dismissed: true }) }), {
      showLog: vi.fn(),
    });
    /** @type {HTMLElement} */ (el.querySelector('[data-why="undismiss"]')).click();
    await vi.waitFor(() => expect(post).toHaveBeenLastCalledWith('/api/docker/containers/dead-id/condition/undismiss'));
    // it could not be dismissed: no reload
    post.mockRejectedValueOnce(new Error('gone'));
    renderWhyStopped(el, dead, ctx);
    /** @type {HTMLElement} */ (el.querySelector('[data-why="dismiss"]')).click();
    await vi.waitFor(() => expect(showToast).toHaveBeenLastCalledWith('dead: gone', 'error'));
    expect(ctx.reload).toHaveBeenCalledTimes(1);
  });
});

describe('the container as the details window knows it', () => {
  it('in the list’s shape, from the overview or the details', () => {
    expect(
      detailsAsContainer(
        {
          overview: {
            name: 'web',
            state: 'exited',
            status: 'Exited (1)',
            restart_policy: 'no',
            exit_code: 1,
            restart_count: 3,
            reason: 'error',
          },
          condition: { kind: 'crashed' },
          stack: 'site',
        },
        'c1',
        'fallback'
      )
    ).toEqual({
      id: 'c1',
      name: 'web',
      state: 'exited',
      status: 'Exited (1)',
      restart_policy: 'no',
      condition: { kind: 'crashed' },
      reason: 'error',
      exit_code: 1,
      restart_count: 3,
      stack: 'site',
    });
    expect(detailsAsContainer({ overview: { running: true, condition_kind: 'running' } }, 'c2', 'db')).toMatchObject({
      name: 'db',
      state: 'running',
      condition: 'running',
      exit_code: null,
      restart_count: 0,
      stack: '',
    });
    expect(detailsAsContainer(null, 'c3', 'x')).toMatchObject({ name: 'x', state: 'exited', condition: '' });
  });
});

describe('versions, backups and access in the overview', () => {
  const answers = (status, wayBack) =>
    vi.spyOn(api, 'get').mockImplementation((url) => {
      if (url === '/api/docker/updates/status')
        return status instanceof Error ? Promise.reject(status) : Promise.resolve(status);
      return wayBack instanceof Error ? Promise.reject(wayBack) : Promise.resolve(wayBack);
    });

  it('has the choice, the way back after an update, restore and access, and each button acts', async () => {
    answers({ containers: { web: { update_policy: 'off' } } }, { apps: { web: { at: 1 } } });
    window.openAppAccess = vi.fn();
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['*'] };
    const el = document.createElement('div');
    el.hidden = true;
    await renderInspectorExtras(el, { id: 'w', name: 'web' });
    expect(el.hidden).toBe(false);
    expect(el.querySelector('.ci-xs-bold-strong')?.textContent).toBe('Versions, backups and access');
    expect([...el.querySelectorAll('[data-more]')].map((b) => b.getAttribute('data-more'))).toEqual([
      'updates',
      'back',
      'restore',
      'access',
    ]);
    expect(el.querySelector('[data-more="updates"]')?.textContent).toContain("New versions: Don't look for them");
    /** @type {HTMLElement} */ (el.querySelector('[data-more="updates"]')).click();
    expect(showBottomSheet.mock.calls.at(-1)[0].title).toBe('New versions of web');
    /** @type {HTMLElement} */ (el.querySelector('[data-more="back"]')).click();
    expect(showConfirmToast.mock.calls.at(-1)[0]).toBe('Put “web” back on the version before its update?');
    /** @type {HTMLElement} */ (el.querySelector('[data-more="restore"]')).click();
    // every backup that holds web, as a copy or in its place (mkt-a)
    await vi.waitFor(() => expect(api.get).toHaveBeenCalledWith('/api/backup/app-restore/web/sources?wake=false'));
    document.getElementById('app-restore-dialog')?.remove();
    /** @type {HTMLElement} */ (el.querySelector('[data-more="access"]')).click();
    expect(window.openAppAccess).toHaveBeenCalledWith('web');
    el.click(); // not a button: nothing
    expect(window.openAppAccess).toHaveBeenCalledTimes(1);
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['containers:read', 'system:view'] };
    await renderInspectorExtras(el, { id: 'w', name: 'web' });
    expect(el.querySelector('[data-more="access"]')).toBeNull(); // its save would be refused (UI-19)
    delete (/** @type {any} */ (globalThis).kibotoUser);
  });

  it('a part of a stack acts for its stack; without the reads it says "Tell me about them" and no way back', async () => {
    answers(new Error('down'), new Error('down'));
    const el = document.createElement('div');
    await renderInspectorExtras(el, { id: 's', name: 'sonarr', stack: 'arr' }, { heading: false });
    expect(el.querySelector('.ci-xs-bold-strong')).toBeNull();
    expect(el.querySelector('[data-more="updates"]')?.textContent).toContain('New versions: Tell me about them');
    expect(el.querySelector('[data-more="back"]')).toBeNull();
    expect(el.querySelector('[data-more="access"]')).toBeNull();
    /** @type {HTMLElement} */ (el.querySelector('[data-more="updates"]')).click();
    expect(showBottomSheet.mock.calls.at(-1)[0].title).toBe('New versions of arr');
    // the way back read answers without a list
    answers({}, null);
    await renderInspectorExtras(el, { __app: true, name: 'arr', stack: 'arr', parts: [] });
    expect(el.querySelector('[data-more="back"]')).toBeNull();
    await renderInspectorExtras(null, { name: 'x' });
  });

  it('draws itself again after a choice was saved', async () => {
    answers({ containers: { web: { update_policy: 'notify' } } }, { apps: {} });
    vi.spyOn(api, 'post').mockResolvedValue({});
    const el = document.createElement('div');
    await renderInspectorExtras(el, { id: 'w', name: 'web' });
    /** @type {HTMLElement} */ (el.querySelector('[data-more="updates"]')).click();
    vi.mocked(api.get).mockImplementation((url) =>
      Promise.resolve(
        url === '/api/docker/updates/status' ? { containers: { web: { update_policy: 'auto' } } } : { apps: {} }
      )
    );
    await showBottomSheet.mock.calls
      .at(-1)[0]
      .items.find((i) => i.label === 'Install them by themselves')
      .onClick();
    await vi.waitFor(() =>
      expect(el.querySelector('[data-more="updates"]')?.textContent).toContain(
        'New versions: Install them by themselves'
      )
    );
  });
});
