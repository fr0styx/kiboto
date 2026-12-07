// A copy whose mark was empty or unreadable (a power cut while it was written) is listed as of a kind
// not known: never as a copy kept before package updates.
import { describe, it, expect, vi } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), delete: vi.fn() } }));
vi.mock('../toast.js', () => ({ showDangerConfirm: vi.fn(), showToast: vi.fn() }));

const dlg = await import('../components/management/boot-envs-dialog.js');

const env = (kind) => ({
  root_fs: 'btrfs',
  supports_boot_envs: true,
  menu_entries: true,
  snapshots: [{ name: '@kiboto-pre-rollback-1', kind, made_at: 1 }],
});

describe('a copy of a kind not known', () => {
  it('says so', () => {
    document.body.innerHTML = String(dlg.renderBootEnvironmentsBox(env('unknown')));
    const title = document.querySelector('.hbe-copy strong')?.textContent || '';
    expect(title).toBe('A copy of the system, of a kind not known');
    expect(title).not.toContain('package');
  });

  it('a copy before package updates is still one', () => {
    document.body.innerHTML = String(dlg.renderBootEnvironmentsBox(env('apt')));
    expect(document.querySelector('.hbe-copy strong')?.textContent).toBe('Before package updates');
  });
});

describe('a copy of a date not known', () => {
  it('says so instead of a blank or 1970', () => {
    const page = { ...env('unknown'), snapshots: [{ name: '@kiboto-pre-x-1', kind: 'unknown', made_at: 0 }] };
    document.body.innerHTML = String(dlg.renderBootEnvironmentsBox(page));
    expect(document.querySelector('.hbe-copy p')?.textContent).toContain('date not known');
    expect(document.querySelector('.hbe-copy p')?.textContent).not.toContain('1970');
  });
});
