// Copies of the system and people's private folders: a copy says private folders are not part of it,
// and "Make permanent" says which folders move into the copy at the restart and which stay.
import { describe, it, expect, vi } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), delete: vi.fn() } }));
vi.mock('../toast.js', () => ({ showDangerConfirm: vi.fn(), showToast: vi.fn() }));

const dlg = await import('../components/management/boot-envs-dialog.js');

describe('private folders and copies of the system', () => {
  it('a copy that left private folders out says so', () => {
    const env = {
      root_fs: 'btrfs',
      supports_boot_envs: true,
      menu_entries: true,
      snapshots: [
        {
          name: '@kiboto-pre-a-1',
          kind: 'apt',
          made_at: 1,
          nested: [{ path: '/mnt/storage/homes/sam', person: 'sam' }],
        },
        { name: '@kiboto-pre-b-2', kind: 'apt', made_at: 2 },
      ],
    };
    document.body.innerHTML = String(dlg.renderBootEnvironmentsBox(env));
    const notes = document.querySelectorAll('[data-hbe-nested]');
    expect(notes.length).toBe(1);
    expect(notes[0].textContent).toContain('Private folders are not part of this copy');
  });

  it('the confirmation names the folders that move and stay', () => {
    const body = dlg.promoteConfirmHtml({
      accounts: { added: [], removed: [], role: [], password: [] },
      keys: [],
      folders: {
        move: [
          { path: '/mnt/storage/homes/sam', person: 'sam' },
          { path: '/var/lib/machines', person: '' },
        ],
        stay: [{ path: '/mnt/storage/homes/ann', person: 'ann', why: 'not_empty' }],
      },
    });
    expect(body).toContain('move into it at the restart: sam, /var/lib/machines');
    expect(body).toContain('stay where they are, in a copy: ann');
    const none = dlg.promoteConfirmHtml({ accounts: null, folders: { move: [], stay: [] } });
    expect(none).not.toContain('Private folders');
    expect(dlg.folderNames(null)).toBe('');
  });
});
