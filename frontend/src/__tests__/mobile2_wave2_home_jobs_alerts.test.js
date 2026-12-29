import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { KibotoEventBus } from '../event-bus.js';
import { ROUTES } from '../router.js';
import { api } from '../api.js';
import { state } from '../state.js';
import {
  clearPhoneHeader,
  enablePhoneShell,
  mutatePhonePin,
  openPinnedCustomizeSheet,
  refreshHealth,
  setPhoneHeader,
  updatePhoneAlertsBadge,
  updatePhoneTasksCard,
  updateStatus,
} from '../components/phone-shell.js';
import { renderJobs, _resetJobsCentreForTesting } from '../components/jobs-centre.js';
import { openJobsApp, showJobsView, _resetJobsAppForTesting } from '../components/jobs-app.js';
import {
  centerContext,
  isActionableEvent,
  resetCheckedEventsState,
  updateNotificationBadge,
} from '../components/dock/notifications.js';
import { drawForMe } from '../components/notif-center/settings.js';

const css = (rel) => readFileSync(resolve(process.cwd(), 'frontend/src/styles', rel), 'utf8');

function mountNavbar() {
  document.body.innerHTML = `
    <header class="suite-navbar">
      <div class="suite-brand">
        <span id="suite-brand-icon">K</span>
        <span id="suite-brand-title">Kiboto</span>
        <div id="topbar-user-pill" class="topbar-user-pill" tabindex="0" role="button" aria-expanded="false">
          <div id="topbar-user-avatar">A</div>
        </div>
      </div>
      <div class="suite-telemetry-pills">
        <button type="button" id="topbar-jobs-btn" class="topbar-jobs-btn"><span id="topbar-jobs-count" hidden></span></button>
      </div>
    </header>
    <div id="os-dock-container"><span id="dock-notif-badge" style="display:none"></span></div>
  `;
}

