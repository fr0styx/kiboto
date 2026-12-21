// hs-2: this NAS's own remote access server, the router step. The card and setup window
// (headscale-setup.js) and the phone test's page (hs-port-test.js), with fetch and WebRTC stubbed.
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn() },
  auth: { getPageKey: () => 'pk-1' },
  PAGE_KEY_HEADER: 'X-Kiboto-Page',
}));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));
vi.mock('../components/elevation-password.js', () => ({ withElevationPassword: (fn) => fn({}) }));
vi.mock('qrcode', () => ({ default: { toString: vi.fn(async () => '<svg data-qr="1"></svg>') } }));

import { api } from '../api.js';
import { showToast } from '../toast.js';
import * as hs from '../components/headscale-setup.js';
import * as pt from '../components/hs-port-test.js';

const NAME = 'home.duckdns.org';
const ROWS = [
  { id: 'server', verdict: 'ok', why: '' },
  { id: 'server', verdict: 'fail', why: 'off' },
  { id: 'server', verdict: 'fail', why: 'no_answer' },
  { id: 'server', verdict: 'fail', why: 'status' },
  { id: 'server', verdict: 'warn', why: 'staging' },
  { id: 'server', verdict: 'warn', why: 'untrusted' },
  { id: 'stun', verdict: 'ok', why: '' },
  { id: 'stun', verdict: 'fail', why: 'no_answer' },
  { id: 'firewall', verdict: 'ok', why: '' },
  { id: 'firewall', verdict: 'ok', why: 'off' },
  { id: 'firewall', verdict: 'fail', why: 'not_allowed' },
  { id: 'firewall', verdict: 'skip', why: 'not_managed' },
  { id: 'ports', verdict: 'ok', why: '' },
  { id: 'ports', verdict: 'fail', why: 'held', held: [{ port: 443, protocol: 'tcp', name: 'npm' }] },
  { id: 'address', verdict: 'ok', why: '', public_ip: '198.51.100.2' },
  { id: 'address', verdict: 'warn', why: 'no_upnp' },
  { id: 'address', verdict: 'warn', why: 'no_wan', router: 'Acme Box' },
  { id: 'address', verdict: 'fail', why: 'cgnat', ipv6: '2001:db8::5' },
  { id: 'address', verdict: 'fail', why: 'double_nat', wan_ip: '192.168.0.2', public_ip: '198.51.100.2' },
  { id: 'address', verdict: 'skip', why: 'unknown' },
  { id: 'netcheck', verdict: 'ok', why: '' },
  { id: 'netcheck', verdict: 'warn', why: 'no_udp' },
  { id: 'netcheck', verdict: 'warn', why: 'hard_nat' },
  { id: 'netcheck', verdict: 'skip', why: 'no_tailscale' },
  { id: 'hairpin', verdict: 'ok', why: '' },
  { id: 'hairpin', verdict: 'warn', why: 'no_loopback' },
  { id: 'hairpin_stun', verdict: 'ok', why: '' },
  { id: 'hairpin_stun', verdict: 'warn', why: 'no_loopback' },
];

