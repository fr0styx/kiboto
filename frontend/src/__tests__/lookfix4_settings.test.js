// lookfix-4: Settings › Shared folders, Backup and Network drawn as their boards (SettingsFolders,
// SettingsBackupSafe/Versions/Computers/Copies, SettingsNetwork): a More menu on folder cards, the bucket
// lock folded away, switches in place of On/Off buttons, one status line per Backup page.
import { describe, it, expect, vi, afterEach } from 'vitest';
import { api } from '../api.js';
import { html } from '../html.js';
import { fetchAndRenderNetworkShares } from '../components/chassis-visualizer.js';
import { jobsHtml } from '../components/management/protection.js';
import { syncPageHead } from '../components/management/settings-nav.js';
import { schedulesHtml } from '../components/snapshot-browser.js';
import { pcBackupHtml } from '../components/pc-backup.js';
import { formHtml, usbCardHtml, usbSettingsHtml } from '../components/offsite-backup.js';
import { homeHtml } from '../components/management/network-home.js';

const share = (name, extra = {}) => ({
  name,
  comment: '',
  security: 'private',
  export_smb: true,
  mountpoint: `/mnt/pool/${name}`,
  used_bytes: 0,
  free_bytes: 2000,
  total_bytes: 3000,
  used_pct: 0,
  ...extra,
});

afterEach(() => {
  document.body.innerHTML = '';
  vi.restoreAllMocks();
  vi.useRealTimers();
});

async function sharesPage(observer = false, manage = true) {
  const container = document.createElement('div');
  document.body.innerHTML = '<span id="mgmt-shares-platform-badge" hidden></span>';
  document.body.appendChild(container);
  vi.spyOn(api, 'get').mockImplementation((url) => {
    if (url === '/api/storage/shares')
      return Promise.resolve({ shares: [share('Family'), share('Media')], is_observer_mode: observer });
    if (url === '/api/samba/status') return Promise.resolve({ running: true });
    if (url === '/api/storage/platform')
      return Promise.resolve({
        platform: 'unraid',
        capabilities: { is_observer_mode: observer, can_manage_shares: manage },
      });
    return Promise.resolve({});
  });
  await fetchAndRenderNetworkShares(container);
  return container;
}

describe('a shared folder card', () => {
  it('keeps Open in Files out front and the rest in its More menu, Delete last', async () => {
    const page = await sharesPage();
    const card = /** @type {HTMLElement} */ (page.querySelector('[data-share="Family"]'));
    const front = [...card.querySelectorAll('.share-card-actions > button')].map((b) => b.className);
    expect(front).toEqual([expect.stringContaining('btn-share-reveal')]);
    const items = [...card.querySelectorAll('.share-more-menu [role="menuitem"]')];
    expect(items.map((b) => b.className.split(' ')[1])).toEqual([
      'btn-share-activity',
      'btn-share-space',
      'btn-share-compress',
      'btn-share-limit',
      'btn-share-delete',
    ]);
    expect(card.querySelector('.share-proto-line')?.textContent?.trim()).toBe(
      'Shared with Windows and Mac (SMB) · not over NFS'
    );
  });

  it('without the right to manage, the menu has Activity only', async () => {
    const page = await sharesPage(false, false);
    const items = page.querySelectorAll('[data-share="Family"] .share-more-menu [role="menuitem"]');
    expect([...items].map((b) => b.textContent)).toEqual(['Activity']);
  });

  it('opens with a click or the arrows, moves with the keys and closes with Escape or a click elsewhere', async () => {
    const page = await sharesPage();
    const btn = /** @type {HTMLElement} */ (page.querySelector('[data-share="Family"] [data-share-more]'));
    const menu = /** @type {HTMLElement} */ (page.querySelector('[data-share="Family"] .share-more-menu'));
    expect(menu.hidden).toBe(true);
    btn.click();
    expect(btn.getAttribute('aria-expanded')).toBe('true');
    expect(menu.hidden).toBe(false);
    expect(btn.closest('.storage-share-card')?.classList.contains('has-menu')).toBe(true);
    const items = /** @type {HTMLElement[]} */ ([...menu.querySelectorAll('[role="menuitem"]')]);
    expect(document.activeElement).toBe(items[0]);
    const key = (k) => document.activeElement?.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true }));
    key('ArrowDown');
    expect(document.activeElement).toBe(items[1]);
    key('ArrowUp');
    key('ArrowUp'); // round to the last
    expect(document.activeElement).toBe(items[items.length - 1]);
    key('Home');
    expect(document.activeElement).toBe(items[0]);
    key('End');
    expect(document.activeElement).toBe(items[items.length - 1]);
    key('Escape');
    expect(menu.hidden).toBe(true);
    expect(document.activeElement).toBe(btn);
    // another card's menu closes the first; a click outside closes all
    btn.click();
    /** @type {HTMLElement} */ (page.querySelector('[data-share="Media"] [data-share-more]')).click();
    expect(menu.hidden).toBe(true);
    document.body.click();
    expect(page.querySelector('.share-more-menu:not([hidden])')).toBeNull();
    // Tab leaves the menu closed; clicking the button again closes it
    btn.click();
    key('Tab');
    expect(menu.hidden).toBe(true);
    btn.click();
    btn.click();
    expect(menu.hidden).toBe(true);
  });

  it('an item closes the menu and does what its button did', async () => {
    const page = await sharesPage();
    const btn = /** @type {HTMLElement} */ (page.querySelector('[data-share="Family"] [data-share-more]'));
    btn.click();
    /** @type {HTMLElement} */ (page.querySelector('[data-share="Family"] .btn-share-limit')).click();
    expect(btn.getAttribute('aria-expanded')).toBe('false');
  });

  it('says who manages the folders only when it is not Kiboto', async () => {
    await sharesPage(false);
    expect(document.getElementById('mgmt-shares-platform-badge')?.hidden).toBe(true);
    await sharesPage(true);
    const badge = document.getElementById('mgmt-shares-platform-badge');
    expect(badge?.hidden).toBe(false);
    expect(badge?.textContent).toMatch(/Managed by/);
  });
});

