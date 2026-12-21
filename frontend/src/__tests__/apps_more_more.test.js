// The Apps rebuild (3 Dec), what every app offers beyond start and stop: the update question in
// its other shapes, what new versions do and the way back, restore from a backup, dismissing a
// stop, notes, the load history behind the sparkline and update jobs that cannot be read.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api } from '../api.js';
import { showToast, showConfirmToast, showBottomSheet } from '../toast.js';
import {
  updateFacts,
  updateQuestionHtml,
  askUpdate,
  asApp,
  choiceOf,
  updateItems,
  openAppRestore,
  setDismissed,
  dismissItems,
  accessItems,
  notesKnown,
  notesSupported,
  setNotesSupported,
  _resetNotesForTesting,
  loadNotes,
  openNotes,
  recordLoad,
  loadHistory,
  sparkPoints,
  updateLineText,
  followUpdateJob,
  updateJobSaid,
  rolledBackSaid,
} from '../components/app-more.js';

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
  showDangerConfirm: vi.fn(),
}));

const cond = (kind, more = {}) => ({ kind, params: {}, exit_code: null, dismissed: false, ...more });
const box = (name, kind = 'running', more = {}) => ({
  id: `${name}-id`,
  name,
  state: ['running', 'unhealthy', 'restarting'].includes(kind) ? 'running' : 'exited',
  condition: cond(kind),
  ...more,
});
const flush = () => new Promise((r) => setTimeout(r, 0));

beforeEach(() => {
  vi.clearAllMocks();
  document.body.innerHTML = '';
  _resetNotesForTesting();
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  delete window.openManagementSection;
  delete window.openAppAccess;
  delete HTMLDialogElement.prototype.showModal;
  delete HTMLDialogElement.prototype.close;
});

describe('the update question', () => {
  it('takes the facts from the container, the check by name or id, or an app row’s first part', () => {
    const own = { from_tag: '1' };
    expect(updateFacts({ name: 'a', update: own }, null)).toBe(own);
    const cache = { containers: { 'b-id': { update: { from_tag: '2' } }, c: { update: { from_tag: '3' } } } };
    expect(updateFacts({ name: 'b', id: 'b-id' }, cache)).toEqual({ from_tag: '2' });
    expect(updateFacts({ __app: true, parts: [{ name: 'x' }, { name: 'c' }] }, cache)).toEqual({ from_tag: '3' });
    expect(updateFacts({ __app: true }, cache)).toBeNull();
    expect(updateFacts({ name: 'none' }, cache)).toBeNull();
    expect(updateFacts(null, null)).toBeNull();
  });

  it('without facts: the old sentence with the name in bold, or what a whole app keeps', () => {
    const div = document.createElement('div');
    div.innerHTML = String(updateQuestionHtml('jellyfin', null));
    expect(div.querySelector('strong')?.textContent).toBe('jellyfin');
    expect(div.textContent).toContain('This pulls the latest image and updates jellyfin to its newest release.');
    expect(div.textContent).toContain('Volumes, folders and environment settings stay as they are.');
    div.innerHTML = String(updateQuestionHtml('arr', null, true));
    expect(div.textContent).toContain('Kiboto protects');
    expect(div.textContent).toContain('Each part with a newer version is updated, one after the other');
  });

  it('with facts: unknown versions, a pin on the running version, and no changelog', () => {
    const div = document.createElement('div');
    div.innerHTML = String(updateQuestionHtml('web', { from_tag: '1.27', pinned: true }, true));
    expect(div.textContent).toContain('A newer build is available.');
    expect(div.textContent).toContain('This app is held at 1.27');
    expect(div.textContent).toContain('The app does not say what changed.');
    expect(div.querySelector('.cw-upd-warn')).toBeNull();
    div.innerHTML = String(updateQuestionHtml('web', {}));
    expect(div.textContent).toContain('A newer build is available.');
    div.innerHTML = String(updateQuestionHtml('dockhand', { from_tag: 'latest', to_tag: 'latest' }));
    expect(div.textContent).not.toContain('latest to latest');
    expect(div.textContent).toContain('Kiboto protects');
  });

  it('asks before updating, as HTML, and runs the update on yes', () => {
    const go = vi.fn();
    askUpdate('web', { from_tag: '1', to_tag: '2' }, go);
    const [title, msg, ok, cancel, opts] = showConfirmToast.mock.calls.at(-1);
    expect(title).toBe('Update “web”?');
    expect(msg).toContain('web: from 1 to 2.');
    expect(ok).toBe(go);
    expect(cancel).toBeNull();
    expect(opts).toMatchObject({ okText: '⬆️ Update now', allowHtml: true, isUpdate: true });
  });
});

