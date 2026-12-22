/** ADR 0030 (multi-1): Manage several boxes on Away from home, the managed box's side. */
import { describe, it, expect, vi, afterEach } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';

vi.mock('../components/admin-password.js', () => ({ postWithOwnPassword: vi.fn(async () => ({})) }));

import { api } from '../api.js';
import { postWithOwnPassword } from '../components/admin-password.js';
import { boxesStatus, nextGrants, renderBoxesManageCard } from '../components/boxes-manage.js';

const A = '1111111111111111';
const BOX = {
  id: A,
  name: 'attic',
  origin: 'fleet',
  fingerprint: 'kb-AAAA-BBBB-CCCC-DDDD-EEEE',
  watch: false,
  manage: false,
  paused: false,
};
const OFF = { enabled: false, fingerprint: '', limit: 8, boxes: [], can_give: true };
const ON = { enabled: true, fingerprint: 'kb-ZZZZ-YYYY-XXXX-WWWW-VVVV', limit: 8, boxes: [BOX], can_give: true };

function mount() {
  document.body.innerHTML = '<div id="boxes-manage-card" hidden></div>';
  return /** @type {HTMLElement} */ (document.getElementById('boxes-manage-card'));
}

const waitFor = (fn) => vi.waitFor(fn, { timeout: 2000 });