describe('Mobile 2.0 Wave 2 — CSS craft, Light Mode 2.0 & OLED parity', () => {
  it('hides duplicate #topbar-jobs-btn on phone-shell & preboot, adds amber 9+ badge and teal info dot', () => {
    const phoneCss = css('56-phone.css');
    expect(phoneCss).toContain('#topbar-jobs-btn');
    expect(phoneCss).toMatch(/:is\(html\.phone-preboot[\s\S]*?#topbar-jobs-btn[\s\S]*?display:\s*none/);
    expect(phoneCss).toContain('.phone-alerts-badge.is-info-dot');
    expect(phoneCss).toContain('background: var(--warn);');
    expect(phoneCss).toContain('.phone-home-search');
    expect(phoneCss).toContain('.phone-bento-2');
    expect(phoneCss).toContain('.phone-bar-fill.is-indeterminate');
    expect(phoneCss).toContain(':root body.theme-light.phone-shell .phone-home-search');
    expect(phoneCss).toContain(':root body.theme-oled:not(.theme-light).phone-shell .phone-launcher');
  });

  it('polishes JobsPhone CSS: hides duplicate Finished back, restores error detail, unwraps done subtitles, adds Light 2.0 & OLED', () => {
    const jobsCss = css('jobs-app-lazy.css');
    expect(jobsCss).toContain('body.phone-shell .jobsapp-fin-head .is-back');
    expect(jobsCss).not.toMatch(/\.jobsapp-need-text\s+p:nth-of-type\(2\)\s*\{\s*display:\s*none/);
    expect(jobsCss).toContain('body.phone-shell .jobsapp-done .jobsapp-sub');
    expect(jobsCss).toContain('max-width: none;');
    expect(jobsCss).toContain('white-space: normal;');
    expect(jobsCss).toContain(':root body.theme-light.phone-shell .jobs-app-window');
    expect(jobsCss).toContain(':root body.theme-oled:not(.theme-light) .jobs-app-window');
  });

  it('converts Notification Settings matrix to stacked 44px cards on phone-shell, bumps push-pause to 44px, and adds OLED parity', () => {
    const notifCss = css('notif-lazy.css');
    expect(notifCss).toContain(':root body.phone-shell .ncs-table tbody tr');
    expect(notifCss).toContain(':root body.phone-shell .ncs-way-label');
    expect(notifCss).toContain('flex-direction: column;');
    expect(notifCss).toContain('white-space: normal;');
    expect(notifCss).toContain(
      ':root body.phone-shell .ncs #push-device-card .push-device .push-pause { min-width: 44px; min-height: 44px; }'
    );
    expect(notifCss).toContain(':root body.theme-oled:not(.theme-light) #notif-center-panel.ncx');
    expect(notifCss).toContain('.ncx.is-phone .ncx-head { padding: 4px 14px 4px;');
  });
});

describe('Mobile 2.0 Wave 2 — Home Appliance Cockpit', () => {
  const origRoutes = { ...ROUTES };

  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    mountNavbar();
    document.documentElement.dataset.performanceMode = '';
    ROUTES.drives = vi.fn();
    ROUTES.storage = vi.fn();
    ROUTES.performance = vi.fn();
    ROUTES.jobs = vi.fn();
    ROUTES.photos = vi.fn();
    ROUTES.overview = vi.fn();
  });

  afterEach(() => {
    enablePhoneShell(false);
    Object.assign(ROUTES, origRoutes);
    delete globalThis.openSpotlight;
    _resetJobsCentreForTesting();
    _resetJobsAppForTesting();
    vi.restoreAllMocks();
  });

  it('renders universal search pill that opens Spotlight cleanly', () => {
    globalThis.openSpotlight = vi.fn();
    enablePhoneShell(true);
    const pill = document.getElementById('phone-home-search');
    expect(pill).not.toBeNull();
    pill.click();
    expect(globalThis.openSpotlight).toHaveBeenCalledWith('');
  });

  it('collapses .phone-health cleanly when healthy and wires [data-ov-toggle], [data-ov-retry], [data-ov-open] when attention needed', async () => {
    const getSpy = vi.spyOn(api, 'get');
    getSpy.mockResolvedValueOnce({ status: 'ok', items: [], hostname: 'home-box' });
    enablePhoneShell(true);
    await refreshHealth(true);
    const health = document.querySelector('.phone-health');
    expect(health.hidden).toBe(true);
    expect(health.innerHTML).toBe('');

    // Attention state renders scoped #phone-ov-list (never colliding with #ov-list) and toggles cleanly
    getSpy.mockResolvedValueOnce({
      status: 'warning',
      items: [{ kind: 'drive_warning', level: 'warning', subject: 'Bay 3', open: 'drives' }],
    });
    await refreshHealth(true);
    expect(health.hidden).toBe(false);
    expect(health.querySelector('#ov-list')).toBeNull();
    const list = health.querySelector('#phone-ov-list');
    const toggle = health.querySelector('[data-ov-toggle]');
    expect(list).not.toBeNull();
    expect(toggle).not.toBeNull();
    const wasExpanded = toggle.getAttribute('aria-expanded') === 'true';
    toggle.click();
    expect(toggle.getAttribute('aria-expanded')).toBe(String(!wasExpanded));
    expect(list.hidden).toBe(wasExpanded);

    // Ensure list is open, click [data-ov-open] -> routes to drives
    if (list.hidden) toggle.click();
    health.querySelector('[data-ov-open="drives"]').click();
    expect(ROUTES.drives).toHaveBeenCalled();

    // Retry button triggers refreshHealth(true)
    getSpy.mockResolvedValueOnce({ status: 'ok', items: [] });
    health.innerHTML = '<div class="ov-status ov-unknown"><button type="button" data-ov-retry>Try again</button></div>';
    health.querySelector('[data-ov-retry]').click();
    await vi.waitFor(() => expect(health.hidden).toBe(true));
  });

  it('renders honest SSE v2 telemetry bento: storage bar + sleeping drives, CPU thermal pill + sparkline (disabled in Eco), memory bar, net + uptime, and tap routes', () => {
    enablePhoneShell(true);
    const sample = {
      system: { hostname: 'kiboto-box', uptime_str: '14d 3h' },
      cpu: { util: 18, temp: 76 },
      mem: { pct: 43, used_gb: 25, total_gb: 58 },
      storage: { used: '15TB', total: '23TB', pct: 88 },
      disks: [
        { name: 'sda', standby: true },
        { name: 'sdb', standby: true },
        { name: 'sdc', standby: false },
        { name: 'nvme0n1', is_nvme: true, standby: true },
      ],
      net: { rx_bytes_sec: 13312, tx_bytes_sec: 33792 },
    };

    // First 3 samples: sparkline stays empty until >=4 samples
    updateStatus(sample);
    updateStatus({ ...sample, cpu: { util: 24, temp: 81 } });
    updateStatus({ ...sample, cpu: { util: 12, temp: 62 } });
    expect(document.querySelector('[data-phone-spark="cpu"] path').getAttribute('d')).toBe('');

    // 4th sample draws sparkline
    updateStatus({ ...sample, cpu: { util: 30, temp: 77 } });
    expect(document.querySelector('[data-phone-spark="cpu"] path').getAttribute('d')).toMatch(/^M0 /);

    // Storage hero + asleep chip (ignores NVMe) + warn threshold (>=85%)
    expect(document.querySelector('[data-phone-stat="storage"]').textContent).toBe('15 TB of 23 TB');
    expect(document.querySelector('[data-phone-stat-pct="storage"]').textContent).toBe('88%');
    const stBar = document.querySelector('[data-phone-bar="storage"]');
    expect(stBar.style.width).toBe('88%');
    expect(stBar.classList.contains('is-warn')).toBe(true);
    expect(document.getElementById('phone-stat-asleep').classList.contains('is-empty')).toBe(false);
    expect(document.getElementById('phone-stat-asleep').textContent).toContain('2');

    // CPU thermal semantic classes (75-79 warn, >=80 crit)
    const tempChip = document.querySelector('[data-phone-stat-temp="cpu"]');
    expect(tempChip.textContent).toBe('77°C');
    expect(tempChip.classList.contains('is-warn')).toBe(true);
    updateStatus({ ...sample, cpu: { util: 50, temp: 82 } });
    expect(tempChip.classList.contains('is-crit')).toBe(true);

    // Eco mode disables sparkline
    document.documentElement.dataset.performanceMode = 'eco';
    updateStatus({ ...sample, cpu: { util: 15, temp: 55 } });
    expect(document.querySelector('[data-phone-spark="cpu"] path').getAttribute('d')).toBe('');
    document.documentElement.dataset.performanceMode = '';

    // Memory sub-label + bar + Net + Uptime
    expect(document.querySelector('[data-phone-stat="ram"]').textContent).toBe('43%');
    expect(document.querySelector('[data-phone-stat-sub="ram"]').textContent).toBe('25/58 GB');
    expect(document.querySelector('[data-phone-bar="ram"]').style.width).toBe('43%');
    expect(document.querySelector('[data-phone-stat="net"]').textContent).toContain('↓ 13 KB/s · ↑ 33 KB/s');
    expect(document.querySelector('[data-phone-stat="uptime"]').textContent).toContain('14d 3h');

    // Every dynamic reading carries data-live for zero-CLS reload parity
    expect(document.querySelector('[data-phone-stat="storage"]').hasAttribute('data-live')).toBe(true);
    expect(document.querySelector('.phone-stat-storage .phone-bar-track').hasAttribute('data-live')).toBe(true);
    expect(document.querySelector('.phone-stat-ram .phone-bar-track').hasAttribute('data-live')).toBe(true);
    expect(document.querySelector('.phone-stat-reading').hasAttribute('data-live')).toBe(true);
    expect(document.querySelector('.phone-stat-net-left').hasAttribute('data-live')).toBe(true);
    expect(document.querySelector('[data-phone-spark="cpu"]').hasAttribute('data-live')).toBe(true);
    expect(document.querySelector('[data-phone-stat="uptime"]').hasAttribute('data-live')).toBe(true);

    // Tapping Storage opens drives; tapping CPU/Memory/Net opens performance
    document.querySelector('.phone-stat-storage').click();
    expect(ROUTES.drives).toHaveBeenCalledTimes(1);
    document.querySelector('.phone-stat-cpu').click();
    document.querySelector('.phone-stat-ram').click();
    document.querySelector('.phone-stat-net').click();
    expect(ROUTES.performance).toHaveBeenCalledTimes(3);
  });

  it('updates Home Live Jobs card from jobs-centre jobs:summary without extra polls and hides when idle', () => {
    enablePhoneShell(true);
    const card = document.getElementById('phone-tasks-card');
    expect(card.hidden).toBe(true);

    // renderJobs emits jobs:summary from already-fetched payload
    renderJobs({
      active: [
        {
          id: 'j1',
          kind: 'backup',
          title: 'Backing up Photos to USB',
          status: 'running',
          percent: 62,
          detail: '3.1 of 5.0 GB',
          started_at: 100,
        },
      ],
      history: [],
    });

    expect(card.hidden).toBe(false);
    expect(document.getElementById('phone-tasks-h').textContent).toBe('Backing up Photos to USB');
    expect(document.getElementById('phone-tasks-pct').textContent).toBe('62%');
    expect(document.getElementById('phone-tasks-bar').style.width).toBe('62%');
    expect(document.getElementById('phone-tasks-bar').classList.contains('is-indeterminate')).toBe(false);
    expect(document.getElementById('phone-tasks-summary').textContent).toBe('3.1 of 5.0 GB');

    // Indeterminate bar when pct is null
    updatePhoneTasksCard({ count: 1, title: 'Checking pool', pct: null, sub: '' });
    expect(document.getElementById('phone-tasks-pct').hidden).toBe(true);
    expect(document.getElementById('phone-tasks-bar').classList.contains('is-indeterminate')).toBe(true);

    // Tapping routes to ROUTES.jobs()
    card.querySelector('.phone-tasks-btn').click();
    expect(ROUTES.jobs).toHaveBeenCalledTimes(1);

    // Collapses cleanly when 0
    renderJobs({ active: [], history: [] });
    expect(card.hidden).toBe(true);
  });

  it('supports long-press / contextmenu customize sheet to reorder and unpin Home pinned apps', async () => {
    localStorage.setItem('kiboto_start_pinned_v1', JSON.stringify(['photos', 'videos', 'notes', 'docs']));
    enablePhoneShell(true);

    expect(mutatePhonePin('videos', 'earlier')).toBe(true);
    expect(JSON.parse(localStorage.getItem('kiboto_start_pinned_v1'))).toEqual(['videos', 'photos', 'notes', 'docs']);

    expect(mutatePhonePin('videos', 'later')).toBe(true);
    expect(JSON.parse(localStorage.getItem('kiboto_start_pinned_v1'))).toEqual(['photos', 'videos', 'notes', 'docs']);

    const opened = await openPinnedCustomizeSheet('notes');
    expect(opened).toBe(true);
    const sheet = document.getElementById('mobile-bottom-sheet');
    expect(sheet).not.toBeNull();
    expect(sheet.textContent).toContain('Move earlier');
    expect(sheet.textContent).toContain('Move later');
    expect(sheet.textContent).toContain('Unpin from Home');
    expect(sheet.querySelector('[data-sheet-item="pin-unpin"]').classList.contains('destructive')).toBe(true);

    expect(mutatePhonePin('notes', 'unpin')).toBe(true);
    expect(JSON.parse(localStorage.getItem('kiboto_start_pinned_v1'))).toEqual(['photos', 'videos', 'docs']);
  });
});

describe('Mobile 2.0 Wave 2 — Canvas JobsPhone & Calm Actionable Notifications', () => {
  afterEach(() => {
    enablePhoneShell(false);
    resetCheckedEventsState();
    _resetJobsAppForTesting();
    state.latestStats = null;
    vi.restoreAllMocks();
  });

  it('opens unified bottom sheet for Jobs overflow on phone-shell and syncs phone Top App Bar header', async () => {
    mountNavbar();
    enablePhoneShell(true);
    globalThis.kibotoUser = { username: 'admin', scopes: ['*'] };
    vi.spyOn(api, 'get').mockResolvedValue({ active: [], history: [], items: [] });

    const win = openJobsApp({ view: 'finished' });
    expect(document.getElementById('phone-page-title').textContent).toBe('Finished');
    showJobsView('now', win);
    expect(document.getElementById('phone-page-title').textContent).toBe('Tasks');

    const moreBtn = win.querySelector('[data-jobsapp="more"]');
    moreBtn.click();
    await vi.waitFor(() => expect(document.getElementById('mobile-bottom-sheet')).not.toBeNull());
    const sheet = document.getElementById('mobile-bottom-sheet');
    expect(sheet.textContent).toContain('Mine');
    expect(sheet.textContent).toContain('Clear finished');
    expect(sheet.querySelector('[data-sheet-item="jobs-clear-finished"]').classList.contains('destructive')).toBe(true);
    expect(win.classList.contains('is-more')).toBe(false);
    globalThis.kibotoUser = null;
  });

  it('emits actionable vs total counts and renders amber 9+ or subtle teal dot on phone bell', () => {
    mountNavbar();
    enablePhoneShell(true);
    resetCheckedEventsState();

    expect(isActionableEvent({ level: 'warning' })).toBe(true);
    expect(isActionableEvent({ level: 'error' })).toBe(true);
    expect(isActionableEvent({ level: 'info', mine: true })).toBe(false);
    expect(isActionableEvent({ level: 'info', mine: true, details: { alert: 'calendar_invite' } })).toBe(true);

    // Info-only unread -> subtle teal dot instead of "97"
    updatePhoneAlertsBadge({ total: 97, actionable: 0 });
    const badge = document.getElementById('phone-alerts-badge');
    expect(badge.hidden).toBe(false);
    expect(badge.textContent).toBe('');
    expect(badge.classList.contains('is-info-dot')).toBe(true);

    // Actionable unread -> amber pill capped at 9+
    updatePhoneAlertsBadge({ total: 97, actionable: 14 });
    expect(badge.hidden).toBe(false);
    expect(badge.textContent).toBe('9+');
    expect(badge.classList.contains('is-info-dot')).toBe(false);

    // dock/notifications.js updateNotificationBadge emits notif:counts cleanly
    state.latestStats = {
      events: [
        { id: 'e1', level: 'warning', ts: 1000, title: 'Drive warm' },
        { id: 'e2', level: 'error', ts: 1001, title: 'Backup failed' },
      ],
    };
    updateNotificationBadge();
    expect(badge.textContent).toBe('2');
    expect(badge.classList.contains('is-info-dot')).toBe(false);
  });

  it('renders channel labels inside .ncs-hit for stacked mobile Notification Settings cards', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ route: {} });
    globalThis.kibotoUser = { username: 'alex', role_id: 'superadmin', scopes: ['*'], preferences: {} };
    const box = document.createElement('div');
    document.body.appendChild(box);
    await drawForMe(box);
    const labels = box.querySelectorAll('.ncs-table .ncs-hit .ncs-way-label');
    expect(labels.length).toBeGreaterThan(0);
    globalThis.kibotoUser = null;
  });
});

