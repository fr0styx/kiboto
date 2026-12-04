// The cast panel keeps drawing what the TV does after a click or tap: only a slider being dragged
// holds the redraw, and letting go ends the hold (a real click sends pointerdown first).
import { describe, it, expect, vi, afterEach } from 'vitest';

vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn(), showPromptToast: vi.fn() }));
const { api } = await import('../api.js');
const { attachCast, castButton } = await import('../components/player/cast.js');
const { videoMarkup } = await import('../components/player/ui.js');

const DEVICE = { id: 'ch-1', name: 'Living Room TV', kind: 'chromecast', video: true, volume: true };
const SESSION = {
  id: 's1',
  device: DEVICE,
  mode: 'direct',
  converted: false,
  state: 'playing',
  position: 42,
  duration: 600,
  volume: { level: 0.4, muted: false },
  path: '/mnt/user/Films/Film.mp4',
};

function setup(polled) {
  document.body.innerHTML = `<div id="host">${videoMarkup(false)}</div>`;
  const root = /** @type {HTMLElement} */ (document.querySelector('#quicklook-video-container'));
  const button = castButton();
  root.append(button);
  vi.spyOn(api, 'get').mockImplementation(async (url) => {
    if (url.startsWith('/api/cast/devices')) return { enabled: true, devices: [DEVICE] };
    if (url === '/api/cast/sessions') return { sessions: [polled()] };
    if (url.startsWith('/api/cast/sessions/')) return polled();
    throw Object.assign(new Error('not here'), { status: 404 });
  });
  vi.spyOn(api, 'post').mockImplementation(async (_url, body) => ({
    ...SESSION,
    state: body.action === 'pause' ? 'paused' : 'playing',
  }));
  const cast = attachCast({
    root,
    button,
    path: SESSION.path,
    video: true,
    now: () => 0,
    pause: vi.fn(),
    resumeAt: vi.fn(),
  });
  return { root, cast, panel: () => /** @type {HTMLElement} */ (root.querySelector('.kbp-cast')) };
}

const press = (el) => {
  el.dispatchEvent(new Event('pointerdown', { bubbles: true }));
  el.dispatchEvent(new Event('pointerup', { bubbles: true }));
  el.click();
};

describe('the cast panel after a click', () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  it('Pause pressed with a pointer turns the button into Play and the polls keep drawing', async () => {
    vi.useFakeTimers();
    let seen = { ...SESSION };
    const { cast, panel } = setup(() => seen);
    await vi.waitFor(() => expect(cast.session()).not.toBeNull());
    expect(panel().querySelector('[data-cast="toggle"]').textContent).toBe('Pause');
    press(panel().querySelector('[data-cast="toggle"]'));
    await vi.waitFor(() => expect(panel().querySelector('[data-cast="toggle"]').textContent).toBe('Play'));
    expect(panel().textContent).toContain('Paused on Living Room TV');
    seen = { ...SESSION, state: 'playing', position: 125 };
    await vi.advanceTimersByTimeAsync(2100);
    expect(panel().textContent).toContain('2:05 / 10:00');
    cast.destroy();
  });

  it('a slider being dragged is not drawn over; letting go anywhere lets the polls draw again', async () => {
    vi.useFakeTimers();
    let seen = { ...SESSION, position: 60 };
    const { cast, panel } = setup(() => seen);
    await vi.waitFor(() => expect(cast.session()).not.toBeNull());
    const pos = panel().querySelector('[data-cast="pos"]');
    pos.dispatchEvent(new Event('pointerdown', { bubbles: true }));
    await vi.advanceTimersByTimeAsync(2100);
    expect(panel().querySelector('[data-cast="pos"]')).toBe(pos); // held while dragging
    document.body.dispatchEvent(new Event('pointerup', { bubbles: true })); // the mouse let go outside the panel
    seen = { ...SESSION, position: 90 };
    await vi.advanceTimersByTimeAsync(2100);
    expect(panel().querySelector('[data-cast="pos"]')).not.toBe(pos);
    expect(panel().textContent).toContain('1:30 / 10:00');
    pos.dispatchEvent(new Event('pointerdown', { bubbles: true }));
    window.dispatchEvent(new Event('pointercancel'));
    seen = { ...SESSION, position: 95 };
    await vi.advanceTimersByTimeAsync(2100);
    expect(panel().textContent).toContain('1:35 / 10:00');
    cast.destroy();
  });

  it('a cast that ends while held starts the next one unheld', async () => {
    const seen = { ...SESSION, state: 'paused' };
    const { cast, panel, root } = setup(() => seen);
    await vi.waitFor(() => expect(cast.session()).not.toBeNull());
    vi.spyOn(api, 'delete').mockResolvedValue({ position: 50 });
    panel()
      .querySelector('[data-cast="pos"]')
      .dispatchEvent(new Event('pointerdown', { bubbles: true }));
    panel().querySelector('[data-cast="stop"]').click();
    await vi.waitFor(() => expect(cast.session()).toBeNull());
    root.querySelector('#kbp-cast-btn').click();
    await vi.waitFor(() => expect(root.querySelector('.kbp-menu-item')).not.toBeNull());
    root.querySelector('.kbp-menu-item').click();
    await vi.waitFor(() => expect(cast.session()).not.toBeNull());
    expect(panel().textContent).toContain('Playing on Living Room TV');
    cast.destroy();
  });
});
