// ADR 0011 and 0012: the dialogs end to end (connect, look, apply, settings, stop; the start order's rows).
import { describe, it, expect, vi, beforeEach } from 'vitest';

const calls = [];
const answers = {};
const answer = (key, body) => {
  const a = answers[key];
  if (a instanceof Error) throw a;
  return typeof a === 'function' ? a(body) : a;
};
vi.mock('../api.js', () => ({
  api: {
    get: async (url) => {
      calls.push(['GET', url]);
      return answer(`GET ${url}`);
    },
    post: async (url, body) => {
      calls.push(['POST', url, body]);
      return answer(`POST ${url}`, body);
    },
    put: async (url, body) => {
      calls.push(['PUT', url, body]);
      return answer(`PUT ${url}`, body);
    },
    delete: async (url) => {
      calls.push(['DELETE', url]);
      return answer(`DELETE ${url}`) || { ok: true };
    },
  },
}));
const confirmed = { yes: true };
const toasts = [];
vi.mock('../toast.js', () => ({
  showToast: (msg, kind) => toasts.push([msg, kind]),
  showConfirmToast: (title, msg, ok, cancel) => (confirmed.yes ? ok() : cancel()),
}));
const copied = [];
vi.mock('../utils.js', async (importOriginal) => ({
  ...(await importOriginal()),
  copyText: async (text) => {
    copied.push(text);
  },
}));
vi.mock('../components/elevation-password.js', () => ({ withElevationPassword: (fn) => fn({}) }));
const job = { end: { status: 'done' } };
vi.mock('../components/stack-apply.js', async (importOriginal) => ({
  ...(await importOriginal()),
  followJob: async () => job.end,
}));

const git = await import('../components/app-git.js');
const order = await import('../components/start-order.js');
const { sourceItems } = await import('../components/app-source-items.js');

const tick = () => new Promise((r) => setTimeout(r, 0));
const submit = async (form) => {
  form.dispatchEvent(new Event('submit', { cancelable: true }));
  for (let i = 0; i < 5; i++) await tick();
};
const click = async (el) => {
  el.click();
  for (let i = 0; i < 5; i++) await tick();
};
const said = (dlg) => dlg.querySelector('#ag-msg')?.textContent || '';
const refused = (msg, extra = {}) => Object.assign(new Error(msg), { status: 400, body: {}, ...extra });

const following = (over = {}) => ({
  url: 'https://example.org/me/apps',
  ref: '',
  path: 'compose.yaml',
  poll: 0,
  policy: 'tell',
  webhook: false,
  last_commit: '',
  last_error: '',
  pending: null,
  ...over,
});

beforeEach(() => {
  calls.length = 0;
  toasts.length = 0;
  copied.length = 0;
  for (const k of Object.keys(answers)) delete answers[k];
  confirmed.yes = true;
  job.end = { status: 'done' };
  document.body.innerHTML = '';
});

