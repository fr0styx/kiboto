import { describe, it, expect, vi, beforeEach } from 'vitest';

const get = vi.fn();
const put = vi.fn();
vi.mock('../api.js', () => ({ api: { get, put } }));

const { renderFanBoard, readFanBoard, initFanBoard } = await import('../components/fan-board.js');
const { kibotoRunsFans } = await import('../components/hw-status.js');
const { updateFanCurveWorkstation } = await import('../components/fan-control.js');

const CARD = `<div id="fan-board-card" hidden>
  <input type="checkbox" id="fan-board-toggle"><div id="fan-board-channels"></div></div>`;
const other = {
  known: false,
  on: false,
  channels: [
    { key: 'pwm1', role: 'board' },
    { key: 'pwm2', role: 'drives' },
  ],
};

/** @param {string} id */
const el = (id) => /** @type {any} */ (document.getElementById(id));

describe('Fans on a PC Kiboto does not know (STORAGE-4)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = CARD;
  });

  it('stays hidden on a known board', () => {
    renderFanBoard({ known: true, on: false, channels: [] });
    expect(el('fan-board-card').hidden).toBe(true);
    renderFanBoard(null);
    expect(el('fan-board-card').hidden).toBe(true);
  });

  it('shows each fan with its role, locked while control is off', () => {
    renderFanBoard(other);
    expect(el('fan-board-card').hidden).toBe(false);
    expect(el('fan-board-toggle').checked).toBe(false);
    const picks = document.querySelectorAll('#fan-board-channels select');
    expect(picks.length).toBe(2);
    expect(/** @type {HTMLSelectElement} */ (picks[1]).value).toBe('drives');
    expect(/** @type {HTMLSelectElement} */ (picks[0]).disabled).toBe(true);
    expect(document.querySelector('label[for="fan-board-pwm1"]')?.textContent).toBe('Fan 1');
    renderFanBoard({ ...other, on: true });
    expect(/** @type {HTMLSelectElement} */ (document.querySelector('#fan-board-pwm1')).disabled).toBe(false);
  });

  it('says so when there is no fan to drive', () => {
    renderFanBoard({ known: false, on: true, channels: [] });
    expect(el('fan-board-channels').textContent).toContain('No fan');
  });

  it('reads the choice back as the page shows it', () => {
    renderFanBoard({ ...other, on: true });
    el('fan-board-pwm1').value = 'drives';
    expect(readFanBoard()).toEqual({ on: true, channel_map: { pwm1: 'drives', pwm2: 'drives' } });
  });

  it('loads once and saves every change', async () => {
    get.mockResolvedValue(other);
    put.mockResolvedValue({ ...other, on: true });
    await initFanBoard();
    await initFanBoard(); // a second call adds nothing
    expect(get).toHaveBeenCalledTimes(1);
    el('fan-board-toggle').checked = true;
    el('fan-board-toggle').dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(put).toHaveBeenCalledTimes(1));
    expect(put.mock.calls[0]).toEqual([
      '/api/fans/board',
      { on: true, channel_map: { pwm1: 'board', pwm2: 'drives' } },
    ]);
    await vi.waitFor(() => expect(el('fan-board-pwm1').disabled).toBe(false));
  });

  it('keeps the page as it is when the server does not answer', async () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    get.mockRejectedValue(new Error('down'));
    put.mockRejectedValue(new Error('down'));
    await initFanBoard();
    el('fan-board-card').dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(warn).toHaveBeenCalledTimes(2));
    expect(el('fan-board-card').hidden).toBe(true);
    warn.mockRestore();
    document.body.innerHTML = '';
    await initFanBoard(); // no card: nothing to do
  });
});

describe('the fan window on such a PC', () => {
  it('says the board runs the fans, and shows no speed of Kiboto', () => {
    document.body.innerHTML = '<span id="fan-status-badge"></span>';
    updateFanCurveWorkstation({ fan_control: { driver_mode: 'bios' } });
    expect(document.getElementById('fan-status-badge')?.textContent).toBe('RUN BY THE BOARD');
    expect(kibotoRunsFans({ driver_mode: 'bios' })).toBe(false);
  });
});
