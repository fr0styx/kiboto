// Casting from the player: the Cast button shows only while casting is on, its menu lists the TVs
// and speakers found, a pick sends the film from where it is and pauses the player here, the panel
// plays, pauses, seeks, sets the TV's volume and stops (back here where the TV was); and the
// Network card that turns casting on.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn(), showPromptToast: vi.fn() }));
const { api } = await import('../api.js');
const { showToast } = await import('../toast.js');
const { attachCast, castButton, castMenuSections, castModeText, castStateText } =
  await import('../components/player/cast.js');
const { attachSlots } = await import('../components/player/slots.js');
const { closeMenu } = await import('../components/player/menu.js');
const { videoMarkup } = await import('../components/player/ui.js');
const { loadCastCard, castStatus, foundHtml, pairedHtml, pinHtml } =
  await import('../components/management/cast-card.js');
const { confirmTextFor } = await import('../confirm-text.js');

const DEVICES = [
  { id: 'ch-1', name: 'Living Room TV', kind: 'chromecast', model: 'Chromecast', video: true, volume: true },
  { id: 'dl-2', name: 'Kitchen speaker', kind: 'dlna', model: '', video: false, volume: true },
  { id: 'ai-3', name: 'Bedroom', kind: 'airplay', model: 'AppleTV6,2', video: true, volume: false, password: true },
];
const SESSION = {
  id: 's1',
  device: DEVICES[0],
  mode: 'direct',
  converted: false,
  state: 'buffering',
  position: 42,
  duration: 600,
  volume: { level: 0.4, muted: false },
  path: '/mnt/user/Films/Film.mp4',
};

function player() {
  document.body.innerHTML = `<div id="host">${videoMarkup(false)}</div>`;
  const root = document.querySelector('#quicklook-video-container');
  const button = castButton();
  root.append(button);
  return { root, button };
}

function mockCast({ enabled = true, sessions = [], devices = DEVICES } = {}) {
  const get = vi.spyOn(api, 'get').mockImplementation(async (url) => {
    if (url.startsWith('/api/cast/devices')) return { enabled, devices, looked_at: 1 };
    if (url === '/api/cast/sessions') return { sessions };
    if (url.startsWith('/api/cast/sessions/')) return { ...SESSION, state: 'playing', position: 50 };
    throw Object.assign(new Error('not here'), { status: 404 });
  });
  const post = vi.spyOn(api, 'post').mockImplementation(async (url, body) => {
    if (url === '/api/cast/sessions') return { ...SESSION };
    if (body.action === 'pause') return { ...SESSION, state: 'paused' };
    if (body.action === 'seek') return { ...SESSION, state: 'playing', position: body.value };
    if (body.action === 'volume') return { ...SESSION, state: 'playing', volume: { level: body.value } };
    return { ...SESSION, state: 'playing' };
  });
  const del = vi.spyOn(api, 'delete').mockResolvedValue({ stopped: true, position: 77 });
  return { get, post, del };
}

