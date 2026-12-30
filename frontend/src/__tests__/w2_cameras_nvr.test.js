import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const calls = [];
let answers = {};
vi.mock('../api.js', () => ({
  api: {
    get: async (url) => {
      calls.push(['GET', url]);
      if (Object.prototype.hasOwnProperty.call(answers, url)) {
        const found = answers[url];
        if (found instanceof Error) throw found;
        return found;
      }
      if (url === '/api/cameras/snooze') return { snooze: {} };
      return undefined;
    },
    put: async (url, body) => {
      calls.push(['PUT', url, body]);
      const found = answers[`PUT ${url}`];
      return typeof found === 'function' ? found(body) : found;
    },
    post: async (url, body) => {
      calls.push(['POST', url, body]);
      const found = answers[`POST ${url}`];
      if (found instanceof Error) throw found;
      return typeof found === 'function' ? found(body) : found;
    },
  },
  signedUrl: (url) => `${url}${url.includes('?') ? '&' : '?'}kv=sig`,
}));
vi.mock('../components/dock.js', () => ({ makeDraggable: vi.fn(), bringToFront: vi.fn() }));

const cams = await import('../components/cameras-app.js');
const flush = () => new Promise((r) => setTimeout(r, 0));

const STATE = { installed: true, running: true, cameras: ['front_door', 'drive'], problem: '', admin: true };
const EVENTS = {
  events: [
    { id: 'e2', camera: 'drive', label: 'car', start: 1765800100, end: 1765800140, score: 0.8, zones: ['lane'] },
    {
      id: 'e1',
      camera: 'front_door',
      label: 'person',
      start: 1765800000,
      end: 1765800025,
      score: 0.91,
      zones: ['porch'],
    },
  ],
};

