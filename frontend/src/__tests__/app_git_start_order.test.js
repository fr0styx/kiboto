// ADR 0011 and 0012: following a Git repository, and one start order for apps and machines.
import { describe, it, expect, vi, beforeEach } from 'vitest';

const calls = [];
const answers = {};
vi.mock('../api.js', () => ({
  api: {
    get: async (url) => {
      calls.push(['GET', url]);
      return answers[`GET ${url}`];
    },
    post: async (url, body) => {
      calls.push(['POST', url, body]);
      const a = answers[`POST ${url}`];
      if (typeof a === 'function') return a(body);
      return a;
    },
    put: async (url, body) => {
      calls.push(['PUT', url, body]);
      return answers[`PUT ${url}`] || { entries: body.entries };
    },
    delete: async (url) => {
      calls.push(['DELETE', url]);
      return { ok: true };
    },
  },
}));
const confirmed = { yes: true };
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: (title, msg, ok, cancel) => (confirmed.yes ? ok() : cancel()),
}));

const { sourceItems, projectOf } = await import('../components/app-source-items.js');
const git = await import('../components/app-git.js');
const order = await import('../components/start-order.js');

beforeEach(() => {
  calls.length = 0;
  for (const k of Object.keys(answers)) delete answers[k];
  confirmed.yes = true;
  document.body.innerHTML = '';
});

describe('the menu items', () => {
  it('are offered for a whole app only', () => {
    expect(projectOf({ __app: true, stack: 'shop', name: 'Shop' })).toBe('shop');
    expect(projectOf({ name: 'lonely' })).toBe('');
    expect(sourceItems({ name: 'lonely' })).toEqual([]);
    const items = sourceItems({ stack: 'shop', name: 'shop-web-1' });
    expect(items.map((i) => i.label)).toEqual(['Follow a Git repository', 'Start order']);
  });
});

describe('following a Git repository', () => {
  it('says how often it looks', () => {
    expect(git.pollWord(0)).toMatch(/Only when I press/);
    expect(git.pollWord(15)).toBe('Every 15 minutes');
    expect(git.pollWord(60)).toBe('Every hour');
    expect(git.pollWord(360)).toBe('Every 6 hours');
    expect(git.pollWord(1440)).toBe('Once a day');
  });

  it('shows what a new commit changes, escaped', () => {
    const out = String(
      git.changeHtml({
        changed: true,
        commit: 'abcdef1234',
        message: '<b>bump</b>',
        plan: { steps: [{ service: 'web', action: 'replace', why: ['image'] }], elevated: [{ service: 'web' }] },
        diff: '-a\n+b',
      })
    );
    expect(out).toContain('Commit abcdef1');
    expect(out).toContain('&lt;b&gt;bump&lt;/b&gt;');
    expect(out).toContain('Replaced: web (image)');
    expect(out).toContain('access to the machine itself');
    expect(String(git.changeHtml({ changed: false, commit: '1234567890' }))).toContain('commit 1234567');
  });

  it('reads the connect form', () => {
    document.body.innerHTML = `<form>${git.connectHtml('shop')}</form>`;
    const form = document.querySelector('form');
    form.querySelector('#ag-url').value = ' https://example.org/me/apps ';
    form.querySelector('#ag-also').value = 'config/, , certs';
    expect(git.connectBody(form)).toEqual({
      url: 'https://example.org/me/apps',
      ref: '',
      path: 'compose.yaml',
      also: ['config/', 'certs'],
      username: '',
      token: '',
    });
  });

  it('asks once before reading from the home network', async () => {
    const refused = Object.assign(new Error('gitea.lan is on your home network.'), {
      status: 409,
      error: 'git_url_private',
      body: {},
    });
    answers['POST /api/docker/apps/shop/git'] = (body) => {
      if (!body.private_ok) throw refused;
      return { changed: true, commit: 'c1' };
    };
    expect(await git.connect('shop', { url: 'http://gitea.lan/x' })).toEqual({ changed: true, commit: 'c1' });
    confirmed.yes = false;
    expect(await git.connect('shop', { url: 'http://gitea.lan/x' })).toBe(null);
  });

  it('applies the commit that was shown and follows the job', async () => {
    answers['POST /api/docker/apps/shop/git/apply'] = { job: 'job:1' };
    answers['GET /api/jobs'] = { active: [], history: [{ id: 'job:1', status: 'done' }] };
    const said = [];
    const ok = await git.applyFound(
      'shop',
      { commit: 'c1', plan: { steps: [] } },
      (s) => said.push(s),
      async () => {}
    );
    expect(ok).toBe(true);
    expect(calls.find((c) => c[1].endsWith('/git/apply'))[2]).toEqual({ commit: 'c1' });
    expect(said.at(-1)).toBe('shop is applied.');
  });

  it('opens on the settings of an app that follows', async () => {
    answers['GET /api/docker/apps/shop/git'] = {
      git: {
        url: 'https://x/r',
        ref: '',
        path: 'compose.yaml',
        poll: 60,
        policy: 'tell',
        webhook: false,
        last_commit: 'abc1234def',
        pending: null,
      },
    };
    const dlg = await git.openAppGit('shop');
    expect(dlg.querySelector('#ag-poll').value).toBe('60');
    expect(dlg.textContent).toContain('Runs commit abc1234.');
    expect(git.settingsBody(dlg.querySelector('form'))).toEqual({ poll: 60, policy: 'tell', webhook: false });
    expect(git.settingsBody(dlg.querySelector('form'), { policy: 'tell' })).toEqual({ poll: 60 });
  });
});