describe('casting from the player', () => {
  beforeEach(() => {
    vi.useRealTimers();
  });
  afterEach(() => {
    closeMenu();
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  it('keeps the button hidden while casting is off', async () => {
    const { get } = mockCast({ enabled: false });
    const { root, button } = player();
    attachCast({ root, button, path: SESSION.path, video: true, now: () => 0, pause: vi.fn(), resumeAt: vi.fn() });
    await vi.waitFor(() => expect(get).toHaveBeenCalledWith('/api/cast/devices?look=false', { dedupe: false }));
    await get.mock.results[0].value;
    expect(get).not.toHaveBeenCalledWith('/api/cast/sessions', expect.anything());
    expect(button.hidden).toBe(true);
    expect(attachCast({ root: null, button: null }).session()).toBeNull();
  });

  it("puts its button in the player's cast slot and takes it away when the player closes", async () => {
    mockCast({ enabled: true });
    document.body.innerHTML = `<div id="host">${videoMarkup(false)}</div>`;
    const root = /** @type {HTMLElement} */ (document.querySelector('#quicklook-video-container'));
    const slot = /** @type {HTMLElement} */ (root.querySelector('[data-kbp-slot="cast"]'));
    const seekTo = vi.fn();
    const detach = attachSlots(root, {
      root,
      path: SESSION.path,
      name: 'Film.mp4',
      kind: 'video',
      now: () => 0,
      pause: vi.fn(),
      seekTo,
    });
    const button = /** @type {HTMLButtonElement} */ (slot.querySelector('#kbp-cast-btn'));
    expect(slot.hidden).toBe(false);
    await vi.waitFor(() => expect(button.hidden).toBe(false));
    detach();
    expect(root.querySelector('#kbp-cast-btn')).toBeNull();
  });

  it('lists the devices, sends the film from where it is, pauses here and controls it from the panel', async () => {
    const { post, del } = mockCast();
    const { root, button } = player();
    const pause = vi.fn();
    const resumeAt = vi.fn();
    const cast = attachCast({ root, button, path: SESSION.path, video: true, now: () => 42, pause, resumeAt });
    await vi.waitFor(() => expect(button.hidden).toBe(false));
    button.click();
    await vi.waitFor(() => expect(root.querySelector('.kbp-menu')).not.toBeNull());
    const items = [...root.querySelectorAll('.kbp-menu-item')].map((b) => b.textContent.trim());
    expect(items).toEqual([
      'Living Room TVChromecast · Chromecast',
      'Kitchen speakerSound only',
      'BedroomAsks to be paired',
      'Look again',
    ]);
    root.querySelector('.kbp-menu-item').click();
    await vi.waitFor(() => expect(cast.session()).not.toBeNull());
    expect(post).toHaveBeenCalledWith('/api/cast/sessions', { device: 'ch-1', path: SESSION.path, start: 42 });
    expect(pause).toHaveBeenCalled();
    const panel = root.querySelector('.kbp-cast');
    expect(panel.hidden).toBe(false);
    expect(panel.textContent).toContain('Starting on Living Room TV');
    expect(panel.textContent).toContain('Sent as it is');
    expect(button.classList.contains('active')).toBe(true);

    panel.querySelector('[data-cast="toggle"]').click(); // buffering counts as not playing: Play
    await vi.waitFor(() =>
      expect(post).toHaveBeenLastCalledWith('/api/cast/sessions/s1/control', { action: 'play', value: undefined })
    );
    panel.querySelector('[data-cast="toggle"]').click();
    await vi.waitFor(() => expect(panel.textContent).toContain('Paused on Living Room TV'));
    const pos = panel.querySelector('[data-cast="pos"]');
    pos.dispatchEvent(new Event('pointerdown', { bubbles: true }));
    pos.value = '300';
    pos.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() =>
      expect(post).toHaveBeenLastCalledWith('/api/cast/sessions/s1/control', { action: 'seek', value: 300 })
    );
    const vol = panel.querySelector('[data-cast="vol"]');
    vol.value = '0.8';
    vol.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() =>
      expect(post).toHaveBeenLastCalledWith('/api/cast/sessions/s1/control', { action: 'volume', value: 0.8 })
    );

    panel.querySelector('[data-cast="stop"]').click();
    await vi.waitFor(() => expect(resumeAt).toHaveBeenCalledWith(77));
    expect(del).toHaveBeenCalledWith('/api/cast/sessions/s1');
    expect(panel.hidden).toBe(true);
    expect(root.querySelector('.kbp-sr').textContent).toBe('Casting stopped');
    cast.destroy();
    expect(root.querySelector('.kbp-cast')).toBeNull();
  });

  it('follows a cast of the same film still running, polls it, and ends when it is gone', async () => {
    vi.useFakeTimers();
    const { get } = mockCast({ sessions: [{ ...SESSION, state: 'playing' }] });
    const { root, button } = player();
    const resumeAt = vi.fn();
    const cast = attachCast({ root, button, path: SESSION.path, video: true, now: () => 0, pause: vi.fn(), resumeAt });
    await vi.waitFor(() => expect(cast.session()).not.toBeNull());
    expect(root.querySelector('.kbp-cast').textContent).toContain('Playing on Living Room TV');
    await vi.advanceTimersByTimeAsync(2100);
    expect(get).toHaveBeenCalledWith('/api/cast/sessions/s1');
    expect(root.querySelector('.kbp-cast').textContent).toContain('0:50 / 10:00');
    get.mockImplementation(async () => {
      throw Object.assign(new Error('gone'), { status: 404 });
    });
    await vi.advanceTimersByTimeAsync(2100);
    expect(cast.session()).toBeNull();
    expect(resumeAt).not.toHaveBeenCalled();
    cast.destroy();
    vi.useRealTimers();
  });

  it('says why when sending fails, offers Look again with nothing found, and stop from the menu', async () => {
    const { post, get } = mockCast({ devices: [] });
    const { root, button } = player();
    const cast = attachCast({
      root,
      button,
      path: SESSION.path,
      video: true,
      now: () => 0,
      pause: vi.fn(),
      resumeAt: vi.fn(),
    });
    await vi.waitFor(() => expect(button.hidden).toBe(false));
    button.click();
    await vi.waitFor(() => expect(root.querySelector('.kbp-menu')).not.toBeNull());
    expect(root.querySelector('.kbp-menu').textContent).toContain('No TVs or speakers found');
    root.querySelector('.kbp-menu-item').click(); // looks again
    await vi.waitFor(() => expect(get).toHaveBeenCalledWith('/api/cast/devices?refresh=true', { dedupe: false }));
    closeMenu();
    get.mockImplementation(async (url) => {
      if (url.startsWith('/api/cast/devices')) throw new Error('Kiboto could not look on the home network.');
      return { sessions: [] };
    });
    button.click();
    await vi.waitFor(() => expect(root.querySelector('.kbp-sr').textContent).toContain('could not look'));
    closeMenu();
    post.mockRejectedValueOnce(new Error('This TV or speaker can’t play this file.'));
    const sections = castMenuSections(DEVICES, {
      video: true,
      current: 'ch-1',
      onPick: vi.fn(),
      onLook: vi.fn(),
      onStop: vi.fn(),
    });
    expect(sections[1].items.map((i) => i.label)).toEqual(['Stop casting', 'Look again']);
    expect(sections[0].items[0].checked).toBe(true);
    cast.destroy();
  });

  it('shows on the film why a cast did not start, not only to a screen reader', async () => {
    const { post } = mockCast();
    const { root, button } = player();
    const cast = attachCast({
      root,
      button,
      path: SESSION.path,
      video: true,
      now: () => 0,
      pause: vi.fn(),
      resumeAt: vi.fn(),
    });
    await vi.waitFor(() => expect(button.hidden).toBe(false));
    post.mockRejectedValueOnce(new Error('This AirPlay receiver needs to be paired once.'));
    button.click();
    await vi.waitFor(() => expect(root.querySelector('.kbp-menu')).not.toBeNull());
    root.querySelectorAll('.kbp-menu-item')[2].click();
    const note = root.querySelector('#ql-video-badge');
    await vi.waitFor(() => expect(note.textContent).toBe('This AirPlay receiver needs to be paired once.'));
    expect(note.classList.contains('show')).toBe(true);
    expect(root.querySelector('.kbp-sr').textContent).toBe('This AirPlay receiver needs to be paired once.');
    cast.destroy();
  });

  it('lets Escape through to the player while the casting panel has focus', async () => {
    mockCast({ sessions: [{ ...SESSION, state: 'playing' }] });
    const { root, button } = player();
    const cast = attachCast({
      root,
      button,
      path: SESSION.path,
      video: true,
      now: () => 0,
      pause: vi.fn(),
      resumeAt: vi.fn(),
    });
    await vi.waitFor(() => expect(cast.session()).not.toBeNull());
    const outside = vi.fn();
    root.addEventListener('keydown', outside);
    const toggle = root.querySelector('[data-cast="toggle"]');
    toggle.dispatchEvent(new KeyboardEvent('keydown', { key: ' ', bubbles: true }));
    expect(outside).not.toHaveBeenCalled(); // Space is the panel's
    toggle.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(outside).toHaveBeenCalledTimes(1); // Escape closes the player as anywhere else
    cast.destroy();
  });

  it('describes the state and how the film goes', () => {
    expect(castStateText({ state: 'ended', device: { name: 'TV' } })).toBe('Finished on TV');
    expect(castStateText({ state: 'lost', device: { name: 'TV' } })).toBe('TV does not answer');
    expect(castStateText({ state: 'stopped', device: { name: 'TV' } })).toBe('Stopped on TV');
    expect(castModeText({ converted: true, mode: 'copy' })).toBe('Sound converted for this device');
    expect(castModeText({ converted: true, mode: 'full' })).toBe('Converted for this device');
    expect(castModeText(null)).toBe('Sent as it is');
  });
});

