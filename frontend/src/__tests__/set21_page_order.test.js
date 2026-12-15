import { describe, it, expect } from 'vitest';
import markup from '../windows/management-window.html?raw';

describe("Backup in the report's order (SET-21 stage 4, six pages since setcv-e)", () => {
  it('safe?, get back, copies outside, earlier versions, phones and computers, then its own settings: six pages (setcv-e)', () => {
    const doc = new DOMParser().parseFromString(markup, 'text/html');
    const pane = /** @type {HTMLElement} */ (doc.getElementById('mgmt-pane-backups'));
    const ids = [
      'backup-verdict',
      'protection-jobs-mount',
      'backup-restore',
      'offsite-backup-mount',
      'backup-fleet-grid',
      'snapshot-schedules-mount',
      'phone-backup-mount',
      'backup-jobs-mount',
    ];
    const at = ids.map((id) => [...pane.querySelectorAll('[id]')].findIndex((e) => e.id === id));
    expect(at.every((n) => n >= 0)).toBe(true);
    expect([...at].sort((a, b) => a - b)).toEqual(at);
    expect(pane.querySelector('details.bk-more')).toBeNull(); // nothing folded under "More" now
    const parts = [...pane.querySelectorAll(':scope > .set-part')].map((p) => p.id);
    expect(parts).toEqual([
      'bkp-safe',
      'bkp-restore',
      'bkp-copies',
      'bkp-versions',
      'bkp-devices',
      'bkp-computers',
      'bkp-settings',
    ]);
    const own = /** @type {HTMLElement} */ (doc.getElementById('bkp-settings'));
    for (const id of [
      'backup-jobs-mount',
      'btn-backup-download',
      'backup-upload-input',
      'restore-staged-card',
      'pool-copy-card',
    ])
      expect(own.querySelector(`#${id}`)).not.toBeNull();
    expect(pane.querySelector('[data-i18n="mgmt.backups_title"]')).toBeNull();
    for (const id of ['btn-refresh-backup-jobs', 'btn-refresh-snapshots', 'btn-refresh-app-backups'])
      expect(doc.getElementById(id)).toBeNull();
    expect(
      /** @type {HTMLDetailsElement} */ (pane.querySelector('details.bk-all-versions')).querySelector(
        '#system-snapshots-mount'
      )
    ).not.toBeNull();
  });
});