describe('the start order', () => {
  const picture = { entries: [], apps: ['db', 'web'], vms: [{ id: 'vm-1', name: 'Home Assistant' }] };

  it('offers what is not in the list yet', () => {
    const add = order.addable(picture, [{ kind: 'app', name: 'db' }]);
    expect(add.map((a) => `${a.kind}:${a.name}`)).toEqual(['app:web', 'vm:vm-1']);
    expect(add[1].label).toBe('Home Assistant (virtual machine)');
    expect(order.entryName({ kind: 'vm', name: 'vm-1' }, picture.vms)).toBe('Home Assistant');
  });

  it('moves, removes and changes the wait', () => {
    const list = [
      { kind: 'app', name: 'db', wait: 'healthy', seconds: 0 },
      { kind: 'app', name: 'web', wait: 'healthy', seconds: 0 },
    ];
    expect(order.changed(list, 1, 'up').map((e) => e.name)).toEqual(['web', 'db']);
    expect(order.changed(list, 1, 'down')).toBe(list);
    expect(order.changed(list, 0, 'remove').map((e) => e.name)).toEqual(['web']);
    expect(order.changed(list, 0, 'wait', 'seconds')[0].wait).toBe('seconds');
    expect(order.changed(list, 0, 'seconds', '9999')[0].seconds).toBe(600);
  });

  it('opens, adds and saves', async () => {
    answers['GET /api/start-order'] = picture;
    const dlg = await order.openStartOrder();
    expect(dlg.textContent).toContain('The list is empty');
    dlg.querySelector('#so-add').value = 'vm:vm-1';
    dlg.querySelector('#so-add-btn').click();
    expect(dlg.querySelectorAll('.so-row').length).toBe(1);
    dlg.querySelector('form').dispatchEvent(new Event('submit', { cancelable: true }));
    await new Promise((r) => setTimeout(r, 0));
    const put = calls.find((c) => c[0] === 'PUT');
    expect(put[2].entries).toEqual([{ kind: 'vm', name: 'vm-1', wait: 'healthy', seconds: 0, limit: 180 }]);
  });

  it('keeps Save in place while a field is changed, so its press is not lost (UI-18)', async () => {
    answers['GET /api/start-order'] = {
      ...picture,
      entries: [{ kind: 'app', name: 'db', wait: 'healthy', seconds: 0 }],
    };
    const dlg = await order.openStartOrder();
    const save = dlg.querySelector('#so-save');
    const wait = dlg.querySelector('[data-act="wait"]');
    wait.value = 'seconds';
    wait.dispatchEvent(new Event('change'));
    const secs = dlg.querySelector('[data-act="seconds"]');
    expect(secs.hidden).toBe(false);
    secs.value = '30';
    secs.dispatchEvent(new Event('input'));
    secs.dispatchEvent(new Event('change')); // as it loses focus to the press on Save
    expect(dlg.querySelector('#so-save')).toBe(save);
    save.click();
    await new Promise((r) => setTimeout(r, 0));
    const put = calls.find((c) => c[0] === 'PUT');
    expect(put[2].entries).toEqual([{ kind: 'app', name: 'db', wait: 'seconds', seconds: 30 }]);
  });
});
