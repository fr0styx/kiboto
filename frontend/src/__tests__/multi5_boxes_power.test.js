// M5 (ADR 0030): the box itself from another box (components/boxes/boxes-power.js). Restart and shut
// down while it answers (shut down after typing its name), Wake it while it is away, a pool's check, a
// drive's short self-test, a backup now and Kiboto's update on its page; Update all boxes on All updates.
import { describe, it, expect, vi, afterEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn(), request: vi.fn() },
  ApiError: class extends Error {},
}));
vi.mock('../toast.js', () => ({ showDangerConfirm: vi.fn() }));

const { api } = await import('../api.js');
const { showDangerConfirm } = await import('../toast.js');
const A = await import('../components/boxes/boxes-act.js');
const P = await import('../components/boxes/boxes-power.js');
const X = await import('../components/boxes/boxes-app.js');

const flush = async (n = 10) => {
  for (let i = 0; i < n; i++) await new Promise((r) => setTimeout(r, 0));
};
const OPS = [
  'manage.apps.check',
  'manage.update.apply',
  'manage.power.restart',
  'manage.power.shutdown',
  'manage.backup.run',
  'manage.drive.smart_short',
  'manage.pool.scrub',
];
const CELLAR = {
  id: 'eeeeeeeeeeeeeeee',
  name: 'cellar',
  state: 'ok',
  there: { watch: true, manage: true, paused: false },
  ops: OPS,
  me: { linked_as: 'den', can_link: true },
  wakeable: true,
  held: '',
  overview: {
    name: 'cellar',
    pools: [{ name: 'tank', state: 'ONLINE', size: 8, used: 3 }],
    drives: [
      { dev: 'sda', name: 'sda', bay: 1, model: 'WD Red', verdict: 'ok', temp: 34 },
      { name: 'sdz', bay: 2, verdict: 'ok' }, // an older box sends no dev: no button
    ],
    backups: [{ id: 'cloud', name: 'Cloud', last_backup: 1, last_result: 'ok' }, { name: 'Old' }],
    kiboto_update: { waiting: true, latest: '2.2.0' },
    apps: [],
  },
  alerts: { items: [] },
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
});

const ops = (html) =>
  [...String(html).matchAll(/data-bxa-op="([^"]+)" data-bxa-target="([^"]*)"/g)].map((m) => `${m[1]} ${m[2]}`);

describe('what the box itself offers', () => {
  it('restart and shut down while it answers, wake while it is away, nothing without the right', () => {
    const line = String(P.powerHtml(CELLAR));
    expect(ops(line)).toEqual(['manage.power.restart ']);
    expect(line).toContain('data-bxp-shutdown');
    expect(line).not.toContain('data-bxp-wake');
    const away = { ...CELLAR, state: 'away' };
    expect(String(P.powerHtml(away))).toContain('data-bxp-wake');
    expect(String(P.powerHtml({ ...away, wakeable: false }))).toBe('');
    expect(A.mayOpen(away)).toBe(false); // an away box is woken, not opened
    expect(String(P.powerHtml({ ...CELLAR, me: { linked_as: '' } }))).toBe('');
    expect(String(P.powerHtml({ ...CELLAR, there: { manage: true, paused: true } }))).toBe('');
    expect(String(P.powerHtml({ ...CELLAR, ops: ['manage.apps.check'] }))).toBe(''); // an older box
  });

  it('the checks and the backup on their rows, only with what that box names them by', () => {
    const ov = CELLAR.overview;
    expect(ops(P.poolOps(CELLAR, ov.pools[0]))).toEqual(['manage.pool.scrub tank']);
    expect(ops(P.driveOps(CELLAR, ov.drives[0]))).toEqual(['manage.drive.smart_short sda']);
    expect(String(P.driveOps(CELLAR, ov.drives[1]))).toBe('');
    expect(ops(P.backupOps(CELLAR, ov.backups[0]))).toEqual(['manage.backup.run cloud']);
    expect(String(P.backupOps(CELLAR, ov.backups[1]))).toBe('');
    expect(ops(P.updateOp(CELLAR))).toEqual(['manage.update.apply ']);
    expect(String(P.updateOp({ ...CELLAR, overview: { ...ov, kiboto_update: { waiting: false } } }))).toBe('');
    expect(String(P.poolOps({ ...CELLAR, state: 'away' }, ov.pools[0]))).toBe(''); // kept, not live
  });

  it('words a box held after an action from here, and the new actions', () => {
    expect(P.heldWord({ state: 'away', held: 'restarting' })).toBe('Restarting');
    expect(P.heldWord({ state: 'ok', held: 'restarting' })).toBe('');
    expect(X.light({ state: 'away', held: 'shut_down' })).toEqual({ tone: 'plain', word: 'Shut down from here' });
    expect(A.opWord('manage.pool.scrub')).toBe('Check for errors');
    expect(A.jobWord('manage.update.apply', { state: 'failed', error: 'current' })).toBe(
      'Kiboto is already up to date there.'
    );
  });
});