describe('Manage several boxes (ADR 0030)', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.mocked(postWithOwnPassword).mockClear();
    document.body.innerHTML = '';
  });

  it('says off or this box’s fingerprint', () => {
    expect(boxesStatus(null)).toContain('Off');
    expect(boxesStatus(OFF)).toContain('Off');
    expect(boxesStatus(ON)).toContain('kb-ZZZZ-YYYY-XXXX-WWWW-VVVV');
    expect(boxesStatus({ enabled: true })).toContain('—');
  });

  it('works out what a tick gives, and a pause goes with managing', () => {
    expect(nextGrants(BOX, 'watch', true)).toEqual({ watch: true, manage: false, paused: false });
    const managed = { ...BOX, manage: true, paused: true };
    expect(nextGrants(managed, 'manage', false)).toEqual({ watch: false, manage: false, paused: false });
    expect(nextGrants({ ...BOX, manage: true }, 'paused', true)).toEqual({ watch: false, manage: true, paused: true });
  });

  it('stays hidden for someone who may not see it', async () => {
    const m = mount();
    vi.spyOn(api, 'get').mockRejectedValue(new Error('403'));
    expect(await renderBoxesManageCard(m)).toBeNull();
    expect(m.hidden).toBe(true);
    expect(await renderBoxesManageCard(null)).toBeNull();
  });

  it('is off with no boxes, and turning it on asks the password', async () => {
    const m = mount();
    let st = { ...OFF };
    vi.spyOn(api, 'get').mockImplementation(async () => st);
    vi.mocked(postWithOwnPassword).mockImplementation(async () => {
      st = { ...ON, boxes: [] };
      return st;
    });
    await renderBoxesManageCard(m);
    expect(m.hidden).toBe(false);
    expect(m.querySelector('#boxm-none')).not.toBeNull();
    const toggle = /** @type {HTMLInputElement} */ (m.querySelector('#boxm-toggle'));
    // a switch, as the other Settings switches, named by the card's title (boxlook-1)
    expect(toggle.type).toBe('checkbox');
    expect(toggle.getAttribute('role')).toBe('switch');
    expect(toggle.classList.contains('sth-switch')).toBe(true);
    expect(toggle.getAttribute('aria-labelledby')).toBe('boxm-title');
    expect(toggle.checked).toBe(false);
    toggle.click();
    await waitFor(() => expect(/** @type {HTMLInputElement} */ (m.querySelector('#boxm-toggle'))?.checked).toBe(true));
    expect(postWithOwnPassword).toHaveBeenCalledWith('/api/boxes/switch', { enabled: true });
  });

  it('puts the switch back when the password is cancelled', async () => {
    const m = mount();
    vi.spyOn(api, 'get').mockResolvedValue({ ...OFF });
    vi.mocked(postWithOwnPassword).mockRejectedValueOnce(Object.assign(new Error('cancelled'), { error: 'cancelled' }));
    await renderBoxesManageCard(m);
    const toggle = /** @type {HTMLInputElement} */ (m.querySelector('#boxm-toggle'));
    toggle.click();
    await waitFor(() => expect(postWithOwnPassword).toHaveBeenCalled());
    await waitFor(() => expect(toggle.checked).toBe(false));
    expect(/** @type {HTMLElement} */ (m.querySelector('#boxm-error')).hidden).toBe(true);
  });

  it('shows its icon: the server sign of the icon set, which the sprite draws', async () => {
    const m = mount();
    vi.spyOn(api, 'get').mockResolvedValue({ ...OFF });
    await renderBoxesManageCard(m);
    expect(m.querySelector('.boxm-tile > svg.boxm-icon')).not.toBeNull(); // in its icon tile
    const use = m.querySelector('svg.boxm-icon use');
    expect(use?.getAttribute('href')).toBe('/zi-sprite.svg#zi-server');
    const sprite = fs.readFileSync(path.resolve(__dirname, '../../public/zi-sprite.svg'), 'utf8');
    expect(sprite).toContain('id="zi-server"');
  });

  it('the tailnet devices card on the same page points at the same server sign (boxlook-1)', () => {
    const page = fs.readFileSync(path.resolve(__dirname, '../windows/management-window.html'), 'utf8');
    const card = page.slice(page.indexOf('id="tailscale-peers-card"'), page.indexOf('net.tailscale_peers_title'));
    expect(card).toContain('<use href="/zi-sprite.svg#zi-server">');
    expect(page).not.toContain('#i-server'); // a symbol no sprite has
  });

  it('turns off at once without a password', async () => {
    const m = mount();
    let st = { ...ON };
    vi.spyOn(api, 'get').mockImplementation(async () => st);
    const post = vi.spyOn(api, 'post').mockImplementation(async () => {
      st = { ...OFF };
      return st;
    });
    await renderBoxesManageCard(m);
    /** @type {HTMLInputElement} */ (m.querySelector('#boxm-toggle')).click();
    await waitFor(() => expect(post).toHaveBeenCalledWith('/api/boxes/switch', { enabled: false }));
    expect(postWithOwnPassword).not.toHaveBeenCalled();
  });

  it('lists a household box and gives, pauses and takes back through the server', async () => {
    const m = mount();
    let st = { ...ON };
    vi.spyOn(api, 'get').mockImplementation(async () => st);
    vi.mocked(postWithOwnPassword).mockImplementation(async (_url, body) => {
      st = { ...st, boxes: [{ ...BOX, ...body }] };
      return st;
    });
    await renderBoxesManageCard(m);
    expect(m.querySelector('.boxm-name')?.textContent).toBe('attic');
    expect(m.textContent).toContain('Paired with a pairing code');
    expect(m.querySelector('input[data-boxm="paused"]')).toBeNull(); // no pause until managing is given
    const manage = /** @type {HTMLInputElement} */ (m.querySelector('input[data-boxm="manage"]'));
    manage.checked = true;
    manage.dispatchEvent(new Event('change'));
    await waitFor(() => expect(m.querySelector('input[data-boxm="paused"]')).not.toBeNull());
    expect(postWithOwnPassword).toHaveBeenLastCalledWith(`/api/boxes/managers/${A}`, {
      watch: false,
      manage: true,
      paused: false,
    });
    const pause = /** @type {HTMLInputElement} */ (m.querySelector('input[data-boxm="paused"]'));
    pause.checked = true;
    pause.dispatchEvent(new Event('change'));
    await waitFor(() => expect(m.textContent).toContain('Paused: managing from there is refused'));
  });

  it('lets an administrator who is not a SuperAdmin take back but not give, and says why', async () => {
    const m = mount();
    vi.spyOn(api, 'get').mockResolvedValue({ ...ON, can_give: false, boxes: [{ ...BOX, watch: true }] });
    await renderBoxesManageCard(m);
    const watch = /** @type {HTMLInputElement} */ (m.querySelector('input[data-boxm="watch"]'));
    const manage = /** @type {HTMLInputElement} */ (m.querySelector('input[data-boxm="manage"]'));
    expect(watch.disabled).toBe(false);
    expect(manage.disabled).toBe(true);
    expect(manage.closest('label')?.getAttribute('title')).toContain('Only a SuperAdmin');
  });

  it('says to turn the switch on before giving while it is off', async () => {
    const m = mount();
    vi.spyOn(api, 'get').mockResolvedValue({ ...OFF, boxes: [BOX] });
    await renderBoxesManageCard(m);
    const watch = /** @type {HTMLInputElement} */ (m.querySelector('input[data-boxm="watch"]'));
    expect(watch.disabled).toBe(true);
    expect(watch.closest('label')?.getAttribute('title')).toContain('Turn on Manage several boxes first');
  });

  it('shows a refusal, and stays quiet when the confirmation is cancelled', async () => {
    const m = mount();
    vi.spyOn(api, 'get').mockResolvedValue({ ...ON });
    vi.mocked(postWithOwnPassword).mockRejectedValueOnce(new Error('At most 8 boxes may watch or manage this one.'));
    await renderBoxesManageCard(m);
    let watch = /** @type {HTMLInputElement} */ (m.querySelector('input[data-boxm="watch"]'));
    watch.checked = true;
    watch.dispatchEvent(new Event('change'));
    await waitFor(() => expect(m.querySelector('#boxm-error')?.textContent).toContain('At most 8'));
    const cancelled = Object.assign(new Error('Cancelled'), { error: 'cancelled' });
    vi.mocked(postWithOwnPassword).mockRejectedValueOnce(cancelled);
    watch = /** @type {HTMLInputElement} */ (m.querySelector('input[data-boxm="watch"]'));
    watch.checked = true;
    watch.dispatchEvent(new Event('change'));
    await waitFor(() => expect(postWithOwnPassword).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(/** @type {HTMLElement} */ (m.querySelector('#boxm-error')).hidden).toBe(true));
  });

  it('shows a refusal of the switch', async () => {
    const m = mount();
    vi.spyOn(api, 'get').mockResolvedValue({ ...ON });
    vi.spyOn(api, 'post').mockRejectedValue(new Error('no'));
    await renderBoxesManageCard(m);
    /** @type {HTMLInputElement} */ (m.querySelector('#boxm-toggle')).click();
    await waitFor(() => expect(m.querySelector('#boxm-error')?.textContent).toBe('no'));
  });
});
