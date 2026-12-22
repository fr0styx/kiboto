/** Remote desktop (RDP) in the browser (ADR 0017): the window, with Apache Guacamole's client mocked. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const fake = vi.hoisted(() => {
  const made = { tunnels: [], clients: [], keyboards: [], mice: [], writers: [], readers: [] };
  class Display {
    constructor() {
      this.el = document.createElement('div');
      this.el.className = 'fake-display';
      this.w = 1000;
      this.h = 500;
      this.scale = vi.fn();
      this.showCursor = vi.fn();
    }
    getElement() {
      return this.el;
    }
    getWidth() {
      return this.w;
    }
    getHeight() {
      return this.h;
    }
  }
  class WebSocketTunnel {
    constructor(url) {
      this.url = url;
      made.tunnels.push(this);
    }
  }
  class Client {
    constructor(tunnel) {
      this.tunnel = tunnel;
      this.display = new Display();
      this.connect = vi.fn();
      this.disconnect = vi.fn();
      this.sendKeyEvent = vi.fn();
      this.sendMouseState = vi.fn();
      this.sendSize = vi.fn();
      this.createClipboardStream = vi.fn(() => ({ index: 1 }));
      made.clients.push(this);
    }
    getDisplay() {
      return this.display;
    }
  }
  class Mouse {
    constructor(el) {
      this.el = el;
      this.handlers = {};
      this.setCursor = vi.fn(() => true);
      made.mice.push(this);
    }
    onEach(types, fn) {
      for (const k of types) this.handlers[k] = fn;
    }
  }
  Mouse.Touchscreen = class extends Mouse {};
  class Keyboard {
    constructor(el) {
      this.el = el;
      this.reset = vi.fn();
      made.keyboards.push(this);
    }
  }
  class StringWriter {
    constructor(stream) {
      this.stream = stream;
      this.sendText = vi.fn();
      this.sendEnd = vi.fn();
      made.writers.push(this);
    }
  }
  class StringReader {
    constructor(stream) {
      this.stream = stream;
      made.readers.push(this);
    }
  }
  const G = {
    WebSocketTunnel,
    Client,
    Mouse,
    Keyboard,
    StringWriter,
    StringReader,
    AudioPlayer: { getSupportedTypes: () => ['audio/L16'] },
    AudioContextFactory: { getAudioContext: () => ({ resume: () => Promise.resolve() }) },
  };
  return { G, made };
});

vi.mock('../../vendor/guacamole-common-js/guacamole-common.js', () => ({ default: fake.G }));
vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));
vi.mock('../components/dock.js', () => ({ bringToFront: vi.fn(), makeDraggable: vi.fn() }));

import { api } from '../api.js';
import { showToast } from '../toast.js';
import { mayTurnOnRdp, offerRemoteDesktop } from '../components/vm/rdp-offer.js';
import {
  closeRemoteDesktop,
  fit,
  keysymFor,
  loadGuacamole,
  mayForget,
  openRemoteDesktop,
  problemWords,
  sendClipboard,
  sizeChanged,
  startSession,
  usesRemembered,
} from '../components/vm/remote-desktop.js';

const VM = { id: 'vm1', name: 'Win11' };
const READY = { service: true, bridged: true, audio: true, remembered: false, user: '' };
const win = () => document.getElementById('vm-rdp-window');
const panel = () => win().querySelector('[data-rdp-panel]');
const act = (what) => /** @type {HTMLButtonElement} */ (win().querySelector(`[data-rdp="${what}"]`));

function fill(form, user, password, remember = false) {
  form.querySelector('[name="username"]').value = user;
  form.querySelector('[name="password"]').value = password;
  form.querySelector('[name="remember"]').checked = remember;
}

