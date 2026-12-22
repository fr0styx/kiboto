// multi-3 (ADR 0030): acting on another box (components/boxes/boxes-act.js). The window offers actions only
// once the person is linked there and that box allows managing; each runs as a job asked about until it
// ends, the same `req` is sent again after no answer, and that box's link request page links with the
// person's own password.
import { describe, it, expect, vi, afterEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn(), request: vi.fn() },
  ApiError: class extends Error {},
}));
vi.mock('../components/admin-password.js', () => ({ postWithOwnPassword: vi.fn() }));

const { api } = await import('../api.js');
const { postWithOwnPassword } = await import('../components/admin-password.js');
const A = await import('../components/boxes/boxes-act.js');
const X = await import('../components/boxes/boxes-app.js');
const M = await import('../components/boxes-manage.js');

const flush = async (n = 8) => {
  for (let i = 0; i < n; i++) await new Promise((r) => setTimeout(r, 0));
};
const OPS = [
  'manage.app.start',
  'manage.app.stop',
  'manage.app.restart',
  'manage.app.update',
  'manage.apps.check',
  'manage.vm.start',
  'manage.vm.shutdown',
  'manage.vm.restart',
  'manage.vm.force_off',
  'manage.alert.ack',
];
const CELLAR = {
  id: 'eeeeeeeeeeeeeeee',
  name: 'cellar',
  state: 'ok',
  there: { watch: true, manage: true, paused: false },
  ops: OPS,
  me: { linked_as: 'den', can_link: true },
  overview: {
    name: 'cellar',
    apps: [
      { name: 'immich', state: 'running', update: true },
      { name: 'paperless', state: 'exited', update: false },
    ],
    machines: [{ id: 'v1', name: 'Windows', kind: 'vm', state: 'running' }],
    kiboto_update: { waiting: false },
  },
  alerts: { items: [{ id: 'drive:sdb', level: 'warning', kind: 'drive_warning', subject: 'sdb' }] },
};
const LIST = {
  enabled: true,
  this: { id: '1111111111111111', state: 'ok', overview: { name: 'attic' } },
  boxes: [CELLAR],
};

afterEach(() => {
  /** @type {HTMLButtonElement | null} */ (document.querySelector('#boxes-dialog [data-bxv-close]'))?.click();
  document.querySelector('#boxes-dialog')?.remove();
  vi.clearAllMocks();
  vi.useRealTimers();
});

describe('what may be done', () => {
  it('offers actions only when linked, allowed, not paused and known there', () => {
    expect(A.canAct(CELLAR)).toBe(true);
    expect(A.canAct({ ...CELLAR, me: { linked_as: '', can_link: true } })).toBe(false);
    expect(A.canAct({ ...CELLAR, there: { manage: true, paused: true } })).toBe(false);
    expect(A.canAct({ ...CELLAR, there: { watch: true, manage: false } })).toBe(false);
    expect(A.opsFor('app', { state: 'running', update: true })).toEqual([
      'manage.app.stop',
      'manage.app.restart',
      'manage.app.update',
    ]);
    expect(A.opsFor('app', { state: 'exited' })).toEqual(['manage.app.start']);
    expect(A.opsFor('vm', { state: 'running' })).toEqual([
      'manage.vm.shutdown',
      'manage.vm.restart',
      'manage.vm.force_off',
    ]);
    expect(A.opsFor('nothing', {})).toEqual([]);
    const old = { ...CELLAR, ops: ['manage.app.start'] }; // an older box knows less
    expect(String(A.itemOps(old, 'app', { name: 'immich', state: 'running' }))).toBe('');
    expect(String(A.itemOps(old, 'app', { name: 'paperless', state: 'exited' }))).toContain(
      'data-bxa-op="manage.app.start"'
    );
    expect(String(A.itemOps(CELLAR, 'vm', { name: 'no id', state: 'running' }))).toBe('');
    expect(String(A.alertOps(CELLAR, { id: 'pool:tank' }))).toBe('');
    expect(String(A.alertOps(CELLAR, { id: 'drive:sdb' }))).toContain('I know about this one');
    expect(String(A.checkOp({ ...CELLAR, me: null }))).toBe('');
    expect(A.opWord('manage.vm.force_off')).toBe('Turn off now');
    expect(A.opWord('x')).toBe('x');
  });

  it('says how the person is linked, or offers linking to those who may', () => {
    expect(String(A.meHtml(CELLAR))).toContain('You act there as den.');
    expect(String(A.meHtml({ ...CELLAR, me: { linked_as: '', can_link: true } }))).toContain('Link my account');
    expect(String(A.meHtml({ ...CELLAR, me: { linked_as: '', can_link: false } }))).toBe('');
    expect(String(A.meHtml({ ...CELLAR, there: { manage: false } }))).toBe('');
  });

  it('words how a job went', () => {
    expect(A.jobWord('manage.app.stop', { state: 'done' })).toBe('Done: Stop.');
    expect(A.jobWord('manage.app.stop', { state: 'running' })).toContain('Working on it');
    expect(A.jobWord('manage.app.update', { state: 'failed', error: 'rolled_back' })).toContain('went back');
    expect(A.jobWord('manage.app.update', { state: 'failed', error: 'on_the_box', text: 'Do it there.' })).toBe(
      'That box asks for this to be done on it itself. Do it there.'
    );
    expect(A.jobWord('x', { state: 'failed', error: 'new' })).toBe('That box could not do it.');
    expect(A.newReq()).toMatch(/^[0-9a-f]{32}$/);
  });
});

