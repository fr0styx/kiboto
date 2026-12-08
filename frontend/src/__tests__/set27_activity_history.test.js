import { describe, it, expect } from 'vitest';
import markup from '../windows/management-window.html?raw';
import { SUBPANE_MAP } from '../components/management.js';
import { ADVANCED_ROUTES, ADVANCED_SECTIONS } from '../advanced.js';
import { applyAdvanced } from '../components/management/overview.js';

const doc = () => new DOMParser().parseFromString(markup, 'text/html');

describe('Performance opens on Right now; History is its second tab (SET-27 Activity 2, UI-16)', () => {
  it('Right now is the first tab and the one shown; the event log is the second, and left Settings', () => {
    const d = doc();
    const act = /** @type {HTMLElement} */ (d.getElementById('mgmt-sec-activity'));
    const tabs = [...act.querySelectorAll('.mgmt-inner-tab')].map(
      (t) => /** @type {HTMLElement} */ (t).dataset.tabTarget
    );
    expect(tabs).toEqual(['mgmt-pane-metrics', 'mgmt-pane-events']);
    const now = /** @type {HTMLElement} */ (act.querySelector('#mgmt-tab-now'));
    const history = /** @type {HTMLElement} */ (act.querySelector('#mgmt-tab-history'));
    expect([now.classList.contains('active'), now.getAttribute('aria-selected')]).toEqual([true, 'true']);
    expect([history.classList.contains('active'), history.getAttribute('aria-selected')]).toEqual([false, 'false']);
    expect(/** @type {HTMLElement} */ (act.querySelector('#mgmt-pane-metrics')).style.display).toBe('block');
    expect(/** @type {HTMLElement} */ (act.querySelector('#mgmt-pane-events')).style.display).toBe('none');
    expect(act.querySelector('#mgmt-pane-events #events-list')).not.toBeNull();
    expect(d.getElementById('mgmt-sec-system-group')?.querySelector('[data-tab-target="mgmt-pane-events"]')).toBeNull();
    // Right now shows with Advanced off too: a new owner saw only History (UI-16)
    expect(now.hasAttribute('data-advanced-tab') || now.hasAttribute('data-advanced-only')).toBe(false);
  });

  it('says "Right now" once in the tab, with the intro line under it and "Now" above the tiles', () => {
    const pane = /** @type {HTMLElement} */ (doc().getElementById('mgmt-pane-metrics'));
    // the tab, a section title and the tiles' heading all said it (8 Dec): the title went
    expect(pane.querySelector('.mgmt-card-intro-title')).toBeNull();
    expect(pane.querySelector('[data-i18n="mgmt.telemetry_desc"]')?.textContent).toBe(
      'What the server is doing now, and how busy it has been over time.'
    );
    expect(pane.querySelector('#act-now-title')?.textContent).toBe('Now');
  });

  it('the page, the sidebar and #/performance open Right now; a link to History still opens History', () => {
    expect(SUBPANE_MAP['mgmt-sec-activity']).toEqual({ section: 'mgmt-sec-activity', pane: 'mgmt-pane-metrics' });
    expect(SUBPANE_MAP['activity']).toEqual({ section: 'mgmt-sec-activity', pane: 'mgmt-pane-metrics' });
    expect(SUBPANE_MAP['mgmt-pane-events']).toEqual({ section: 'mgmt-sec-activity', pane: 'mgmt-pane-events' });
    expect(SUBPANE_MAP['mgmt-sec-events']).toEqual({ section: 'mgmt-sec-activity', pane: 'mgmt-pane-events' });
    expect(SUBPANE_MAP['mgmt-pane-metrics'].pane).toBe('mgmt-pane-metrics');
    expect(ADVANCED_ROUTES).not.toContain('activity');
    expect(ADVANCED_SECTIONS).not.toContain('mgmt-sec-activity');
  });

  it('Right now stays with Advanced off; only its expert details go', () => {
    const d = doc();
    document.body.innerHTML = d.getElementById('mgmt-sec-activity')?.outerHTML || '';
    applyAdvanced(false);
    expect(/** @type {HTMLElement} */ (document.getElementById('mgmt-tab-now')).hidden).toBe(false);
    for (const id of ['metrics-device-summary-strip', 'metrics-reset-zoom-btn']) {
      expect(document.getElementById(id)?.hasAttribute('data-advanced-only')).toBe(true);
    }
    expect(document.querySelector('.act-zoom-hint')?.hasAttribute('data-advanced-only')).toBe(true);
    expect(document.getElementById('right-now')?.hasAttribute('data-advanced-only')).toBe(false);
    expect(document.getElementById('metricsChart')?.closest('[data-advanced-only]')).toBeNull();
  });

  it('Over time opens on Processor and memory with no "All", and its row of values wraps', () => {
    const act = /** @type {HTMLElement} */ (doc().getElementById('mgmt-sec-activity'));
    const groups = [...act.querySelectorAll('.metrics-device-btn')].map(
      (b) => /** @type {HTMLElement} */ (b).dataset.metricGroup
    );
    expect(groups).toEqual(['system', 'disks', 'network', 'fans']);
    expect(act.querySelector('.metrics-device-btn.active')?.getAttribute('data-metric-group')).toBe('system');
    const strip = /** @type {HTMLElement} */ (act.querySelector('#metrics-device-summary-strip'));
    expect(strip.hasAttribute('data-side-scroll')).toBe(false); // it wraps: no bare sideways scrollbar
    expect(strip.hasAttribute('tabindex')).toBe(false);
  });
});
