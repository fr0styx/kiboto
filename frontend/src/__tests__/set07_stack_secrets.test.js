/** SET-07 (S21): the stack editor hides secrets, says so, and has "Show secrets". */
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showDangerConfirm: vi.fn(),
  showPromptToast: vi.fn(),
}));

const { api } = await import('../api.js');
// "Show secrets" posts an administrator's password (owner 14 Dec); the elevation dialog is the
// password check's own and is tested with it: here the server answers as if it was given
let post;
const toast = await import('../toast.js');
const { initStackModal, openStackModal, toggleStackSecrets, _resetStackModalForTesting } =
  await import('../components/stack-modal.js');

const MASKED = {
  compose_yaml: 'services:\n  app:\n    environment:\n      - DB_PASSWORD=••••••••',
  env_content: 'TOKEN=••••••••',
  has_real_file: true,
  containers: [],
  secrets_shown: false,
};
const SHOWN = {
  compose_yaml: 'services:\n  app:\n    environment:\n      - DB_PASSWORD=hunter2',
  env_content: 'TOKEN=abc',
  has_real_file: true,
  containers: [],
  secrets_shown: true,
};
const byId = (id) => document.getElementById(id);

describe('secrets in the stack editor (SET-07)', () => {
  let get;
  beforeEach(async () => {
    vi.restoreAllMocks();
    vi.clearAllMocks();
    document.body.innerHTML = '';
    get = vi.spyOn(api, 'get').mockResolvedValue(MASKED);
    post = vi.spyOn(api, 'post').mockResolvedValue(SHOWN);
    _resetStackModalForTesting();
    initStackModal();
    await openStackModal('authentik');
  });

  it('opens with secrets hidden and says how to edit them', () => {
    expect(get).toHaveBeenCalledWith('/api/docker/stacks/authentik');
    expect(byId('stack-compose-editor').value).toContain('••••••••');
    expect(byId('stack-modal-msg').textContent).toContain('Passwords and keys are hidden');
    expect(byId('stack-secrets-btn').textContent).toBe('Show secrets');
    expect(byId('stack-secrets-btn').getAttribute('aria-pressed')).toBe('false');
  });

  it('"Show secrets" loads the real values, and "Hide secrets" hides them again', async () => {
    await toggleStackSecrets();
    expect(post).toHaveBeenCalledWith('/api/docker/stacks/authentik/shown', {});
    // a GET never shows them any more
    expect(get.mock.calls.map((c) => c[0]).some((u) => u.includes('unmask'))).toBe(false);
    expect(byId('stack-compose-editor').value).toContain('DB_PASSWORD=hunter2');
    expect(byId('stack-env-editor').value).toBe('TOKEN=abc');
    expect(byId('stack-secrets-btn').textContent).toBe('Hide secrets');
    expect(byId('stack-modal-msg').textContent).not.toContain('are hidden');
    post.mockClear();
    await toggleStackSecrets();
    expect(post).not.toHaveBeenCalled();
    expect(byId('stack-compose-editor').value).toContain('••••••••');
  });

  it('does not throw away what was typed', async () => {
    byId('stack-compose-editor').value += '\n# a note';
    get.mockClear();
    await toggleStackSecrets();
    expect(get).not.toHaveBeenCalled();
    expect(toast.showToast).toHaveBeenCalledWith(
      'Save or undo your changes first: showing or hiding secrets loads the file again.',
      'warn'
    );
    expect(byId('stack-compose-editor').value).toContain('# a note');
  });

  it('says so when the account may not see them', async () => {
    post.mockRejectedValueOnce(Object.assign(new Error('Forbidden'), { status: 403 }));
    await toggleStackSecrets();
    expect(toast.showToast).toHaveBeenCalledWith('Only people who manage apps can see this value.', 'warning');
    expect(byId('stack-secrets-btn').textContent).toBe('Show secrets');
    expect(byId('stack-compose-editor').value).toContain('••••••••');
  });
});