describe('new versions and the way back', () => {
  const cache = {
    containers: {
      a: { update_policy: 'auto' },
      'b-id': { update_policy: 'auto' },
      c: { update_policy: 'off' },
    },
  };

  it('a single container is an app of its own name', () => {
    const c = box('web', 'crashed');
    expect(asApp(c)).toEqual({ name: 'web', stack: 'web', parts: [c], condition: 'crashed' });
    const row = { __app: true, name: 'arr', parts: [] };
    expect(asApp(row)).toBe(row);
  });

  it('"off" in any part wins, all "auto" is auto, else notify', () => {
    expect(choiceOf({ name: 'a' }, cache)).toBe('auto');
    expect(choiceOf({ __app: true, parts: [{ name: 'a' }, { name: 'b', id: 'b-id' }] }, cache)).toBe('auto');
    expect(choiceOf({ __app: true, parts: [{ name: 'a' }, { name: 'c' }] }, cache)).toBe('off');
    expect(choiceOf({ __app: true, parts: [{ name: 'a' }, { name: 'z' }] }, cache)).toBe('notify');
    expect(choiceOf({ __app: true, parts: [] }, cache)).toBe('notify');
    expect(choiceOf({ name: 'a' }, null)).toBe('notify');
  });

  it('offers the choice always, and both ways back only after an update that can be undone', () => {
    const reload = vi.fn();
    const plain = updateItems(box('web'), cache, null, reload);
    expect(plain.map((i) => i.label)).toEqual(['New versions: Tell me about them']);
    expect(updateItems(box('web'), cache, { other: true }, reload)).toHaveLength(1);
    const items = updateItems(box('a'), cache, { a: { at: 1 } }, reload);
    expect(items.map((i) => i.label)).toEqual([
      'New versions: Install them by themselves',
      'Go back to the version before',
      'Go back, with its folders as they were',
    ]);
    items[0].onClick();
    expect(showBottomSheet.mock.calls.at(-1)[0].title).toBe('New versions of a');
    items[1].onClick();
    expect(showConfirmToast.mock.calls.at(-1)[1]).toContain('what it saved since stays');
    items[2].onClick();
    expect(showConfirmToast.mock.calls.at(-1)[1]).toContain('What it saved since the update is lost.');
  });
});

describe('restore from a backup', () => {
  it('says where backups are on a page without Settings', () => {
    expect(openAppRestore()).toBe(false);
    expect(showToast).toHaveBeenCalledWith('App backups are under Settings, Backup.', 'info');
  });

  it('opens the one-app restore for an app', async () => {
    const get = vi.spyOn(api, 'get').mockResolvedValue({ sources: [], held_back: [], replace_offsite: true });
    expect(openAppRestore('web')).toBe(true);
    await vi.waitFor(() => expect(document.getElementById('app-restore-dialog')).not.toBeNull());
    expect(get).toHaveBeenCalledWith('/api/backup/app-restore/web/sources?wake=false');
    document.getElementById('app-restore-dialog')?.remove();
  });

  it('opens Backup at App backups with no app', () => {
    vi.useFakeTimers();
    window.openManagementSection = vi.fn();
    document.body.innerHTML = `<section><select id="app-backups-filter-app"><option value="">All apps</option></select></section>`;
    const scroll = vi.spyOn(Element.prototype, 'scrollIntoView');
    expect(openAppRestore()).toBe(true);
    expect(window.openManagementSection).toHaveBeenCalledWith('settings/backup/restore'); // Get something back (setcv-e)
    vi.advanceTimersByTime(400);
    expect(scroll).toHaveBeenCalled();
    // the Backup page drew no list
    document.body.innerHTML = '';
    openAppRestore();
    expect(() => vi.advanceTimersByTime(400)).not.toThrow();
  });
});

