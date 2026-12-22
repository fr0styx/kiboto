/** ADR 0015: scheduled machine backups in a machine's Backups tab: the plans that copy it, their last
 *  copy and test start in words, Back up now and Test now as jobs, the plan editor (7 / 4 / 3 kept and
 *  monthly test starts by default), restoring a copy, and the move into a dataset of its own. */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { api } from '../api.js';
import { showToast } from '../toast.js';
import { vmState } from '../components/vm/state.js';
import {
  mountPlanCard,
  openCopies,
  openPlanEditor,
  readEditor,
  scheduleWords,
  targetWords,
  testWords,
  howWords,
  planHtml,
  planWarnings,
  placeHtml,
  topHtml,
} from '../components/vm/backup-plans.js';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
  auth: { hasToken: vi.fn().mockReturnValue(true), getToken: vi.fn(() => 'x') },
}));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn((a, b, c) => (typeof c === 'function' ? c() : undefined)),
  showDangerConfirm: vi.fn((a, b, c) => (typeof c === 'function' ? c() : undefined)),
}));

const flush = async (n = 8) => {
  for (let i = 0; i < n; i += 1) await new Promise((r) => setTimeout(r, 0));
};

const PLAN = {
  id: 'abcdef123456',
  name: 'Nightly',
  vms: ['v1'],
  target: { type: 'local', pool: 'usb' },
  schedule: 'daily',
  hour: 2,
  keep: { daily: 7, weekly: 4, monthly: 3 },
  test: 'monthly',
  machines: [{ id: 'v1', name: 'web', last_ok: 1764730000, how: 'frozen', problems: [] }],
  last_test: { at: 1764730000, result: 'passed', how: 'start', vm_name: 'web', shot: true },
};

function answer(url) {
  if (url === '/api/vms/backup-plans')
    return Promise.resolve({
      available: true,
      plans: [PLAN],
      targets: { pools: [{ id: 'usb', name: 'usb', fs: 'zfs' }], remotes: [{ host: 'nas2' }] },
    });
  if (url.endsWith('/place'))
    return Promise.resolve({ own: false, can_move: true, kind: 'folder', why_not: '', moving: false });
  if (url.startsWith('/api/vms/backup-plans/abcdef123456/copies'))
    return Promise.resolve({ copies: [{ snapshot: 'kiboto-repl-x-20261203-010000', at: 1764723600 }] });
  if (url === '/api/jobs') return Promise.resolve({ active: [], history: [{ id: 'j1', status: 'done' }] });
  return Promise.resolve({});
}

