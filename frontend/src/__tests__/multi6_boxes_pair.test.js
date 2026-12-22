// M6 (ADR 0030): pairing another box of the household from the Boxes window (components/boxes/boxes-pair.js),
// with the ceremony of Friends' Kiboto: an invite as text or a QR code, the check numbers read from both
// screens, and both screens ending on what the new pair may do here (nothing until ticked).
import { describe, it, expect, vi, afterEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn(), request: vi.fn() },
  ApiError: class extends Error {},
}));
vi.mock('../toast.js', () => ({ showDangerConfirm: vi.fn(), showToast: vi.fn() }));
vi.mock('../components/admin-password.js', () => ({ postWithOwnPassword: vi.fn() }));
vi.mock('../components/remote-access.js', () => ({ qrSvg: vi.fn(async () => '<svg></svg>') }));

const { api } = await import('../api.js');
const { showDangerConfirm, showToast } = await import('../toast.js');
const { postWithOwnPassword } = await import('../components/admin-password.js');
const Q = await import('../components/boxes/boxes-pair.js');
const X = await import('../components/boxes/boxes-app.js');

const flush = async (n = 12) => {
  for (let i = 0; i < n; i++) await new Promise((r) => setTimeout(r, 0));
};
const CELLAR = 'eeeeeeeeeeeeeeee';
const WAITING = { id: CELLAR, name: 'cellar', fingerprint: 'kb-AAAA-BBBB', numbers: '482 913 507 116', role: 'host' };
const IDLE = { enabled: true, fingerprint: 'kb-ATTI-C000', invites: [], waiting: [], unconfirmed: [], max: 8 };
const LIST = { enabled: true, this: { id: '1111111111111111', state: 'ok', overview: { name: 'attic' } }, boxes: [] };