describe('the Network card for casting', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  it('is off by default, turns on through the server (which asks first) and looks', async () => {
    document.body.innerHTML = '<div id="cast-card" hidden></div>';
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url === '/api/cast/settings') return { enabled: false, how: 'helper', found: 0 };
      if (url.startsWith('/api/cast/devices')) return { enabled: true, devices: DEVICES };
      throw new Error('no');
    });
    const put = vi.spyOn(api, 'put').mockResolvedValue({ enabled: true, how: 'helper', found: 0 });
    await loadCastCard();
    const card = document.getElementById('cast-card');
    expect(card.hidden).toBe(false);
    expect(card.textContent).toContain('Find TVs and speakers on the home network');
    expect(card.textContent).toContain('Off: Kiboto does not look for TVs and speakers.');
    expect(card.querySelector('#cast-toggle').getAttribute('role')).toBe('switch'); // a switch, not an Off button
    expect(card.querySelector('#cast-toggle').checked).toBe(false);
    card.querySelector('#cast-toggle').click();
    await vi.waitFor(() => expect(card.querySelector('#cast-toggle').checked).toBe(true));
    expect(put).toHaveBeenCalledWith('/api/cast/settings', { enabled: true });
    expect(card.textContent).toContain('a small helper on the host’s network');
    card.querySelector('#cast-look').click();
    await vi.waitFor(() => expect(card.querySelector('.cast-found')).not.toBeNull());
    expect(card.querySelector('.cast-found').textContent).toContain('Kitchen speaker');
    put.mockRejectedValueOnce(Object.assign(new Error('Forbidden'), { error: 'forbidden' }));
    card.querySelector('#cast-toggle').click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Forbidden', 'error'));
  });

  it('tells people calmly they may not see it (setui-c), and words', async () => {
    document.body.innerHTML = '<div id="cast-card" hidden></div>';
    vi.spyOn(api, 'get').mockRejectedValue(Object.assign(new Error('Forbidden'), { status: 403 }));
    await loadCastCard();
    const card = /** @type {HTMLElement} */ (document.getElementById('cast-card'));
    expect(card.hidden).toBe(false);
    expect(card.textContent).toContain('Only an administrator can see and change this.');
    expect(castStatus({ enabled: true, how: 'self' })).toContain('Kiboto looks on the home network');
    expect(String(foundHtml([]))).toContain('No TVs or speakers found');
    const asked = confirmTextFor({ action: 'network.cast', target: '' });
    expect(asked.title).toBe('Turn on');
    expect(asked.msg).toContain('look for TVs and speakers on the home network');
  });
});

