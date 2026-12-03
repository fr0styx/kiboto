import { describe, it, expect, vi, beforeEach } from 'vitest';

const post = vi.fn();
vi.mock('../api.js', () => ({ api: { post } }));
const showToast = vi.fn();
vi.mock('../toast.js', () => ({ showToast }));

const { scheduleFormHtml, readScheduleForm, mountScheduleEditor } =
  await import('../components/drive-health-schedule.js');

const CFG = {
  short_test_interval: 'weekly',
  short_test_day: 0, // the weekday (0 = Monday) is asked for and sent with a weekly test
  short_test_hour: 2,
  extended_test_interval: 'monthly',
  extended_test_day: 15,
  extended_test_hour: 3,
};

describe('changing the automatic self-tests (B13)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '<div id="host"></div>';
  });

  it('shows the schedule as it is and reads it back as the server takes it', () => {
    const host = /** @type {HTMLElement} */ (document.getElementById('host'));
    host.innerHTML = scheduleFormHtml(CFG);
    expect(readScheduleForm(host)).toEqual({ ...CFG });
    expect(host.textContent).toContain('never woken');
    /** @type {HTMLSelectElement} */ (host.querySelector('[data-dhs="extended_test_interval"]')).value = 'disabled';
    expect(readScheduleForm(host).extended_test_interval).toBe('disabled');
  });

  it('saves and hands back what the server kept; a refusal is said', async () => {
    const host = /** @type {HTMLElement} */ (document.getElementById('host'));
    const saved = vi.fn();
    post.mockResolvedValueOnce({ ...CFG, short_test_hour: 5 });
    mountScheduleEditor(host, CFG, saved);
    /** @type {HTMLSelectElement} */ (host.querySelector('[data-dhs="short_test_hour"]')).value = '5';
    /** @type {HTMLButtonElement} */ (host.querySelector('[data-dhs-save]')).click();
    await new Promise((r) => setTimeout(r, 0));
    expect(post).toHaveBeenCalledWith('/api/storage/smart/schedule', { ...CFG, short_test_hour: 5 });
    expect(saved).toHaveBeenCalledWith({ ...CFG, short_test_hour: 5 });
    post.mockRejectedValueOnce(new Error('no'));
    /** @type {HTMLButtonElement} */ (host.querySelector('[data-dhs-save]')).click();
    await new Promise((r) => setTimeout(r, 0));
    expect(showToast).toHaveBeenLastCalledWith('no', 'error');
    mountScheduleEditor(null, CFG, saved); // nothing to fill: nothing happens
  });
});
