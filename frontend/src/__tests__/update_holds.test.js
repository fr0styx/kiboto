// App updates that wait for the person: an app needing an admin's password (Kiboto OS) never
// updates by itself, and a database's major-version jump asks first, with a backup offered.
import { describe, it, expect, vi, beforeEach } from 'vitest';

const calls = [];
let answers = [];
vi.mock('../api.js', () => ({
  api: {
    post: async (url, body) => {
      calls.push([url, body]);
      const a = answers.length ? answers.shift() : {};
      if (a instanceof Error) throw a;
      return a;
    },
  },
}));
const sheets = [];
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showBottomSheet: (sheet) => sheets.push(sheet),
}));
const { appMenu, appNeedsPassword, appUpdateInfo, chooseUpdates, runAppAction } =
  await import('../components/app-rows.js');
const { buildContainerRowInner, computeContainerRowSignature } = await import('../components/docker-table.js');

const app = {
  name: 'immich',
  stack: 'immich',
  condition: 'running',
  parts: [
    { id: 'a', name: 'immich-web' },
    { id: 'b', name: 'immich-db' },
  ],
};

function waiting(body) {
  return Object.assign(new Error('waits'), { error: 'database_upgrade_waiting', body });
}

beforeEach(() => {
  calls.length = sheets.length = 0;
  answers = [];
});

describe('an app that needs an admin password', () => {
  const cache = { containers: { 'immich-web': { update_policy: 'auto', needs_password: true } } };

  it('is known from the update check', () => {
    expect(appNeedsPassword(app, cache)).toBe(true);
    expect(appNeedsPassword(app, { containers: {} })).toBe(false);
  });

  it('says in the menu and the choice that it updates after your password', () => {
    const labels = appMenu(app, false, vi.fn(), () => {}, { choice: 'auto', needsPassword: true }).map((i) => i.label);
    expect(labels).toContain('New versions: Install them by themselves, after your password');
    const plain = appMenu(app, false, vi.fn(), () => {}, { choice: 'notify', needsPassword: true }).map((i) => i.label);
    expect(plain).toContain('New versions: Tell me about them');
    chooseUpdates(app, () => {}, true);
    expect(sheets[0].subtitle).toMatch(/only when you approve it with your password/);
    chooseUpdates(app, () => {});
    expect(sheets[1].subtitle).toBeUndefined();
  });
});

describe('a database major upgrade', () => {
  const cache = {
    containers: { 'immich-db': { has_update: true, database_upgrade: { from: 'postgres:14', to: 'postgres:16' } } },
  };

  it('is flagged on the app and drawn as its own badge', () => {
    expect(appUpdateInfo(app, cache)).toEqual({ has_update: true, database_upgrade: true });
    expect(appUpdateInfo(app, { containers: { 'immich-web': { has_update: true } } })).toEqual({ has_update: true });
    const c = { id: 'b', name: 'immich-db', state: 'running', ports: [] };
    const info = { has_update: true, database_upgrade: { from: 'postgres:14', to: 'postgres:16' } };
    expect(buildContainerRowInner(c, 'nas', info)).toContain('Database upgrade waiting');
    expect(buildContainerRowInner(c, 'nas', { has_update: true })).not.toContain('Database upgrade waiting');
    expect(computeContainerRowSignature(c, info)).not.toBe(computeContainerRowSignature(c, { has_update: true }));
  });

  it('asks before a whole-app update and sends the confirmation', async () => {
    answers = [
      waiting({ databases: [{ name: 'immich-db', from: 'postgres:14', to: 'postgres:16' }] }),
      { status: 'started', job: 'job:1', parts: ['immich-db'] },
    ];
    const follow = vi.fn().mockResolvedValue({ status: 'done' });
    const done = runAppAction(app, 'update', { follow });
    await vi.waitFor(() => expect(sheets).toHaveLength(1));
    expect(sheets[0].title).toBe('Database upgrade waiting');
    expect(sheets[0].subtitle).toContain('postgres:14 to postgres:16');
    sheets[0].items[0].onClick();
    expect(await done).toBe(true);
    expect(calls).toEqual([
      ['/api/docker/stacks/immich/update', undefined],
      ['/api/docker/stacks/immich/update', { confirm_database_upgrade: true }],
    ]);
  });

  it('cancelled, nothing is updated', async () => {
    answers = [waiting({ databases: [] })];
    const done = runAppAction(app, 'update', { follow: vi.fn() });
    await vi.waitFor(() => expect(sheets).toHaveLength(1));
    sheets[0].onCancel();
    expect(await done).toBe(false);
    expect(calls).toHaveLength(1);
  });
});