describe('running an action', () => {
  it('asks again with the same req after no answer, then follows the job to its end', async () => {
    vi.useFakeTimers();
    const said = [];
    const notSure = Object.assign(new Error('not sure'), { error: 'boxes_not_sure' });
    api.post.mockRejectedValueOnce(notSure).mockResolvedValueOnce({ job: 'ab12', state: 'running' });
    api.get.mockResolvedValueOnce({ state: 'running' }).mockResolvedValueOnce({ state: 'done' });
    const done = A.runAction(CELLAR.id, 'manage.app.stop', 'immich', (s) => said.push(s));
    await vi.advanceTimersByTimeAsync(5000);
    expect((await done).state).toBe('done');
    const [first, second] = api.post.mock.calls;
    expect(first[0]).toBe(`/api/boxes/${CELLAR.id}/actions`);
    expect(second[1].req).toBe(first[1].req); // never done twice there
    expect(api.get).toHaveBeenCalledWith(`/api/boxes/${CELLAR.id}/jobs/ab12`);
    expect(said[0]).toContain('asking once more');
    expect(said.at(-1)).toBe('Done: Stop.');
    api.post.mockRejectedValueOnce(Object.assign(new Error('no'), { error: 'boxes_no_right' }));
    await expect(A.runAction(CELLAR.id, 'manage.app.stop', 'immich', () => {})).rejects.toThrow('no');
  });

  it('shows the buttons on a linked box and runs one from the window', async () => {
    api.get.mockImplementation((url) =>
      Promise.resolve(url === '/api/boxes' ? LIST : url.includes('/jobs/') ? { state: 'done' } : CELLAR)
    );
    api.post.mockResolvedValue({ job: 'ab12', state: 'done' });
    const dlg = await X.openBoxes();
    /** @type {HTMLButtonElement} */ (dlg.querySelector(`[data-bxv-open="${CELLAR.id}"]`)).click();
    await flush();
    expect(dlg.textContent).toContain('You act there as den.');
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-bxv-tab="apps"]')).click();
    const ops = [...dlg.querySelectorAll('[data-bxa-op]')].map((b) => b.getAttribute('data-bxa-op'));
    expect(ops).toEqual(['manage.app.stop', 'manage.app.restart', 'manage.app.update', 'manage.app.start']);
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-bxa-op="manage.app.start"]')).click();
    await flush();
    expect(api.post.mock.calls[0][1]).toMatchObject({ op: 'manage.app.start', target: 'paperless' });
    expect(dlg.querySelector('[role="status"]')?.textContent).toBe('Done: Start.');
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-bxv-tab="machines"]')).click();
    expect(dlg.querySelector('[data-bxa-op="manage.vm.force_off"]')?.getAttribute('data-bxa-target')).toBe('v1');
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-bxv-tab="alerts"]')).click();
    expect(dlg.querySelector('[data-bxa-op="manage.alert.ack"]')).not.toBeNull();
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-bxv-tab="updates"]')).click();
    api.post.mockRejectedValueOnce(new Error('That box does not allow it.'));
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-bxa-op="manage.apps.check"]')).click();
    await flush();
    expect(dlg.querySelector('.bxv-bad')?.textContent).toBe('That box does not allow it.');
  });

  it('links and unlinks the person from the window', async () => {
    const unlinked = { ...CELLAR, me: { linked_as: '', can_link: true } };
    api.get.mockImplementation((url) =>
      Promise.resolve(url === '/api/boxes' ? { ...LIST, boxes: [unlinked] } : unlinked)
    );
    api.post.mockResolvedValue({ url: 'https://cellar.example/#/boxes/link.abc' });
    const open = vi.spyOn(window, 'open').mockReturnValue(null);
    const dlg = await X.openBoxes();
    /** @type {HTMLButtonElement} */ (dlg.querySelector(`[data-bxv-open="${CELLAR.id}"]`)).click();
    await flush();
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-bxa-link]')).click();
    await flush();
    expect(open).toHaveBeenCalledWith('https://cellar.example/#/boxes/link.abc', '_blank', 'noopener');
    expect(dlg.textContent).toContain('Sign in on that box’s page');
    api.get.mockImplementation((url) => Promise.resolve(url === '/api/boxes' ? LIST : CELLAR));
    await X.openBoxes();
    const again = /** @type {HTMLElement} */ (document.querySelector('#boxes-dialog'));
    /** @type {HTMLButtonElement} */ (again.querySelector(`[data-bxv-open="${CELLAR.id}"]`)).click();
    await flush();
    /** @type {HTMLButtonElement} */ (again.querySelector('[data-bxa-unlink]')).click();
    await flush();
    expect(api.delete).toHaveBeenCalledWith(`/api/boxes/${CELLAR.id}/link`);
  });
});

