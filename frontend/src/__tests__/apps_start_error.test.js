// P1-2: "Why it stopped" names a refused start's cause (a taken port and the app that holds it, a
// folder that is not there) with the fix beside it, and a refused Start says the same in its message.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api } from '../api.js';
import { showToast } from '../toast.js';
import { whyFacts, whyStoppedHtml, renderWhyStopped } from '../components/app-why-stopped.js';
import { startErrorWords, actionError } from '../components/app-condition.js';

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
  showDangerConfirm: vi.fn(),
}));

const PORT = { kind: 'port_in_use', port: 8080, proto: 'tcp', holder: 'media', text: 'listen tcp4 0.0.0.0:8080' };
const FREE = { ...PORT, holder: '' };
const FOLDER = { kind: 'folder_missing', path: '/mnt/disk3/media', text: 'bind source path does not exist' };
const OTHER = { kind: 'other', text: 'OCI runtime create failed: exec: "/init": permission denied' };
const box = (kind, startError, state = 'created') => ({
  id: 'web-id',
  name: 'web',
  state,
  condition: { kind, params: {}, exit_code: 128, dismissed: false, start_error: startError },
});
const render = (f) => {
  const div = document.createElement('div');
  div.innerHTML = whyStoppedHtml(f);
  return div;
};

beforeEach(() => {
  vi.clearAllMocks();
  document.body.innerHTML = '';
});
afterEach(() => vi.restoreAllMocks());

describe('the cause in words', () => {
  it('a taken port names its holder, or another program', () => {
    expect(startErrorWords(PORT)).toEqual({
      lead: 'Port 8080 is already used by media.',
      fix: 'Give this app another port, or stop media first.',
    });
    expect(startErrorWords(FREE)).toEqual({
      lead: 'Port 8080 is already used by another program on this machine.',
      fix: 'Give this app another port, or stop the program that uses it.',
    });
    expect(startErrorWords(FOLDER)?.lead).toBe('The folder /mnt/disk3/media it uses is not there.');
    expect(startErrorWords(OTHER)).toBeNull();
    expect(startErrorWords(null)).toBeNull();
  });

  it('a refused Start says the cause; any other error keeps its message', () => {
    expect(actionError({ message: 'raw', body: { why: FREE } })).toBe(
      'Port 8080 is already used by another program on this machine. Give this app another port, or stop the program that uses it.'
    );
    expect(actionError({ message: 'raw', body: { why: OTHER } })).toBe('raw');
    expect(actionError(new Error('plain'))).toBe('plain');
    expect(actionError(null)).toBe('');
  });
});

describe('the block', () => {
  it('an app that never started because of a taken port says why, with Change the port', () => {
    const f = whyFacts(box('never_started', PORT));
    expect(f?.title).toBe('Why it did not start');
    expect(f?.look).toBe('crit');
    const div = render(f);
    expect(div.querySelector('.ci-why-lead')?.textContent).toBe('Port 8080 is already used by media.');
    expect(div.querySelector('[data-why-fix="port_in_use"]')?.textContent).toContain('stop media first');
    expect(div.querySelector('[data-why="ports"]')?.textContent).toBe('Change the port');
    expect(div.querySelector('[data-why="mkdir"]')).toBeNull();
  });

  it('a missing folder offers to make it or pick another', () => {
    const div = render(whyFacts(box('crashed', FOLDER, 'exited')));
    expect(div.querySelector('[data-why="mkdir"]')?.textContent).toBe('Make the folder');
    expect(div.querySelector('[data-why="folders"]')?.textContent).toBe('Pick another folder');
  });

  it('another start error shows what Docker said; a plain new app still shows nothing', () => {
    const f = whyFacts(box('never_started', OTHER));
    expect(Object.fromEntries(f?.facts || [])['Docker said']).toBe(OTHER.text);
    expect(f?.fix).toBeNull();
    expect(whyFacts(box('never_started', null))).toBeNull();
  });

  it('its buttons open the ports or the edit tab, and make the folder', async () => {
    const el = document.createElement('div');
    const ctx = { showLog: vi.fn(), reload: vi.fn(), showTab: vi.fn() };
    renderWhyStopped(el, box('never_started', PORT), ctx);
    /** @type {HTMLElement} */ (el.querySelector('[data-why="ports"]')).click();
    expect(ctx.showTab).toHaveBeenCalledWith('ports');
    const post = vi.spyOn(api, 'post').mockResolvedValue({ status: 'ok' });
    renderWhyStopped(el, box('never_started', FOLDER), ctx);
    /** @type {HTMLElement} */ (el.querySelector('[data-why="folders"]')).click();
    expect(ctx.showTab).toHaveBeenLastCalledWith('edit');
    /** @type {HTMLElement} */ (el.querySelector('[data-why="mkdir"]')).click();
    await vi.waitFor(() => expect(ctx.reload).toHaveBeenCalledTimes(1));
    expect(post).toHaveBeenCalledWith('/api/mkdir', { path: '/mnt/disk3/media' });
    expect(showToast).toHaveBeenLastCalledWith(
      'The folder /mnt/disk3/media is there now. Start the app again.',
      'success'
    );
    // the Files rules refuse it: said, and nothing reloads
    post.mockRejectedValueOnce(new Error('Path is outside the allowed folders.'));
    /** @type {HTMLElement} */ (el.querySelector('[data-why="mkdir"]')).click();
    await vi.waitFor(() =>
      expect(showToast).toHaveBeenLastCalledWith(
        'The folder /mnt/disk3/media could not be made: Path is outside the allowed folders.',
        'error'
      )
    );
    expect(ctx.reload).toHaveBeenCalledTimes(1);
  });
});
