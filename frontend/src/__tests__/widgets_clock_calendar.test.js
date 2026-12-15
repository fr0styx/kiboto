import { describe, it, expect, beforeEach, vi } from 'vitest';

// Calendar is an app of its own (D2): the widget opens it, at the day clicked
const calendarApp = vi.hoisted(() => ({ openCalendarApp: vi.fn() }));
vi.mock('../components/calendar-app/calendar-app.js', () => calendarApp);

import {
  openTimezoneModal,
  closeTimezoneModal,
  setupTimezoneModalEvents,
  openCalendarModal,
  setupWidgetSettingsEvents,
  applyWidgetConfig,
  loadWidgetConfig,
  saveWidgetConfig,
  initTimezoneControls,
} from '../components/widgets.js';
import { api } from '../api.js';

describe('Desktop Widgets - Time Clock & Calendar Interactivity', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();

    document.body.innerHTML = `
      <div id="desktop-widgets-container" class="pos-top-right glass-standard scale-normal">
        <!-- 1. Time Clock Widget -->
        <div class="desktop-widget" id="widget-clock" role="button" tabindex="0" title="Click to change timezone & clock format" style="cursor: pointer;">
          <div class="widget-header">
            <span class="widget-title">Time Clock</span>
            <span class="widget-badge" id="w-clock-tz" title="Click to toggle 12h/24h" style="cursor: pointer;">24H</span>
          </div>
          <div>
            <div id="w-clock-time">12:00<span id="w-clock-sec">:00</span></div>
            <span id="w-clock-ampm"></span>
            <div id="w-clock-date">Mon, Oct 19, 2026</div>
          </div>
        </div>

        <!-- 2. Calendar Widget -->
        <div class="desktop-widget" id="widget-calendar" title="Click to view notes, reminders & calendar sync" style="display: block; cursor: pointer;">
          <div class="widget-header">
            <span class="widget-title"><button type="button" id="w-cal-open">Calendar</button> <span class="widget-badge" id="w-cal-country-badge">US</span></span>
            <div>
              <button id="w-cal-prev">◀</button>
              <span class="widget-badge" id="w-cal-month">OCT 2026</span>
              <button id="w-cal-next">▶</button>
            </div>
          </div>
          <div id="w-calendar-grid" class="widget-calendar-grid">
            <div class="cal-day" data-day="19">19</div>
          </div>
          <div id="w-cal-glance-bar" class="cal-glance-bar" data-date-key="2026-10-12">
            <span>Oct 12: Columbus Day</span>
          </div>
        </div>
      </div>

      <!-- Timezone Modal -->
      <div id="modal-clock-timezone" class="smart-modal-backdrop" role="dialog" aria-modal="true" style="display: none;">
        <div class="smart-modal-window">
          <div class="smart-modal-header">
            <span class="smart-modal-title">Time zone and clock</span>
            <button class="win-btn close-btn" id="modal-clock-tz-close-btn" title="Close"></button>
          </div>
          <div class="smart-modal-body">
            <div id="modal-tz-preview-time">--:--</div>
            <div id="modal-tz-preview-sec">:--</div>
            <div id="modal-tz-preview-ampm"></div>
            <div id="modal-tz-preview-date">--</div>
            <div id="modal-tz-active-pill">Local Time (Auto)</div>
            <button type="button" id="btn-tz-fmt-12">12H</button>
            <button type="button" id="btn-tz-fmt-24">24H</button>
            <button type="button" id="btn-tz-use-browser">Use Local</button>
            <input type="text" id="tz-search-input" />
            <div id="tz-region-pills">
              <button type="button" class="tz-region-pill active" data-region="all">All</button>
              <button type="button" class="tz-region-pill" data-region="Americas">Americas</button>
            </div>
            <div id="tz-items-list"></div>
            <input type="text" id="tz-custom-input" />
            <button type="button" id="btn-tz-apply-custom">Apply</button>
            <button type="button" id="modal-clock-tz-cancel-btn">Cancel</button>
            <button type="button" id="modal-clock-tz-save-btn">Apply & Save</button>
          </div>
        </div>
      </div>
    `;

    loadWidgetConfig();
    saveWidgetConfig({
      widgets: { clock: true, calendar: true },
    });
    applyWidgetConfig();
    setupWidgetSettingsEvents();
    setupTimezoneModalEvents();
    calendarApp.openCalendarApp.mockClear();

    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url.includes('/api/calendar/events')) return { events: [] };
      if (url.includes('/api/calendar/feeds')) return { feeds: [] };
      return {};
    });
  });

  describe('Time Clock Widget & Timezone Modal', () => {
    it('opens timezone modal with .open class and display:flex when openTimezoneModal() is called', () => {
      const modal = document.getElementById('modal-clock-timezone');
      expect(modal.classList.contains('open')).toBe(false);
      expect(modal.style.display).toBe('none');

      openTimezoneModal();

      expect(modal.classList.contains('open')).toBe(true);
      expect(modal.style.display).toBe('flex');
    });

    it('removes .open class and sets display:none when closeTimezoneModal() is called', () => {
      const modal = document.getElementById('modal-clock-timezone');
      openTimezoneModal();
      expect(modal.classList.contains('open')).toBe(true);

      closeTimezoneModal();
      expect(modal.classList.contains('open')).toBe(false);
      expect(modal.style.display).toBe('none');
    });

    it('opens modal when clicking on the #widget-clock container', () => {
      const wClock = document.getElementById('widget-clock');
      const modal = document.getElementById('modal-clock-timezone');

      wClock.click();

      expect(modal.classList.contains('open')).toBe(true);
      expect(modal.style.display).toBe('flex');
    });

    it('opens modal when clicking child elements of #widget-clock (time text)', () => {
      const timeEl = document.getElementById('w-clock-time');
      const modal = document.getElementById('modal-clock-timezone');

      timeEl.click();

      expect(modal.classList.contains('open')).toBe(true);
      expect(modal.style.display).toBe('flex');
    });

    it('closes modal when clicking the close button (#modal-clock-tz-close-btn)', () => {
      const modal = document.getElementById('modal-clock-timezone');
      const closeBtn = document.getElementById('modal-clock-tz-close-btn');

      openTimezoneModal();
      expect(modal.classList.contains('open')).toBe(true);

      closeBtn.click();
      expect(modal.classList.contains('open')).toBe(false);
      expect(modal.style.display).toBe('none');
    });

    it('Undo (#modal-clock-tz-cancel-btn) puts the saved choice back and keeps the card open (NUX-8)', () => {
      const modal = document.getElementById('modal-clock-timezone');
      const cancelBtn = document.getElementById('modal-clock-tz-cancel-btn');

      openTimezoneModal();
      document.getElementById('tz-items-list').querySelector('[data-tz-id="UTC"]').click();
      cancelBtn.click();

      expect(modal.classList.contains('open')).toBe(true);
      expect(document.querySelector('#tz-items-list [aria-selected="true"]').dataset.tzId).toBe('auto');
    });

    it('closes modal when clicking directly on the backdrop overlay', () => {
      const modal = document.getElementById('modal-clock-timezone');
      openTimezoneModal();

      modal.dispatchEvent(new MouseEvent('click', { bubbles: true }));

      expect(modal.classList.contains('open')).toBe(false);
      expect(modal.style.display).toBe('none');
    });

    it('closes modal when pressing the Escape key', () => {
      const modal = document.getElementById('modal-clock-timezone');
      openTimezoneModal();
      expect(modal.classList.contains('open')).toBe(true);

      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));

      expect(modal.classList.contains('open')).toBe(false);
      expect(modal.style.display).toBe('none');
    });

    it('toggles 12H/24H format on #w-clock-tz badge click with stopPropagation without opening modal', () => {
      const tzBadge = document.getElementById('w-clock-tz');
      const modal = document.getElementById('modal-clock-timezone');

      tzBadge.click();

      // Badge toggles format, should NOT open the timezone modal
      expect(modal.classList.contains('open')).toBe(false);
      expect(modal.style.display).toBe('none');
    });
  });

  describe('Calendar Widget opens the Calendar app', () => {
    const opened = () => calendarApp.openCalendarApp.mock.calls.map((c) => c[0]);

    it('openCalendarModal() opens the app, never Settings', async () => {
      window.openManagementWindow = vi.fn();
      openCalendarModal();
      await vi.waitFor(() => expect(opened()).toEqual([{ day: '' }]));
      openCalendarModal('2026-10-19');
      await vi.waitFor(() => expect(opened().at(-1)).toEqual({ day: '2026-10-19' }));
      expect(window.openManagementWindow).not.toHaveBeenCalled();
    });

    it('a click on a day opens the app on that day', async () => {
      const dayCell = /** @type {HTMLElement} */ (
        document.querySelector('#w-calendar-grid .cal-day[data-day]:not(.cal-other-month)')
      );
      dayCell.click();
      const dd = String(dayCell.dataset.day).padStart(2, '0');
      await vi.waitFor(() => expect(opened().at(-1)?.day).toMatch(new RegExp(`^\\d{4}-\\d{2}-${dd}$`)));
    });

    it('a day of the next or last month opens that month', async () => {
      const other = /** @type {HTMLElement | null} */ (
        document.querySelector('#w-calendar-grid .cal-day.cal-other-month')
      );
      if (!other) return; // a month that fills its weeks exactly
      other.click();
      await vi.waitFor(() => expect(opened().length).toBe(1));
      expect(opened()[0].day).toMatch(/^\d{4}-\d{2}-\d{2}$/);
    });

    it('the holiday line and the rest of the widget open it too, and its title button does', async () => {
      const glance = document.getElementById('w-cal-glance-bar');
      glance.dataset.dateKey = '2026-10-12';
      glance.click();
      await vi.waitFor(() => expect(opened().at(-1)).toEqual({ day: '2026-10-12' }));
      document.getElementById('widget-calendar').click();
      await vi.waitFor(() => expect(opened().length).toBe(2));
      // the widget is no button around buttons (A11-UX-21): its title is the one that opens it (Enter clicks it)
      expect(document.getElementById('widget-calendar').hasAttribute('role')).toBe(false);
      expect(document.getElementById('widget-calendar').hasAttribute('tabindex')).toBe(false);
      document.getElementById('w-cal-open').click();
      await vi.waitFor(() => expect(opened().length).toBe(3));
    });

    it('does not open when navigating months with prev/next buttons', async () => {
      document.getElementById('w-cal-prev').click();
      document.getElementById('w-cal-next').click();
      await new Promise((r) => setTimeout(r, 20));
      expect(opened()).toEqual([]);
    });
  });

  describe('Mission Control In-Flow Routing & Controls Initialization', () => {
    it('calls window.openManagementWindow with correct section and subtab when openTimezoneModal is invoked', () => {
      const openMgmtSpy = vi.fn();
      window.openManagementWindow = openMgmtSpy;

      openTimezoneModal();

      expect(openMgmtSpy).toHaveBeenCalledWith('mgmt-sec-system-group', 'mgmt-pane-language'); // Settings since APP-C
    });

    it('initializes timezone list and clock preview with initTimezoneControls without crashing', () => {
      expect(() => initTimezoneControls()).not.toThrow();

      const timeEl = document.getElementById('modal-tz-preview-time');
      expect(timeEl.textContent).not.toBe('--:--');
      expect(timeEl.textContent).toMatch(/\d{1,2}:\d{2}/);

      const tzList = document.getElementById('tz-items-list');
      expect(tzList.children.length).toBeGreaterThan(0);
    });
  });
});