describe('scheduled machine backups (ADR 0015)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
    vmState.list = [
      { id: 'v1', name: 'web', state: 'stopped' },
      { id: 'v2', name: 'db', state: 'running' },
    ];
    vmState.reload = vi.fn();
    api.get.mockImplementation(answer);
    api.post.mockResolvedValue({ job_id: 'j1' });
    api.put.mockResolvedValue({ plan: PLAN });
  });

  it('says where, when and how many copies in words', () => {
    expect(targetWords({ type: 'local', pool: 'usb' })).toBe('To pool usb on this Kiboto');
    expect(targetWords({ type: 'remote_ssh', host: 'nas2', pool: 'tank' })).toBe('To nas2, pool tank');
    expect(scheduleWords(PLAN)).toBe('Every day at 02:00, keeps 7 daily, 4 weekly and 3 monthly copies');
    expect(scheduleWords({ ...PLAN, schedule: 'weekly' })).toContain('Every Sunday');
    expect(howWords('crash')).toContain('like a power cut');
    expect(testWords(PLAN)).toContain('web started fine');
    expect(testWords({ test: 'monthly' })).toBe('Not tested yet.');
    expect(testWords({ test: 'off' })).toBe('Test starts are off.');
    expect(testWords({ last_test: { result: 'passed', how: 'integrity', at: 1 } })).toContain('other NAS is fine');
    expect(testWords({ last_test: { result: 'failed', said: 'no boot', at: 1 } })).toContain('no boot');
  });

  it("shows the machine's plans, its last copy, the test picture, and runs a backup as a job", async () => {
    const root = document.createElement('div');
    document.body.appendChild(root);
    await mountPlanCard(root, vmState.list[0]);
    expect(root.textContent).toContain('Nightly');
    expect(root.textContent).toContain('its files held still by its guest agent');
    expect(root.querySelector('a[href="/api/vms/backup-plans/abcdef123456/test-shot"]')).not.toBeNull();
    root.querySelector('[data-plan-act="run"]').click();
    await flush();
    expect(api.post).toHaveBeenCalledWith('/api/vms/backup-plans/abcdef123456/run', {}); // no go-ahead given: the server asks
  });

  it('moves a machine that is off into its own dataset on a yes', async () => {
    const root = document.createElement('div');
    document.body.appendChild(root);
    await mountPlanCard(root, vmState.list[0]);
    expect(root.textContent).toContain('plain folder');
    root.querySelector('[data-place-move]').click();
    await flush();
    expect(api.post).toHaveBeenCalledWith('/api/vms/v1/place/move', {});
  });

  it('says why plans are not offered off Kiboto OS', async () => {
    api.get.mockImplementation((url) =>
      url === '/api/vms/backup-plans' ? Promise.resolve({ available: false, plans: [] }) : Promise.resolve(null)
    );
    const root = document.createElement('div');
    await mountPlanCard(root, vmState.list[0]);
    expect(root.textContent).toContain('need Kiboto OS');
    expect(root.querySelector('[data-plan-new]')).toBeNull();
  });

  it('a new plan keeps 7 daily, 4 weekly, 3 monthly and tests monthly, for the machine it came from', async () => {
    openPlanEditor(null, { targets: { pools: [{ id: 'usb', name: 'usb', fs: 'zfs' }], remotes: [] } }, vmState.list[0]);
    const modal = document.getElementById('modal-vm-plan');
    expect(readEditor(modal)).toEqual({
      name: 'web nightly',
      vms: ['v1'],
      target: { type: 'local', pool: 'usb' },
      schedule: 'daily',
      hour: 1,
      keep: { daily: 7, weekly: 4, monthly: 3 },
      test: 'monthly',
    });
    const nas = modal.querySelector('input[value="remote_ssh"]');
    nas.checked = true;
    nas.dispatchEvent(new Event('change'));
    expect(modal.querySelector('[data-kind="remote_ssh"]').hidden).toBe(false);
    modal.querySelector('#vbp-host').value = 'nas2';
    modal.querySelector('#vbp-rpool').value = 'tank';
    modal.querySelector('[data-x="save"]').click();
    await flush();
    expect(api.post).toHaveBeenCalledWith(
      '/api/vms/backup-plans',
      expect.objectContaining({ target: { type: 'remote_ssh', host: 'nas2', user: 'root', port: 22, pool: 'tank' } })
    );
  });

  it("a saved plan says at once that an encrypted pool's key must be loaded and which machine can't be copied", async () => {
    const note = 'usb is encrypted: its key must be loaded when the plan runs.';
    const plain = 'It is in a plain folder, not a dataset or subvolume of its own.';
    const saved = { ...PLAN, notes: [note], machines: [{ ...PLAN.machines[0], problems: [plain] }] };
    expect(planWarnings(saved)).toEqual([note, `web: ${plain}`]);
    expect(planWarnings(undefined)).toEqual([]);
    const card = document.createElement('div');
    card.innerHTML = planHtml(saved);
    expect(card.querySelector('[data-plan-note]').textContent).toBe(note);
    api.post.mockResolvedValueOnce({ plan: saved });
    openPlanEditor(null, { targets: { pools: [{ id: 'usb', name: 'usb', fs: 'zfs' }], remotes: [] } }, vmState.list[0]);
    document.querySelector('#modal-vm-plan [data-x="save"]').click();
    await flush();
    expect(showToast).toHaveBeenCalledWith(`Plan web nightly saved. ${note} web: ${plain}`, 'warning');
    api.put.mockResolvedValueOnce({ plan: PLAN });
    openPlanEditor(PLAN, { targets: { pools: [{ id: 'usb', name: 'usb', fs: 'zfs' }], remotes: [] } }, vmState.list[0]);
    document.querySelector('#modal-vm-plan [data-x="save"]').click();
    await flush();
    expect(showToast).toHaveBeenLastCalledWith('Plan Nightly saved.', 'success');
  });

  it('a plan needs a name and a machine', () => {
    openPlanEditor(null, { targets: { pools: [] } }, null);
    const modal = document.getElementById('modal-vm-plan');
    expect(readEditor(modal)).toBeNull();
  });

  it('restores a copy as a new machine after the server asks to confirm', async () => {
    await openCopies(PLAN, vmState.list[0]);
    const modal = document.getElementById('modal-vm-plan-copies');
    modal.querySelector('[data-copy-act="new"]').click();
    await flush();
    expect(api.post).toHaveBeenCalledWith(
      '/api/vms/backup-plans/abcdef123456/restore',
      { vm_id: 'v1', snapshot: 'kiboto-repl-x-20261203-010000', as_new: true, name: 'web-restored' },
      { confirmed: true }
    );
  });
});

