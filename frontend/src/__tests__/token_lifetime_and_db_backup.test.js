// Every token ends when unused (at most a year; in use it renews itself), and a single app's database
// upgrade offers a backup before it goes ahead.
import { describe, it, expect, vi, afterEach } from 'vitest';
import { tokenRowHtml, tokenEndsSaid } from '../components/settings.js';
import { updateImageAsking } from '../components/containers-manager.js';
import { api } from '../api.js';
import { showBottomSheet } from '../toast.js';

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
}));

afterEach(() => vi.restoreAllMocks());

describe('token lifetimes', () => {
  it('says when a token ends unless used, and that it renews itself while in use', () => {
    expect(tokenEndsSaid({ expires_at: 1767225600 })).toMatch(/^Ends .+ unless used; renews itself while in use$/);
    expect(tokenRowHtml({ id: 'a', name: 'HA', masked_token: 'zat_x', expires_at: 1767225600 })).toContain(
      'data-token-ends'
    );
    expect(tokenRowHtml({ id: 'b', name: 'Old', masked_token: 'zat_x' })).not.toContain('data-token-ends');
  });
});

describe('a single app moving its database to another major version', () => {
  const waiting = () =>
    Object.assign(new Error('waits'), {
      error: 'database_upgrade_waiting',
      body: { databases: [{ name: 'db', from: 'mongo:7', to: 'mongo:8' }] },
    });

  it('offers a backup first, then updates with the confirmation', async () => {
    const post = vi
      .spyOn(api, 'post')
      .mockRejectedValueOnce(waiting())
      .mockResolvedValueOnce({ backup: { filename: 'db.tar.gz' } })
      .mockResolvedValueOnce({ status: 'success' });
    const done = updateImageAsking('c1', 'db', {});
    await vi.waitFor(() => expect(showBottomSheet).toHaveBeenCalled());
    const sheet = showBottomSheet.mock.calls.at(-1)[0];
    expect(sheet.items.map((i) => i.label)).toEqual(['Back up first, then update', 'Update without a backup']);
    sheet.items[0].onClick();
    expect(await done).toEqual({ status: 'success' });
    expect(post.mock.calls.map((c) => [c[0], c[1]])).toEqual([
      ['/api/docker/containers/c1/update-image', {}],
      ['/api/docker/containers/c1/backup', undefined],
      ['/api/docker/containers/c1/update-image', { confirm_database_upgrade: true }],
    ]);
  });

  it('cancelled, it stops as a cancel the page knows', async () => {
    vi.spyOn(api, 'post').mockRejectedValueOnce(waiting());
    const done = updateImageAsking('c1', 'db', { current_password: 'x' });
    await vi.waitFor(() => expect(showBottomSheet).toHaveBeenCalled());
    showBottomSheet.mock.calls.at(-1)[0].onCancel();
    await expect(done).rejects.toMatchObject({ body: { error: 'cancelled' } });
  });
});