afterEach(() => {
  /** @type {HTMLButtonElement | null} */ (document.querySelector('#boxes-dialog [data-bxv-close]'))?.click();
  document.querySelector('#boxes-dialog')?.remove();
  Q.stopPair();
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('the pairing page', () => {
  it('draws the check numbers, the last step and the open invites', () => {
    const st = {
      ...IDLE,
      waiting: [WAITING],
      invites: [{ id: 'a'.repeat(16), expires: 1767000000, where: 'tailnet' }],
    };
    const live = String(Q.liveHtml(st));
    expect(live).toContain('Check numbers with cellar');
    expect(live).toContain('482 913 507 116');
    expect(live).toContain(`data-bxq-match="${CELLAR}"`);
    expect(live).toContain('Open invite, Tailscale: works until');
    const done = { id: CELLAR, name: 'cellar', watch: false, manage: false };
    const after = String(Q.liveHtml({ ...IDLE, unconfirmed: [{ id: CELLAR, name: 'cellar' }] }, done));
    expect(after).toContain('What may cellar do here?');
    expect(after).toContain('Waiting for cellar to confirm the check numbers.');
    expect(after).not.toContain('checked'); // nothing is given until ticked
    expect(String(Q.liveHtml(IDLE, { ...done, watch: true }))).not.toContain('Waiting for');
    const page = String(Q.pageHtml(IDLE));
    expect(page).toContain('This box: kb-ATTI-C000');
    expect(page).toContain('Pair a box of this household');
    expect(page).toContain('Friends&#039; Kiboto');
    expect(String(Q.liveHtml(null))).toBe('');
  });

  it('says the refusals in words of its own', () => {
    expect(Q.refusal({ error: 'boxes_pair_off' })).toBe('Turn on Manage several boxes first.');
    expect(Q.refusal({ error: 'boxes_pair_off' }, true)).toContain('off on the other box');
    expect(Q.refusal({ error: 'boxes_pair_friend_invite' })).toContain("friend's invite");
    expect(Q.refusal({ error: 'boxes_pair_already_friend' })).toContain('the invite was not used');
    expect(Q.refusal({ error: 'boxes_pair_no_home' })).toContain('choose Tailscale');
    expect(Q.refusal({ error: 'boxes_superadmin_only' })).toContain('Only a SuperAdmin');
    expect(Q.refusal({ error: 'other', message: 'As the server said.' })).toBe('As the server said.');
    expect(Q.refusal('plain')).toBe('plain');
  });

  it('invites, copies, takes an invite, confirms and gives nothing until ticked', async () => {
    let st = { ...IDLE };
    api.get.mockImplementation(async () => st);
    const mount = document.createElement('div');
    document.body.append(mount);
    await Q.showPair(mount);
    await flush();
    expect(mount.querySelector('[data-bxq-live]')?.textContent?.trim()).toBe('');
    postWithOwnPassword.mockResolvedValueOnce({ invite: 'kbinv1:ABCD', id: 'b'.repeat(16), expires: 1767000000 });
    /** @type {HTMLSelectElement} */ (mount.querySelector('#bxq-where')).value = 'tailnet';
    /** @type {HTMLElement} */ (mount.querySelector('[data-bxq-invite-new]')).click();
    await flush();
    expect(postWithOwnPassword).toHaveBeenCalledWith('/api/boxes/pairing/invites', { where: 'tailnet' });
    expect(/** @type {HTMLTextAreaElement} */ (mount.querySelector('[data-bxq-text]')).value).toBe('kbinv1:ABCD');
    expect(mount.querySelector('[data-bxq-qr]')?.innerHTML).toBe('<svg></svg>');
    Object.assign(navigator, { clipboard: { writeText: vi.fn(async () => {}) } });
    /** @type {HTMLElement} */ (mount.querySelector('[data-bxq-copy]')).click();
    await flush();
    expect(showToast).toHaveBeenCalled();

    // taking the other box's invite: asked with the password, then the numbers show
    postWithOwnPassword.mockImplementationOnce(async () => {
      st = { ...IDLE, waiting: [WAITING] };
      return { ...WAITING, role: 'guest' };
    });
    /** @type {HTMLTextAreaElement} */ (mount.querySelector('#bxq-paste')).value = '  kbinv1:WXYZ ';
    /** @type {HTMLElement} */ (mount.querySelector('[data-bxq-join]')).click();
    await flush();
    expect(postWithOwnPassword).toHaveBeenLastCalledWith('/api/boxes/pairing/join', { invite: 'kbinv1:WXYZ' });
    expect(/** @type {HTMLTextAreaElement} */ (mount.querySelector('#bxq-paste')).value).toBe('');
    expect(mount.querySelector('[data-bxq-numbers]')?.textContent).toBe('482 913 507 116');

    api.post.mockImplementationOnce(async () => {
      st = { ...IDLE, unconfirmed: [{ id: CELLAR, name: 'cellar' }] };
      return { paired: true, both: false };
    });
    /** @type {HTMLElement} */ (mount.querySelector(`[data-bxq-match="${CELLAR}"]`)).click();
    await flush();
    expect(api.post).toHaveBeenCalledWith(`/api/boxes/pairing/waiting/${CELLAR}`, { match: true });
    expect(mount.textContent).toContain('What may cellar do here?');
    expect(mount.textContent).toContain('Waiting for cellar to confirm');

    // ticking Show its health there asks the password; a cancelled ask gives nothing
    postWithOwnPassword.mockResolvedValueOnce(null);
    const watch = /** @type {HTMLInputElement} */ (mount.querySelector('[data-bxq-grant="watch"]'));
    watch.checked = true;
    watch.dispatchEvent(new Event('change', { bubbles: true }));
    await flush();
    expect(/** @type {HTMLInputElement} */ (mount.querySelector('[data-bxq-grant="watch"]')).checked).toBe(false);
    postWithOwnPassword.mockResolvedValueOnce({ boxes: [] });
    const again = /** @type {HTMLInputElement} */ (mount.querySelector('[data-bxq-grant="watch"]'));
    again.checked = true;
    again.dispatchEvent(new Event('change', { bubbles: true }));
    await flush();
    expect(postWithOwnPassword).toHaveBeenLastCalledWith(`/api/boxes/managers/${CELLAR}`, {
      watch: true,
      manage: false,
      paused: false,
    });
    expect(/** @type {HTMLInputElement} */ (mount.querySelector('[data-bxq-grant="watch"]')).checked).toBe(true);
    expect(mount.querySelector('[data-bxq-note]')?.textContent).toBe('Saved.');
  });

  it("they don't match drops it; withdraw and refusals are said", async () => {
    let st = { ...IDLE, waiting: [WAITING], invites: [{ id: 'c'.repeat(16), expires: 1, where: 'home' }] };
    api.get.mockImplementation(async () => st);
    const mount = document.createElement('div');
    document.body.append(mount);
    await Q.showPair(mount);
    await flush();
    api.post.mockImplementationOnce(async () => {
      st = { ...IDLE, invites: st.invites };
      return { paired: false };
    });
    /** @type {HTMLElement} */ (mount.querySelector(`[data-bxq-nomatch="${CELLAR}"]`)).click();
    await flush();
    expect(api.post).toHaveBeenCalledWith(`/api/boxes/pairing/waiting/${CELLAR}`, { match: false });
    expect(mount.querySelector('[data-bxq-note]')?.textContent).toContain('Not paired');
    api.delete.mockResolvedValueOnce({ ok: true });
    /** @type {HTMLElement} */ (mount.querySelector('[data-bxq-withdraw]')).click();
    await flush();
    expect(api.delete).toHaveBeenCalledWith(`/api/boxes/pairing/invites/${'c'.repeat(16)}`);
    postWithOwnPassword.mockRejectedValueOnce({ error: 'boxes_pair_friend_invite', message: 'x' });
    /** @type {HTMLTextAreaElement} */ (mount.querySelector('#bxq-paste')).value = 'kbinv1:FRND';
    /** @type {HTMLElement} */ (mount.querySelector('[data-bxq-join]')).click();
    await flush();
    const err = /** @type {HTMLElement} */ (mount.querySelector('[data-bxq-error]'));
    expect(err.hidden).toBe(false);
    expect(err.textContent).toContain("friend's invite");
    postWithOwnPassword.mockRejectedValueOnce({ error: 'cancelled' });
    /** @type {HTMLElement} */ (mount.querySelector('[data-bxq-invite-new]')).click();
    await flush();
    expect(mount.querySelector('[data-bxq-made]')?.hasAttribute('hidden')).toBe(true);
  });

  it('a page that cannot be read says why', async () => {
    api.get.mockRejectedValue({ error: 'boxes_superadmin_only' });
    const mount = document.createElement('div');
    await Q.showPair(mount);
    expect(mount.querySelector('[data-bxq-error]')?.textContent).toContain('Only a SuperAdmin');
  });
});

describe('the Boxes window', () => {
  it('offers Pair a box to a SuperAdmin only, on the list only', () => {
    const ui = { view: 'boxes', box: '', tab: 'health', error: '', note: '', link: false, pair: false };
    expect(String(X.bodyHtml({ ...LIST, can_pair: true }, ui))).toContain('data-bxv-pair');
    expect(String(X.bodyHtml({ ...LIST, can_pair: false }, ui))).not.toContain('data-bxv-pair');
    expect(String(X.bodyHtml({ ...LIST, enabled: false, can_pair: true }, ui))).not.toContain('data-bxv-pair');
    const page = String(X.bodyHtml({ ...LIST, can_pair: true }, { ...ui, pair: true }));
    expect(page).toContain('data-bxq-mount');
    expect(page).not.toContain('data-bxv-pair');
  });

  it('opens the pairing page and goes back to the list', async () => {
    api.get.mockImplementation(async (url) =>
      url === '/api/boxes/pairing' ? { ...IDLE, can_pair: true } : { ...LIST }
    );
    const dlg = await X.openBoxes();
    await flush();
    /** @type {HTMLElement} */ (dlg.querySelector('[data-bxv-pair]')).click();
    await flush();
    expect(dlg.querySelector('[data-bxq-mount] h3')?.textContent).toBe('Pair a box of this household');
    expect(document.activeElement?.hasAttribute('data-bxq-back')).toBe(true);
    /** @type {HTMLElement} */ (dlg.querySelector('[data-bxq-back]')).click();
    await flush();
    expect(dlg.querySelector('[data-bxq-mount]')).toBeNull();
    expect(dlg.querySelector('[data-bxv-pair]')).not.toBeNull();
  });
});

describe('Unpair this box on Away from home', () => {
  it('only for a box paired here as a box of the household, after asking', async () => {
    expect(String(Q.unpairHtml({ id: CELLAR, origin: 'household' }))).toContain(`data-bxq-unpair="${CELLAR}"`);
    expect(String(Q.unpairHtml({ id: CELLAR, origin: 'fleet' }))).toBe('');
    showDangerConfirm.mockImplementationOnce((_t, _m, ok) => ok());
    api.delete.mockResolvedValueOnce({ told: true });
    await expect(Q.unpair({ id: CELLAR, name: 'cellar' })).resolves.toBe(true);
    expect(api.delete).toHaveBeenCalledWith(`/api/boxes/pairing/boxes/${CELLAR}`);
    showDangerConfirm.mockImplementationOnce((_t, _m, _ok, cancel) => cancel());
    await expect(Q.unpair({ id: CELLAR, name: 'cellar' })).resolves.toBe(false);
  });
});
