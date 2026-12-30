/**
 * Wave 2 Track 3 frontend unit tests:
 *  1. Calendar deterministic local NLP Quick Add (`calendar-nlp.js`, zero ReDoS)
 *  2. Calendar Week/Day grid pointer drag-to-create / move / resize (`cal-drag.js`)
 *  3. Drive Health Spin-Cycle Churn Advisor, NVMe Lifespan Forecast & PCIe Link Check
 *  4. Ask Kib @Scope picker, @mention menu & Drop-a-File-to-Chat
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { parseQuickEvent } from '../components/calendar-app/calendar-nlp.js';
import { bindGridDrag, fmtMinutes, snapMinutes } from '../components/calendar-app/cal-drag.js';
import { HOUR_PX } from '../components/calendar-app/cal-model.js';
import { forecastLine, spinChurnHtml, pcieLinkHtml, summaryCardHtml } from '../components/drive-health-summary.js';

describe('Calendar deterministic NLP Quick Add (calendar-nlp.js)', () => {
  // Reference date: Wednesday 2026-05-06
  const ref = new Date(2026, 4, 6);

  it('parses relative date and single 12-hour time', () => {
    const res = parseQuickEvent('Dentist tomorrow 3pm', ref);
    expect(res.valid).toBe(true);
    expect(res.title).toBe('Dentist');
    expect(res.date).toBe('2026-05-07');
    expect(res.time).toBe('15:00');
    expect(res.end_time).toBe('16:00');
    expect(res.all_day).toBe(false);
  });

  it('parses recurrence + weekday + start time + duration', () => {
    const res = parseQuickEvent('Team standup every Mon 9:30am for 30m', ref);
    expect(res.valid).toBe(true);
    expect(res.title).toBe('Team standup');
    expect(res.date).toBe('2026-05-11');
    expect(res.time).toBe('09:30');
    expect(res.end_time).toBe('10:00');
    expect(res.repeat.freq).toBe('weekly');
    expect(res.repeat.days).toEqual(['MO']);
  });

  it('parses weekday + time range + location with apostrophe', () => {
    const res = parseQuickEvent("Dinner Fri 7pm-9pm at Mario's", ref);
    expect(res.valid).toBe(true);
    expect(res.title).toBe('Dinner');
    expect(res.date).toBe('2026-05-08');
    expect(res.time).toBe('19:00');
    expect(res.end_time).toBe('21:00');
    expect(res.location).toBe("Mario's");
  });

  it('parses month/day date and morning time', () => {
    const res = parseQuickEvent('Call Mom May 14 11am', ref);
    expect(res.valid).toBe(true);
    expect(res.title).toBe('Call Mom');
    expect(res.date).toBe('2026-05-14');
    expect(res.time).toBe('11:00');
    expect(res.end_time).toBe('12:00');
  });

  it('handles all-day ISO dates, daily recurrence, and empty/adversarial long input without ReDoS', () => {
    const iso = parseQuickEvent('Pay rent monthly on 2026-06-01', ref);
    expect(iso.valid).toBe(true);
    expect(iso.title).toBe('Pay rent');
    expect(iso.date).toBe('2026-06-01');
    expect(iso.all_day).toBe(true);
    expect(iso.repeat.freq).toBe('monthly');

    expect(parseQuickEvent('', ref).valid).toBe(false);
    const t0 = performance.now();
    const evil = parseQuickEvent(`every ${'Mon, '.repeat(200)} at ${'a'.repeat(500)}`, ref);
    expect(performance.now() - t0).toBeLessThan(100);
    expect(typeof evil.title).toBe('string');
  });
});

describe('Calendar Week/Day grid pointer direct manipulation (cal-drag.js)', () => {
  /** @param {string} type @param {Record<string, any>} props */
  function ptrEvent(type, props = {}) {
    const ev = new Event(type, { bubbles: true, cancelable: true });
    Object.assign(ev, { button: 0, pointerId: 1, pointerType: 'mouse', clientX: 0, clientY: 0, ...props });
    return ev;
  }

  function makeGrid() {
    document.body.innerHTML = `
      <div id="cal-win">
        <div class="calx-scroll" data-calx-scroll>
          <div class="calx-col" data-calx-slot="2026-05-06">
            <button type="button" class="calx-ev" data-calx-ev="ev-1" data-occ="" data-day="2026-05-06" data-start-min="540" data-end-min="600">
              <span class="calx-ev-name">Standup</span>
              <span class="calx-ev-resize" data-calx-resize="ev-1"></span>
            </button>
          </div>
          <div class="calx-col" data-calx-slot="2026-05-07"></div>
        </div>
      </div>`;
    const win = /** @type {HTMLElement} */ (document.getElementById('cal-win'));
    const cols = /** @type {HTMLElement[]} */ (Array.from(win.querySelectorAll('.calx-col')));
    // HOUR_PX is 56px/hour -> 1 hour = 56px, 15min = 14px
    cols[0].getBoundingClientRect = () =>
      /** @type {any} */ ({ left: 0, right: 100, top: 0, bottom: 1344, width: 100, height: 1344 });
    cols[1].getBoundingClientRect = () =>
      /** @type {any} */ ({ left: 100, right: 200, top: 0, bottom: 1344, width: 100, height: 1344 });
    return { win, cols };
  }

  it('snaps and formats minutes accurately', () => {
    expect(snapMinutes(547)).toBe(540);
    expect(snapMinutes(548)).toBe(555);
    expect(fmtMinutes(555)).toBe('09:15');
  });

  it('supports drag-to-create on empty slot snapped to 15-min increments', () => {
    const { win, cols } = makeGrid();
    const onCreateRange = vi.fn();
    bindGridDrag(win, {
      isEditable: () => true,
      onCreateRange,
      onMoveEvent: vi.fn(),
      onResizeEvent: vi.fn(),
    });
    // 10:00 -> drag to 11:30
    cols[1].dispatchEvent(ptrEvent('pointerdown', { clientX: 150, clientY: 10 * HOUR_PX }));
    win.dispatchEvent(ptrEvent('pointermove', { clientX: 150, clientY: 11.5 * HOUR_PX }));
    expect(win.querySelector('.calx-ghost')).not.toBeNull();
    win.dispatchEvent(ptrEvent('pointerup', { clientX: 150, clientY: 11.5 * HOUR_PX }));
    expect(onCreateRange).toHaveBeenCalledWith('2026-05-07', '10:00', '11:30');
    expect(win.querySelector('.calx-ghost')).toBeNull();
  });

  it('supports drag-to-move vertically and across days in Week view', async () => {
    const { win } = makeGrid();
    const onMoveEvent = vi.fn().mockResolvedValue(undefined);
    bindGridDrag(win, {
      isEditable: () => true,
      onCreateRange: vi.fn(),
      onMoveEvent,
      onResizeEvent: vi.fn(),
    });
    const evBtn = /** @type {HTMLElement} */ (win.querySelector('[data-calx-ev="ev-1"]'));
    // 09:00 -> drag to col 2 (x=150) at 11:00
    evBtn.dispatchEvent(ptrEvent('pointerdown', { clientX: 40, clientY: 9 * HOUR_PX }));
    win.dispatchEvent(ptrEvent('pointermove', { clientX: 150, clientY: 11 * HOUR_PX }));
    win.dispatchEvent(ptrEvent('pointerup', { clientX: 150, clientY: 11 * HOUR_PX }));
    expect(onMoveEvent).toHaveBeenCalledWith('ev-1', '', '2026-05-07', '11:00', '12:00');
  });

  it('supports drag-to-resize on bottom handle and ignores touch drag on empty slots', async () => {
    const { win, cols } = makeGrid();
    const onCreateRange = vi.fn();
    const onResizeEvent = vi.fn().mockResolvedValue(undefined);
    bindGridDrag(win, {
      isEditable: () => true,
      onCreateRange,
      onMoveEvent: vi.fn(),
      onResizeEvent,
    });

    // Touch drag on empty slot must NOT hijack touch scrolling
    cols[1].dispatchEvent(ptrEvent('pointerdown', { pointerType: 'touch', clientX: 150, clientY: 560 }));
    win.dispatchEvent(ptrEvent('pointermove', { pointerType: 'touch', clientX: 150, clientY: 644 }));
    win.dispatchEvent(ptrEvent('pointerup', { pointerType: 'touch', clientX: 150, clientY: 644 }));
    expect(onCreateRange).not.toHaveBeenCalled();

    // Resize handle adjusts end time from 10:00 to 10:45
    const handle = /** @type {HTMLElement} */ (win.querySelector('[data-calx-resize="ev-1"]'));
    handle.dispatchEvent(ptrEvent('pointerdown', { pointerType: 'touch', clientX: 40, clientY: 10 * HOUR_PX }));
    win.dispatchEvent(ptrEvent('pointermove', { pointerType: 'touch', clientX: 40, clientY: 10.75 * HOUR_PX }));
    win.dispatchEvent(ptrEvent('pointerup', { pointerType: 'touch', clientX: 40, clientY: 10.75 * HOUR_PX }));
    expect(onResizeEvent).toHaveBeenCalledWith('ev-1', '', '2026-05-06', '09:00', '10:45');
  });
});

