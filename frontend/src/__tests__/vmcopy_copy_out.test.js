/** vmcopy: "Copy files out…" of a running machine, driven as a person would: the guest tools' state,
 *  the path, the NAS folder from the folder picker, then the copy's job to its end. */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { api } from '../api.js';
import { showToast } from '../toast.js';
import { examplePath, openCopyOutDialog, stateWords, whyNotYet } from '../components/vm/copy-out.js';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
  auth: { hasToken: vi.fn().mockReturnValue(true), getToken: vi.fn(() => 'x') },
}));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showDangerConfirm: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
}));

const READY = { ready: true, reason: '', system: 'unix', folders: true, max_bytes: 4 * 1024 ** 3 };
const VM = { id: 'v1', name: 'Den' };

/** api.get answering the machine's state and then the Jobs centre with the job's end. */
function answers(state, job = { id: 'job:1', status: 'done', percent: 100 }) {
  api.get.mockImplementation((url) => {
    if (url === '/api/vms/v1/copy-out') return state instanceof Error ? Promise.reject(state) : Promise.resolve(state);
    if (url === '/api/jobs') return Promise.resolve({ active: [], history: [job] });
    return Promise.reject(new Error(`unexpected ${url}`));
  });
}

const until = (fn) => vi.waitFor(() => expect(fn()).toBeTruthy());
const go = (m) => /** @type {HTMLButtonElement} */ (m.querySelector('[data-x="go"]'));

function typePath(m, value) {
  const input = /** @type {HTMLInputElement} */ (m.querySelector('#vmcp-path'));
  input.value = value;
  input.dispatchEvent(new Event('input'));
}

describe('the words of the copy dialog', () => {
  it('says what to do while the machine is off or has no guest tools, and what it copies', () => {
    expect(stateWords(null)).toBe('Checking the guest tools…');
    expect(stateWords({ ready: false, reason: 'off', system: 'unix', folders: false })).toBe(
      'Start the machine and install its guest tools to copy files out.'
    );
    expect(stateWords({ ready: false, reason: 'no_agent', system: 'unix', folders: false })).toContain(
      'The Overview shows how.'
    );
    expect(stateWords({ ready: false, reason: 'no_file_access', system: 'unix', folders: false })).toContain(
      'Turn on their file commands'
    );
    expect(stateWords(READY)).toContain('a whole folder');
    expect(stateWords({ ...READY, folders: false })).toContain('one file at a time');
    expect(examplePath({ ...READY, system: 'windows' })).toBe('C:\\Users\\sam\\Documents\\report.pdf');
    expect(examplePath(READY)).toBe('/home/sam/Documents');
  });

  it('keeps Copy off until the tools can copy, a path is typed and a folder chosen', () => {
    expect(whyNotYet(null)).toBe('Checking the guest tools…');
    expect(whyNotYet({ ...READY, ready: false, reason: 'off' }, '/a', '/mnt/x')).toContain('Start the machine');
    expect(whyNotYet(READY, '  ', '/mnt/x')).toBe('Type the path inside the machine first.');
    expect(whyNotYet(READY, '/a', '')).toBe('Choose the folder to copy into first.');
    expect(whyNotYet(READY, '/a', '/mnt/x')).toBe('');
  });
});

describe('the copy dialog', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
  });

  it('copies a path into the folder picked on the NAS and follows the job to its end', async () => {
    answers(READY);
    api.post.mockResolvedValue({ job_id: 'job:1', name: 'Documents' });
    const browse = vi.fn((start, picked) => picked('/mnt/user/Den'));
    const m = openCopyOutDialog(VM, browse);
    expect(m.querySelector('.smart-modal-title').textContent).toContain('Copy files out of Den');
    expect(go(m).disabled).toBe(true);
    await until(() => m.querySelector('[data-x="state"]').textContent.includes('a whole folder'));
    expect(go(m).title).toBe('Type the path inside the machine first.');
    expect(m.querySelector('#vmcp-path').placeholder).toBe('/home/sam/Documents');
    typePath(m, ' /home/sam/Documents ');
    expect(go(m).title).toBe('Choose the folder to copy into first.');
    m.querySelector('[data-x="pick"]').click();
    expect(browse).toHaveBeenCalledWith('', expect.any(Function));
    expect(m.querySelector('#vmcp-dest').value).toBe('/mnt/user/Den');
    expect(go(m).disabled).toBe(false);
    go(m).click();
    await until(() => showToast.mock.calls.length);
    expect(api.post).toHaveBeenCalledWith('/api/vms/v1/copy-out', {
      path: '/home/sam/Documents',
      destination_dir: '/mnt/user/Den',
    });
    expect(showToast).toHaveBeenCalledWith('Documents was copied into Den.', 'success');
    expect(m.isConnected).toBe(false);
  });

  it('says why a running machine without guest tools cannot copy, and keeps Copy off', async () => {
    answers(new Error('no answer'));
    const m = openCopyOutDialog(VM, vi.fn());
    await until(() => m.querySelector('[data-x="state"]').textContent.includes('The Overview shows how.'));
    typePath(m, '/a');
    expect(go(m).disabled).toBe(true);
    go(m).click();
    expect(api.post).not.toHaveBeenCalled();
    expect(m.querySelector('#vmcp-path-hint').textContent).toBe(
      'The full path of one file, for example /home/sam/Documents/report.pdf.'
    );
  });

  it('a Windows machine copies one file, given in its own form', async () => {
    answers({ ...READY, system: 'windows', folders: false });
    const m = openCopyOutDialog(VM, vi.fn());
    await until(() => m.querySelector('[data-x="state"]').textContent.includes('one file at a time'));
    expect(m.querySelector('#vmcp-path').placeholder).toBe('C:\\Users\\sam\\Documents\\report.pdf');
    expect(m.querySelector('#vmcp-path-hint').textContent).toContain('C:\\Users\\sam\\Documents\\report.pdf');
  });

  it('shows the server’s refusal and the job’s failure in words', async () => {
    answers(READY, {
      id: 'job:2',
      status: 'error',
      error: 'There is not enough free space in that folder for this copy.',
    });
    const refusal = Object.assign(new Error('There is nothing at /x in the machine.'), {
      status: 404,
      body: { text_key: 'vmcp.e_missing', params: { path: '/x' }, detail: 'There is nothing at /x in the machine.' },
    });
    api.post.mockRejectedValueOnce(refusal).mockResolvedValueOnce({ job_id: 'job:2', name: 'x' });
    const m = openCopyOutDialog(VM, (start, picked) => picked('/mnt/user/Den'));
    await until(() => m.querySelector('[data-x="state"]').textContent.includes('a whole folder'));
    typePath(m, '/x');
    m.querySelector('#vmcp-dest').click();
    go(m).click();
    await until(() => showToast.mock.calls.length === 1);
    expect(showToast.mock.calls[0]).toEqual([
      'The copy did not finish: There is nothing at /x in the machine.',
      'error',
    ]);
    await until(() => !go(m).disabled);
    go(m).click();
    await until(() => showToast.mock.calls.length === 2);
    expect(showToast.mock.calls[1][0]).toContain('not enough free space');
    expect(m.isConnected).toBe(true);
    m.querySelector('[data-x="cancel"]').click();
    expect(m.isConnected).toBe(false);
  });
});
