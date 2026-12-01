// E2: each app chooses what happens with a new version (tell me, install by themselves, don't look).
// E3: after an update, the app can go back to the version before, after a question.
import { describe, it, expect, vi, beforeEach } from 'vitest';

const calls = [];
let answer = {};
vi.mock('../api.js', () => ({
  api: {
    post: async (url, body) => {
      calls.push([url, body]);
      if (answer instanceof Error) throw answer;
      return answer;
    },
  },
}));
const toasts = [];
const confirms = [];
const sheets = [];
vi.mock('../toast.js', () => ({
  showToast: (msg, kind) => toasts.push([msg, kind]),
  showConfirmToast: (title, msg, ok) => confirms.push([title, msg, ok]),
  showBottomSheet: (sheet) => sheets.push(sheet),
}));
const { appMenu, appUpdateChoice, chooseUpdates, askGoBack, runAppAction, updateChoiceWord } =
  await import('../components/app-rows.js');

const app = {
  name: 'immich',
  stack: 'immich',
  condition: 'running',
  parts: [
    { id: 'a', name: 'immich-web' },
    { id: 'b', name: 'immich-db' },
  ],
};

beforeEach(() => {
  calls.length = toasts.length = confirms.length = sheets.length = 0;
  answer = {};
});

describe('new versions of an app (E2, E3)', () => {
  it('an app follows its parts: any part off is off, all auto is auto, else it tells', () => {
    const cache = (a, b) => ({ containers: { 'immich-web': { update_policy: a }, 'immich-db': { update_policy: b } } });
    expect(appUpdateChoice(app, cache('auto', 'auto'))).toBe('auto');
    expect(appUpdateChoice(app, cache('auto', 'notify'))).toBe('notify');
    expect(appUpdateChoice(app, cache('notify', 'off'))).toBe('off');
    expect(appUpdateChoice(app, null)).toBe('notify');
    expect(updateChoiceWord('auto')).toBe('Install them by themselves');
  });

  it('the menu shows the choice, and the way back while there is one', () => {
    const run = vi.fn();
    const labels = (extra) => appMenu(app, false, run, () => {}, extra).map((i) => i.label);
    expect(labels({ choice: 'off' })).toContain("New versions: Don't look for them");
    expect(labels({ choice: 'notify' })).not.toContain('Go back to the version before');
    const items = appMenu(app, false, run, () => {}, { choice: 'notify', wayBack: true });
    items.find((i) => i.label === 'Go back to the version before').onClick();
    items.find((i) => i.label.startsWith('New versions')).onClick();
    expect(run.mock.calls).toEqual([['go-back'], ['updates']]);
  });

  it('a choice is kept for every part of the app', async () => {
    const reload = vi.fn();
    chooseUpdates(app, reload);
    expect(sheets[0].title).toBe('New versions of immich');
    expect(sheets[0].items.map((i) => i.label)).toEqual([
      'Tell me about them',
      'Install them by themselves',
      "Don't look for them",
    ]);
    await sheets[0].items[1].onClick();
    expect(calls).toEqual([
      ['/api/docker/updates/policies', { policies: { 'immich-web': 'auto', 'immich-db': 'auto' } }],
    ]);
    expect(toasts[0]).toEqual(['immich: Install them by themselves.', 'success']);
    expect(reload).toHaveBeenCalled();
    answer = new Error('refused');
    await sheets[0].items[0].onClick();
    expect(toasts.at(-1)).toEqual(['immich: refused', 'error']);
  });

  it('going back asks first, then says the app now tells about new versions', async () => {
    askGoBack(app, () => {});
    expect(confirms[0][0]).toBe('Put “immich” back on the version before its update?');
    answer = { app: 'immich', stuck: [] };
    await confirms[0][2]();
    expect(calls).toEqual([['/api/docker/apps/immich/go-back', undefined]]);
    expect(toasts[0][0]).toContain('runs the version from before its update again');
    answer = { app: 'immich', stuck: ['immich-db'] };
    expect(await runAppAction(app, 'go-back')).toBe(false);
    expect(toasts.at(-1)).toEqual(['Some parts of immich could not go back: immich-db', 'error']);
  });

  it('the updates action opens the choice', async () => {
    await runAppAction(app, 'updates');
    expect(sheets).toHaveLength(1);
  });
});
