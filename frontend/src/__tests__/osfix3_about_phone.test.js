// About and name on a phone (design q04): the same parts as the desktop's page in a phone's order, back
// in their places on a wide screen.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fitAbout, layOut, runningWords } from '../components/management/about-phone.js';

const $ = (id) => /** @type {HTMLElement} */ (document.getElementById(id));
const PAGE = `<div id="mgmt-pane-about"><div class="mgmt-detail-body">
  <div class="ab-box about-id"><div class="ab-row"><div class="ab-row-2"><div class="ab-logo"></div>
      <div><div id="about-server-name">Kiboto at home</div><p id="about-id-line"></p></div></div></div>
    <button id="about-upd"></button>
    <div id="about-tiles"><div id="t1"></div><div id="up"><div>Running for</div><div id="about-system-uptime">12 days</div></div><div id="t3"></div></div></div>
  <div id="about-diagnostics"></div>
  <aside id="about-side"><nav class="about-links"></nav><div id="machine-card"></div><div id="health-signal-card"></div></aside>
</div></div>`;
const order = (sel) => [...document.querySelectorAll(`${sel} > *`)].map((e) => e.id || e.classList[0]);

beforeEach(() => {
  document.body.innerHTML = PAGE;
});
afterEach(() => vi.unstubAllGlobals());

describe('About and name on a phone', () => {
  it('puts what to open next into one list and the uptime under the name, and back again', () => {
    const parts = document.querySelectorAll('[id]').length;
    layOut(document, true);
    expect(order('#about-rows')).toEqual(['about-running', 'about-upd', 'machine-card', 'about-links']);
    expect(order('.about-id').slice(0, 2)).toEqual(['ab-row', 'about-rows']); // before the facts, as the design has it
    expect($('about-server-name').parentElement?.contains($('about-system-uptime'))).toBe(true);
    expect(order('#about-side')).toEqual(['health-signal-card']); // the weekly report stays as it is
    expect(document.querySelectorAll('[id]').length).toBe(parts + 2); // the list and its first row; nothing lost
    expect($('mgmt-pane-about').classList.contains('about-narrow')).toBe(true);
    layOut(document, true); // drawn twice, once there
    expect(document.querySelectorAll('.about-box')).toHaveLength(1);
    layOut(document, false);
    expect(order('#about-tiles')).toEqual(['t1', 'up', 't3']);
    expect(order('#about-side')).toEqual(['about-links', 'machine-card', 'health-signal-card']);
    expect(order('.about-id')).toEqual(['ab-row', 'about-rows', 'about-upd', 'about-tiles']);
  });

  it('a wide screen keeps the desktop’s page', async () => {
    vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener: vi.fn() }));
    const fetched = vi.fn();
    vi.stubGlobal('fetch', fetched);
    await fitAbout(document);
    expect($('about-rows')).toBeNull();
    expect($('mgmt-pane-about').classList.contains('about-narrow')).toBe(false);
    expect(fetched).not.toHaveBeenCalled();
  });

  it('says that all is running only when the health answer does', async () => {
    vi.stubGlobal('matchMedia', () => ({ matches: true, addEventListener: vi.fn() }));
    const health = { status: 'ok', stalled: [], daemons: { a: { state: 'running' }, b: { state: 'running' } } };
    vi.stubGlobal('fetch', async () => ({ json: async () => health }));
    await fitAbout(document);
    expect($('about-running').hidden).toBe(false);
    expect($('about-running').textContent).toContain('Everything is running');
    expect($('about-running').textContent).toContain('2 background jobs run');
    expect(runningWords({ ...health, status: 'degraded' })).toMatchObject({
      ok: false,
      title: 'Something has stopped',
    });
    expect(runningWords({ ...health, stalled: ['a'] })?.ok).toBe(false);
    // a job that crashed is waiting to be started again: the status stays "ok", and it is not running
    expect(runningWords({ ...health, daemons: { ...health.daemons, c: { state: 'crashed' } } })).toMatchObject({
      ok: false,
      line: '2 background jobs run',
    });
    // one that finished its work is no fault
    expect(runningWords({ ...health, daemons: { ...health.daemons, c: { state: 'stopped' } } })?.ok).toBe(true);
    expect(runningWords({ ...health, status: 'starting' })).toBeNull();
    vi.stubGlobal('fetch', async () => {
      throw new Error('offline');
    });
    await fitAbout(document);
    expect($('about-running').hidden).toBe(true);
  });
});
