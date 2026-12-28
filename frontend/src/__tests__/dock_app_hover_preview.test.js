import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { DockManager, KNOWN_APPS, DOCK_PINNED_KEY } from '../components/dock.js';
import { state } from '../state.js';

describe('Revamped Dock App Hover Preview Engine', () => {
  let dockContainer;
  let dockEl;

  beforeEach(() => {
    localStorage.clear();
    document.body.innerHTML = `
      <div id="os-dock-container" class="os-dock-container dock-pos-bottom">
        <div id="os-dock" class="os-dock active"></div>
      </div>
      <div id="management-window" class="management-window" style="width: 1080px; height: 680px; display: flex;">
        <div class="window-titlebar"><span>Mission Control</span></div>
        <div class="window-content"><canvas width="200" height="100"></canvas><p>Telemetry</p></div>
      </div>
      <div id="containers-manager-window" class="containers-manager-window" style="width: 1040px; height: 660px; display: none;">
        <div class="window-titlebar"><span>Containers</span></div>
        <div class="window-content"><p>Active Stacks</p></div>
      </div>
    `;

    dockContainer = document.getElementById('os-dock-container');
    dockEl = document.getElementById('os-dock');

    // Register test windows in DockManager
    const mgmtWin = document.getElementById('management-window');
    DockManager.windows['management'] = {
      id: 'management',
      el: mgmtWin,
      title: 'Mission Control',
      icon: '#i-management',
      minimized: false,
      closed: false,
    };

    const containersWin = document.getElementById('containers-manager-window');
    DockManager.windows['containers'] = {
      id: 'containers',
      el: containersWin,
      title: 'Containers',
      icon: '#i-chip',
      minimized: true,
      closed: false,
    };

    DockManager.render();
  });

  afterEach(() => {
    const tooltip = document.getElementById('dock-hover-tooltip');
    if (tooltip) tooltip.remove();
    vi.restoreAllMocks();
  });

  const row = () => document.querySelector('#dock-tooltip-app .dkw');
  const show = (id, minimized = false, closed = false) =>
    DockManager.showTooltip(dockEl.querySelector(`[data-window-id="${id}"]`), id, '', '#i-chip', minimized, closed);

  it('on top: one row with its name and state, nothing to click but Minimise and Close, and the small picture', async () => {
    DockManager.setActiveId('management');
    await show('management');
    const tooltip = document.getElementById('dock-hover-tooltip');
    expect(tooltip.classList.contains('visible')).toBe(true);
    expect(tooltip.classList.contains('is-app')).toBe(true);
    expect(row().dataset.state).toBe('top');
    expect(row().querySelector('.dkw-name').textContent).toBe('Mission Control');
    expect(row().querySelector('.dkw-state').textContent).toBe('On top now');
    expect(tooltip.querySelector('button.dkw-main')).toBeNull();
    expect(tooltip.textContent).not.toContain('Bring to Front');
    expect([...row().querySelectorAll('button')].map((b) => b.getAttribute('aria-label'))).toEqual([
      'Minimize',
      'Close Window',
    ]);

    const live = tooltip.querySelector('.dock-preview-live-container');
    expect(live.classList.contains('dkw-opens')).toBe(false);
    const scaler = live.querySelector('.dock-preview-live-scaler');
    expect(scaler.style.transform).toContain('scale(');
    expect(scaler.querySelector('.dock-cloned-preview-win').getAttribute('id')).toBeNull();

    const minimize = vi.spyOn(DockManager, 'minimize').mockImplementation(() => {});
    const close = vi.spyOn(DockManager, 'closeWindow').mockImplementation(() => {});
    row().querySelector('.dkw-min').click();
    expect(minimize).toHaveBeenCalledWith('management');
    await vi.waitFor(() => expect(tooltip.classList.contains('visible')).toBe(false));
    row().querySelector('.dkw-close').click();
    expect(close).toHaveBeenCalledWith('management');
  });

  it('open behind: the row and the picture bring the window forward', async () => {
    DockManager.setActiveId(null);
    await show('management');
    expect(row().dataset.state).toBe('open');
    expect(row().querySelector('.dkw-state').textContent).toBe('Open behind');
    const restore = vi.spyOn(DockManager, 'restore').mockImplementation(() => {});
    row().querySelector('button.dkw-main').click();
    document.querySelector('.dock-preview-live-container.dkw-opens').click();
    expect(restore.mock.calls).toEqual([['management'], ['management']]);
  });

  it('minimised: no Minimise button, and the row opens the window again', async () => {
    await show('containers', true);
    expect(row().dataset.state).toBe('min');
    expect(row().querySelector('.dkw-state').textContent).toBe('Minimized');
    expect(row().querySelector('.dkw-min')).toBeNull();
    expect(row().querySelector('.dkw-close')).not.toBeNull();
    const restore = vi.spyOn(DockManager, 'restore').mockImplementation(() => {});
    row().querySelector('button.dkw-main').click();
    expect(restore).toHaveBeenCalledWith('containers');
  });

  it('pinned but not open: the same row without buttons, and a click opens the app', async () => {
    DockManager.windows['vm'] = { id: 'vm', title: 'Virtual Machines', icon: '#i-vm', minimized: true, closed: true };
    localStorage.setItem(DOCK_PINNED_KEY, JSON.stringify(['vm']));
    DockManager.render();
    await show('vm', true, true);
    expect(row().dataset.state).toBe('closed');
    expect(row().querySelector('.dkw-name').textContent).toBe('Machines');
    expect(row().querySelector('.dkw-state').textContent).toBe('Not open');
    expect(row().querySelectorAll('.dkw-btn, .dkw-mark').length).toBe(0);
    expect(document.getElementById('dock-tooltip-preview-content').style.display).toBe('none');
    const launch = vi.spyOn(KNOWN_APPS.vm, 'launch').mockImplementation(() => {});
    row().querySelector('button.dkw-main').click();
    expect(launch).toHaveBeenCalled();
  });

  it('several Files windows: the card is about the one used last, and so are its buttons', async () => {
    DockManager.windows = {
      fm: { id: 'fm', el: document.createElement('div'), title: 'Photos', icon: '#i-storage', lastUsed: 1 },
      'fm-2': { id: 'fm-2', el: document.createElement('div'), title: 'Music', icon: '#i-storage', lastUsed: 2 },
    };
    const minimize = vi.spyOn(DockManager, 'minimize').mockImplementation(() => {});
    const close = vi.spyOn(DockManager, 'closeWindow').mockImplementation(() => {});
    const { buildAppRow } = await import('../components/dock/dock-hover-preview.js');
    const card = buildAppRow({ id: 'fm', title: 'Files', DockManager, KNOWN_APPS, hideDockTooltip: () => {} });
    expect(card.querySelector('.dkw-name').textContent).toBe('Music');
    card.querySelector('.dkw-min').click();
    card.querySelector('.dkw-close').click();
    expect(minimize).toHaveBeenCalledWith('fm-2');
    expect(close).toHaveBeenCalledWith('fm-2');
  });

  it("on the way to the card's buttons, a neighbour's icon and the Dock's gap leave the card alone", async () => {
    DockManager.setActiveId('management');
    await show('management');
    const card = document.getElementById('dock-hover-tooltip');
    const item = (id) => dockEl.querySelector(`[data-window-id="${id}"]`);
    const go = (id, type, clientX, clientY, relatedTarget = null) =>
      item(id).dispatchEvent(new MouseEvent(type, { clientX, clientY, relatedTarget }));
    vi.useFakeTimers();
    try {
      go('management', 'mouseleave', 100, 100, dockEl);
      vi.advanceTimersByTime(600); // slowly through the gap
      expect(card.classList.contains('visible')).toBe(true);
      go('containers', 'mouseenter', 116, 91); // up and to the side: toward the card
      expect(card.dataset.currentWindowId).toBe('management');
      go('containers', 'mouseleave', 130, 80);
      vi.advanceTimersByTime(300);
      expect(card.classList.contains('visible')).toBe(false);
      card.classList.add('visible');
      go('management', 'mouseleave', 100, 100, dockEl);
      go('containers', 'mouseenter', 116, 100); // sideways along the Dock: the next card at once
      expect(card.dataset.currentWindowId).toBe('containers');
    } finally {
      vi.useRealTimers();
    }
  });

  it("the Dock button says what its mark shows, and nothing for an app that isn't open", () => {
    const label = (id) => dockEl.querySelector(`[data-window-id="${id}"]`).getAttribute('aria-label');
    DockManager.windows['vm'] = { id: 'vm', title: 'Machines', icon: '#i-vm', minimized: true, closed: true };
    localStorage.setItem(DOCK_PINNED_KEY, JSON.stringify(['vm']));
    DockManager.setActiveId(null);
    DockManager.render();
    expect(label('management')).toBe('Mission Control, Open behind');
    expect(label('containers')).toBe('Containers, Minimized');
    expect(label('vm')).not.toContain(',');
    DockManager.setActiveId('management');
    expect(label('management')).toBe('Mission Control, On top now');
    DockManager.updateTitle('management', 'Settings');
    expect(label('management')).toBe('Settings, On top now');
  });

  it('renders Desktop Home miniature workspace preview with open window counts', async () => {
    const homeItem = dockEl.querySelector('.dock-item[aria-label*="Dashboard"]');
    expect(homeItem).not.toBeNull();

    await DockManager.showTooltip(homeItem, 'home', 'Dashboard Home', '#i-globe', false, false);

    const badge = document.getElementById('dock-tooltip-badge');
    expect(badge.textContent).toBe('Desktop');

    const previewContent = document.getElementById('dock-tooltip-preview-content');
    const homeCard = previewContent.querySelector('.dock-preview-desktop-home');
    expect(homeCard).not.toBeNull();
    expect(homeCard.textContent).toContain('Desktop Workspace');
    expect(homeCard.textContent).toMatch(/\d+ active windows?/);
  });

  it('renders Notification Center summary feed preview with alerts', async () => {
    const notifItem = dockEl.querySelector('.dock-notif-btn');
    expect(notifItem).not.toBeNull();

    state.latestStats = {
      events: [
        { ts: Math.floor(Date.now() / 1000), level: 'error', title: 'Drive Warning', message: 'Temp elevated' },
        { ts: Math.floor(Date.now() / 1000) - 60, level: 'info', title: 'Backup Done', message: 'Snapshot saved' },
      ],
    };

    await DockManager.showTooltip(notifItem, 'notif', 'Notification Center', '#i-bell', false, false);

    const badge = document.getElementById('dock-tooltip-badge');
    expect(badge.textContent).toContain('UNREAD');

    const previewContent = document.getElementById('dock-tooltip-preview-content');
    const notifFeed = previewContent.querySelector('.dock-preview-notif-feed');
    expect(notifFeed).not.toBeNull();
    expect(notifFeed.textContent).toContain('Drive Warning');
    expect(notifFeed.textContent).toContain('Temp elevated');
    expect(notifFeed.querySelector('.dkp-head-count').textContent).toBe('1 in all'); // the finished backup is in the Event Log, not the bell
  });

  it('dynamically computes arrow offset --arrow-x to point directly at dock items', async () => {
    const mgmtItem = dockEl.querySelector('[data-window-id="management"]');
    mgmtItem.getBoundingClientRect = () => ({
      left: 350,
      top: 800,
      width: 48,
      height: 48,
      right: 398,
      bottom: 848,
    });

    await DockManager.showTooltip(mgmtItem, 'management', 'Mission Control', '#i-management', false, false);

    const tooltip = document.getElementById('dock-hover-tooltip');
    const arrowX = tooltip.style.getPropertyValue('--arrow-x');
    expect(arrowX).toBeTruthy();
    expect(arrowX).toMatch(/\d+px/);
  });

  it('accurately centers live preview and clears desktop window offsets (left, top, margin) on cloned windows', async () => {
    // Simulate Containers window dragged to custom coordinates on desktop
    const containersWin = document.getElementById('containers-manager-window');
    containersWin.style.left = '450px';
    containersWin.style.top = '180px';
    containersWin.style.margin = '20px';
    containersWin.style.width = '1040px';
    containersWin.style.height = '660px';

    const containersItem = dockEl.querySelector('[data-window-id="containers"]');
    await DockManager.showTooltip(containersItem, 'containers', 'Containers', '#i-chip', false, false);

    const previewContent = document.getElementById('dock-tooltip-preview-content');
    const liveContainer = previewContent.querySelector('.dock-preview-live-container');
    expect(liveContainer).not.toBeNull();

    const scaler = liveContainer.querySelector('.dock-preview-live-scaler');
    expect(scaler).not.toBeNull();

    // Verify scaler horizontal centering:
    // origW=1040, origH=660, scale = min(251/1040, 150/660) = 150/660 = 0.22727
    // scaledW = 1040 * (150/660) = 236.4 -> leftOffset = Math.round((251 - 236.4)/2) = 7px
    expect(scaler.style.left).toBe('7px');
    expect(scaler.style.top).toBe('0px');

    // Cloned window must have left, top, margin, transform reset to 0 / none so it is not shifted to bottom-right
    const clonedWin = scaler.querySelector('.dock-cloned-preview-win');
    expect(clonedWin).not.toBeNull();
    expect(clonedWin.style.top).toBe('0px');
    expect(clonedWin.style.left).toBe('0px');
    expect(clonedWin.style.right).toBe('auto');
    expect(clonedWin.style.bottom).toBe('auto');
    expect(clonedWin.style.margin).toBe('0px');
    expect(clonedWin.style.transform).toBe('none');
  });
});