async function connected(info = READY) {
  vi.mocked(api.get).mockResolvedValue(info);
  vi.mocked(api.post).mockResolvedValue({ ticket: 'zdt_x', ws_path: '/api/vms/vm1/desktop/ws?ticket=zdt_x' });
  await openRemoteDesktop(VM);
  const form = panel().querySelector('form');
  fill(form, 'alice', 'Dummy-Other-77');
  form.requestSubmit();
  await vi.waitFor(() => expect(fake.made.clients.length).toBe(1));
  const client = fake.made.clients[0];
  client.onstatechange(3);
  return client;
}

beforeEach(() => {
  document.body.innerHTML = '';
  for (const list of Object.values(fake.made)) list.length = 0;
  vi.mocked(api.get).mockReset();
  vi.mocked(api.post).mockReset();
  vi.mocked(api.put).mockReset();
  vi.mocked(showToast).mockReset();
  /** @type {any} */ (globalThis).kibotoUser = { scopes: ['vms:read'] };
});
afterEach(() => {
  closeRemoteDesktop();
  vi.useRealTimers();
  delete (/** @type {any} */ (globalThis).kibotoUser);
});

describe('what a session problem says', () => {
  it('reads the tunnel close reasons and guacd status codes as plain words', () => {
    expect(problemWords({ code: NaN, message: "The remote desktop service isn't running." })).toContain(
      "service isn't running on this Kiboto"
    );
    expect(problemWords({ code: NaN, message: 'Unauthorized or expired desktop ticket' })).toContain('took too long');
    expect(problemWords({ code: NaN, message: 'Forbidden origin' })).toContain('usual address');
    expect(problemWords({ code: NaN, message: 'The remote desktop could not be opened.' })).toContain("didn't answer");
    expect(problemWords({ code: 0x0301, message: 'Authentication failure' })).toBe(
      "The machine didn't accept that account name or password."
    );
    expect(problemWords({ code: 0x0207 })).toContain('remote desktop port');
    // xrdp without NLA, with Remember ticked: not a wrong password
    for (const message of ['Security negotiation failed (wrong security type?)', 'wrong security type']) {
      const said = problemWords({ code: 0x0301, message });
      expect(said).toContain('(NLA)');
      expect(said).toContain('Untick Remember');
    }
    expect(problemWords({ code: 0x0209 })).toContain('elsewhere');
    expect(problemWords({ code: 0x020b })).toBe('The machine ended the session.');
    expect(problemWords({ code: 0x0200 })).toBe('The remote desktop stopped.');
    expect(problemWords(null)).toBe('The remote desktop stopped.');
  });
});

describe('the console offers Remote desktop', () => {
  it('when the service is on, or to someone who may turn it on', async () => {
    const btn = document.createElement('button');
    vi.mocked(api.get).mockResolvedValue({ service: true });
    expect(await offerRemoteDesktop(btn, 'vm1')).toBe(true);
    expect(btn.hidden).toBe(false);
    expect(api.get).toHaveBeenCalledWith('/api/vms/vm1/desktop');
    vi.mocked(api.get).mockResolvedValue({ service: false });
    expect(await offerRemoteDesktop(btn, 'vm1')).toBe(false);
    expect(btn.hidden).toBe(true);
    expect(await offerRemoteDesktop(btn, 'vm1', { scopes: ['system:config'] })).toBe(true);
    vi.mocked(api.get).mockRejectedValue(new Error('no'));
    expect(await offerRemoteDesktop(btn, 'vm1', { scopes: ['*'] })).toBe(false);
    expect(await offerRemoteDesktop(null, 'vm1')).toBe(false);
    expect(mayTurnOnRdp({ user: { scopes: ['*'] } })).toBe(true);
    expect(mayTurnOnRdp(null)).toBe(false);
  });

  it('keeps the answer for the machine shown last', async () => {
    const btn = document.createElement('button');
    let first;
    vi.mocked(api.get)
      .mockReturnValueOnce(new Promise((r) => (first = r)))
      .mockResolvedValueOnce({ service: false });
    const a = offerRemoteDesktop(btn, 'vm1');
    await offerRemoteDesktop(btn, 'vm2');
    first({ service: true });
    expect(await a).toBe(false);
    expect(btn.hidden).toBe(true);
  });
});