describe('the Git dialog', () => {
  it('connects, shows the change, goes back, and applies', async () => {
    answers['GET /api/docker/apps/shop/git'] = { git: null };
    answers['POST /api/docker/apps/shop/git'] = {
      changed: true,
      commit: 'abcdef123',
      message: 'first',
      plan: { steps: [{ service: 'web', action: 'new' }], elevated: [] },
      env_example: 'TZ=UTC',
    };
    answers['POST /api/docker/apps/shop/git/apply'] = { job: 'job:1' };
    const dlg = await git.openAppGit('shop');
    const form = dlg.querySelector('form');
    form.querySelector('#ag-url').value = 'https://example.org/me/apps';
    await submit(form);
    expect(dlg.textContent).toContain('Commit abcdef1');
    expect(dlg.textContent).toContain('TZ=UTC');
    await click(dlg.querySelector('#ag-back'));
    expect(dlg.querySelector('#ag-url')).not.toBe(null);
    await submit(form);
    answers['GET /api/docker/apps/shop/git'] = { git: following({ last_commit: 'abcdef123' }) };
    await submit(form);
    expect(calls.find((c) => c[1].endsWith('/git/apply'))[2]).toEqual({ commit: 'abcdef123' });
    expect(toasts.at(-1)).toEqual(['shop is applied.', 'success']);
    expect(dlg.textContent).toContain('Runs commit abcdef1.');
  });

  it('says what went wrong when connecting fails or is declined', async () => {
    answers['GET /api/docker/apps/shop/git'] = { git: null };
    answers['POST /api/docker/apps/shop/git'] = refused('The address is not https.');
    const dlg = await git.openAppGit('shop');
    const form = dlg.querySelector('form');
    await submit(form);
    expect(said(dlg)).toBe('The address is not https.');
    expect(form.querySelector('#ag-go').disabled).toBe(false);
    answers['POST /api/docker/apps/shop/git'] = refused('gitea.lan is on your home network.', {
      status: 409,
      error: 'git_url_private',
    });
    confirmed.yes = false;
    await submit(form);
    expect(said(dlg)).toBe('');
    await click(dlg.querySelector('#ag-close'));
    expect(document.getElementById('app-git-dialog')).toBe(null);
  });

  it('applies nothing when the question is declined, and says why an apply failed', async () => {
    const found = { commit: 'c1', plan: { steps: [], elevated: [{ service: 'web', reasons: ['privileged'] }] } };
    const lines = [];
    confirmed.yes = false;
    expect(await git.applyFound('shop', found, (s) => lines.push(s))).toBe(false);
    expect(calls).toEqual([]);
    confirmed.yes = true;
    answers['POST /api/docker/apps/shop/git/apply'] = refused('The repository moved on.');
    expect(await git.applyFound('shop', found, (s) => lines.push(s))).toBe(false);
    expect(lines.at(-1)).toBe('The repository moved on.');
    answers['POST /api/docker/apps/shop/git/apply'] = refused('no', { error: 'cancelled' });
    lines.length = 0;
    expect(await git.applyFound('shop', found, (s) => lines.push(s))).toBe(false);
    expect(lines).toEqual([]);
    answers['POST /api/docker/apps/shop/git/apply'] = { job: 'job:2' };
    job.end = { status: 'failed', error: 'web did not start' };
    expect(await git.applyFound('shop', found, (s) => lines.push(s))).toBe(false);
    expect(lines.at(-1)).toBe('shop was not applied: web did not start');
    job.end = { status: 'failed' };
    await git.applyFound('shop', found, (s) => lines.push(s));
    expect(lines.at(-1)).toContain('look in Jobs');
  });

  it('keeps the settings, shows the webhook address once and copies it', async () => {
    answers['GET /api/docker/apps/shop/git'] = {
      git: following({ pending: { commit: 'beef1234', message: 'bump' }, last_error: 'timed out', poll: 60 }),
    };
    const dlg = await git.openAppGit('shop');
    expect(dlg.textContent).toContain('Commit beef123 waits to be applied: bump');
    expect(dlg.textContent).toContain('Last problem: timed out');
    dlg.querySelector('#ag-hook').checked = true;
    dlg.querySelector('input[value="apply_safe"]').checked = true;
    answers['PUT /api/docker/apps/shop/git'] = { hook_path: '/api/v1/docker/git-hook/s3cret' };
    await click(dlg.querySelector('#ag-save'));
    expect(calls.at(-1)[2]).toEqual({ poll: 60, policy: 'apply_safe', webhook: true });
    expect(dlg.querySelector('#ag-hook-url').hidden).toBe(false);
    expect(dlg.querySelector('#ag-hook-text').value).toContain('/api/v1/docker/git-hook/s3cret');
    await click(dlg.querySelector('#ag-hook-copy'));
    expect(copied[0]).toContain('/git-hook/s3cret');
    expect(toasts.at(-1)).toEqual(['Copied', 'success']);
    answers['PUT /api/docker/apps/shop/git'] = refused('Saving did not work.');
    await click(dlg.querySelector('#ag-save'));
    expect(said(dlg)).toBe('Saving did not work.');
  });

  it('looks for changes and says when there is nothing new or the look failed', async () => {
    answers['GET /api/docker/apps/shop/git'] = { git: following({ last_commit: '1234567890' }) };
    answers['POST /api/docker/apps/shop/git/check'] = refused('The repository did not answer.');
    const dlg = await git.openAppGit('shop');
    const form = dlg.querySelector('form');
    await submit(form);
    expect(said(dlg)).toBe('The repository did not answer.');
    expect(form.querySelector('#ag-go').disabled).toBe(false);
    answers['POST /api/docker/apps/shop/git/check'] = { changed: false, commit: '1234567890' };
    await submit(form);
    expect(dlg.textContent).toContain('Nothing new: the app runs commit 1234567.');
    expect(dlg.querySelector('#ag-go')).toBe(null);
  });

  it('stops following after a yes, and keeps going after a no or a failure', async () => {
    answers['GET /api/docker/apps/shop/git'] = { git: following() };
    const dlg = await git.openAppGit('shop');
    confirmed.yes = false;
    await click(dlg.querySelector('#ag-stop'));
    expect(calls.some((c) => c[0] === 'DELETE')).toBe(false);
    confirmed.yes = true;
    answers['DELETE /api/docker/apps/shop/git'] = refused('Not now.');
    await click(dlg.querySelector('#ag-stop'));
    expect(said(dlg)).toBe('Not now.');
    answers['DELETE /api/docker/apps/shop/git'] = { ok: true };
    await click(dlg.querySelector('#ag-stop'));
    expect(document.getElementById('app-git-dialog')).toBe(null);
    expect(toasts.at(-1)).toEqual(['shop no longer follows a repository.', 'success']);
  });

  it('says when the app cannot be read', async () => {
    answers['GET /api/docker/apps/shop/git'] = refused('No such app.');
    const dlg = await git.openAppGit('shop');
    expect(dlg.querySelector('[role="alert"]').textContent).toBe('No such app.');
    await click(dlg.querySelector('#ag-close'));
    expect(document.getElementById('app-git-dialog')).toBe(null);
  });

  it('opens from the app menu', async () => {
    answers['GET /api/docker/apps/shop/git'] = { git: null };
    answers['GET /api/start-order'] = { entries: [], apps: [], vms: [] };
    const [follow, start] = sourceItems({ __app: true, stack: 'shop' });
    await follow.onClick();
    expect(document.getElementById('app-git-dialog')).not.toBe(null);
    await start.onClick();
    expect(document.getElementById('start-order-dialog')).not.toBe(null);
  });
});