describe('Update all boxes', () => {
  const STEPS = [
    { id: 'c', name: 'cellar', from: '2.1.5', to: '2.2.0', state: 'done', why: '' },
    { id: 'd', name: 'shed', from: '2.1.5', to: '2.2.0', state: 'failed', why: 'kept_old' },
    { id: 'e', name: 'garage', from: '2.1.5', to: '2.2.0', state: 'skipped', why: '' },
  ];

  it('shows each box of the run and why it stopped', () => {
    const out = String(P.updateAllHtml({ running: false, steps: STEPS, ready: [{ id: 'd' }], can: true }));
    expect(out).toContain('Back and checked');
    expect(out).toContain('Stopped at shed: It came back on its old version.');
    expect(out).toContain('data-bxp-update-all');
    expect(out).toContain('kb-tag--crit');
    const running = String(
      P.updateAllHtml({ running: true, steps: [{ ...STEPS[1], state: 'restarting' }], ready: [], can: true })
    );
    expect(running).toContain('Restarting…');
    expect(running).not.toContain('data-bxp-update-all');
    expect(running).not.toContain('role="alert"');
    expect(String(P.updateAllHtml({ steps: [], ready: [{ id: 'd' }], can: false }))).toBe('');
    expect(String(P.updateAllHtml(null))).toBe('');
    expect(P.whyWord('nope')).toBe('Its update did not go through.');
  });

  it('starts from the window and reads the run again', async () => {
    let started = false;
    api.get.mockImplementation((url) =>
      Promise.resolve(
        url === '/api/boxes/all/update'
          ? { running: started, steps: [], ready: [{ id: CELLAR.id, name: 'cellar', to: '2.2.0' }], can: true }
          : LIST
      )
    );
    api.post.mockImplementation(() => {
      started = true;
      return Promise.resolve({ running: true });
    });
    const dlg = await X.openBoxes();
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-bxv-view="updates"]')).click();
    await flush();
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-bxp-update-all]')).click();
    await flush();
    expect(api.post).toHaveBeenCalledWith('/api/boxes/all/update', {});
    expect(dlg.querySelector('[data-bxp-update-all]')).toBeNull();
  });
});

describe('from the box page', () => {
  const open = async (card = CELLAR) => {
    api.get.mockImplementation((url) =>
      Promise.resolve(
        url === '/api/boxes' ? { ...LIST, boxes: [card] } : url.includes('/jobs/') ? { state: 'done' } : card
      )
    );
    const dlg = await X.openBoxes();
    /** @type {HTMLButtonElement} */ (dlg.querySelector(`[data-bxv-open="${card.id}"]`)).click();
    await flush();
    return dlg;
  };

  it('shut down asks for the name, then sends it with the confirmation given', async () => {
    showDangerConfirm.mockImplementation((title, msg, ok, cancel, options) => {
      expect(options.typeToConfirm).toBe('cellar');
      expect(title).toBe('Shut down cellar');
      ok();
    });
    api.post.mockResolvedValue({ job: 'ab12', state: 'done' });
    const dlg = await open();
    expect(ops(dlg.innerHTML)).toContain('manage.pool.scrub tank');
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-bxp-shutdown]')).click();
    await flush();
    const [url, body, options] = api.post.mock.calls[0];
    expect(url).toBe(`/api/boxes/${CELLAR.id}/actions`);
    expect(body).toMatchObject({ op: 'manage.power.shutdown', target: '', typed: 'cellar' });
    expect(options).toEqual({ confirmed: true });
    expect(dlg.querySelector('[role="status"]')?.textContent).toBe('Done: Shut down.');
  });

  it('a cancelled shut down sends nothing', async () => {
    showDangerConfirm.mockImplementation((title, msg, ok, cancel) => cancel());
    const dlg = await open();
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-bxp-shutdown]')).click();
    await flush();
    expect(api.post).not.toHaveBeenCalled();
  });

  it('wakes an away box and says so; a refusal is shown', async () => {
    api.post.mockResolvedValueOnce({ sent: true, box: 'cellar' });
    const dlg = await open({ ...CELLAR, state: 'away' });
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-bxp-wake]')).click();
    await flush();
    expect(api.post).toHaveBeenCalledWith(`/api/boxes/${CELLAR.id}/wake`, {});
    expect(dlg.querySelector('[role="status"]')?.textContent).toContain('Wake-up sent to cellar.');
    api.post.mockRejectedValueOnce(new Error('This box and cellar are not on the same home network.'));
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-bxp-wake]')).click();
    await flush();
    expect(dlg.querySelector('.bxv-bad')?.textContent).toContain('same home network');
  });

  it('offers Kiboto’s update on Updates', async () => {
    const dlg = await open();
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-bxv-tab="updates"]')).click();
    expect(dlg.querySelector('[data-bxa-op="manage.update.apply"]')).not.toBeNull();
  });
});
