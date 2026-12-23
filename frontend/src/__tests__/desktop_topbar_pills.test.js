import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { KibotoEventBus } from '../event-bus.js';
import { drawKept, readHints } from '../boot-hints.js';
import { initWidgets } from '../components/widgets.js';
import { fetchAndRenderAiStatus, updateAiReindexProgress } from '../components/management/ai.js';
import { api } from '../api.js';
import { state } from '../state.js';
import { readStyleCss } from './helpers/read-style-css.js';

function declared(css, selector) {
  const out = {};
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const re = new RegExp(`(?:^|[}\\s])${escaped}\\s*\\{([^}]*)\\}`, 'g');
  for (const m of css.matchAll(re)) {
    for (const part of m[1].split(';')) {
      const i = part.indexOf(':');
      if (i > 0) out[part.slice(0, i).trim()] = part.slice(i + 1).trim();
    }
  }
  return out;
}

describe('desktop topbar pills: uniform typography, UPS order & AI live status', () => {
  const css = readStyleCss().replace(/\/\*[\s\S]*?\*\//g, '');

  const emitStats = (stats) => {
    KibotoEventBus.emit('stats:updated', stats);
    vi.advanceTimersByTime(20);
  };

  beforeEach(() => {
    vi.restoreAllMocks();
    vi.useFakeTimers();
    state.latestStats = null;
    localStorage.clear();
    sessionStorage.clear();
    document.body.innerHTML = `
      <div class="suite-telemetry-pills">
        <button id="topbar-security-pill" type="button" class="suite-pill hidden">
          <span class="pulse-dot" id="topbar-security-dot"></span>
          <span>Security</span>: <strong id="topbar-security-count">—</strong>
        </button>
        <div id="topbar-ai-accel-pill" class="suite-pill">
          <span class="pulse-dot" id="topbar-ai-accel-dot"></span>
          <span>AI</span>: <strong id="topbar-ai-accel-text">—</strong>
        </div>
        <div id="topbar-ups-pill" class="suite-pill hidden">
          <span class="pulse-dot" id="topbar-ups-dot"></span>
          <span>UPS</span>: <strong id="topbar-ups-text">—</strong>
        </div>
      </div>
      <div id="desktop-widgets-container">
        <div id="w-ai-reindex-strip" style="display:none">
          <div id="w-ai-reindex-bar"></div>
          <span id="w-ai-reindex-pct"></span>
          <span id="w-ai-reindex-chunks"></span>
          <span id="w-ai-reindex-eta"></span>
        </div>
      </div>
    `;
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('gives button and div .suite-pill elements matching typography without font:inherit override on #topbar-security-pill', () => {
    const pill = declared(css, '.suite-pill');
    expect(pill['font-family']).toBe('inherit');
    expect(pill['font-size']).toBe('var(--kb-fs-xs)');
    expect(pill['line-height']).toBe('normal');

    const sec = declared(css, '#topbar-security-pill');
    expect(sec.cursor).toBe('pointer');
    expect(sec.font).toBeUndefined();

    const sync = declared(css, '#topbar-sync-pill');
    expect(sync.cursor).toBe('pointer');
    expect(sync.font).toBeUndefined();
  });

  it('removes AI pill, puts #topbar-jobs-btn directly left of #suite-lang-select, and uses 2-letter language codes', () => {
    const html = readFileSync(resolve(process.cwd(), 'frontend/index.html'), 'utf8');
    const doc = new DOMParser().parseFromString(html, 'text/html');
    const pills = doc.querySelector('.suite-telemetry-pills');
    expect(pills).not.toBeNull();
    const ids = [...pills.children].map((el) => el.id);
    expect(ids).not.toContain('topbar-ai-accel-pill');
    const secIdx = ids.indexOf('topbar-security-pill');
    const upsIdx = ids.indexOf('topbar-ups-pill');
    const jobsIdx = ids.indexOf('topbar-jobs-btn');
    const langIdx = ids.indexOf('suite-lang-select');
    expect(secIdx).toBeGreaterThan(-1);
    expect(upsIdx).toBe(secIdx + 1);
    expect(jobsIdx).toBe(upsIdx + 1);
    expect(langIdx).toBe(jobsIdx + 1);

    const langSelect = doc.getElementById('suite-lang-select');
    expect(langSelect).not.toBeNull();
    const labels = [...langSelect.querySelectorAll('option')].map((o) => o.textContent.trim());
    expect(labels).toEqual(['EN', 'DE', 'ZH', 'FR', 'ES']);
  });

  it('updates #topbar-ai-accel-text and dot from live stats across all hardware states even when widgets are hidden', () => {
    vi.spyOn(api, 'get').mockResolvedValue({ events: [] });
    initWidgets();
    const topText = document.getElementById('topbar-ai-accel-text');
    const topDot = document.getElementById('topbar-ai-accel-dot');
    document.getElementById('desktop-widgets-container').style.display = 'none';

    const cases = [
      {
        stats: { npu: { present: true, util_pct: 40 }, gpu: { present: true, util_pct: 60 } },
        label: 'DUAL RUN',
        bg: 'var(--kb-ai-dot, var(--brand))',
        shadow: 'var(--kb-ai-glow, 0 0 6px var(--brand))',
      },
      {
        stats: { npu: { present: true, util_pct: 25 }, gpu: { present: true, util_pct: 0 } },
        label: 'NPU RUN',
        bg: 'var(--kb-ai-dot, var(--brand))',
        shadow: 'var(--kb-ai-glow, 0 0 6px var(--brand))',
      },
      {
        stats: {
          npu: { present: true, util_pct: 0 },
          gpu: { present: true, util_pct: 0 },
          ai_active: true,
          ai_accelerator: 'npu',
        },
        label: 'NPU RUN',
        bg: 'var(--kb-ai-dot, var(--brand))',
        shadow: 'var(--kb-ai-glow, 0 0 6px var(--brand))',
      },
      {
        stats: { npu: { present: false }, gpu: { present: true, util_pct: 35 } },
        label: 'GPU RUN',
        bg: 'var(--kb-text-ai)',
        shadow: 'var(--kb-ai-glow, 0 0 6px var(--kb-text-ai))',
      },
      {
        stats: {
          npu: { present: false },
          gpu: { present: true, util_pct: 0 },
          ai_active: true,
          ai_accelerator: 'arc',
        },
        label: 'GPU RUN',
        bg: 'var(--kb-text-ai)',
        shadow: 'var(--kb-ai-glow, 0 0 6px var(--kb-text-ai))',
      },
      {
        stats: { npu: { present: true, util_pct: 0 }, gpu: { present: true, util_pct: 0 } },
        label: 'NPU + GPU',
        bg: 'var(--kb-ai-dot, var(--ok2))',
        shadow: 'var(--kb-ai-glow, 0 0 6px var(--ok2))',
      },
      {
        stats: { npu: { present: true, util_pct: 0 }, gpu: { present: false } },
        label: 'NPU',
        bg: 'var(--kb-ai-dot, var(--brand))',
        shadow: 'var(--kb-ai-glow, 0 0 6px var(--brand))',
      },
      {
        stats: { npu: { present: false }, gpu: { present: true, util_pct: 0 } },
        label: 'GPU',
        bg: 'var(--kb-text-ai)',
        shadow: 'var(--kb-ai-glow, 0 0 6px var(--kb-text-ai))',
      },
      {
        stats: { npu: { present: false }, gpu: { present: false } },
        label: 'CPU',
        bg: 'var(--muted)',
        shadow: 'none',
      },
    ];

    for (const c of cases) {
      emitStats(c.stats);
      expect(topText.textContent).toBe(c.label);
      expect(topDot.style.background).toBe(c.bg);
      expect(topDot.style.boxShadow).toBe(c.shadow);
    }
  });

  it('preserves management/ai.js detailed status across idle ticks and refreshes cleanly after re-indexing', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ events: [] });
    initWidgets();
    const topText = document.getElementById('topbar-ai-accel-text');
    const topDot = document.getElementById('topbar-ai-accel-dot');

    // Initial idle stats populate compact label immediately
    emitStats({
      npu: { present: true, util_pct: 0 },
      gpu: { present: true, util_pct: 0 },
    });
    expect(topText.textContent).toBe('NPU + GPU');
    expect(topText.dataset.aiDetailed).toBeUndefined();

    // Opening Settings -> AI upgrades pill with detailed status
    vi.spyOn(api, 'get').mockResolvedValue({
      status: 'ok',
      hardware: { tier_number: 1, name: 'Intel AI Boost NPU' },
      config: { respect_standby: true },
      index_stats: { total_files: 42, total_chunks: 120, total_photos: 5 },
      sync_progress: { state: 'idle' },
      reindex_status: { status: 'idle' },
    });
    await fetchAndRenderAiStatus();
    expect(topText.textContent).toBe('NPU • Standby Safe');
    expect(topText.dataset.aiDetailed).toBe('1');

    // Subsequent idle stats ticks do not clobber detailed status
    emitStats({
      npu: { present: true, util_pct: 0 },
      gpu: { present: true, util_pct: 0 },
    });
    expect(topText.textContent).toBe('NPU • Standby Safe');

    // Re-indexing via stats overrides detailed status across seconds/minutes/hours ETA and clears aiDetailed
    emitStats({
      npu: { present: true, util_pct: 10 },
      gpu: { present: true, util_pct: 0 },
      reindex_status: { status: 'running', total: 100, completed: 40, percentage: 40, eta_sec: 30 },
    });
    expect(topText.textContent).toContain('40%');
    expect(topText.textContent).toContain('30s');
    expect(topText.dataset.aiDetailed).toBeUndefined();
    expect(topText.dataset.aiReindexing).toBe('1');
    expect(topDot.style.background).toBe('var(--kb-ai-dot, var(--brand))');

    emitStats({
      npu: { present: true, util_pct: 10 },
      gpu: { present: true, util_pct: 0 },
      reindex_status: { status: 'running', total: 100, completed: 50, eta_sec: 180 },
    });
    expect(topText.textContent).toContain('50%');
    expect(topText.textContent).toContain('3m');

    emitStats({
      npu: { present: true, util_pct: 10 },
      gpu: { present: true, util_pct: 0 },
      reindex_status: { status: 'running', total: 100, completed: 60, eta_sec: 7260 },
    });
    expect(topText.textContent).toContain('60%');
    expect(topText.textContent).toContain('2h 1m');

    // Re-indexing completion restores live hardware label cleanly
    emitStats({
      npu: { present: true, util_pct: 0 },
      gpu: { present: true, util_pct: 0 },
      reindex_status: { status: 'idle', total: 100, completed: 100 },
    });
    expect(topText.textContent).toBe('NPU + GPU');
    expect(topText.dataset.aiReindexing).toBeUndefined();
    expect(topDot.style.background).toBe('var(--kb-ai-dot, var(--ok2))');

    // Re-indexing driven via management/ai.js updateAiReindexProgress also clears aiDetailed cleanly
    topText.dataset.aiDetailed = '1';
    updateAiReindexProgress({ status: 'running', total: 50, completed: 25, percentage: 50, eta_sec: 15 });
    expect(topText.textContent).toContain('50%');
    expect(topText.dataset.aiDetailed).toBeUndefined();
    expect(topText.dataset.aiReindexing).toBe('1');

    updateAiReindexProgress({ status: 'idle', total: 50, completed: 50 });
    expect(topText.dataset.aiReindexing).toBeUndefined();
    expect(topText.dataset.aiDetailed).toBeUndefined();

    emitStats({ npu: { present: false }, gpu: { present: true, util_pct: 0 } });
    expect(topText.textContent).toBe('GPU');
  });

  it('keeps static AI hardware label in boot hints and restores it before first paint on reload', () => {
    vi.spyOn(api, 'get').mockResolvedValue({ events: [] });
    localStorage.setItem('kiboto_desktop_owner', 'u-sam');
    document.documentElement.classList.add('has-auth-session');
    initWidgets();

    emitStats({ npu: { present: true, util_pct: 40 }, gpu: { present: true, util_pct: 0 } });
    expect(readHints().ai).toBe('NPU + GPU');

    // Simulate reload: fresh DOM starts with placeholder dash; drawKept() restores cached hardware label synchronously
    document.getElementById('topbar-ai-accel-text').textContent = '—';
    drawKept();
    expect(document.getElementById('topbar-ai-accel-text').textContent).toBe('NPU + GPU');
    document.documentElement.classList.remove('has-auth-session');
  });

  it('clears aiDetailed and redraws the pill on kiboto:lang-changed', () => {
    vi.spyOn(api, 'get').mockResolvedValue({ events: [] });
    initWidgets();
    const topText = document.getElementById('topbar-ai-accel-text');
    topText.textContent = 'NPU • Standby Safe';
    topText.dataset.aiDetailed = '1';

    state.latestStats = { npu: { present: true, util_pct: 50 }, gpu: { present: false } };
    const bootAi = vi.fn();
    const off = KibotoEventBus.on('boot:ai', bootAi);
    window.dispatchEvent(new Event('kiboto:lang-changed'));
    off();

    expect(topText.dataset.aiDetailed).toBeUndefined();
    expect(topText.textContent).toBe('NPU RUN');
    expect(bootAi.mock.calls.map(([v]) => v)).toEqual(['NPU']);
  });

  it('resets topbar AI state on auth:logout and session:user without leaking listeners across initWidgets()', () => {
    vi.spyOn(api, 'get').mockResolvedValue({ events: [] });
    localStorage.setItem('kiboto_desktop_owner', 'u-alice');
    initWidgets();
    initWidgets(); // repeated calls must not register duplicate listeners

    const topText = document.getElementById('topbar-ai-accel-text');
    emitStats({ npu: { present: true, util_pct: 0 }, gpu: { present: true, util_pct: 0 } });
    expect(readHints().ai).toBe('NPU + GPU');

    topText.textContent = 'NPU • Standby Safe';
    topText.dataset.aiDetailed = '1';
    topText.dataset.aiReindexing = '1';

    // Logout resets text to em-dash, clears dataset flags, and resets _aiHwHint
    KibotoEventBus.emit('auth:logout');
    expect(topText.textContent).toBe('—');
    expect(topText.dataset.aiDetailed).toBeUndefined();
    expect(topText.dataset.aiReindexing).toBeUndefined();

    // Switching to a new user clears flags and allows boot:ai to be emitted once for the new owner
    localStorage.setItem('kiboto_desktop_owner', 'u-bob');
    topText.textContent = 'NPU • Standby Safe';
    topText.dataset.aiDetailed = '1';
    topText.dataset.aiReindexing = '1';
    KibotoEventBus.emit('session:user', { username: 'bob' });
    expect(topText.dataset.aiDetailed).toBeUndefined();
    expect(topText.dataset.aiReindexing).toBeUndefined();

    const bootAi = vi.fn();
    const off = KibotoEventBus.on('boot:ai', bootAi);
    emitStats({ npu: { present: true, util_pct: 0 }, gpu: { present: true, util_pct: 0 } });
    off();
    expect(topText.textContent).toBe('NPU + GPU');
    expect(bootAi).toHaveBeenCalledTimes(1);
    expect(readHints().ai).toBe('NPU + GPU');
  });

  it('guards in-flight fetchAndRenderAiStatus() during re-indexing and keeps aiDetailed on idle updateAiReindexProgress()', async () => {
    const topText = document.getElementById('topbar-ai-accel-text');
    topText.textContent = 'Re-indexing 45% • 20s';
    topText.dataset.aiReindexing = '1';

    vi.spyOn(api, 'get').mockResolvedValue({
      status: 'ok',
      hardware: { tier_number: 1, name: 'Intel AI Boost NPU' },
      config: { respect_standby: true },
      index_stats: { total_files: 42, total_chunks: 120, total_photos: 5 },
      sync_progress: { state: 'idle' },
      reindex_status: { status: 'idle' },
    });
    await fetchAndRenderAiStatus();
    expect(topText.textContent).toBe('Re-indexing 45% • 20s');
    expect(topText.dataset.aiDetailed).toBeUndefined();
    expect(topText.dataset.aiReindexing).toBe('1');

    // Idle updateAiReindexProgress() when NOT re-indexing must not wipe aiDetailed
    delete topText.dataset.aiReindexing;
    topText.textContent = 'NPU • Standby Safe';
    topText.dataset.aiDetailed = '1';
    updateAiReindexProgress({ status: 'idle', total: 0, completed: 0 });
    expect(topText.dataset.aiDetailed).toBe('1');
    expect(topText.textContent).toBe('NPU • Standby Safe');
  });
});