describe('the Remote desktop window', () => {
  it('says the service is off and lets an admin turn it on, then asks for the account', async () => {
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['*'] };
    vi.mocked(api.get)
      .mockResolvedValueOnce({ ...READY, service: false })
      .mockResolvedValueOnce(READY);
    vi.mocked(api.put).mockResolvedValue({ enabled: true });
    await openRemoteDesktop(VM);
    expect(win().querySelector('#vm-rdp-title').textContent).toBe('Remote desktop: Win11');
    expect(panel().textContent).toContain('Remote desktop is off on this Kiboto.');
    act('on').click();
    await vi.waitFor(() => expect(panel().querySelector('form')).not.toBeNull());
    expect(api.put).toHaveBeenCalledWith('/api/vm-desktop', { on: true });
  });

  it('tells someone else to ask an admin, and says a refused turn-on', async () => {
    vi.mocked(api.get).mockResolvedValue({ ...READY, service: false });
    await openRemoteDesktop(VM);
    expect(panel().textContent).toContain('Ask an admin to turn it on.');
    expect(act('on')).toBeNull();
    closeRemoteDesktop();
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['system:config'] };
    vi.mocked(api.put).mockRejectedValue(Object.assign(new Error('Docker did not answer'), { error: 'x' }));
    await openRemoteDesktop(VM);
    act('on').click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Docker did not answer', 'error'));
    expect(act('on').disabled).toBe(false);
  });

  it('says a machine on the private network cannot use it before offering to turn the service on', async () => {
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['*'] };
    vi.mocked(api.get).mockResolvedValue({ ...READY, service: false, bridged: false });
    await openRemoteDesktop(VM);
    expect(panel().textContent).toContain('Remote desktop needs the machine on the home network.');
    expect(act('on')).toBeNull(); // no download for a machine that still couldn't connect
  });

  it('explains a machine on the private network instead of asking for a password', async () => {
    vi.mocked(api.get).mockResolvedValue({ ...READY, bridged: false });
    await openRemoteDesktop(VM);
    expect(panel().textContent).toContain('Remote desktop needs the machine on the home network.');
    expect(panel().textContent).toContain('Bridge');
    expect(panel().querySelector('form')).toBeNull();
  });

  it('after a Bridge fallback says the bridge is not available here instead of "set it to Bridge"', async () => {
    vi.mocked(api.get).mockResolvedValue({ ...READY, bridged: false, fell_back: true, chosen: 'br0' });
    await openRemoteDesktop(VM);
    const words = panel().textContent;
    expect(words).toContain('Remote desktop needs the machine on the home network.');
    expect(words).toContain("This machine is set to br0, but that bridge isn't available to Kiboto here");
    expect(words).not.toContain('set its network to Bridge');
  });

  it('says so in a toast when the machine cannot be read', async () => {
    vi.mocked(api.get).mockRejectedValue(new Error('Virtual machine not found.'));
    expect(await openRemoteDesktop(VM)).toBeNull();
    expect(showToast).toHaveBeenCalledWith('Virtual machine not found.', 'error');
  });

  it('asks for a password each time, with Remember off until ticked', async () => {
    vi.mocked(api.get).mockResolvedValue(READY);
    await openRemoteDesktop(VM);
    const form = panel().querySelector('form');
    expect(form.querySelector('[name="remember"]').checked).toBe(false);
    expect(form.textContent).toContain('Otherwise the password is asked each time.');
    fill(form, 'alice', '');
    form.requestSubmit();
    expect(form.querySelector('[data-rdp-form-problem]').hidden).toBe(false);
    expect(form.textContent).toContain("Type the password of the machine's account.");
    expect(api.post).not.toHaveBeenCalled();
  });

  it('asks for a ticket with the account, the size and the sound, then opens the tunnel', async () => {
    vi.mocked(api.get).mockResolvedValue(READY);
    vi.mocked(api.post).mockResolvedValue({ ticket: 'zdt_x', ws_path: '/api/vms/vm1/desktop/ws?ticket=zdt_x' });
    await openRemoteDesktop(VM);
    const form = panel().querySelector('form');
    fill(form, ' alice ', 'Dummy-Other-77', true);
    form.requestSubmit();
    await vi.waitFor(() => expect(fake.made.clients.length).toBe(1));
    const [url, body] = vi.mocked(api.post).mock.calls[0];
    expect(url).toBe('/api/vms/vm1/desktop/ticket');
    expect(body).toMatchObject({
      username: 'alice',
      password: 'Dummy-Other-77',
      remember: true,
      width: 1280,
      height: 800,
      dpi: 96,
      audio: ['audio/L16'],
    });
    expect(body.timezone).toMatch(/^[A-Za-z0-9_+/-]*$/);
    expect(fake.made.tunnels[0].url).toBe('/api/vms/vm1/desktop/ws');
    const client = fake.made.clients[0];
    expect(client.connect).toHaveBeenCalledWith('ticket=zdt_x');
    expect(win().querySelector('.vm-rdp-screen').contains(client.display.el)).toBe(true);
    expect(win().querySelector('#vm-rdp-pill').textContent).toBe('● Connecting…');
    client.onstatechange(3);
    expect(win().querySelector('#vm-rdp-pill').textContent).toBe('● Live');
    expect(win().querySelector('.vm-rdp-toolbar').hidden).toBe(false);
  });

  it('sends no sound formats when the machine has sound off, and uses a remembered password', async () => {
    vi.mocked(api.get).mockResolvedValue({ ...READY, audio: false, remembered: true, user: 'bob' });
    vi.mocked(api.post).mockResolvedValue({ ticket: 'zdt_y', ws_path: '/api/vms/vm1/desktop/ws?ticket=zdt_y' });
    await openRemoteDesktop(VM);
    const form = panel().querySelector('form');
    expect(form.querySelector('[name="username"]').value).toBe('bob');
    expect(form.textContent).toContain('A password is remembered for bob.');
    form.requestSubmit();
    await vi.waitFor(() => expect(fake.made.clients.length).toBe(1));
    expect(vi.mocked(api.post).mock.calls[0][1]).toMatchObject({ username: 'bob', password: '', audio: [] });
  });

  it('asks for the password when this person may not use the remembered one, and offers no Remember', async () => {
    vi.mocked(api.get).mockResolvedValue({ ...READY, remembered: true, remembered_usable: false, user: 'bob' });
    await openRemoteDesktop(VM);
    const form = panel().querySelector('form');
    expect(form.textContent).not.toContain('A password is remembered');
    expect(form.querySelector('[data-rdp="forget"]')).toBeNull();
    // keeping a password would replace the account of those who look after the machine
    expect(form.querySelector('[name="remember"]')).toBeNull();
    expect(form.textContent).not.toContain('Network Level Authentication (NLA)');
    form.requestSubmit();
    await vi.waitFor(() =>
      expect(form.querySelector('[data-rdp-form-problem]').textContent).toContain('Type the password')
    );
    expect(api.post).not.toHaveBeenCalled();
    expect(usesRemembered({ remembered: true })).toBe(true);
    expect(usesRemembered({ remembered: true, remembered_usable: true })).toBe(true);
    expect(usesRemembered({ remembered: false, remembered_usable: true })).toBe(false);
    expect(usesRemembered(null)).toBe(false);
  });

  it('forgets a remembered password on request', async () => {
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['vms:manage'] };
    vi.mocked(api.get).mockResolvedValue({ ...READY, remembered: true, user: 'bob' });
    vi.mocked(api.put).mockResolvedValue(READY);
    await openRemoteDesktop(VM);
    act('forget').click();
    await vi.waitFor(() => expect(panel().textContent).not.toContain('remembered for'));
    expect(api.put).toHaveBeenCalledWith('/api/vms/vm1/desktop', { forget_password: true });
  });

  it("shows the server's words when no ticket is given, with Connect again", async () => {
    vi.mocked(api.get).mockResolvedValue(READY);
    vi.mocked(api.post).mockRejectedValue(new Error('Start the machine first.'));
    await openRemoteDesktop(VM);
    const form = panel().querySelector('form');
    fill(form, 'alice', 'Dummy-Other-77');
    form.requestSubmit();
    await vi.waitFor(() => expect(panel().textContent).toContain('Start the machine first.'));
    expect(win().querySelector('.vm-rdp-screen').hidden).toBe(true);
    act('again').click();
    await vi.waitFor(() => expect(panel().querySelector('form')).not.toBeNull());
  });

  it('passes keys, the mouse and Ctrl+Alt+Del to the machine', async () => {
    const client = await connected();
    const keyboard = fake.made.keyboards[0];
    expect(keyboard.el).toBe(win().querySelector('.vm-rdp-screen'));
    expect(keyboard.onkeydown(0x61)).toBe(false);
    keyboard.onkeyup(0x61);
    expect(client.sendKeyEvent.mock.calls).toEqual([
      [1, 0x61],
      [0, 0x61],
    ]);
    const state = { x: 10, y: 20, left: true };
    fake.made.mice[0].handlers.mousedown({ state });
    fake.made.mice[1].handlers.mousemove({ state });
    expect(client.sendMouseState).toHaveBeenCalledWith(state, true);
    client.display.oncursor('canvas', 1, 2);
    expect(client.display.showCursor).toHaveBeenCalledWith(false);
    client.sendKeyEvent.mockClear();
    act('cad').click();
    expect(client.sendKeyEvent.mock.calls).toEqual([
      [1, 0xffe3],
      [1, 0xffe9],
      [1, 0xffff],
      [0, 0xffff],
      [0, 0xffe9],
      [0, 0xffe3],
    ]);
  });

  it('copies text from the machine and sends this computer’s clipboard', async () => {
    const writeText = vi.fn(() => Promise.resolve());
    const readText = vi.fn(() => Promise.resolve('hello'));
    Object.defineProperty(navigator, 'clipboard', { value: { writeText, readText }, configurable: true });
    const client = await connected();
    client.onclipboard({}, 'image/png');
    expect(fake.made.readers.length).toBe(0);
    client.onclipboard({}, 'text/plain');
    const reader = fake.made.readers[0];
    reader.ontext('hel');
    reader.ontext('lo');
    reader.onend();
    expect(writeText).toHaveBeenCalledWith('hello');
    act('clip').click();
    await vi.waitFor(() => expect(fake.made.writers.length).toBe(1));
    expect(client.createClipboardStream).toHaveBeenCalledWith('text/plain');
    expect(fake.made.writers[0].sendText).toHaveBeenCalledWith('hello');
    expect(fake.made.writers[0].sendEnd).toHaveBeenCalled();
    readText.mockRejectedValueOnce(new Error('denied'));
    expect(await sendClipboard(fake.G, { client })).toBe(false);
    expect(showToast).toHaveBeenLastCalledWith(expect.stringContaining('clipboard has no text'), 'info');
  });

  it('says a wrong password in words and lets go of the session', async () => {
    const client = await connected();
    client.onerror({ code: 0x0301, message: 'Authentication failure (invalid credentials?)' });
    expect(panel().textContent).toContain("The machine didn't accept that account name or password.");
    expect(panel().textContent).toContain('Details: Authentication failure');
    expect(client.disconnect).toHaveBeenCalled();
    expect(fake.made.keyboards[0].reset).toHaveBeenCalled();
    expect(win().querySelector('#vm-rdp-pill').textContent).toBe('● Disconnected');
    client.onstatechange(5); // the client's own close afterwards changes nothing
    expect(panel().textContent).toContain('account name or password');
  });

  it('says when guacd is missing and when the session ends', async () => {
    let client = await connected();
    client.tunnel.onerror({ code: NaN, message: "The remote desktop service isn't running." });
    expect(panel().textContent).toContain("The remote desktop service isn't running on this Kiboto.");
    closeRemoteDesktop();
    fake.made.clients.length = 0;
    client = await connected();
    client.onstatechange(5);
    expect(panel().textContent).toContain('The remote desktop session ended.');
  });

  it('offers Full screen only where the browser has it, for the whole window with its toolbar', async () => {
    const had = Object.getOwnPropertyDescriptor(Element.prototype, 'requestFullscreen');
    delete (/** @type {any} */ (Element.prototype).requestFullscreen);
    try {
      await connected();
      expect(act('full').hidden).toBe(true); // an iPhone: no Full screen that does nothing
      closeRemoteDesktop();
      fake.made.clients.length = 0;
      const ask = vi.fn(() => Promise.resolve());
      /** @type {any} */ (Element.prototype).requestFullscreen = ask;
      await connected();
      expect(act('full').hidden).toBe(false);
      act('full').click();
      expect(ask.mock.contexts[0]).toBe(win());
      expect(win().contains(win().querySelector('[data-rdp-keys]'))).toBe(true);
      expect(win().contains(win().querySelector('.vm-rdp-toolbar'))).toBe(true);
    } finally {
      if (had) Object.defineProperty(Element.prototype, 'requestFullscreen', had);
      else delete (/** @type {any} */ (Element.prototype).requestFullscreen);
    }
  });

  it('disconnects on request and closes with its session', async () => {
    const client = await connected();
    act('end').click();
    expect(client.disconnect).toHaveBeenCalled();
    expect(panel().textContent).toContain('The remote desktop session ended.');
    act('close').click();
    expect(win()).toBeNull();
  });

  it('scales the screen to the window and asks the machine for the new size once it settles', async () => {
    vi.useFakeTimers();
    const box = { width: 500, height: 500 };
    const client = { sendSize: vi.fn() };
    const display = { getWidth: () => 1000, getHeight: () => 500, scale: vi.fn() };
    const screen = { getBoundingClientRect: () => box };
    const s = { client, display, screen, sent: '1280x800', timer: 0 };
    fit(s);
    expect(display.scale).toHaveBeenLastCalledWith(0.5);
    box.width = 1200;
    box.height = 700;
    sizeChanged(s);
    sizeChanged(s);
    expect(client.sendSize).not.toHaveBeenCalled();
    vi.advanceTimersByTime(300);
    expect(client.sendSize).toHaveBeenCalledTimes(1);
    expect(client.sendSize).toHaveBeenCalledWith(1200, 700);
    sizeChanged(s);
    vi.advanceTimersByTime(300);
    expect(client.sendSize).toHaveBeenCalledTimes(1); // the same size is not asked again
    display.getWidth = () => 0;
    display.scale.mockClear();
    fit(s);
    expect(display.scale).not.toHaveBeenCalled();
  });

  it('loads the client once', async () => {
    const a = await loadGuacamole();
    expect(a).toBe(fake.G);
    expect(await loadGuacamole()).toBe(a);
  });
});