describe('Mobile 2.0 Wave 2 — Adversarial Review Regressions', () => {
  const origRoutes = { ...ROUTES };

  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    mountNavbar();
    ROUTES.drives = vi.fn();
    ROUTES.storage = vi.fn();
    ROUTES.performance = vi.fn();
    ROUTES.hardware = vi.fn();
    ROUTES.overview = vi.fn();
    ROUTES.photos = vi.fn();
  });

  afterEach(() => {
    enablePhoneShell(false);
    KibotoEventBus.emit('session:user', null);
    resetCheckedEventsState();
    Object.assign(ROUTES, origRoutes);
    state.latestStats = null;
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('sets topbar status tone to crit when status-summary items contain a critical item', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({
      status: 'ok',
      items: [{ kind: 'drive_failing', level: 'critical', subject: 'Bay 2', open: 'drives' }],
    });
    enablePhoneShell(true);
    await refreshHealth(true);
    expect(document.getElementById('phone-bar-status').dataset.tone).toBe('crit');
  });

  it('normalizes pin aliases, seeds when stored list only holds desktop IDs, and prevents unpinning the last pin', async () => {
    // Desktop-only IDs stored: seeding preserves desktop IDs and allows reordering/unpinning Home defaults
    localStorage.setItem('kiboto_start_pinned_v1', JSON.stringify(['fm', 'kib']));
    enablePhoneShell(true);
    expect(mutatePhonePin('videos', 'earlier')).toBe(true);
    const afterSeed = JSON.parse(localStorage.getItem('kiboto_start_pinned_v1'));
    expect(afterSeed).toContain('fm');
    expect(afterSeed.indexOf('videos')).toBeLessThan(afterSeed.indexOf('photos'));

    // Single remaining Home pin cannot be unpinned and omits Unpin from Home in sheet
    localStorage.setItem('kiboto_start_pinned_v1', JSON.stringify(['photos']));
    KibotoEventBus.emit('desktop-prefs:changed');
    expect(mutatePhonePin('photos', 'unpin')).toBe(false);
    expect(JSON.parse(localStorage.getItem('kiboto_start_pinned_v1'))).toEqual(['photos']);
    await openPinnedCustomizeSheet('photos');
    expect(document.querySelector('[data-sheet-item="pin-unpin"]')).toBeNull();
  });

  it('prevents sticky long-press tap swallow after release and avoids Android double-open on contextmenu', async () => {
    vi.useFakeTimers();
    localStorage.setItem('kiboto_start_pinned_v1', JSON.stringify(['photos', 'notes']));
    enablePhoneShell(true);
    const tile = document.querySelector('.phone-pin-tile[data-app-id="photos"]');

    tile.dispatchEvent(new Event('pointerdown', { bubbles: true }));
    vi.advanceTimersByTime(500);
    // Simulate Android firing contextmenu right after 500ms timer
    const ctxEv = new Event('contextmenu', { bubbles: true, cancelable: true });
    tile.dispatchEvent(ctxEv);
    expect(ctxEv.defaultPrevented).toBe(true);

    // Release over backdrop (no click on tile), wait 450ms -> next normal tap is NOT swallowed
    tile.dispatchEvent(new Event('pointerup', { bubbles: true }));
    vi.advanceTimersByTime(450);
    tile.click();
    expect(ROUTES.photos).toHaveBeenCalledTimes(1);
  });

  it('hides hardware-only bento cards for restricted family_view users and never falls back to overview', () => {
    enablePhoneShell(true);
    KibotoEventBus.emit('session:user', { username: 'kid', role_id: 'kid', scopes: ['shares:read'] });
    expect(document.querySelector('#phone-shell .phone-bento-2').hidden).toBe(true);
    expect(document.querySelector('#phone-shell .phone-stat-net').hidden).toBe(true);

    // Clicking Storage or CPU must NOT fall back to overview
    document.querySelector('.phone-stat-storage').click();
    document.querySelector('.phone-stat-cpu').click();
    expect(ROUTES.overview).not.toHaveBeenCalled();

    // Even without user object, family_view stats omitting cpu/mem/net hide hardware cards
    KibotoEventBus.emit('session:user', null);
    updateStatus({ storage: { used: '1TB', total: '4TB', pct: 25 } });
    expect(document.querySelector('#phone-shell .phone-bento-2').hidden).toBe(true);
    expect(document.querySelector('#phone-shell .phone-stat-net').hidden).toBe(true);
  });

  it('scopes clearPhoneHeader(pageId) to the owning page and preserves sign-in actionable counts across badge updates', async () => {
    enablePhoneShell(true);
    const page = document.createElement('div');
    page.id = 'other-win';
    page.className = 'os-window open';
    page.style.display = 'flex';
    document.body.appendChild(page);
    setPhoneHeader({ pageId: 'other-win', title: 'Other Page' });
    expect(document.getElementById('phone-page-title').textContent).toBe('Other Page');

    // Clearing another pageId must not wipe other-win's header
    clearPhoneHeader('jobs-app-window');
    expect(document.getElementById('phone-page-title').textContent).toBe('Other Page');
    clearPhoneHeader('other-win');
    page.remove();

    // the person's own sign-ins, which come with their news, are in the phone's count
    state.latestStats = { events: [{ id: 'e1', level: 'warning', ts: 2000, title: 'Warm' }] };
    vi.spyOn(api, 'get').mockResolvedValue({ items: [], signins: { new_devices: [{ key: 's:1' }, { key: 's:2' }] } });
    await centerContext.loadMyNews(true);
    updateNotificationBadge();
    expect(document.getElementById('phone-alerts-badge').textContent).toBe('3');
  });
});