describe('dismissing a stop', () => {
  it('says it, brings it back, and says why it could not', async () => {
    const post = vi.spyOn(api, 'post').mockResolvedValue({});
    const reload = vi.fn();
    expect(await setDismissed('c/1', true, 'web', reload)).toBe(true);
    expect(post).toHaveBeenCalledWith('/api/docker/containers/c%2F1/condition/dismiss');
    expect(showToast).toHaveBeenLastCalledWith('web: this stop is no longer counted above the list.', 'success');
    expect(reload).toHaveBeenCalled();
    expect(await setDismissed('c1', false, 'web')).toBe(true);
    expect(post).toHaveBeenLastCalledWith('/api/docker/containers/c1/condition/undismiss');
    expect(showToast).toHaveBeenLastCalledWith('web: this stop is counted again.', 'success');
    post.mockRejectedValueOnce(new Error('gone'));
    expect(await setDismissed('c1', true, 'web')).toBe(false);
    expect(showToast).toHaveBeenLastCalledWith('web: gone', 'error');
  });

  it('offers "Count this stop again" for a dismissed one, and nothing for an app that runs', async () => {
    const post = vi.spyOn(api, 'post').mockResolvedValue({});
    const reload = vi.fn();
    const seen = box('db', 'crashed', { condition: cond('crashed', { exit_code: 1, dismissed: true }) });
    const items = dismissItems({ __app: true, name: 'stack', parts: [seen, box('web')] }, reload);
    expect(items.map((i) => i.label)).toEqual(['Count this stop again']);
    await items[0].onClick();
    expect(post).toHaveBeenCalledWith('/api/docker/containers/db-id/condition/undismiss');
    expect(reload).toHaveBeenCalled();
    expect(dismissItems(box('web'), reload)).toEqual([]);
    // an old server's stop without a kind cannot be dismissed
    expect(dismissItems({ name: 'old', state: 'exited', condition: 'crashed' }, reload)).toEqual([]);
    // a part without a name is said with the row's
    const nameless = { ...box('x', 'unhealthy'), name: '' };
    await dismissItems({ __app: true, name: 'stack', parts: [nameless] }, null)[0].onClick();
    expect(showToast).toHaveBeenLastCalledWith('stack: this stop is no longer counted above the list.', 'success');
  });

  it('offers who can open it only where that dialog exists', () => {
    const admin = { scopes: ['system:config'] };
    expect(accessItems('web', admin)).toEqual([]);
    window.openAppAccess = vi.fn();
    accessItems('web', admin)[0].onClick();
    expect(window.openAppAccess).toHaveBeenCalledWith('web');
  });

  it('offers who can open it only to someone whose save the server takes (UI-19)', () => {
    window.openAppAccess = vi.fn();
    expect(accessItems('web', { scopes: ['containers:read', 'system:view'] })).toEqual([]);
    expect(accessItems('web', { scopes: ['containers:manage'] })).toEqual([]);
    expect(accessItems('web', null)).toEqual([]);
    expect(accessItems('web', { scopes: ['*'] })).toHaveLength(1);
    expect(accessItems('web', { user: { scopes: ['system:*'] } })).toHaveLength(1);
  });
});

describe('notes', () => {
  it('are read once per app, and the layout route turns them on', async () => {
    expect(notesSupported()).toBe(false);
    setNotesSupported(1);
    expect(notesSupported()).toBe(true);
    const get = vi.spyOn(api, 'get').mockResolvedValueOnce({ notes: 'old field' }).mockResolvedValueOnce(null);
    expect(await loadNotes('a b')).toBe('old field');
    expect(await loadNotes('a b')).toBe('old field');
    expect(get).toHaveBeenCalledTimes(1);
    expect(get).toHaveBeenCalledWith('/api/docker/apps/a%20b/notes');
    expect(await loadNotes('empty')).toBe('');
    expect(notesKnown('empty')).toBe('');
  });

  it('the dialog loads them, saves them for everyone and says when it could not', async () => {
    HTMLDialogElement.prototype.showModal = function showModal() {
      this.setAttribute('open', '');
    };
    HTMLDialogElement.prototype.close = function close() {
      this.removeAttribute('open');
      this.dispatchEvent(new Event('close'));
    };
    vi.spyOn(api, 'get').mockResolvedValue({ text: 'files on /mnt/user/web' });
    const put = vi.spyOn(api, 'put').mockRejectedValueOnce(new Error('read-only')).mockResolvedValue({});
    const changed = vi.fn();
    const dlg = await openNotes('web', changed);
    expect(dlg.open).toBe(true);
    expect(dlg.querySelector('h2')?.textContent).toBe('Notes for web');
    const text = /** @type {HTMLTextAreaElement} */ (dlg.querySelector('#app-notes-text'));
    expect(text.value).toBe('files on /mnt/user/web');
    expect(text.disabled).toBe(false);
    expect(document.activeElement).toBe(text);
    text.value = 'files on /mnt/user/web2';
    const form = /** @type {HTMLFormElement} */ (dlg.querySelector('form'));
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    expect(dlg.querySelector('#app-notes-msg')?.textContent).toBe('read-only');
    expect(dlg.isConnected).toBe(true);
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    expect(put).toHaveBeenLastCalledWith('/api/docker/apps/web/notes', { text: 'files on /mnt/user/web2' });
    expect(showToast).toHaveBeenLastCalledWith('Notes for web saved.', 'success');
    expect(dlg.isConnected).toBe(false);
    expect(changed).toHaveBeenCalled();
    expect(notesKnown('web')).toBe('files on /mnt/user/web2');
  });

  it('says when they could not be read; Cancel closes it; opening again starts fresh', async () => {
    vi.spyOn(api, 'get').mockRejectedValue(new Error('timeout'));
    const first = await openNotes('db');
    expect(first.hasAttribute('open')).toBe(true); // no modal dialog in this browser
    expect(first.querySelector('#app-notes-msg')?.textContent).toBe('The notes could not be read: timeout');
    const second = await openNotes('db');
    expect(first.isConnected).toBe(false);
    /** @type {HTMLElement} */ (second.querySelector('#app-notes-cancel')).click();
    expect(document.getElementById('app-notes-dialog')).toBeNull();
    // saving without a "changed" callback
    vi.spyOn(api, 'put').mockResolvedValue({});
    const third = await openNotes('db');
    third.querySelector('form')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    expect(third.isConnected).toBe(false);
  });
});