describe('the setup window words', () => {
  it('says every check in a sentence of its own', () => {
    const said = ROWS.map((r) => hs.checkWords(r, NAME));
    expect(new Set(said).size).toBe(ROWS.length);
    expect(said.every((s) => s && !s.includes('{'))).toBe(true);
    expect(hs.checkWords(ROWS[13])).toContain('TCP 443 (npm)');
    expect(hs.checkWords(ROWS[17])).toContain('2001:db8::5');
    expect(hs.checkWords(ROWS[18])).toContain('192.168.0.2');
    expect(hs.checkWords(ROWS[25], NAME)).toContain(NAME);
    expect(hs.checkWords({ id: 'hairpin', verdict: 'skip', why: 'off' })).toBe('Not checked this time.');
  });

  it('names the state, the verdicts, the last word and the phone test', () => {
    expect(hs.stateWords({ state: 'running', hostname: NAME })).toBe(`Running at ${NAME}`);
    expect(hs.stateWords({ state: 'missing' })).toContain('missing');
    expect(hs.stateWords(null)).toBe('Off');
    expect(['ok', 'warn', 'fail', 'skip', 'x'].map(hs.verdictWords)).toEqual([
      'Works',
      'Look at this',
      'Fix this',
      'Not checked',
      'x',
    ]);
    expect(hs.overallWords('ready')).toContain('phone test');
    expect(hs.overallWords('cgnat')).toContain('IPv4');
    expect(hs.overallWords('fix')).toContain('Fix');
    expect(hs.overallWords('?')).toBe('');
    expect(hs.phoneWords(null)).toBe('No phone test yet.');
    expect(hs.phoneWords({ https: true, stun: true, at: 1 })).toContain('the server and the relay answered');
    expect(hs.phoneWords({ https: true, stun: false, at: 1 })).toContain('UDP 3478');
    expect(hs.phoneWords({ https: false, stun: false, at: 1 })).toContain('TCP 443');
    expect(hs.phoneUrl({ origin: 'http://192.168.1.5:8082' })).toBe('http://192.168.1.5:8082/port-test/');
  });

  it('draws each step from what the server says', () => {
    expect(String(hs.nameStep(null))).toContain('Set up Dynamic DNS first');
    expect(String(hs.nameStep({ hostname: NAME, token_set: true }))).toContain(`https://${NAME}`);
    const off = String(hs.startStep({ state: 'off', cert: {}, last_error: 'The certificate could not be obtained.' }));
    expect(off).toContain('data-hs="on" disabled') && expect(off).toContain('data-hs-terms');
    expect(off).toContain('could not be obtained');
    const on = String(hs.startStep({ state: 'running', hostname: NAME, cert: { days_left: 80 } }));
    expect(on).toContain('data-hs="off"') && expect(on).toContain('80');
    const router = String(
      hs.routerStep(
        { outside: true },
        { hostname: NAME, lan_ips: ['192.168.1.5'], rows: [ROWS[16]], verdict: 'fix' },
        { result: null },
        '<svg></svg>'
      )
    );
    expect(router).toContain('192.168.1.5') && expect(router).toContain('Acme Box');
    expect(router).toContain('Stop allowing from the internet') && expect(router).toContain('data-hs-check="address"');
    expect(String(hs.routerStep({}, null, null))).toContain('this NAS');
    expect(String(hs.cardHtml({ state: 'off' }))).toContain('Set up…');
    expect(String(hs.cardHtml({ state: 'running', hostname: NAME }))).toContain('Open setup');
  });

  it('shows the card only to someone who may change settings', async () => {
    expect(hs.mayChange({ scopes: ['system:view'] })).toBe(false);
    expect(hs.mayChange({ scopes: ['system:config'] })).toBe(true);
    expect(hs.mayChange(null)).toBe(true);
    document.body.innerHTML = '';
    expect(await hs.loadOwnServerCard()).toBe(null);
    document.body.innerHTML = '<div id="away-cards-grid"></div>';
    api.get.mockResolvedValueOnce({ state: 'off' });
    const card = await hs.loadOwnServerCard();
    expect(card?.textContent).toContain('Your own remote access server');
    api.get.mockRejectedValueOnce(new Error('down'));
    expect((await hs.loadOwnServerCard())?.textContent).toContain('Set up');
    expect(document.querySelectorAll('#hs-card').length).toBe(1);
  });
});