describe('the start order dialog', () => {
  const picture = () => ({
    entries: [
      { kind: 'app', name: 'db', wait: 'healthy', seconds: 0, limit: 180 },
      { kind: 'vm', name: 'vm-1', wait: 'healthy', seconds: 0, limit: 180 },
    ],
    apps: ['db', 'web'],
    vms: [{ id: 'vm-1', name: 'Home Assistant' }],
  });
  const names = (dlg) => [...dlg.querySelectorAll('.so-name strong')].map((n) => n.textContent);

  it('moves, changes the wait, removes and saves', async () => {
    answers['GET /api/start-order'] = picture();
    answers['PUT /api/start-order'] = (body) => ({ entries: body.entries });
    const dlg = await order.openStartOrder();
    expect(names(dlg)).toEqual(['db', 'Home Assistant']);
    const first = dlg.querySelector('.so-row [data-act="up"]');
    expect(first.disabled).toBe(true);
    expect(first.title).toBe('Already the first one');
    await click(dlg.querySelectorAll('.so-row [data-act="down"]')[0]);
    expect(names(dlg)).toEqual(['Home Assistant', 'db']);
    await click(dlg.querySelectorAll('.so-row [data-act="up"]')[1]);
    expect(names(dlg)).toEqual(['db', 'Home Assistant']);
    const wait = dlg.querySelector('.so-row [data-act="wait"]');
    wait.value = 'seconds';
    wait.dispatchEvent(new Event('change'));
    const secs = dlg.querySelector('.so-row [data-act="seconds"]');
    expect(secs.hidden).toBe(false);
    secs.value = '45';
    secs.dispatchEvent(new Event('change'));
    await click(dlg.querySelectorAll('.so-row [data-act="remove"]')[1]);
    expect(names(dlg)).toEqual(['db']);
    await submit(dlg.querySelector('form'));
    expect(calls.at(-1)[2].entries).toEqual([{ kind: 'app', name: 'db', wait: 'seconds', seconds: 45, limit: 180 }]);
    expect(dlg.querySelector('#so-msg').textContent).toBe('Saved');
    expect(toasts.at(-1)[1]).toBe('success');
  });

  it('says why a save was refused, and when everything is in the list', async () => {
    answers['GET /api/start-order'] = { ...picture(), apps: ['db'] };
    answers['PUT /api/start-order'] = () => {
      throw refused('At most 40 entries.');
    };
    const dlg = await order.openStartOrder();
    const add = dlg.querySelector('#so-add-btn');
    expect(add.disabled).toBe(true);
    expect(add.title).toBe('Every app and machine is in the list already');
    await submit(dlg.querySelector('form'));
    expect(dlg.querySelector('#so-msg').textContent).toBe('At most 40 entries.');
    expect(dlg.querySelector('#so-save').disabled).toBe(false);
    await click(dlg.querySelector('#so-close'));
    expect(document.getElementById('start-order-dialog')).toBe(null);
  });

  it('says when the list cannot be read', async () => {
    answers['GET /api/start-order'] = refused('Signed out.');
    const dlg = await order.openStartOrder();
    expect(dlg.querySelector('[role="alert"]').textContent).toBe('Signed out.');
    await click(dlg.querySelector('#so-close'));
    expect(document.getElementById('start-order-dialog')).toBe(null);
  });

  it('names a machine that is gone by its id', () => {
    expect(order.entryName({ kind: 'vm', name: 'vm-9' }, [])).toBe('vm-9');
    expect(order.entryName({ kind: 'app', name: 'db' })).toBe('db');
  });
});
