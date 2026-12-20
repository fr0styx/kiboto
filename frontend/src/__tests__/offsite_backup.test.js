import { describe, it, expect, vi } from 'vitest';
import { api } from '../api.js';
import { reposHtml, formHtml, filesHtml, coverageMessages, openVersions } from '../components/offsite-backup.js';

describe('offsite backup UI (Batch 6)', () => {
  it('explains an unverified recovery point and the next step', () => {
    expect(coverageMessages({ name: 'Family', backup_gaps: ['unverified'] })).toEqual([
      'Kiboto could not verify the files and settings in Family. Run the backup again.',
    ]);
  });

  it('lists legacy exclusions and reports a failed export once with the database name', () => {
    const lines = coverageMessages(
      {
        name: 'USB',
        backup_gaps: ['database'],
        database_exports: [{ name: 'notes-db', ok: false }],
        apps_outside: [{}],
        check_failed: true,
        last_complete_backup: 1786000000,
      },
      { compact: true }
    );
    expect(lines).toHaveLength(4);
    expect(lines.join(' ')).toContain('notes-db');
    expect(lines.join(' ')).toContain('excluded');
    expect(lines.join(' ')).toContain('integrity');
    expect(lines.join(' ')).toContain('without warnings');
  });

  it('explains when the machine recovery copy is missing', () => {
    const lines = coverageMessages({ name: 'Home', backup_gaps: ['recovery_key'] });
    expect(lines.join(' ')).toContain('recovery information');
    expect(lines.join(' ')).toContain('Home');
  });

  it('keeps a read-only visit in browse mode for both files and apps', async () => {
    const get = vi.spyOn(api, 'get');
    const version = { id: 'abc12345', paths: ['/home'], time: '2026-08-01T01:00:00Z' };
    vi.stubGlobal('kibotoUser', { scopes: ['backup:read'] });
    try {
      get
        .mockResolvedValueOnce({ snapshots: [version] })
        .mockResolvedValueOnce({ entries: [{ name: 'photo', path: '/home/photo', size: 50 }] });
      await openVersions('drive');
      const dlg = document.getElementById('offsite-versions');
      dlg.querySelector('[data-ver]').click();
      await vi.waitFor(() => expect(dlg.querySelector('[data-restore]')?.hidden).toBe(true));
      expect(get).toHaveBeenLastCalledWith('/api/offsite/repos/drive/snapshots/abc12345/browse?path=%2Fhome');
      get
        .mockResolvedValueOnce({ snapshots: [version] })
        .mockResolvedValueOnce({ found: true, apps: [{ in_version: true, name: 'gallery' }] });
      await openVersions('drive');
      dlg.querySelector('[data-apps]').click();
      await vi.waitFor(() => expect(dlg.querySelector('[data-aro]')?.hidden).toBe(true));
      expect(dlg.textContent).toContain('gallery');
    } finally {
      document.getElementById('offsite-versions')?.remove();
      vi.unstubAllGlobals();
      get.mockRestore();
    }
  });

  it('lists backups with retention, last run and actions', () => {
    document.body.innerHTML = reposHtml({
      available: true,
      repos: [
        {
          id: 'usb',
          name: 'USB disk',
          location: '/mnt/disks/usb',
          paths: ['/mnt/user/family'],
          keep: { daily: 7, weekly: 4, monthly: 12 },
          last_backup: 0,
          last_check: 0,
          last_result: 'failed: disk full',
        },
      ],
    });
    expect(document.body.textContent).toContain('keeps 7 daily, 4 weekly, 12 monthly');
    expect(document.body.textContent).toContain('failed: disk full');
    expect(document.querySelectorAll('[data-off]').length).toBe(6); // RES-7 adds Bring back everything
  });

  it('says when restic is missing', () => {
    document.body.innerHTML = reposHtml({ available: false, repos: [] });
    expect(document.body.textContent).toContain('no restic');
  });

  it('offers the shares as folders and lists files with restore', () => {
    document.body.innerHTML = formHtml([{ name: 'family', path: '/mnt/user/family' }]);
    expect(document.querySelector('input[name=paths][value="/mnt/user/family"]')).not.toBeNull();
    document.body.innerHTML = filesHtml(
      [{ name: 'taxes.txt', path: '/mnt/user/family/taxes.txt', is_dir: false, size: 10 }],
      '/mnt/user/family'
    );
    expect(document.querySelector('[data-restore="/mnt/user/family/taxes.txt"]')).not.toBeNull();
    expect(document.querySelector('[data-open="/mnt/user"]')).not.toBeNull();
  });
});