describe('a ticket or answer that comes back too late (UI-10)', () => {
  /** A ticket request that answers only when told. */
  function heldTicket() {
    /** @type {(v: any) => void} */
    let give = () => {};
    vi.mocked(api.post).mockImplementationOnce(() => new Promise((r) => (give = r)));
    return (v = { ticket: 'zdt_x', ws_path: '/api/vms/vm1/desktop/ws?ticket=zdt_x' }) => give(v);
  }

  it('opens no tunnel when the window was closed while the ticket was on its way', async () => {
    vi.mocked(api.get).mockResolvedValue(READY);
    const give = heldTicket();
    await openRemoteDesktop(VM);
    const form = panel().querySelector('form');
    fill(form, 'alice', 'Dummy-Other-77');
    form.requestSubmit();
    await vi.waitFor(() => expect(api.post).toHaveBeenCalled());
    closeRemoteDesktop();
    give();
    await new Promise((r) => setTimeout(r, 0));
    expect(fake.made.tunnels.length).toBe(0);
    expect(fake.made.clients.length).toBe(0);
  });

  it("does not open A's session under B when B is opened while A's ticket is on its way", async () => {
    vi.mocked(api.get).mockResolvedValue(READY);
    const give = heldTicket();
    await openRemoteDesktop(VM);
    const form = panel().querySelector('form');
    fill(form, 'alice', 'Dummy-Other-77');
    form.requestSubmit();
    await vi.waitFor(() => expect(api.post).toHaveBeenCalled());
    await openRemoteDesktop({ id: 'vm2', name: 'Ubuntu' });
    give();
    await new Promise((r) => setTimeout(r, 0));
    expect(fake.made.clients.length).toBe(0);
    expect(win().querySelector('#vm-rdp-title').textContent).toBe('Remote desktop: Ubuntu');
    expect(panel().querySelector('form')).not.toBeNull();
    expect(win().querySelector('#vm-rdp-pill').hidden).toBe(true);
  });

  it('drops an older machine answer that arrives after a newer one', async () => {
    /** @type {(v: any) => void} */
    let first = () => {};
    vi.mocked(api.get)
      .mockImplementationOnce(() => new Promise((r) => (first = r)))
      .mockResolvedValueOnce({ ...READY, user: 'bee' });
    const a = openRemoteDesktop(VM);
    await openRemoteDesktop({ id: 'vm2', name: 'Ubuntu' });
    first({ ...READY, user: 'ay' });
    expect(await a).toBeNull();
    expect(win().querySelector('#vm-rdp-title').textContent).toBe('Remote desktop: Ubuntu');
    expect(panel().querySelector('[name="username"]').value).toBe('bee');
  });

  it('ends the old session before a new one starts, and Connect again adds no second keyboard', async () => {
    const client = await connected();
    const s = startSession(win(), fake.G, { ws_path: '/api/vms/vm1/desktop/ws?ticket=zdt_y' });
    expect(client.disconnect).toHaveBeenCalled();
    expect(fake.made.keyboards.length).toBe(1);
    fake.made.keyboards[0].onkeydown(0x62);
    expect(s.client.sendKeyEvent).toHaveBeenCalledWith(1, 0x62);
    expect(client.sendKeyEvent).not.toHaveBeenCalledWith(1, 0x62);
  });
});

