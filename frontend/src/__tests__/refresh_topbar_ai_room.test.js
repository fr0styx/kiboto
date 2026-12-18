/**
 * The top bar's pills sit at its right edge: the AI pill's label going from "NPU + GPU" to "GPU RUN" and
 * back with the chips' load moved every pill and button left of it. The label keeps the room of the
 * widest one this machine can show, from the first frame of a refresh too.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { KibotoEventBus } from '../event-bus.js';
import { drawKept, readHints } from '../boot-hints.js';
import { initWidgets } from '../components/widgets.js';
import { api } from '../api.js';
import { state } from '../state.js';
import { readStyleCss } from './helpers/read-style-css.js';

const text = () => /** @type {HTMLElement} */ (document.getElementById('topbar-ai-accel-text'));
const emitStats = (stats) => {
  KibotoEventBus.emit('stats:updated', stats);
  vi.advanceTimersByTime(20);
};

beforeEach(() => {
  vi.restoreAllMocks();
  vi.useFakeTimers();
  state.latestStats = null;
  localStorage.clear();
  document.body.innerHTML = `
    <div class="suite-telemetry-pills">
      <div id="topbar-ai-accel-pill" class="suite-pill">
        <span class="pulse-dot" id="topbar-ai-accel-dot"></span>
        <span>AI</span>: <strong id="topbar-ai-accel-text">—</strong>
      </div>
    </div>
    <div id="desktop-widgets-container"></div>`;
  // a label is as wide as its letters, 8 px each
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function () {
    const width = (this.textContent || '').length * 8;
    return /** @type {DOMRect} */ ({ width, height: 16, top: 0, left: 0, right: width, bottom: 16, x: 0, y: 0 });
  });
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  document.documentElement.classList.remove('has-auth-session');
});

describe('the AI pill keeps its room', () => {
  it('as wide as its widest label while the chips work and rest, and from the first frame after a refresh', () => {
    vi.spyOn(api, 'get').mockResolvedValue({ events: [] });
    localStorage.setItem('kiboto_desktop_owner', 'u-sam');
    document.documentElement.classList.add('has-auth-session');
    initWidgets();

    emitStats({ npu: { present: true, util_pct: 0 }, gpu: { present: true, util_pct: 0 } });
    expect(text().textContent).toBe('NPU + GPU');
    expect(text().style.minWidth).toBe('72px'); // "NPU + GPU", the widest of the four
    emitStats({ npu: { present: true, util_pct: 0 }, gpu: { present: true, util_pct: 40 } });
    expect(text().textContent).toBe('GPU RUN');
    expect(text().style.minWidth).toBe('72px');
    expect(readHints().aiRoom).toBe(72);
    expect(document.querySelectorAll('#topbar-ai-accel-pill > strong')).toHaveLength(1); // the probe is gone

    // a refresh: the markup's dash, then the kept label and its room before the first paint
    text().textContent = '—';
    text().style.minWidth = '';
    drawKept();
    expect(text().textContent).toBe('NPU + GPU');
    expect(text().style.minWidth).toBe('72px');
  });

  it('a machine with only a graphics chip keeps the room of "GPU RUN"', () => {
    vi.spyOn(api, 'get').mockResolvedValue({ events: [] });
    initWidgets();
    emitStats({ npu: { present: false }, gpu: { present: true, util_pct: 0 } });
    expect(text().textContent).toBe('GPU');
    expect(text().style.minWidth).toBe('56px');
  });

  it('the label is drawn as a box that can keep a width', () => {
    expect(readStyleCss().replace(/\/\*[\s\S]*?\*\//g, '')).toMatch(
      /#topbar-ai-accel-text\s*\{\s*display:\s*inline-block;?\s*\}/
    );
  });
});