describe("the managed box's side", () => {
  it('asks who links, takes the request out of the address bar and links with the own password', async () => {
    window.location.hash = '#/boxes/link.abcdefghijklmnopqrstuvwxyz';
    api.post.mockResolvedValue({ box: 'attic', person: 'sam', as: 'den', fingerprint: 'kb-AAAA', can_link: true });
    postWithOwnPassword.mockResolvedValue({ box: 'attic', person: 'sam', as: 'den' });
    const dlg = await X.openBoxes({ link: 'abcdefghijklmnopqrstuvwxyz' });
    expect(window.location.hash).toBe('#/boxes');
    expect(api.post).toHaveBeenCalledWith('/api/boxes/link-info', { request: 'abcdefghijklmnopqrstuvwxyz' });
    expect(api.get).not.toHaveBeenCalled();
    expect(dlg.textContent).toContain('Let sam on attic act here as den');
    expect(dlg.textContent).toContain('kb-AAAA');
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-bxa-accept]')).click();
    await flush();
    expect(postWithOwnPassword).toHaveBeenCalledWith('/api/boxes/link-accept', {
      request: 'abcdefghijklmnopqrstuvwxyz',
    });
    expect(dlg.textContent).toContain('Linked: sam on attic now acts here as den.');
  });

  it('draws the request page as its board: the fingerprint in its own type, Close and Link in one last row', async () => {
    const info = { box: 'attic', person: 'sam', as: 'den', fingerprint: 'kb-AAAA', can_link: true };
    const page = document.createElement('div');
    page.innerHTML = String(A.acceptHtml(info));
    expect(page.querySelector('.bxa-q')?.textContent).toBe('Let sam on attic act here as den, with your rights here?');
    expect(page.querySelector('.bxa-fp')?.textContent).toBe('kb-AAAA');
    expect(page.querySelector('.bxa-fp')?.closest('.bxa-note')?.textContent).toBe(
      'That box’s fingerprint: kb-AAAA. Check it is the one shown on that box.'
    );
    const rows = page.querySelectorAll('.drive-guide-actions');
    expect(rows).toHaveLength(1);
    expect([...rows[0].querySelectorAll('button')].map((b) => b.textContent)).toEqual(['Close', 'Link']);
    expect(page.querySelectorAll('p:not([class])')).toHaveLength(0); // no plain paragraphs
    page.innerHTML = String(A.acceptHtml(info, { error: '', done: 'Linked.' }));
    expect([...page.querySelectorAll('button')].map((b) => b.textContent)).toEqual(['Close']);
    page.innerHTML = String(A.acceptHtml({ ...info, can_link: false }));
    expect(page.querySelector('[data-bxa-accept]')).toBeNull();
    page.innerHTML = String(A.acceptHtml(null));
    expect(page.querySelector('.bxa-note')?.textContent).toBe('Loading…');
    // the window around it draws no second row of its own on that page, and the list keeps its row
    const linkPage = document.createElement('div');
    linkPage.innerHTML = String(
      X.bodyHtml(null, { view: 'boxes', box: '', tab: 'health', error: '', note: '', link: true, pair: false })
    );
    expect(linkPage.querySelector('.drive-guide-actions')).toBeNull();
    const list = document.createElement('div');
    list.innerHTML = String(X.bodyHtml({ enabled: true, can_pair: true, boxes: [] }));
    expect([...list.querySelectorAll('.drive-guide-actions button')].map((b) => b.textContent)).toEqual([
      'Pair a box',
      'Close',
    ]);
  });

  it('closes the window from the request page', async () => {
    api.post.mockResolvedValue({ box: 'attic', person: 'sam', as: 'den', fingerprint: 'kb-AAAA', can_link: true });
    const dlg = await X.openBoxes({ link: 'abcdefghijklmnopqrstuvwxyz' });
    /** @type {HTMLButtonElement} */ (dlg.querySelector('.bxa-accept [data-bxv-close]')).click();
    await flush();
    expect(dlg.isConnected).toBe(false);
  });

  it('says when a request is used or the account may not be linked', async () => {
    const mount = document.createElement('div');
    api.post.mockRejectedValueOnce(new Error('That link request is used or too old.'));
    await A.showAccept(mount, 'x'.repeat(40));
    expect(mount.textContent).toContain('used or too old');
    const kid = document.createElement('div');
    api.post.mockResolvedValueOnce({ box: 'attic', person: 'sam', as: 'kiddo', can_link: false });
    await A.showAccept(kid, 'y'.repeat(40));
    expect(kid.textContent).toContain('can’t be linked');
    expect(kid.querySelector('[data-bxa-accept]')).toBeNull();
    const later = document.createElement('div');
    api.post.mockResolvedValueOnce({ box: 'attic', person: 'sam', as: 'den', can_link: true });
    postWithOwnPassword.mockRejectedValueOnce(new Error('Wrong password.'));
    await A.showAccept(later, 'z'.repeat(40));
    /** @type {HTMLButtonElement} */ (later.querySelector('[data-bxa-accept]')).click();
    await flush();
    expect(later.textContent).toContain('Wrong password.');
  });

  it('lists the people linked from a box and the last actions on Away from home, and unlinks one', async () => {
    const box = {
      id: 'aaaaaaaaaaaaaaaa',
      name: 'attic',
      origin: 'household',
      watch: true,
      manage: true,
      accounts: [{ uid: 'u-sam', their_name: 'sam', local_name: 'den' }],
      done: [
        { op: 'manage.app.stop', target: 'immich', from_person: 'sam', as: 'den', result: 'done', at: 1797828000 },
      ],
    };
    expect(String(A.managedHtml({ id: 'x' }))).toBe('');
    document.body.innerHTML = '<div id="boxes-manage-card"></div>';
    api.get.mockResolvedValue({ enabled: true, can_give: true, boxes: [box] });
    api.delete.mockResolvedValue({ ok: true });
    await M.renderBoxesManageCard();
    const card = /** @type {HTMLElement} */ (document.getElementById('boxes-manage-card'));
    expect(card.textContent).toContain('sam there acts here as den');
    expect(card.textContent).toContain('Stop');
    expect(card.textContent).toContain('sam as den');
    /** @type {HTMLButtonElement} */ (card.querySelector('[data-bxa-drop="u-sam"]')).click();
    await flush();
    expect(api.delete).toHaveBeenCalledWith('/api/boxes/managers/aaaaaaaaaaaaaaaa/accounts/u-sam');
    api.delete.mockRejectedValueOnce(new Error('Only an administrator or that person can unlink it.'));
    /** @type {HTMLButtonElement} */ (card.querySelector('[data-bxa-drop="u-sam"]')).click();
    await flush();
    expect(card.querySelector('#boxm-error')?.textContent).toContain('Only an administrator');
  });

  it('is a route only with a well-formed request', async () => {
    const { routeFromHash } = await import('../router.js');
    expect(routeFromHash('#/boxes/link.abcdefghijklmnopqrstuvwxyz')).toBe('boxes');
    expect(routeFromHash('#/boxes/link.short')).toBeNull();
    expect(routeFromHash('#/boxes/link-abcdefghijklmnopqrstuvwxyz')).toBeNull();
    expect(routeFromHash('#/boxes/other')).toBeNull();
  });
});
