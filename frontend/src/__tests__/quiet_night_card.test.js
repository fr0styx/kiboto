// Quieter at night (hardware extra, off by default): the Hardware page card.
import { describe, it, expect, vi, afterEach } from 'vitest';
import { api } from '../api.js';
import { quietStatus, renderQuietNightCard } from '../components/quiet-night-card.js';
import { loadTexts, setLanguage } from '../i18n.js';
await loadTexts('settings'); // the window's words, as its first module loads them (langsplit-a)

const ST = { enabled: false, start: '23:00', end: '07:00', shift_c: 4, warm_c: 50, active_now: false };

describe('quieter at night', () => {
  afterEach(async () => {
    vi.restoreAllMocks();
    await setLanguage('en');
    document.body.innerHTML = '';
  });

  it('says what it does', () => {
    expect(quietStatus(ST)).toBe('Off');
    expect(quietStatus(null)).toBe('Off');
    expect(quietStatus({ ...ST, enabled: true })).toBe('On from 23:00 to 07:00.');
    expect(quietStatus({ ...ST, enabled: true, active_now: true })).toBe('On from 23:00 to 07:00. Quieter now.');
  });

  it('turns on with the times, and saves new times', async () => {
    document.body.innerHTML = '<section id="quiet-night-card" hidden></section>';
    let state = { ...ST };
    vi.spyOn(api, 'get').mockImplementation(async () => state);
    const put = vi.spyOn(api, 'put').mockImplementation(async (_u, body) => {
      state = { ...state, ...body };
      return state;
    });
    await renderQuietNightCard();
    expect(document.querySelector('.fw-why').textContent).toMatch(/4 °C cooler\. From 50 °C/);
    // the card is built as the other hardware cards are: a switch, not an On/Off button
    expect(document.querySelector('#quiet-night-card .drawer-card .card-headline .switch')).not.toBeNull();
    document.getElementById('qn-toggle').click(); // a checkbox: its change event saves
    // the card is drawn again from the saved state
    await vi.waitFor(() => expect(document.getElementById('qn-status').textContent).toMatch(/On from 23:00/));
    expect(document.getElementById('qn-toggle').checked).toBe(true);
    expect(put).toHaveBeenLastCalledWith('/api/fans/quiet-night', { enabled: true, start: '23:00', end: '07:00' });
    const start = document.getElementById('qn-start');
    start.value = '22:00';
    start.dispatchEvent(new Event('change')); // new times save as they change
    await vi.waitFor(() =>
      expect(put).toHaveBeenLastCalledWith('/api/fans/quiet-night', { enabled: true, start: '22:00', end: '07:00' })
    );
  });

  it('says why when saving fails, and hides when it cannot load', async () => {
    document.body.innerHTML = '<section id="quiet-night-card"></section>';
    vi.spyOn(api, 'get').mockResolvedValue(ST);
    vi.spyOn(api, 'put').mockRejectedValue(new Error('Use times like 23:00 and 07:00.'));
    await renderQuietNightCard();
    document.getElementById('qn-end').dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(document.getElementById('qn-error').hidden).toBe(false));
    vi.spyOn(api, 'get').mockRejectedValue(new Error('x'));
    expect(await renderQuietNightCard()).toBeNull();
    expect(document.getElementById('quiet-night-card').hidden).toBe(true);
    expect(await renderQuietNightCard(null)).toBeNull();
  });

  it('in German', async () => {
    await setLanguage('de');
    expect(quietStatus({ ...ST, enabled: true })).toMatch(/23:00/);
    expect(quietStatus({ ...ST, enabled: true })).not.toBe('On from 23:00 to 07:00.');
  });
});