describe('Backup', () => {
  it('only Are your files safe? repeats the group line', () => {
    document.body.innerHTML = `<div id="mgmt-content-pane"></div>
      <div class="mgmt-home-row" data-home-group="backup"><span class="mgmt-home-row-line">No copy outside this Kiboto yet</span></div>
      <button id="safe"></button><button id="versions" data-no-group-line></button>`;
    const group = /** @type {HTMLElement} */ (document.createElement('div'));
    group.dataset.settingsGroup = 'backup';
    const line = () => /** @type {HTMLElement} */ (document.querySelector('.mgmt-page-line'));
    syncPageHead(/** @type {Element} */ (document.getElementById('safe')), group, false);
    expect(line().textContent).toBe('No copy outside this Kiboto yet');
    document.getElementById('safe')?.setAttribute('data-page-line', '1 folder without a copy elsewhere');
    syncPageHead(/** @type {Element} */ (document.getElementById('safe')), group, false);
    expect(line().textContent).toBe('No copy outside this Kiboto yet · 1 folder without a copy elsewhere');
    syncPageHead(/** @type {Element} */ (document.getElementById('versions')), group, false);
    expect(line().textContent).toBe('');
    expect(line().hidden).toBe(true);
  });

  it('What protects your data is a list of rows with a dot, not a table, the note its last row', () => {
    vi.useFakeTimers({ now: new Date(2026, 11, 22, 12, 0) }); // a fixed clock: "today" is the same for both reads
    const jobs = [
      { kind: 'offsite', name: 'Backblaze', status: 'ok', last_ok: new Date(2026, 11, 22, 10, 0).getTime() / 1000 },
      { kind: 'snapshot', name: 'Family', status: 'overdue', why: 'none made lately' },
      { kind: 'scrub', name: 'Main pool', status: 'off', why: 'off', enabled: false, id: 'tank' },
    ];
    document.body.innerHTML = String(jobsHtml(jobs, { switches: true, foot: html`<span>Note</span>` }));
    expect(document.querySelector('table')).toBeNull();
    const rows = [...document.querySelectorAll('.prot-row:not(.prot-foot)')];
    expect(rows.map((r) => r.querySelector('.prot-state')?.getAttribute('data-tone'))).toEqual(['ok', 'warn', 'idle']);
    expect(rows[0].querySelector('.prot-kind')?.textContent).toBe('Off-site backup');
    expect(rows[1].textContent).toContain('Overdue · none made lately');
    // the date as the board says it (no year, no mono digits), the full one on hover
    const when = /** @type {HTMLElement} */ (rows[0].querySelector('.prot-when'));
    expect(when.textContent).toMatch(/^Today, /);
    expect(when.title).toMatch(/^Last success: .*20\d\d/);
    expect(rows[1].querySelector('.prot-when')?.textContent).toBe('—');
    expect(rows[2].querySelector('[data-scrub-pool="tank"]')).not.toBeNull();
    expect(document.querySelector('.prot-foot')?.textContent).toBe('Note');
    expect(String(jobsHtml([]))).toContain('Nothing protects your data yet');
  });

  it('Earlier versions: one card, the form its last row with named fields and one main button', () => {
    document.body.innerHTML = schedulesHtml([{ share: 'Family', every: 'hourly', keep: 24, last_run: 0 }], ['Family']);
    const card = /** @type {HTMLElement} */ (document.querySelector('.snap-sched-card'));
    expect(card.querySelector('.snap-sched-list + .snap-sched-form')).not.toBeNull();
    expect([...card.querySelectorAll('.snap-sched-label')].map((l) => l.textContent)).toEqual([
      'Shared folder',
      'How often',
      'Keep',
      'One a day for days',
      'Lock new snapshots for',
    ]);
    expect(card.querySelectorAll('.is-primary')).toHaveLength(1);
    expect(card.querySelector('.is-primary')?.textContent).toBe('Keep versions of this folder');
    expect(card.querySelector('.snap-sched-what .snap-sched-sub')?.textContent).toContain('keep 24');
  });

  it('Computers: a plain line, the Docker error only in its title', () => {
    const base = { installed: false, running: false, connected: false, computers: [], late_days: 3 };
    const box = document.createElement('div');
    box.innerHTML = String(pcBackupHtml(base, 'nas.local'));
    expect(box.querySelector('.pcb-state')?.textContent?.trim()).toBe('UrBackup is not installed yet');
    expect(box.querySelector('.pcb-state')?.getAttribute('data-tone')).toBe('idle');
    box.innerHTML = String(pcBackupHtml({ ...base, problem: 'Docker does not answer.' }, 'nas.local'));
    const line = /** @type {HTMLElement} */ (box.querySelector('.pcb-state'));
    expect(line.dataset.tone).toBe('warn');
    expect(line.textContent).not.toContain('Docker');
    expect(line.title).toBe('Docker does not answer.');
    expect(box.querySelector('.pcb-warn')).toBeNull();
  });

  it('Copies elsewhere: the bucket lock folded away for experts, Add the copy', () => {
    document.body.innerHTML = formHtml([]);
    const more = document.querySelector('[data-off-lock] details.offsite-lock-more');
    expect(more?.querySelector('summary')?.textContent).toBe('Lock each copy in the bucket (for experts)');
    expect(more?.querySelector('input[name="lock_days"]')).not.toBeNull();
    expect(document.querySelector('button[type="submit"]')?.textContent).toBe('Add the copy');
  });

  it('USB disks: a card of two switches, with the disks plugged in', () => {
    expect(usbSettingsHtml(null)).toBe('');
    expect(usbCardHtml(null, null)).toBe('');
    document.body.innerHTML = usbCardHtml({ offer: true, auto_backup: false }, { opens_disks: true, disks: [] });
    const sws = /** @type {HTMLInputElement[]} */ ([
      ...document.querySelectorAll('[data-off-usb] input[role="switch"]'),
    ]);
    expect(sws.map((s) => [s.name, s.checked])).toEqual([
      ['usb_offer', true],
      ['usb_auto_backup', false],
    ]);
    expect(document.querySelector('.offsite-usb-title')?.textContent).toBe('USB disks');
    expect(document.body.textContent).toContain('No USB disk is plugged in.');
  });
});

describe('Network', () => {
  it('an address not read is a quiet line', () => {
    document.body.innerHTML = homeHtml({ primary_ip: '?' });
    expect(document.querySelector('.net-home-unknown')?.textContent).toBe("Kiboto could not read this NAS's address.");
    expect(document.querySelector('.net-home-line')).toBeNull();
  });
});
