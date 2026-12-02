import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), put: vi.fn() } }));
import { api } from '../api.js';
import { installHealthSignal, renderHealthSignal } from '../components/management/health-signal.js';

const STATUS = {
  enabled: false,
  available: true,
  last_sent: 0,
  preview: { schema: 2, id: '(a random id)', version: '2.1.2', platform: '<b>unraid</b>', channel: 'release' },
  preview_details: { features: ['ups'], ram: '8-16', catalog: ['<i>jellyfin</i>'] },
  details: false,
};

describe('Help improve Kiboto card', () => {
  beforeEach(() => {
    document.body.innerHTML = '<div class="drawer-card"><div id="update-status-box"></div></div><div id="after"></div>';
    vi.clearAllMocks();
  });

  it('shows the exact report, escaped, and starts off', () => {
    const card = document.createElement('div');
    renderHealthSignal(card, STATUS);
    const sw = card.querySelector('#health-signal-switch');
    expect(sw.checked).toBe(false);
    expect(sw.disabled).toBe(false);
    expect(card.querySelector('.hs-preview').textContent).toContain('"<b>unraid</b>"');
    expect(card.querySelector('.hs-preview b')).toBeNull();
  });

  it('is disabled when no receiver is configured, and says when HEALTH_SIGNAL=off switched it off', () => {
    const card = document.createElement('div');
    renderHealthSignal(card, { ...STATUS, available: false });
    expect(card.querySelector('#health-signal-switch').disabled).toBe(true);
    expect(card.querySelector('#health-signal-details').disabled).toBe(true);
    renderHealthSignal(card, { ...STATUS, available: false, switched_off: true });
    expect(card.textContent).toContain('HEALTH_SIGNAL=off');
  });

  it('shows the usage details apart, escaped, off and only switchable with the report on', async () => {
    const card = document.createElement('div');
    renderHealthSignal(card, STATUS);
    expect(card.querySelector('#health-signal-details').disabled).toBe(true); // the report is off
    expect(card.querySelector('#health-signal-preview-details').textContent).toContain('"<i>jellyfin</i>"');
    expect(card.querySelector('#health-signal-preview-details i')).toBeNull();
    api.put.mockResolvedValue({ ...STATUS, enabled: true, details: true });
    renderHealthSignal(card, { ...STATUS, enabled: true, first_report_after: 1_790_086_400 });
    expect(card.querySelector('#health-signal-last').textContent).toMatch(/run for a day/);
    const sw = card.querySelector('#health-signal-details');
    expect(sw.disabled).toBe(false);
    expect(sw.checked).toBe(false);
    sw.checked = true;
    sw.dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(api.put).toHaveBeenCalledWith('/api/system/health-signal', { details: true }));
    await vi.waitFor(() => expect(card.querySelector('#health-signal-details').checked).toBe(true));
  });

  it('turns on through the API and lands under Software Updates', async () => {
    api.get.mockResolvedValue(STATUS);
    api.put.mockResolvedValue({ ...STATUS, enabled: true, last_sent: 0 });
    await installHealthSignal();
    const card = document.getElementById('health-signal-card');
    expect(card.previousElementSibling.classList.contains('drawer-card')).toBe(true);
    const sw = card.querySelector('#health-signal-switch');
    sw.checked = true;
    sw.dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(api.put).toHaveBeenCalledWith('/api/system/health-signal', { enabled: true }));
    await vi.waitFor(() => expect(card.querySelector('#health-signal-switch').checked).toBe(true));
    await installHealthSignal(); // only once
    expect(document.querySelectorAll('#health-signal-card').length).toBe(1);
  });
});
