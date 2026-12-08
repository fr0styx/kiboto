import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn() }));
vi.mock('../api.js', () => ({ api: { post: vi.fn(), delete: vi.fn() } }));

import { transferCenter, taskStatus } from '../components/transfer-center.js';
import { showToast, showConfirmToast } from '../toast.js';
import { api } from '../api.js';

const stopped = {
  id: 't1',
  status: 'interrupted',
  action: 'copy',
  sources: ['/mnt/user/a'],
  destination: '/mnt/user/b',
  created_at: 1,
  can_undo: true,
};

// the buttons as the ⇅ panel draws them (jobs-centre.js jobRowHtml), answered by the transfers
let host = document.createElement('div');
const draw = () => {
  host.innerHTML = [...transferCenter.tasks.values()]
    .flatMap((tk) =>
      transferCenter.actsOf(tk).map(([act, label]) => `<button data-act="${act}" data-id="${tk.id}">${label}</button>`)
    )
    .join('');
};

describe('B12b (REL-25): a transfer stopped by a restart', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    transferCenter.tasks.clear();
    transferCenter.watch.clear();
    document.body.innerHTML = '';
    host = document.createElement('div');
    host.addEventListener('click', (e) => transferCenter.onAction(e));
    document.body.append(host);
  });

  const click = (act) => /** @type {HTMLElement} */ (host.querySelector(`[data-act='${act}']`)).click();

  it('says so and offers resume, undo and dismiss', () => {
    expect(taskStatus(stopped)).toBe('Stopped by a restart');
    transferCenter.update(stopped);
    draw();
    for (const act of ['resume', 'undo', 'dismiss']) expect(host.querySelector(`[data-act='${act}']`)).not.toBeNull();
    transferCenter.update({ ...stopped, can_undo: false });
    draw();
    expect(host.querySelector('[data-act="undo"]')).toBeNull();
  });

  it('resume follows the rerun in place of the stopped transfer', async () => {
    api.post.mockResolvedValue({
      status: 'ok',
      task: { id: 't2', status: 'running', action: 'copy', sources: ['/mnt/user/a'], destination: '/mnt/user/b' },
    });
    transferCenter.update(stopped);
    draw();
    click('resume');
    await vi.waitFor(() => expect(transferCenter.tasks.has('t2')).toBe(true));
    expect(api.post).toHaveBeenCalledWith('/api/fs/transfers/t1/resume', {});
    expect(transferCenter.tasks.has('t1')).toBe(false);
  });

  it('undo asks first and says what it kept', async () => {
    api.post.mockResolvedValue({ status: 'ok', binned: 0, kept: ['album'], tasks: [] });
    transferCenter.update(stopped);
    draw();
    click('undo');
    expect(api.post).not.toHaveBeenCalled();
    const [, onOk] = showConfirmToast.mock.calls[0];
    await onOk();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith(expect.stringContaining('album'), 'info'));
    expect(transferCenter.tasks.has('t1')).toBe(false);
  });

  it('a failed dismiss says why', async () => {
    api.post.mockRejectedValue(new Error('gone'));
    transferCenter.update(stopped);
    draw();
    click('dismiss');
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith(expect.stringContaining('gone'), 'error'));
  });
});
