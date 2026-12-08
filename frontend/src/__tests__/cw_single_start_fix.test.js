// A refused Start of one app from the Apps list (the Docker details view) offers its fix in the
// message, as the app rows and the details window do: "Make the folder" for a folder that is gone,
// "Change the port" for a taken port. Any other refusal is a plain error message.
import { describe, it, expect, vi, beforeEach } from 'vitest';

let refusal = null;
vi.mock('../api.js', () => ({
  api: {
    get: async () => [],
    post: async () => {
      if (refusal) throw refusal;
      return {};
    },
    delete: async () => ({}),
  },
}));
const toasts = [];
const actionToasts = [];
vi.mock('../toast.js', async (importOriginal) => ({
  ...(await importOriginal()),
  showToast: (msg, kind) => toasts.push([msg, kind]),
  showActionToast: (msg, label, onAction) => actionToasts.push([msg, label, onAction]),
}));
const made = [];
vi.mock('../components/app-why-stopped.js', async (importOriginal) => ({
  ...(await importOriginal()),
  makeMissingFolder: async (path) => made.push(path) > 0,
}));

const { cwContainerAct } = await import('../components/containers-manager.js');

const FOLDER = {
  kind: 'folder_missing',
  path: '/mnt/storage/p/appdata/web/data',
  text: 'bind source path does not exist',
};
const refused = (why) => Object.assign(new Error('refused'), { body: why ? { why } : {} });

beforeEach(() => {
  toasts.length = 0;
  actionToasts.length = 0;
  made.length = 0;
  refusal = null;
});

describe('Start of one app refused', () => {
  it('a missing folder offers to make it, for this app', async () => {
    refusal = refused(FOLDER);
    const btn = document.createElement('button');
    await cwContainerAct('start', 'c73e8561f1fe', 'web', btn);
    expect(toasts.filter(([, kind]) => kind === 'error')).toEqual([]);
    expect(actionToasts).toHaveLength(1);
    const [said, label, onAction] = actionToasts[0];
    expect(said).toContain('/mnt/storage/p/appdata/web/data');
    expect(label).toBe('Make the folder');
    await onAction();
    await vi.waitFor(() => expect(made).toEqual([FOLDER.path]));
    expect(btn.disabled).toBe(false);
  });

  it('any other refusal is a plain error message', async () => {
    refusal = refused(null);
    await cwContainerAct('start', 'c73e8561f1fe', 'web');
    expect(actionToasts).toEqual([]);
    expect(toasts.at(-1)[1]).toBe('error');
  });
});