describe('scheduled machine backups: the other paths (ADR 0015)', () => {
  const root = () => {
    const r = document.createElement('div');
    document.body.appendChild(r);
    return r;
  };
  const toasts = () => showToast.mock.calls.map((c) => `${c[1]}: ${c[0]}`).join('\n');

  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
    vmState.list = [
      { id: 'v1', name: 'web', state: 'stopped' },
      { id: 'v2', name: 'db', state: 'running' },
    ];
    vmState.reload = vi.fn();
    api.get.mockImplementation(answer);
    api.post.mockResolvedValue({ job_id: 'j1' });
    api.put.mockResolvedValue({ plan: PLAN });
    api.delete.mockResolvedValue({});
  });

  it('words for every state of a plan, a copy and a test', () => {
    expect(targetWords(null)).toBe('To pool  on this Kiboto');
    expect(scheduleWords({})).toBe('Every day at 01:00, keeps 7 daily, 4 weekly and 3 monthly copies');
    expect(howWords('stopped')).toBe('made while it was off');
    expect(howWords('frozen_no_thaw')).toContain('did not answer');
    expect(howWords('else')).toBe('');
    expect(testWords({ last_test: { result: 'skipped', said: 'no memory', at: 1 } })).toContain('skipped');
    expect(testWords({ last_test: { result: 'skipped', at: 1 } })).toContain('skipped');
    expect(testWords({ last_test: { result: 'failed', at: 1 } })).toContain('failed');
    expect(testWords({ last_test: { result: 'passed', at: 0 } })).toContain('started fine');
    const card = String(
      planHtml({
        id: 'p2',
        name: 'Weekly',
        running: true,
        enabled: false,
        target: { type: 'remote_ssh', host: 'nas2', pool: 'tank' },
        machines: [
          { id: 'v1', name: 'web', last_error: 'no route', problems: ['a disk outside its folder'] },
          { id: 'v2', name: 'db', last_ok: 1764730000 },
        ],
      })
    );
    expect(card).toContain('Running…');
    expect(card).toContain('Paused');
    expect(card).toContain('No copy yet');
    expect(card).toContain('Last try failed: no route');
    expect(card).toContain('a disk outside its folder');
    expect(card).not.toContain('test-shot');
    expect(String(planHtml({ id: 'p3', name: 'x' }))).toContain('Not tested yet.');
  });

  it('where the files are: own dataset, kept folder, moving, or a folder that cannot move', () => {
    const vm = vmState.list[1];
    expect(placeHtml(null, vm)).toBe('');
    expect(String(placeHtml({ own: true, kept: true }, vm))).toContain('old folder is kept');
    expect(String(placeHtml({ own: true }, vm))).not.toContain('old folder');
    expect(String(placeHtml({ moving: true }, vm))).toContain('Moving into');
    const running = String(placeHtml({ can_move: true, why_not: '' }, vm));
    expect(running).toContain('Shut db down first.');
    const stuck = String(placeHtml({ can_move: false, why_not: 'The pool is ext4.' }, vm));
    expect(stuck).toContain('The pool is ext4.');
    expect(stuck).not.toContain('data-place-move');
  });

  it('says when the plans cannot be read, and when no plan copies this machine', async () => {
    api.get.mockImplementation(() => Promise.reject(new Error('offline')));
    const r = root();
    await mountPlanCard(r, vmState.list[0]);
    expect(r.textContent).toContain('Could not load the backup plans: offline');
    api.get.mockImplementation((url) =>
      url === '/api/vms/backup-plans' ? Promise.resolve(null) : Promise.reject(new Error('x'))
    );
    await mountPlanCard(r, vmState.list[0]);
    expect(r.textContent).toContain('need Kiboto OS');
    api.get.mockImplementation((url) =>
      url === '/api/vms/backup-plans' ? Promise.resolve({ available: true }) : Promise.reject(new Error('x'))
    );
    await mountPlanCard(r, vmState.list[0]);
    expect(r.textContent).toContain('No plan backs up this machine yet.');
    r.querySelector('[data-plan-new]').click();
    expect(document.getElementById('modal-vm-plan')).not.toBeNull();
  });

  it('a running machine is not moved; a failed move is said', async () => {
    const r = root();
    await mountPlanCard(r, vmState.list[1]);
    r.querySelector('[data-place-move]').click();
    expect(toasts()).toContain('warning: Shut db down first.');
    expect(api.post).not.toHaveBeenCalled();
    await mountPlanCard(r, vmState.list[0]);
    api.get.mockImplementation((url) =>
      url === '/api/jobs'
        ? Promise.resolve({ active: [], history: [{ id: 'j1', status: 'error', error: 'disk full' }] })
        : answer(url)
    );
    r.querySelector('[data-place-move]').click();
    await flush();
    expect(toasts()).toContain('error: It did not work: disk full');
  });

  it('a move that works says so', async () => {
    const r = root();
    await mountPlanCard(r, vmState.list[0]);
    r.querySelector('[data-place-move]').click();
    await flush();
    expect(toasts()).toContain('success: web has a dataset of its own now.');
  });

  it('Test now runs as a job, and a job that fails is said', async () => {
    const r = root();
    await mountPlanCard(r, vmState.list[0]);
    api.get.mockImplementation((url) =>
      url === '/api/jobs' ? Promise.resolve({ active: [], history: [{ id: 'j1', status: 'error' }] }) : answer(url)
    );
    r.querySelector('[data-plan-act="test"]').click();
    await flush();
    expect(api.post).toHaveBeenCalledWith('/api/vms/backup-plans/abcdef123456/test', {});
    expect(toasts()).toContain('error: It did not work: It stopped with an error.');
    api.post.mockRejectedValueOnce(new Error('busy'));
    r.querySelector('[data-plan-act="run"]').click();
    await flush();
    expect(toasts()).toContain('error: It did not work: busy');
    api.post.mockResolvedValueOnce({});
    r.querySelector('[data-plan-act="run"]').click();
    await flush();
  });

  it('deletes a plan on a yes, and says when that fails', async () => {
    const r = root();
    await mountPlanCard(r, vmState.list[0]);
    r.querySelector('[data-plan-act="delete"]').click();
    await flush();
    expect(api.delete).toHaveBeenCalledWith('/api/vms/backup-plans/abcdef123456');
    expect(toasts()).toContain('Plan Nightly deleted.');
    api.delete.mockRejectedValueOnce(new Error('locked'));
    r.querySelector('[data-plan-act="delete"]').click();
    await flush();
    expect(toasts()).toContain('error: It did not work: locked');
  });

  it('edits a plan to another NAS and saves it with PUT; Cancel closes; a refused save is said', async () => {
    const r = root();
    await mountPlanCard(r, vmState.list[0]);
    r.querySelector('[data-plan-act="edit"]').click();
    let modal = document.getElementById('modal-vm-plan');
    expect(modal.textContent).toContain('Edit backup plan');
    modal.querySelector('#vbp-name').value = 'Night';
    modal.querySelector('#vbp-schedule').value = 'weekly';
    modal.querySelector('#vbp-test').checked = false;
    modal.querySelector('[data-x="save"]').click();
    await flush();
    expect(api.put).toHaveBeenCalledWith(
      '/api/vms/backup-plans/abcdef123456',
      expect.objectContaining({
        name: 'Night',
        schedule: 'weekly',
        test: 'off',
        target: { type: 'local', pool: 'usb' },
      })
    );
    const remote = { ...PLAN, target: { type: 'remote_ssh', host: 'nas2', user: 'kb', port: 2222, pool: 'tank' } };
    openPlanEditor(remote, { targets: {} }, vmState.list[0]);
    modal = document.getElementById('modal-vm-plan');
    expect(modal.querySelector('[data-kind="local"]').hidden).toBe(true);
    expect(modal.textContent).toContain('no other ZFS or btrfs pool');
    expect(readEditor(modal).target).toEqual({
      type: 'remote_ssh',
      host: 'nas2',
      user: 'kb',
      port: 2222,
      pool: 'tank',
    });
    modal.querySelector('#vbp-port').value = 'x';
    expect(readEditor(modal).target.port).toBe(22);
    api.put.mockRejectedValueOnce(new Error('bad pool'));
    modal.querySelector('[data-x="save"]').click();
    await flush();
    expect(toasts()).toContain('error: It did not work: bad pool');
    modal.querySelector('[data-x="cancel"]').click();
    openPlanEditor(null, null, null);
    document.querySelector('#modal-vm-plan [data-x="save"]').click();
    expect(toasts()).toContain('warning: Give the plan a name');
  });

  it('copies: none yet, unreadable, a bad name, a running machine, a failed restore, over a machine that is off', async () => {
    api.get.mockImplementation((url) => (url.includes('/copies') ? Promise.resolve({}) : answer(url)));
    await openCopies(PLAN, vmState.list[0]);
    expect(document.getElementById('modal-vm-plan-copies').textContent).toContain('No copies on the target yet.');
    api.get.mockImplementation((url) => (url.includes('/copies') ? Promise.reject(new Error('gone')) : answer(url)));
    await openCopies(PLAN, vmState.list[0]);
    expect(document.getElementById('modal-vm-plan-copies').textContent).toContain('Could not load the copies: gone');

    api.get.mockImplementation(answer);
    await openCopies(PLAN, vmState.list[1]);
    let modal = document.getElementById('modal-vm-plan-copies');
    modal.querySelector('#vbp-new-name').value = 'no spaces allowed';
    modal.querySelector('[data-copy-act="new"]').click();
    expect(modal.querySelector('#vbp-new-name').getAttribute('aria-invalid')).toBe('true');
    modal.querySelector('[data-copy-act="over"]').click();
    expect(toasts()).toContain('warning: Shut db down first to restore over it.');
    expect(api.post).not.toHaveBeenCalled();

    const after = vi.fn();
    await openCopies(PLAN, vmState.list[0], after);
    modal = document.getElementById('modal-vm-plan-copies');
    api.post.mockRejectedValueOnce(new Error('no room'));
    modal.querySelector('[data-copy-act="over"]').click();
    await flush();
    expect(toasts()).toContain('error: Restore failed: no room');
    modal.querySelector('[data-copy-act="over"]').click();
    await flush();
    expect(api.post).toHaveBeenLastCalledWith('/api/vms/backup-plans/abcdef123456/restore', {
      vm_id: 'v1',
      snapshot: 'kiboto-repl-x-20261203-010000',
      as_new: false,
      name: null,
    }); // over a machine: no go-ahead sent, the server's confirmation asks
    expect(toasts()).toContain('success: The copy was restored as web.');
    expect(after).toHaveBeenCalled();
  });

  it('restoring over a machine leaves the question to the server, says nothing on Cancel and runs once', async () => {
    await openCopies(PLAN, vmState.list[0]);
    const modal = document.getElementById('modal-vm-plan-copies');
    /** @type {(v: any) => void} */
    let finish = () => {};
    api.post.mockImplementationOnce(() => new Promise((r) => (finish = r)));
    const over = modal.querySelector('[data-copy-act="over"]');
    over.click();
    over.dispatchEvent(new MouseEvent('click'));
    modal.querySelector('[data-copy-act="new"]').dispatchEvent(new MouseEvent('click'));
    await flush();
    expect(api.post).toHaveBeenCalledTimes(1);
    expect(api.post.mock.calls[0][2]).toBeUndefined();
    expect(over.disabled).toBe(true);
    finish({ job_id: 'j1' });
    await flush();
    expect(toasts()).toContain('success: The copy was restored as web.');

    vi.clearAllMocks();
    await openCopies(PLAN, vmState.list[0]);
    const again = document.getElementById('modal-vm-plan-copies');
    api.post.mockRejectedValueOnce(Object.assign(new Error('Cancelled'), { error: 'cancelled' }));
    again.querySelector('[data-copy-act="over"]').click();
    await flush();
    expect(showToast).not.toHaveBeenCalled();
    expect(again.querySelector('[data-copy-act="over"]').disabled).toBe(false);
  });

  it('a restore job that ends in an error is said', async () => {
    api.get.mockImplementation((url) =>
      url === '/api/jobs'
        ? Promise.resolve({ active: [], history: [{ id: 'j1', status: 'error', error: 'bad copy' }] })
        : answer(url)
    );
    await openCopies(PLAN, vmState.list[0]);
    document.querySelector('#modal-vm-plan-copies [data-copy-act="new"]').click();
    await flush();
    expect(toasts()).toContain('error: Restore failed: bad copy');
  });

  it("names what is in a plain machines' folder on ZFS and moves it on the server's confirmed yes", async () => {
    const top = {
      path: '/mnt/tank/vms',
      machines: ['web'],
      others: ['isos'],
      count: 4,
      can_move: true,
      why_not: '',
    };
    expect(topHtml(null)).toBe('');
    const words = String(placeHtml({ kind: 'folder', can_move: false, why_not: 'x', top }, vmState.list[0]));
    expect(words).toContain('folder /mnt/tank/vms is a plain folder, so on ZFS');
    expect(words).toContain('It holds: web, isos and 2 more.');
    expect(words).toContain('data-place-top-move');
    expect(words).not.toContain('data-place-move>');
    const stuck = String(topHtml({ ...top, can_move: false, why_not: 'Shut these machines down first: db.' }));
    expect(stuck).toContain('Shut these machines down first: db.');
    expect(stuck).not.toContain('data-place-top-move');

    api.get.mockImplementation((url) =>
      url.endsWith('/place') ? Promise.resolve({ own: false, kind: 'folder', can_move: false, top }) : answer(url)
    );
    const r = root();
    await mountPlanCard(r, vmState.list[0]);
    r.querySelector('[data-place-top-move]').click();
    await vi.waitFor(() =>
      expect(toasts()).toContain(
        "success: The machines' folder is a dataset now. Next, move each machine into its own dataset; the old folder is listed in Storage › Pools under Kept copies."
      )
    );
    expect(api.post).toHaveBeenCalledWith('/api/vms/machines-folder/dataset', {}); // the server asks to confirm

    await vi.waitFor(() => expect(r.querySelector('[data-place-top-move]')).not.toBeNull());
    api.post.mockRejectedValueOnce(Object.assign(new Error('Cancelled'), { error: 'cancelled' }));
    const places = () => api.get.mock.calls.filter((c) => String(c[0]).endsWith('/place')).length;
    const before = places();
    r.querySelector('[data-place-top-move]').click();
    await vi.waitFor(() => expect(places()).toBe(before + 1)); // reloaded after the cancel
    expect(api.post).toHaveBeenCalledTimes(2);
    expect(toasts()).not.toContain('error:');

    await vi.waitFor(() => expect(r.querySelector('[data-place-top-move]')).not.toBeNull());
    api.get.mockImplementation((url) =>
      url === '/api/jobs'
        ? Promise.resolve({ active: [], history: [{ id: 'j1', status: 'error', error: 'not enough free space' }] })
        : url.endsWith('/place')
          ? Promise.resolve({ own: false, kind: 'folder', can_move: false, top })
          : answer(url)
    );
    r.querySelector('[data-place-top-move]').click();
    await vi.waitFor(() => expect(toasts()).toContain('error: It did not work: not enough free space'));
  });
});