describe('the load behind the sparkline', () => {
  it('keeps the last 30 ticks of each running app', () => {
    for (let i = 0; i < 35; i += 1) recordLoad([box('busy', 'running', { cpu_pct: i, mem_used: i * 10 })]);
    recordLoad([box('busy', 'stopped_by_you', { cpu_pct: 99 }), { state: 'running' }]);
    recordLoad(null);
    recordLoad([box('busy', 'running', { cpu_pct: 'n/a', mem_used: undefined })]);
    const h = loadHistory(box('busy'));
    expect(h.cpu).toHaveLength(30);
    expect(h.cpu.slice(0, 2)).toEqual([6, 7]);
    expect(h.cpu.at(-1)).toBe(0);
    expect(h.mem.at(-1)).toBe(0);
    expect(loadHistory(box('never'))).toEqual({ cpu: [], mem: [] });
  });

  it('a server’s own history wins, and an app row sums its parts by the newest points', () => {
    const app = {
      __app: true,
      parts: [
        { id: 'p1', cpu_history: [1, 2, 3], mem_history: [10, 20, 30] },
        { id: 'p2', cpu_history: [5], ram_history: [7] },
        { id: 'p3', cpu_history: [1, 1] },
      ],
    };
    expect(loadHistory(app)).toEqual({ cpu: [1, 3, 9], mem: [10, 20, 37] });
    expect(sparkPoints([0, 5, Number.NaN, 10], 20, 12)).toBe('0,11 10,6 20,1');
    expect(sparkPoints(null)).toBe('');
  });
});

describe('update jobs', () => {
  it('every line in words, an unknown status as not updated, the server words first', () => {
    expect(updateLineText({ app: 'a', status: 'waiting' })).toBe('a: waiting');
    expect(updateLineText({ app: 'a', status: 'skipped', reason: 'pinned' })).toBe('a: skipped (pinned)');
    expect(updateLineText({ app: 'a', status: 'weird' })).toBe('a: not updated ()');
    expect(updateLineText(null)).toBe(': not updated ()');
    expect(updateLineText({ app: 'a', status: 'updated', text_key: 'no.such.key' })).toBe('a: updated');
    expect(updateJobSaid(null)).toEqual(['0 updated, 0 put back, 0 not updated, 0 skipped.', 'success', []]);
  });

  it('keeps following through a report it could not read, and gives up after its tries', async () => {
    const get = vi
      .spyOn(api, 'get')
      .mockRejectedValueOnce(new Error('502'))
      .mockResolvedValueOnce({ finished: false, apps: [] })
      .mockRejectedValueOnce(new Error('502'))
      .mockResolvedValue({ finished: false, apps: [{ app: 'a', status: 'waiting' }] });
    const progress = vi.fn();
    const wait = vi.fn(() => Promise.resolve());
    const last = await followUpdateJob('j 1', { wait, progress, tries: 4 });
    expect(get).toHaveBeenCalledWith('/api/docker/updates/jobs/j%201');
    expect(progress).toHaveBeenCalledTimes(3); // not for the first report it could not read
    expect(wait).toHaveBeenCalledTimes(4);
    expect(last.apps[0].status).toBe('waiting');
    get.mockReset().mockRejectedValue(new Error('down'));
    expect(await followUpdateJob('j', { wait, tries: 2 })).toBeNull();
  });

  it('waits two seconds between reads by itself', async () => {
    vi.useFakeTimers();
    vi.spyOn(api, 'get').mockResolvedValueOnce({ finished: false }).mockResolvedValueOnce({ finished: true, apps: [] });
    const end = followUpdateJob('j');
    await vi.advanceTimersByTimeAsync(2000);
    expect((await end).finished).toBe(true);
  });

  it('a put-back update without a log, and with only the error’s message', () => {
    expect(rolledBackSaid(new Error('it did not start'), 'web')).toBe(
      'web was put back on the version it ran before: it did not start'
    );
    expect(rolledBackSaid(null, 'web')).toBe('web was put back on the version it ran before: ');
  });
});