describe('who sees "Forget it" (UI-19)', () => {
  it('only someone who may manage machines, as the server asks', async () => {
    vi.mocked(api.get).mockResolvedValue({ ...READY, remembered: true, user: 'bob' });
    await openRemoteDesktop(VM);
    expect(panel().textContent).toContain('A password is remembered for bob');
    expect(panel().querySelector('[data-rdp="forget"]')).toBeNull();
    expect(mayForget({ scopes: ['vms:read'] })).toBe(false);
    expect(mayForget({ user: { scopes: ['vms:manage'] } })).toBe(true);
    expect(mayForget({ scopes: ['*'] })).toBe(true);
    expect(mayForget(null)).toBe(false);
  });
});

describe('the phone keyboard (UI-23)', () => {
  afterEach(() => {
    delete (/** @type {any} */ (window).matchMedia);
  });

  it('is offered on touch screens and types into the machine', async () => {
    /** @type {any} */ (window).matchMedia = (q) => ({ matches: q === '(pointer: coarse)' });
    const client = await connected();
    const keys = act('keys');
    expect(keys.hidden).toBe(false);
    const field = /** @type {HTMLInputElement} */ (win().querySelector('[data-rdp-keys]'));
    keys.click();
    expect(document.activeElement).toBe(field);
    client.sendKeyEvent.mockClear();
    field.value = 'hé€';
    field.dispatchEvent(new Event('input'));
    expect(field.value).toBe('');
    expect(client.sendKeyEvent.mock.calls).toEqual([
      [1, 0x68],
      [0, 0x68],
      [1, 0xe9],
      [0, 0xe9],
      [1, 0x010020ac],
      [0, 0x010020ac],
    ]);
    client.sendKeyEvent.mockClear();
    field.dispatchEvent(new KeyboardEvent('keydown', { key: 'Backspace', cancelable: true }));
    field.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', cancelable: true }));
    field.dispatchEvent(new KeyboardEvent('keydown', { key: 'a', cancelable: true }));
    expect(client.sendKeyEvent.mock.calls).toEqual([
      [1, 0xff08],
      [0, 0xff08],
      [1, 0xff0d],
      [0, 0xff0d],
    ]);
    expect(keysymFor('\n')).toBe(0xff0d);
  });

  it('is not offered with a mouse', async () => {
    await connected();
    expect(act('keys').hidden).toBe(true);
  });

  /** @returns {Promise<[any, HTMLInputElement]>} */
  async function phoneField() {
    /** @type {any} */ (window).matchMedia = (q) => ({ matches: q === '(pointer: coarse)' });
    const client = await connected();
    client.sendKeyEvent.mockClear();
    return [client, /** @type {HTMLInputElement} */ (win().querySelector('[data-rdp-keys]'))];
  }

  const typing = (type, data = null, extra = {}) =>
    new InputEvent('beforeinput', { inputType: type, data, cancelable: true, ...extra });

  it('sends each typed character, deletion and line as it comes, never through the field', async () => {
    const [client, field] = await phoneField();
    const ev = typing('insertText', 'a');
    field.dispatchEvent(ev);
    expect(ev.defaultPrevented).toBe(true);
    field.dispatchEvent(typing('deleteContentBackward')); // Android: Backspace as "Unidentified"
    field.dispatchEvent(new KeyboardEvent('keydown', { key: 'Unidentified', cancelable: true }));
    field.dispatchEvent(typing('insertLineBreak'));
    const other = typing('insertReplacementText');
    field.dispatchEvent(other);
    expect(other.defaultPrevented).toBe(false); // lands in the field; input sends it
    expect(client.sendKeyEvent.mock.calls).toEqual([
      [1, 0x61],
      [0, 0x61],
      [1, 0xff08],
      [0, 0xff08],
      [1, 0xff0d],
      [0, 0xff0d],
    ]);
  });

  it('sends a word the keyboard composes once, when it is finished', async () => {
    const [client, field] = await phoneField();
    field.dispatchEvent(new CompositionEvent('compositionstart', { data: '' }));
    for (const part of ['h', 'he', 'hey']) {
      field.dispatchEvent(typing('insertCompositionText', part, { isComposing: true }));
      field.value = part;
      field.dispatchEvent(new InputEvent('input', { data: part, isComposing: true }));
    }
    field.dispatchEvent(typing('deleteContentBackward', null, { isComposing: true }));
    expect(client.sendKeyEvent).not.toHaveBeenCalled(); // nothing twice, nothing half
    field.dispatchEvent(new CompositionEvent('compositionend', { data: 'hey' }));
    field.dispatchEvent(new InputEvent('input', { data: 'hey' })); // Safari's input after the end
    expect(field.value).toBe('');
    expect(client.sendKeyEvent.mock.calls.map((c) => c[1])).toEqual([0x68, 0x68, 0x65, 0x65, 0x79, 0x79]);
  });

  it('keeps the field at 16px so iOS does not zoom the page', async () => {
    const fs = await import('node:fs');
    const path = await import('node:path');
    const css = fs.readFileSync(path.resolve(__dirname, '../styles/vm-lazy.css'), 'utf8');
    expect(css).toMatch(/\.vm-rdp-keys \{[^}]*font-size: 16px/);
  });
});