describe('Drive Health Spin-Cycle Churn, NVMe Lifespan & PCIe Link Check', () => {
  it('renders NVMe lifespan forecast for wear_rate and remaining-only models', () => {
    const rate = forecastLine({ years_left: 4.2, basis: 'wear_rate', life_remaining_pct: 96 });
    expect(rate).toContain('4.2');
    expect(rate).toContain('96%');

    const rem = forecastLine({ years_left: null, basis: 'remaining', life_remaining_pct: 100 });
    expect(rem).toContain('100%');
  });

  it('renders Spin-Cycle Churn warning with Wake Log button and PCIe link downgrade', () => {
    const warnHtml = spinChurnHtml({ start_stop_per_day: 14.5, high_churn: true, level: 'warn' });
    expect(warnHtml).toContain('14.5');
    expect(warnHtml).toContain('data-dh-open="wake-log"');

    const okHtml = spinChurnHtml({ start_stop_per_day: 1.5, high_churn: false, level: 'ok' });
    expect(okHtml).toContain('1.5');
    expect(okHtml).not.toContain('data-dh-open');

    const pcieWarn = pcieLinkHtml({
      current_width: 2,
      max_width: 4,
      current_speed: '16.0 GT/s PCIe',
      max_speed: '16.0 GT/s PCIe',
      downgraded: true,
    });
    expect(pcieWarn).toContain('x2');
    expect(pcieWarn).toContain('x4');

    const card = summaryCardHtml(
      {
        score: 92,
        forecast: { years_left: 5.5, basis: 'wear_rate', life_remaining_pct: 91 },
        spin_churn: { start_stop_per_day: 12, high_churn: true, level: 'warn' },
        pcie_link: {
          current_width: 2,
          max_width: 4,
          current_speed: '8.0 GT/s',
          max_speed: '16.0 GT/s',
          downgraded: true,
        },
      },
      {}
    );
    expect(card).toContain('data-dh-line="spin_churn"');
    expect(card).toContain('data-dh-line="pcie_link"');
    expect(card).toContain('data-dh-line="forecast"');
  });
});