describe('the setup window', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
  });

  const answers = (server) => (url) => {
    if (url === '/api/network/headscale') return Promise.resolve(server);
    if (url === '/api/network/ddns') return Promise.resolve({ hostname: NAME, token_set: true });
    if (url === '/api/network/headscale/port-test')
      return Promise.resolve({ result: { https: true, stun: true, at: 5 } });
    if (url === '/api/network/headscale/checks')
      return Promise.resolve({ hostname: NAME, lan_ips: ['192.168.1.5'], rows: [ROWS[0]], verdict: 'ready' });
    return Promise.reject(new Error(url));
  };
  const press = async (dlg, what) => {
    const b = /** @type {HTMLElement} */ (dlg.querySelector(`[data-hs="${what}"]`));
    b.click();
    await vi.waitFor(() => expect(b.isConnected && b.hasAttribute('disabled')).toBe(false)); // redrawn or let go
  };

  it('walks from the name to the router, starts the server and runs the checks', async () => {
    let server = { state: 'off', cert: {}, outside: false };
    api.get.mockImplementation((url) => answers(server)(url));
    api.post.mockImplementation(async (url, body) => {
      if (url.endsWith('/on'))
        return (server = { state: 'running', hostname: NAME, cert: { days_left: 89 }, outside: false });
      if (url.endsWith('/outside')) return { outside: body.allow, firewall_on: true };
      if (url.endsWith('/off')) return (server = { state: 'off', cert: {} });
      throw new Error(url);
    });
    const dlg = await hs.openHeadscaleSetup();
    expect(dlg.textContent).toContain(`https://${NAME}`);
    await press(dlg, 'next');
    const terms = /** @type {HTMLInputElement} */ (dlg.querySelector('[data-hs-terms]'));
    terms.checked = true;
    terms.dispatchEvent(new Event('change', { bubbles: true }));
    expect(/** @type {HTMLButtonElement} */ (dlg.querySelector('[data-hs="on"]')).disabled).toBe(false);
    await press(dlg, 'on');
    expect(api.post).toHaveBeenCalledWith('/api/network/headscale/on', { accept_terms: true });
    expect(dlg.textContent).toContain(`Running at ${NAME}`);
    await press(dlg, 'next');
    await vi.waitFor(() => expect(dlg.querySelector('[data-hs-phone]')?.textContent).toContain('answered'));
    expect(dlg.querySelector('.remote-qr svg')).not.toBe(null);
    await press(dlg, 'outside');
    expect(api.post).toHaveBeenCalledWith('/api/network/headscale/outside', { allow: true });
    expect(dlg.textContent).toContain('Stop allowing');
    await press(dlg, 'check');
    expect(api.get).toHaveBeenCalledWith('/api/network/headscale/checks', { timeout: 60000 });
    expect(dlg.querySelector('[data-hs-check="server"]')?.textContent).toContain('Works');
    await press(dlg, 'back');
    await press(dlg, 'off');
    expect(dlg.textContent).toContain('Start the server');
    api.get.mockResolvedValue({ state: 'off' });
    /** @type {HTMLElement} */ (dlg.querySelector('[data-hs="close"]')).click();
    expect(document.getElementById('hs-setup-dialog')).toBe(null);
  });

  it('says what went wrong and lets the button be pressed again', async () => {
    api.get.mockImplementation((url) => answers({ state: 'running', hostname: NAME, cert: {} })(url));
    api.post.mockRejectedValue(new Error('Start the server first.'));
    const dlg = await hs.openHeadscaleSetup();
    await press(dlg, 'next');
    await press(dlg, 'next');
    await press(dlg, 'outside');
    expect(showToast).toHaveBeenCalledWith('Start the server first.', 'error');
    api.post.mockRejectedValue(Object.assign(new Error('x'), { error: 'cancelled' }));
    await press(dlg, 'outside');
    expect(showToast).toHaveBeenCalledTimes(1);
    dlg.dispatchEvent(new Event('close'));
  });

  it('keeps Next off until the step is done', async () => {
    api.get.mockImplementation((url) =>
      url === '/api/network/ddns' ? Promise.resolve({ hostname: '', token_set: false }) : answers({ state: 'off' })(url)
    );
    const dlg = await hs.openHeadscaleSetup();
    const next = /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-hs="next"]'));
    expect(next.disabled).toBe(true) && expect(next.title).toBe('Finish this step first');
    next.click(); // nothing happens
    expect(dlg.textContent).toContain('Set up Dynamic DNS first');
  });

  it('shows a new phone result while the router step is open', async () => {
    const view = { step: 2, phone: { result: null } };
    const dlg = document.createElement('div');
    dlg.innerHTML = '<p data-hs-phone></p>';
    document.body.append(dlg);
    api.get.mockResolvedValueOnce({ result: { https: false, stun: false, at: 9 } });
    await hs.pollPhone(view, dlg);
    expect(dlg.textContent).toContain('didn’t answer');
    api.get.mockResolvedValueOnce({ result: { https: false, stun: false, at: 9 } });
    dlg.querySelector('[data-hs-phone]').textContent = 'same';
    await hs.pollPhone(view, dlg);
    expect(dlg.textContent).toBe('same'); // unchanged result: nothing drawn
    await hs.pollPhone({ step: 1 }, dlg);
    expect(api.get).toHaveBeenCalledTimes(2);
  });
});