describe('pairing an Apple TV from the Network card', () => {
  const APPLE = { ...DEVICES[2], pairable: true, paired: false };
  afterEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  function mockPairing({ paired = [] } = {}) {
    const kept = { paired };
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url === '/api/cast/settings') return { enabled: true, how: 'self', found: 1 };
      if (url.startsWith('/api/cast/devices')) return { enabled: true, devices: [DEVICES[0], APPLE] };
      if (url === '/api/cast/paired') return { available: true, paired: kept.paired };
      throw new Error('no');
    });
    const post = vi.spyOn(api, 'post').mockImplementation(async (url, body) => {
      if (url === '/api/cast/pairing') return { pairing: 'p1', name: 'Bedroom', expires_in: 120 };
      if (body.pin !== '4321') throw new Error('That PIN was not accepted. Start again and type the PIN the TV shows.');
      kept.paired = [{ id: 'AA:BB:CC:DD:EE:01', name: 'Bedroom', model: '', paired_at: 1 }];
      return { paired: true, id: 'AA:BB:CC:DD:EE:01', name: 'Bedroom' };
    });
    const del = vi.spyOn(api, 'delete').mockResolvedValue({ cancelled: true, forgotten: true });
    return { post, del, kept };
  }

  async function openCard() {
    document.body.innerHTML = '<div id="cast-card" hidden></div>';
    await loadCastCard();
    const card = document.getElementById('cast-card');
    card.querySelector('#cast-look').click();
    await vi.waitFor(() => expect(card.querySelector('[data-cast-pair]')).not.toBeNull());
    return card;
  }

  function typePin(card, pin) {
    const input = card.querySelector('#cast-pin');
    input.value = pin;
    card.querySelector('[data-cast-pin-form]').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
  }

  it('asks the TV for a PIN, sends the four digits, then lists it to forget', async () => {
    const { post, del } = mockPairing();
    const card = await openCard();
    expect(card.textContent).toContain('Newer Apple TVs ask to be paired once');
    const pair = card.querySelector('[data-cast-pair]');
    expect(pair.getAttribute('aria-label')).toBe('Pair Bedroom');
    pair.click();
    await vi.waitFor(() => expect(card.querySelector('#cast-pin')).not.toBeNull());
    expect(post).toHaveBeenCalledWith('/api/cast/pairing', { device: 'ai-3' });
    expect(card.textContent).toContain('Type the four digits Bedroom shows.');
    typePin(card, ' 4321 ');
    await vi.waitFor(() => expect(card.querySelector('#cast-pair-said').textContent).toBe('Bedroom is paired.'));
    expect(post).toHaveBeenCalledWith('/api/cast/pairing/p1', { pin: '4321' });
    expect(card.querySelector('#cast-pin')).toBeNull();
    await vi.waitFor(() => expect(card.querySelector('[data-cast-forget]')).not.toBeNull());
    expect(card.textContent).toContain('Paired Apple TVs');
    card.querySelector('[data-cast-forget]').click();
    await vi.waitFor(() => expect(card.querySelector('#cast-pair-said').textContent).toContain('Bedroom is forgotten'));
    expect(del).toHaveBeenCalledWith('/api/cast/paired/AA%3ABB%3ACC%3ADD%3AEE%3A01');
  });

  it('says a refused PIN or a TV that does not answer, and cancels a pairing', async () => {
    const { post, del } = mockPairing();
    vi.spyOn(api, 'put').mockResolvedValue({ enabled: true, how: 'self', found: 1 });
    const card = await openCard();
    card.querySelector('[data-cast-pair]').click();
    await vi.waitFor(() => expect(card.querySelector('#cast-pin')).not.toBeNull());
    typePin(card, '0000');
    await vi.waitFor(() =>
      expect(card.querySelector('#cast-pair-said').textContent).toContain('That PIN was not accepted')
    );
    card.querySelector('[data-cast-pair]').click();
    await vi.waitFor(() => expect(card.querySelector('[data-cast-pair-cancel]')).not.toBeNull());
    card.querySelector('[data-cast-pair-cancel]').click();
    await vi.waitFor(() => expect(del).toHaveBeenCalledWith('/api/cast/pairing/p1'));
    expect(card.querySelector('#cast-pin')).toBeNull();
    post.mockRejectedValueOnce(new Error('The Apple TV did not start pairing. Check that it is on, then try again.'));
    card.querySelector('[data-cast-pair]').click();
    await vi.waitFor(() =>
      expect(card.querySelector('#cast-pair-said').textContent).toContain('did not start pairing')
    );
  });

  it('shows the paired list when the card opens, and says a forget that failed', async () => {
    const { del } = mockPairing({ paired: [{ id: 'AA:BB:CC:DD:EE:01', name: 'Bedroom', model: '', paired_at: 1 }] });
    const card = await openCard();
    await vi.waitFor(() => expect(card.querySelector('[data-cast-forget]')).not.toBeNull());
    del.mockRejectedValueOnce(new Error('Forbidden'));
    card.querySelector('[data-cast-forget]').click();
    await vi.waitFor(() => expect(card.querySelector('#cast-pair-said').textContent).toBe('Forbidden'));
    vi.spyOn(api, 'get').mockRejectedValue(new Error('gone'));
    del.mockRejectedValueOnce(new Error(''));
    card.querySelector('[data-cast-forget]').click();
    await vi.waitFor(() => expect(card.querySelector('#cast-paired').textContent).toBe(''));
    expect(card.querySelector('#cast-pair-said').textContent).toBe('Casting could not be changed.');
  });

  it('marks paired devices, in the card and in the player menu', () => {
    const shown = String(foundHtml([{ ...APPLE, paired: true }]));
    expect(shown).toContain('Paired');
    expect(shown).not.toContain('data-cast-pair=');
    expect(String(foundHtml([{ ...APPLE, pairable: false }]))).not.toContain('data-cast-pair=');
    expect(pairedHtml([])).toBe('');
    expect(String(pinHtml('Den'))).toContain('Type the four digits Den shows.');
    const [found] = castMenuSections([{ ...APPLE, paired: true }], {
      video: true,
      current: null,
      onPick() {},
      onLook() {},
      onStop() {},
    });
    expect(found.items[0].hint).toBe('AirPlay · AppleTV6,2');
  });
});