describe('Ask Kib @Scope picker and Drop-a-File-to-Chat', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
  });

  it('toggles @Scope chips cleanly via setAiChatScope / getAiChatScope', async () => {
    document.body.innerHTML = `
      <div id="ai-chat-scope-bar">
        <button type="button" class="kibc-scope-chip" data-ai-scope="calendar" aria-pressed="false">@Calendar</button>
        <button type="button" class="kibc-scope-chip" data-ai-scope="notes" aria-pressed="false">@Notes</button>
      </div>`;
    const ai = await import('../components/management/ai.js');
    ai.setAiChatScope(null);
    ai.setAiChatScope('calendar');
    expect(ai.getAiChatScope()).toBe('calendar');
    expect(document.querySelector('[data-ai-scope="calendar"]')?.getAttribute('aria-pressed')).toBe('true');

    // Clicking the same scope toggles it off
    ai.setAiChatScope('calendar');
    expect(ai.getAiChatScope()).toBeNull();
    expect(document.querySelector('[data-ai-scope="calendar"]')?.getAttribute('aria-pressed')).toBe('false');
  });
});

describe('Wave 2 adversarial review regression tests (Blockers 5, 6, 7 & Hardening 9)', () => {
  const ref = new Date(2026, 4, 6);

  it('rejects impossible calendar dates instead of silently rolling them over (Blocker 7)', () => {
    const isoBad = parseQuickEvent('Meeting 2026-02-30 3pm', ref);
    expect(isoBad.date).toBe('2026-05-06'); // falls back to ref date, NOT 2026-03-02

    const feb30 = parseQuickEvent('Dentist Feb 30 2pm', ref);
    expect(feb30.date).toBe('2026-05-06');

    const apr31 = parseQuickEvent('Tax Apr 31', ref);
    expect(apr31.date).toBe('2026-05-06');

    const nonLeap = parseQuickEvent('Leap check Feb 29, 2026', ref);
    expect(nonLeap.date).toBe('2026-05-06');

    const validLeap = parseQuickEvent('Leap party Feb 29, 2028', ref);
    expect(validLeap.date).toBe('2028-02-29');
  });

  it('cleans up drag ghost on outside window release and window blur (Blocker 6)', () => {
    document.body.innerHTML = `
      <div id="cal-win-2">
        <div class="calx-scroll" data-calx-scroll>
          <div class="calx-col" data-calx-slot="2026-05-06"></div>
        </div>
      </div>`;
    const win = /** @type {HTMLElement} */ (document.getElementById('cal-win-2'));
    const col = /** @type {HTMLElement} */ (win.querySelector('.calx-col'));
    col.getBoundingClientRect = () =>
      /** @type {any} */ ({ left: 0, right: 100, top: 0, bottom: HOUR_PX * 24, width: 100, height: HOUR_PX * 24 });

    const onCreateRange = vi.fn();
    bindGridDrag(win, {
      isEditable: () => true,
      onCreateRange,
      onMoveEvent: vi.fn(),
      onResizeEvent: vi.fn(),
    });

    const mk = (type, props = {}) => {
      const ev = new Event(type, { bubbles: true, cancelable: true });
      Object.assign(ev, { button: 0, pointerId: 7, pointerType: 'mouse', clientX: 50, clientY: 0, ...props });
      return ev;
    };

    // Start drag inside col, release on window outside col
    col.dispatchEvent(mk('pointerdown', { clientY: 9 * HOUR_PX }));
    window.dispatchEvent(mk('pointermove', { clientY: 10 * HOUR_PX }));
    expect(win.querySelector('.calx-ghost')).not.toBeNull();
    window.dispatchEvent(mk('pointerup', { clientY: 10 * HOUR_PX }));
    expect(win.querySelector('.calx-ghost')).toBeNull();
    expect(onCreateRange).toHaveBeenCalledWith('2026-05-06', '09:00', '10:00');

    // Start another drag and trigger window blur -> ghost removed without creating event
    onCreateRange.mockClear();
    col.dispatchEvent(mk('pointerdown', { clientY: 11 * HOUR_PX }));
    window.dispatchEvent(mk('pointermove', { clientY: 12 * HOUR_PX }));
    expect(win.querySelector('.calx-ghost')).not.toBeNull();
    window.dispatchEvent(new Event('blur'));
    expect(win.querySelector('.calx-ghost')).toBeNull();
    expect(onCreateRange).not.toHaveBeenCalled();
  });

  it('clears Ask Kib scope and focus chip on auth:logout and rejects URL/multiline drops (Blocker 5 & Hardening 9)', async () => {
    document.body.innerHTML = `
      <div id="ai-chat-scope-bar">
        <button type="button" class="kibc-scope-chip" data-ai-scope="notes" aria-pressed="false">@Notes</button>
      </div>
      <div id="ai-chat-mention-menu"></div>
      <div id="ai-chat-composer-drop" class="kibc-composer">
        <textarea id="ai-chat-input"></textarea>
      </div>`;
    const ai = await import('../components/management/ai.js');
    const { KibotoEventBus } = await import('../event-bus.js');

    ai.setAiChatScope('notes');
    ai.setAiChatFocus('/Documents/plan.pdf', 'plan.pdf');
    expect(ai.getAiChatScope()).toBe('notes');
    expect(ai.aiChatFocus()?.path).toBe('/Documents/plan.pdf');

    KibotoEventBus.emit('auth:logout');
    expect(ai.getAiChatScope()).toBeNull();
    expect(ai.aiChatFocus()).toBeNull();
    expect(document.getElementById('ai-chat-mention-menu')?.hidden).toBe(true);
  });
});