describe('the phone test', () => {
  beforeEach(() => {
    sessionStorage.clear();
    vi.clearAllMocks();
  });

  it('asks the NAS with this browser’s sign-in', async () => {
    const fetchFn = vi.fn(async () => ({ ok: true }));
    await pt.call('POST', { https: true, stun: false }, { fetchFn });
    const [url, opts] = fetchFn.mock.calls[0];
    expect(url).toBe('/api/network/headscale/port-test');
    expect(opts.credentials).toBe('same-origin') && expect(opts.headers['X-Kiboto-Page']).toBe('pk-1');
    expect(JSON.parse(opts.body)).toEqual({ https: true, stun: false });
  });

  it('reaches the server with an opaque request and tells a failure apart', async () => {
    const fetchFn = vi.fn(async () => ({ type: 'opaque' }));
    expect(await pt.httpsWorks(NAME, { fetchFn })).toBe(true);
    expect(fetchFn.mock.calls[0][0]).toBe(`https://${NAME}/health`);
    expect(fetchFn.mock.calls[0][1].mode).toBe('no-cors');
    expect(await pt.httpsWorks(NAME, { fetchFn: async () => Promise.reject(new TypeError('Failed')) })).toBe(false);
  });

  class Peer {
    static next = [];
    constructor(cfg) {
      this.cfg = cfg;
      this.closed = false;
      Peer.made = this;
    }
    createDataChannel() {}
    createOffer() {
      return Promise.resolve({ sdp: 'x' });
    }
    setLocalDescription() {
      setTimeout(() => Peer.next.forEach((c) => this.onicecandidate({ candidate: c })), 0);
      return Promise.resolve();
    }
    close() {
      this.closed = true;
    }
  }

  it('asks the relay’s STUN for the phone’s own address', async () => {
    Peer.next = [
      { type: 'host', candidate: 'candidate:1 1 udp 1 x.local 5 typ host' },
      { candidate: 'candidate:2 1 udp 1 203.0.113.9 6 typ srflx raddr 0' },
    ];
    expect(await pt.stunWorks(NAME, 3478, { Peer })).toBe(true);
    expect(Peer.made.cfg.iceServers[0].urls).toBe(`stun:${NAME}:3478`) && expect(Peer.made.closed).toBe(true);
    Peer.next = [{ type: 'host', candidate: 'x' }, null];
    expect(await pt.stunWorks(NAME, 3478, { Peer })).toBe(false);
    Peer.next = [];
    expect(await pt.stunWorks(NAME, 3478, { Peer, ms: 20 })).toBe(false);
    expect(await pt.stunWorks(NAME, 3478, { Peer: undefined })).toBe(false);
  });

  it('keeps the result until the NAS answers again', async () => {
    expect(await pt.stillHome({ fetchFn: async () => ({ ok: true }) })).toBe(true);
    expect(await pt.stillHome({ fetchFn: async () => Promise.reject(new Error('offline')) })).toBe(false);
    expect(pt.kept()).toBe(null);
    sessionStorage.setItem('kiboto_hs_port_test', '{bad');
    expect(pt.kept()).toBe(null);
    sessionStorage.setItem('kiboto_hs_port_test', JSON.stringify({ https: true, stun: false }));
    let tries = 0;
    const fetchFn = vi.fn(async () => {
      tries += 1;
      if (tries === 1) throw new Error('offline');
      return { ok: tries > 2 };
    });
    expect(await pt.sendKept({ fetchFn, every: 1 })).toBe(true);
    expect(tries).toBe(3) && expect(pt.kept()).toBe(null);
    expect(await pt.sendKept({ fetchFn })).toBe(true); // nothing kept
    sessionStorage.setItem('kiboto_hs_port_test', JSON.stringify({ https: false, stun: false }));
    expect(await pt.sendKept({ fetchFn: async () => ({ ok: false }), tries: 2, every: 1 })).toBe(false);
  });

  it('says the result plainly', () => {
    expect(pt.resultWords({ https: true, stun: true })).toContain('Both work');
    expect(pt.resultWords({ https: true, stun: false })).toContain('relay');
    expect(pt.resultWords({ https: false, stun: true })).toContain('TCP 443');
  });

  const page = () => {
    document.body.innerHTML = '<h1 id="pt-title"></h1><p id="pt-note"></p><button id="pt-test" hidden></button>';
  };

  it('runs on the page: at home, then without Wi-Fi, then home again', async () => {
    page();
    const answers = [
      { ok: true, status: 200, json: async () => ({ on: true, hostname: NAME, ports: { udp: 3478 } }) },
      { ok: true, status: 200 }, // still home: Wi-Fi on
    ];
    globalThis.fetch = vi.fn(async (url) => {
      if (String(url).startsWith('https://')) return { type: 'opaque' };
      const next = answers.shift();
      if (next) return next;
      if (answers.length === 0 && !globalThis.__away) {
        globalThis.__away = true;
        throw new Error('offline');
      }
      return { ok: true, status: 200 };
    });
    await pt.start();
    const note = document.getElementById('pt-note');
    expect(note?.textContent).toContain('turn Wi-Fi off');
    const button = /** @type {HTMLButtonElement} */ (document.getElementById('pt-test'));
    expect(button.hidden).toBe(false);
    button.click();
    await vi.waitFor(() => expect(note?.textContent).toContain('Wi-Fi still reaches'));
    button.click();
    await vi.waitFor(() => expect(note?.textContent).toContain('Sent'), { timeout: 15000 });
    delete globalThis.__away;
  });

  it('says why it can’t start', async () => {
    page();
    globalThis.fetch = vi.fn(async () => ({ ok: false, status: 401 }));
    await pt.start();
    expect(document.getElementById('pt-note')?.textContent).toContain('Sign in to Kiboto');
    page();
    globalThis.fetch = vi.fn(async () => Promise.reject(new Error('offline')));
    await pt.start();
    expect(document.getElementById('pt-note')?.textContent).toContain('at home, on Wi-Fi');
    page();
    globalThis.fetch = vi.fn(async () => ({ ok: true, status: 200, json: async () => ({ on: false }) }));
    await pt.start();
    expect(document.getElementById('pt-note')?.textContent).toContain('not on');
    page();
    sessionStorage.setItem('kiboto_hs_port_test', JSON.stringify({ https: true, stun: true }));
    globalThis.fetch = vi.fn(async () => ({ ok: true, status: 200 }));
    await pt.start();
    expect(document.getElementById('pt-note')?.textContent).toContain('Sent');
  });
});
