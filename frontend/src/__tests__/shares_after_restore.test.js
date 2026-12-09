/** After settings came back on Kiboto OS: the shared folders from other computers open again at each
 *  person's first sign-in, and the sign-in and the Shared folders page say so (VM trial A, 8 Dec). */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { showToast } from '../toast.js';
import { meText, pageText, showOnPage, sayAtSignIn } from '../components/shares-after-restore.js';

vi.mock('../toast.js', () => ({ showToast: vi.fn() }));

describe('shared folders after a restore', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '<div id="page"><div id="mount"></div></div>';
  });

  it('tells each person their own step', () => {
    expect(meText('own_password')).toContain('Make a new shared folders password in My account');
    expect(meText('sign_in')).toContain('Sign in on the web once more');
    expect(meText('')).toBe('');
  });

  it('names who waits on the Shared folders page, and takes the line away once nobody does', () => {
    const mount = /** @type {HTMLElement} */ (document.getElementById('mount'));
    const status = { after_restore_waiting: ['den', 'sam'], after_restore_me: 'sign_in' };
    expect(pageText(status)).toContain('once they sign in on the web: den, sam.');
    expect(showOnPage(mount, status)).toBe(true);
    const line = /** @type {HTMLElement} */ (document.getElementById('shares-after-restore'));
    expect(line.nextElementSibling).toBe(mount);
    expect(line.getAttribute('role')).toBe('status');
    expect(line.textContent).toContain('Sign in on the web once more');
    showOnPage(mount, { after_restore_waiting: ['den'] });
    expect(document.querySelectorAll('#shares-after-restore')).toHaveLength(1);
    expect(document.getElementById('shares-after-restore')?.textContent).not.toContain('sam');
    expect(showOnPage(mount, {})).toBe(false);
    expect(document.getElementById('shares-after-restore')).toBeNull();
    expect(pageText(null)).toBe('');
  });

  it('says at sign-in that the shares are back, or what is still to do', () => {
    expect(sayAtSignIn('back')).toBe(true);
    expect(showToast).toHaveBeenLastCalledWith(
      'Your shared folders open from other computers again with this password.',
      'success'
    );
    expect(sayAtSignIn('own_password')).toBe(true);
    expect(showToast.mock.calls.at(-1)?.[1]).toBe('info');
    expect(sayAtSignIn('')).toBe(false);
    expect(showToast).toHaveBeenCalledTimes(2);
  });
});