describe('Wave 2 Cameras NVR', () => {
  beforeEach(() => {
    calls.length = 0;
    window.localStorage?.clear?.();
    answers = {
      '/api/cameras': STATE,
      '/api/cameras/snooze': { snooze: {} },
      '/api/cameras/events': EVENTS,
      '/api/cameras/events?day=2025-12-14': { events: [] },
      '/api/cameras/events?day=2025-12-16': { events: [] },
      'PUT /api/cameras/snooze': (body) => ({
        snooze: body.duration === 'off' ? {} : { [body.camera]: Math.floor(Date.now() / 1000) + 1800 },
      }),
    };
    document.body.innerHTML = '';
    delete window.RTCPeerConnection;
  });

  afterEach(() => {
    cams.stopLiveStreams();
    delete window.RTCPeerConnection;
  });

  it('switches multi-view grid layouts and persists selection to localStorage', async () => {
    const win = await cams.openCamerasApp();
    const btn2x2 = /** @type {HTMLButtonElement} */ (win.querySelector('[data-cams-layout="2x2"]'));
    expect(btn2x2).toBeTruthy();
    btn2x2.click();
    expect(win.querySelector('.cams-grid')?.classList.contains('cams-grid--2x2')).toBe(true);
    expect(cams.readLayout()).toBe('2x2');

    const btn3x3 = /** @type {HTMLButtonElement} */ (win.querySelector('[data-cams-layout="3x3"]'));
    btn3x3.click();
    expect(win.querySelector('.cams-grid')?.classList.contains('cams-grid--3x3')).toBe(true);
    expect(cams.readLayout()).toBe('3x3');
  });

  it('connects WebRTC live stream when available and gracefully falls back to snapshots when unavailable', async () => {
    const win = await cams.openCamerasApp();
    // Without RTCPeerConnection, toggling Live falls back cleanly to snapshots with notice
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-cams-stream="live"]')).click();
    await flush();
    expect(win.querySelector('.cams-live-note')?.textContent).toMatch(/snapshots/i);
    expect(win.querySelector('[data-cams-stream="snapshot"]')?.getAttribute('aria-pressed')).toBe('true');

    // With mocked RTCPeerConnection + valid SDP answer, attaches video element
    const closed = [];
    class FakePeer {
      constructor() {
        this.ontrack = null;
        this.onconnectionstatechange = null;
        this.localDescription = null;
        this.connectionState = 'connected';
      }
      addTransceiver() {}
      async createOffer() {
        return { type: 'offer', sdp: 'v=0\r\no=- 1 1 IN IP4 127.0.0.1\r\n' };
      }
      async setLocalDescription(desc) {
        this.localDescription = desc;
      }
      async setRemoteDescription(desc) {
        this.remoteDescription = desc;
        this.ontrack?.({ streams: [{}], track: {} });
      }
      close() {
        closed.push(true);
      }
    }
    /** @type {any} */ (window).RTCPeerConnection = FakePeer;
    answers['POST /api/cameras/live/front_door/webrtc'] = { sdp: 'v=0\r\no=- 2 2 IN IP4 127.0.0.1\r\n' };
    answers['POST /api/cameras/live/drive/webrtc'] = { sdp: 'v=0\r\no=- 2 2 IN IP4 127.0.0.1\r\n' };

    /** @type {HTMLButtonElement} */ (win.querySelector('[data-cams-stream="live"]')).click();
    await flush();
    await flush();
    expect(calls.some(([m, u]) => m === 'POST' && u === '/api/cameras/live/front_door/webrtc')).toBe(true);
    expect(win.querySelectorAll('video.cams-live-video').length).toBe(2);

    // Switching back to Snapshots closes peers cleanly
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-cams-stream="snapshot"]')).click();
    expect(closed.length).toBeGreaterThanOrEqual(2);
  });

  it('snoozes and resumes per-camera alerts via PUT /api/cameras/snooze', async () => {
    const win = await cams.openCamerasApp();
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-cams-snooze-open="front_door"]')).click();
    const opt30m = /** @type {HTMLButtonElement} */ (
      win.querySelector('[data-cams-snooze-cam="front_door"][data-cams-snooze-dur="30m"]')
    );
    expect(opt30m).toBeTruthy();
    opt30m.click();
    await flush();
    expect(calls).toContainEqual(['PUT', '/api/cameras/snooze', { camera: 'front_door', duration: '30m' }]);
    expect(win.querySelector('.cams-snooze-badge')?.textContent).toMatch(/Snoozed/i);

    // Open menu again and resume alerts
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-cams-snooze-open="front_door"]')).click();
    const optOff = /** @type {HTMLButtonElement} */ (
      win.querySelector('[data-cams-snooze-cam="front_door"][data-cams-snooze-dur="off"]')
    );
    optOff.click();
    await flush();
    expect(calls).toContainEqual(['PUT', '/api/cameras/snooze', { camera: 'front_door', duration: 'off' }]);
    expect(win.querySelector('.cams-snooze-badge')).toBeNull();
  });

  it('renders 24h scrubbable detection timeline, updates tooltip on hover, navigates days, and opens event modal on click', async () => {
    const win = await cams.openCamerasApp();
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-cams-tab="events"]')).click();
    await flush();

    const bands = [...win.querySelectorAll('[data-cams-tl-event]')];
    expect(bands.length).toBe(2);
    expect(/** @type {HTMLElement} */ (bands[0]).style.left).toMatch(/%$/);

    // Hover updates timeline tip text
    bands[0].dispatchEvent(new MouseEvent('mouseover', { bubbles: true }));
    expect(win.querySelector('[data-cams-tl-tip]')?.textContent).toContain('Drive');

    // Click jumps directly to event clip/snapshot modal
    /** @type {HTMLButtonElement} */ (bands[0]).click();
    expect(win.querySelector('[data-cams-ev-back]')).toBeTruthy();
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-cams-ev-close]')).click();

    // Stepping to previous day queries /api/cameras/events?day=2025-12-14
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-cams-day-step="-1"]')).click();
    await flush();
    expect(calls).toContainEqual(['GET', '/api/cameras/events?day=2025-12-14']);
    expect(cams.shiftUtcDay('2025-12-15', 1)).toBe('2025-12-16');
  });

  it('closes prior peer on reconnect, dismisses snooze menu on Escape, and cleans up on visibilitychange / auth:logout', async () => {
    const { KibotoEventBus } = await import('../event-bus.js');
    const closedPeers = [];
    class TrackedPeer {
      constructor() {
        this.ontrack = null;
        this.onconnectionstatechange = null;
        this.localDescription = null;
        this.connectionState = 'connected';
      }
      addTransceiver() {}
      async createOffer() {
        return { type: 'offer', sdp: 'v=0\r\no=- 1 1 IN IP4 127.0.0.1\r\n' };
      }
      async setLocalDescription(d) {
        this.localDescription = d;
      }
      async setRemoteDescription() {}
      close() {
        closedPeers.push(this);
      }
    }
    /** @type {any} */ (window).RTCPeerConnection = TrackedPeer;
    answers['POST /api/cameras/live/front_door/webrtc'] = { sdp: 'v=0\r\no=- 2 2 IN IP4 127.0.0.1\r\n' };
    answers['POST /api/cameras/live/drive/webrtc'] = { sdp: 'v=0\r\no=- 2 2 IN IP4 127.0.0.1\r\n' };

    const win = await cams.openCamerasApp();
    await cams.show('live');
    // Escape dismisses open snooze menu popover
    /** @type {HTMLButtonElement} */ (win.querySelector('[data-cams-snooze-open="front_door"]')).click();
    expect(win.querySelector('.cams-snooze-menu')).toBeTruthy();
    win.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
    expect(win.querySelector('.cams-snooze-menu')).toBeNull();

    // Calling connectLiveStream twice for the same camera closes the prior peer
    const tile = win.querySelector('[data-cams-cam="front_door"]');
    await cams.connectLiveStream(tile, 'front_door');
    const before = closedPeers.length;
    await cams.connectLiveStream(tile, 'front_door');
    expect(closedPeers.length).toBeGreaterThan(before);

    // visibilitychange when hidden stops active live streams
    const beforeVis = closedPeers.length;
    Object.defineProperty(document, 'hidden', { configurable: true, value: true });
    document.dispatchEvent(new Event('visibilitychange'));
    expect(closedPeers.length).toBeGreaterThan(beforeVis);
    Object.defineProperty(document, 'hidden', { configurable: true, value: false });

    // auth:logout clears window and stops streams
    await cams.connectLiveStream(tile, 'front_door');
    const beforeLogout = closedPeers.length;
    KibotoEventBus.emit('auth:logout');
    expect(closedPeers.length).toBeGreaterThan(beforeLogout);
    expect(win.classList.contains('open')).toBe(false);
  });
});
