/** Console share links (ADR 0016) and the desktop app (ADR 0017): what each screen does when used. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const { FakeRFB } = vi.hoisted(() => {
  class FakeRFB extends EventTarget {
    static made = [];
    constructor(el, url, opts) {
      super();
      this.url = url;
      this.opts = opts;
      FakeRFB.made.push(this);
    }
  }
  return { FakeRFB };
});

vi.mock('@novnc/novnc', () => ({ default: FakeRFB }));
vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn(), downloadBlob: vi.fn() },
}));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));
vi.mock('../utils.js', async (importOriginal) => ({ ...(await importOriginal()), copyText: vi.fn() }));
vi.mock('../i18n.js', async (importOriginal) => ({ ...(await importOriginal()), initI18n: vi.fn() }));

import { api } from '../api.js';
import { showToast } from '../toast.js';
import { copyText } from '../utils.js';
import { start } from '../console-share-page.js';
import { openShareDialog } from '../components/vm/console-share-dialog.js';
import { openDesktopAppDialog } from '../components/vm/desktop-app.js';

const VM = { id: 'vm1', name: 'Box' };
const TOKEN = `zcs_${'b'.repeat(43)}`;

function answer(status, data) {
  return {
    ok: status < 400,
    status,
    json: data === undefined ? () => Promise.reject(new Error('not JSON')) : () => Promise.resolve(data),
  };
}

beforeEach(() => {
  document.body.innerHTML = '';
  vi.mocked(showToast).mockReset();
  for (const fn of Object.values(api)) vi.mocked(fn).mockReset();
});

describe('the page a link opens', () => {
  let calls;
  function serve(...answers) {
    calls = [];
    globalThis.fetch = vi.fn((path, init) => {
      calls.push([path, JSON.parse(init.body)]);
      return Promise.resolve(answers.shift());
    });
  }

  beforeEach(() => {
    FakeRFB.made = [];
    document.body.innerHTML = `<h1 id="cs-title"></h1><span id="cs-mode"></span><span id="cs-left"></span>
      <div id="cs-note" hidden></div><div id="cs-screen"></div>`;
  });
  afterEach(() => {
    delete globalThis.fetch;
    window.history.replaceState(null, '', '/');
  });

  it('asks for the PIN, opens the screen with it, and offers to open it again once it closes', async () => {
    window.history.replaceState(null, '', `/console-share/#${TOKEN}`);
    serve(
      answer(403, { why: 'pin_needed' }),
      answer(200, {}),
      answer(200, { vm_name: 'Box', mode: 'view', expires_at: 1, ws_path: '/console-share/ws' }),
      answer(200, { vm_name: 'Box', mode: 'control', expires_at: 1, ws_path: '/console-share/ws' })
    );
    await start();
    expect(window.location.hash).toBe('');
    const note = document.getElementById('cs-note');
    expect(note.textContent).toContain('Type the PIN you were given.');
    note.querySelector('#cs-pin').value = ' 123456 ';
    note.querySelector('form').dispatchEvent(new Event('submit', { cancelable: true }));
    await vi.waitFor(() => expect(FakeRFB.made).toHaveLength(1));
    expect(calls.map((c) => c[0])).toEqual(['/console-share/open', '/console-share/open', '/console-share/ticket']);
    expect(calls[1][1]).toEqual({ token: TOKEN, pin: '123456' });
    const rfb = FakeRFB.made[0];
    expect(rfb.viewOnly).toBe(true);
    expect(rfb.url).toBe(`ws://${window.location.host}/console-share/ws`);
    expect(document.getElementById('cs-title').textContent).toBe('Box');
    expect(document.getElementById('cs-mode').textContent).toBe('Watching only');

    rfb.dispatchEvent(new Event('connect'));
    expect(note.hidden).toBe(true);
    rfb.dispatchEvent(new Event('disconnect'));
    expect(note.hidden).toBe(false);
    expect(note.textContent).toContain('The screen closed.');
    [...note.querySelectorAll('button')].find((b) => b.textContent === 'Open it again').click();
    await vi.waitFor(() => expect(FakeRFB.made).toHaveLength(2));
    expect(FakeRFB.made[1].viewOnly).toBe(false);
    expect(document.getElementById('cs-mode').textContent).toBe('You can use this screen');
  });

  it('says the PIN is wrong and keeps asking for it', async () => {
    window.history.replaceState(null, '', `/console-share/#${TOKEN}`);
    serve(answer(403, { why: 'pin_wrong' }));
    await start();
    const note = document.getElementById('cs-note');
    expect(note.textContent).toContain("The PIN isn't right.");
    expect(note.querySelector('#cs-pin')).not.toBeNull();
  });

  it('says why a link does not open, with no PIN box', async () => {
    window.history.replaceState(null, '', `/console-share/#${TOKEN}`);
    serve(answer(410, { why: 'expired' }));
    await start();
    const note = document.getElementById('cs-note');
    expect(note.textContent).toContain('This link has ended.');
    expect(note.querySelector('#cs-pin')).toBeNull();
  });

  it('opened again without a token, tries this browser’s cookie and explains a refusal', async () => {
    serve(answer(403, { why: 'off' }));
    await start();
    expect(calls[0][0]).toBe('/console-share/ticket');
    expect(document.getElementById('cs-note').textContent).toContain('Console links are turned off on this Kiboto.');
    expect(FakeRFB.made).toHaveLength(0);
  });

  it('copes with an answer that is not JSON', async () => {
    serve(answer(502));
    await start();
    expect(document.getElementById('cs-note').textContent).toContain("The screen couldn't be opened.");
  });
});

describe('the Desktop app dialog', () => {
  const INFO = { spice: false, spice_module: true };

  it('says why it cannot open when the machine cannot be read', async () => {
    vi.mocked(api.get).mockRejectedValue(new Error('No such machine'));
    expect(await openDesktopAppDialog(VM)).toBeNull();
    expect(showToast).toHaveBeenCalledWith('No such machine', 'error');
  });

  it('turns SPICE on for the machine and says a running machine needs a restart', async () => {
    vi.mocked(api.get).mockResolvedValue(INFO);
    vi.mocked(api.put).mockResolvedValue({ spice: true, spice_module: true });
    const modal = await openDesktopAppDialog(VM);
    const box = modal.querySelector('#vmdesk-spice');
    expect(box.checked).toBe(false);
    box.checked = true;
    box.dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(modal.querySelector('#vmdesk-state').textContent).toContain('needs a restart'));
    expect(api.put).toHaveBeenCalledWith('/api/vms/vm1/desktop', { spice: true });
  });

  it('puts the switch back when the change is refused', async () => {
    vi.mocked(api.get).mockResolvedValue(INFO);
    vi.mocked(api.put).mockRejectedValue(new Error('Not allowed'));
    const modal = await openDesktopAppDialog(VM);
    const box = modal.querySelector('#vmdesk-spice');
    box.checked = true;
    box.dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Not allowed', 'error'));
    expect(box.checked).toBe(false);
  });

  it('downloads the connection file, and says why when it cannot', async () => {
    vi.mocked(api.get).mockResolvedValue({ spice: true, spice_module: true });
    vi.mocked(api.downloadBlob).mockResolvedValueOnce(undefined).mockRejectedValueOnce(new Error('Machine is off'));
    const modal = await openDesktopAppDialog(VM);
    const go = modal.querySelector('[data-x="go"]');
    go.click();
    await vi.waitFor(() => expect(go.disabled).toBe(false));
    expect(api.downloadBlob).toHaveBeenCalledWith('/api/vms/vm1/spice/file', 'vm1.vv', { method: 'POST' });
    go.click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Machine is off', 'error'));
    expect(go.disabled).toBe(false);
  });
});

describe('the Share screen dialog', () => {
  const LINK = {
    id: 'abcd',
    mode: 'control',
    created_by_name: 'admin',
    expires_at: 1,
    opened_at: 2,
    opened_ip: '10.0.0.5',
  };

  it('says why it cannot open when the links cannot be read', async () => {
    vi.mocked(api.get).mockRejectedValue(new Error('Forbidden'));
    expect(await openShareDialog(VM)).toBeNull();
    expect(showToast).toHaveBeenCalledWith('Forbidden', 'error');
  });

  it('lists live links, stops one, and copies a made link', async () => {
    vi.mocked(api.get)
      .mockResolvedValueOnce({ allowed: true, links: [LINK] })
      .mockResolvedValueOnce({ allowed: true, links: [LINK] })
      .mockResolvedValue({ allowed: true, links: [] });
    vi.mocked(api.delete).mockResolvedValueOnce({}).mockRejectedValueOnce(new Error('Already stopped'));
    const modal = await openShareDialog(VM);
    const list = modal.querySelector('#vmshare-list');
    expect(list.textContent).toContain('Watch and use');
    expect(list.textContent).toContain('Opened from 10.0.0.5');
    list.querySelector('[data-stop="abcd"]').click();
    await vi.waitFor(() => expect(list.textContent).toContain('No links yet.'));
    expect(api.delete).toHaveBeenCalledWith('/api/vms/vm1/console-shares/abcd');
    expect(showToast).toHaveBeenCalledWith('Sharing stopped.', 'success');

    list.innerHTML = '<button data-stop="abcd"></button>';
    list.querySelector('button').click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Already stopped', 'error'));

    modal.querySelector('#vmshare-link').value = 'https://nas/console-share/#zcs_x';
    modal.querySelector('[data-x="copy"]').click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Link copied.', 'success'));
    expect(copyText).toHaveBeenCalledWith('https://nas/console-share/#zcs_x');
  });

  it('refuses a PIN that is not 6 digits, and says why a link was not made', async () => {
    vi.mocked(api.get).mockResolvedValue({ allowed: true, links: [] });
    vi.mocked(api.post).mockRejectedValue(new Error('Wrong password'));
    const modal = await openShareDialog(VM);
    const go = modal.querySelector('[data-x="go"]');
    modal.querySelector('#vmshare-pin').value = '12ab';
    go.click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('A PIN is 6 digits.', 'warning'));
    expect(api.post).not.toHaveBeenCalled();
    modal.querySelector('#vmshare-pin').value = '123456';
    go.click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Wrong password', 'error'));
    expect(vi.mocked(api.post).mock.calls[0][1]).toMatchObject({ mode: 'view', pin: '123456' });
  });

  it('allows links and reopens itself; a cancelled confirmation says nothing', async () => {
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['*'] };
    vi.mocked(api.get)
      .mockResolvedValueOnce({ allowed: false, links: [] })
      .mockResolvedValue({ allowed: true, links: [] });
    vi.mocked(api.put)
      .mockResolvedValueOnce({ allowed: true })
      .mockRejectedValueOnce(Object.assign(new Error('cancelled'), { error: 'cancelled' }))
      .mockRejectedValueOnce(new Error('Admins only'));
    const modal = await openShareDialog(VM);
    modal.querySelector('[data-x="go"]').click();
    await vi.waitFor(() =>
      expect(document.querySelector('#modal-vm-share [data-x="go"]')?.textContent).toContain('Make the link')
    );
    expect(api.put).toHaveBeenCalledWith('/api/console-share/settings', { allowed: true });

    document.body.innerHTML = '';
    vi.mocked(api.get).mockResolvedValue({ allowed: false, links: [] });
    const again = await openShareDialog(VM);
    again.querySelector('[data-x="go"]').click();
    await vi.waitFor(() => expect(api.put).toHaveBeenCalledTimes(2));
    expect(showToast).not.toHaveBeenCalled();
    again.querySelector('[data-x="go"]').click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Admins only', 'error'));
    delete (/** @type {any} */ (globalThis).kibotoUser);
  });
});
