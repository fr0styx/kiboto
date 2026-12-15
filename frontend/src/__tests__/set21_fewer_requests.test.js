import { describe, it, expect, vi, beforeEach } from 'vitest';
import { api } from '../api.js';

const bk = await import('../components/management/backup.js');
// the parts the pane imports when their pages open: loaded here, so its lazy imports come from the cache
// and none is still loading when this file's worker closes (an unhandled rejection under load)
await import('../components/two-way-sync.js');
await import('../components/management/protection.js');
// Backup's pages are parts of its pane (setcv-e): the one open shows, the rest are hidden
const PAGE = `<div id="mgmt-pane-backups">
  <div class="set-part" id="bkp-safe"><div id="protection-jobs-mount"></div></div>
  <div class="set-part" id="bkp-restore" hidden><div id="app-backups-mount"></div></div>
  <div class="set-part" id="bkp-copies" hidden><div id="offsite-backup-mount"></div><div id="two-way-sync-mount"></div></div>
  <div class="set-part" id="bkp-versions" hidden><div id="snapshot-schedules-mount"></div>
    <details class="bk-all-versions"><summary>All</summary><div id="system-snapshots-mount"></div></details></div>
  <div class="set-part" id="bkp-settings" hidden><div id="backup-jobs-mount"></div></div></div>`;
const asked = (get) => get.mock.calls.map((c) => String(c[0]));

describe('Backup asks for less when it opens (SET-21, B13)', () => {
  let get;
  beforeEach(() => {
    vi.restoreAllMocks();
    get = vi.spyOn(api, 'get').mockResolvedValue({ jobs: [], snapshots: [], repos: [], schedules: [], backups: [] });
    document.body.innerHTML = PAGE;
  });

  it('the folded parts and the other pages are not read until they are opened', async () => {
    bk.loadBackupPane(document);
    await new Promise((r) => setTimeout(r, 20));
    expect(asked(get)).not.toContain('/api/backup/snapshots');
    expect(asked(get)).not.toContain('/api/backup/schedule');
    expect(asked(get).some((u) => u.includes('app-backups') || u.includes('/apps/backups'))).toBe(false);
    const versions = /** @type {HTMLElement} */ (document.getElementById('bkp-versions'));
    versions.hidden = false; // its page opens: the fold is still closed
    await new Promise((r) => setTimeout(r, 20));
    expect(asked(get)).not.toContain('/api/backup/snapshots');
    const all = /** @type {HTMLDetailsElement} */ (document.querySelector('details.bk-all-versions'));
    all.open = true;
    all.dispatchEvent(new Event('toggle'));
    await vi.waitFor(() => expect(asked(get)).toContain('/api/backup/snapshots'));
    /** @type {HTMLElement} */ (document.getElementById('bkp-settings')).hidden = false; // Kiboto's own settings
    await vi.waitFor(() => expect(asked(get)).toContain('/api/backup/schedule'));
  });

  it('a hidden page loads once, when it is shown, however often the pane opens', async () => {
    const load = vi.fn();
    const y = document.getElementById('app-backups-mount');
    expect(bk.whenOpen(y, load)).toBe(false);
    expect(bk.whenOpen(y, load)).toBe(false); // the pane opened again: still one wait
    const part = /** @type {HTMLElement} */ (document.getElementById('bkp-restore'));
    part.hidden = false;
    await vi.waitFor(() => expect(load).toHaveBeenCalledTimes(1));
    part.hidden = true;
    part.hidden = false;
    await new Promise((r) => setTimeout(r, 10));
    expect(load).toHaveBeenCalledTimes(1);
  });

  it('whenOpen runs at once without a fold, and binds a fold once', () => {
    const load = vi.fn();
    document.body.innerHTML = '<div id="x"></div><details id="d"><div id="y"></div></details>';
    expect(bk.whenOpen(document.getElementById('x'), load)).toBe(true);
    expect(bk.whenOpen(document.getElementById('y'), load)).toBe(false);
    expect(bk.whenOpen(document.getElementById('y'), load)).toBe(false);
    const d = /** @type {HTMLDetailsElement} */ (document.getElementById('d'));
    d.open = true;
    d.dispatchEvent(new Event('toggle'));
    expect(load).toHaveBeenCalledTimes(2);
  });
});
