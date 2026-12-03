import { afterEach, describe, expect, it, vi } from 'vitest';
import { withOwnPassword } from '../components/admin-password.js';
import { withElevationPasswordResponse } from '../components/elevation-password.js';

const reply = (status, body) => ({ status, ok: status < 300, json: async () => body });
const tick = () => new Promise((r) => setTimeout(r, 0));

describe('Kiboto OS: your own password for an administrator change, and for a streamed install', () => {
  afterEach(() => document.getElementById('elevation-password-overlay')?.remove());

  it('asks for your password when the server does, keeps asking on a wrong one, then sends it', async () => {
    const send = vi
      .fn()
      .mockResolvedValueOnce(reply(409, { error: 'admin_password_needed', detail: 'Type your own password' }))
      .mockResolvedValueOnce(reply(403, { error: 'reauth_failed', detail: 'Your password is not right.' }))
      .mockResolvedValueOnce(reply(200, { status: 'ok' }));
    const done = withOwnPassword(send);
    await tick();
    const overlay = document.getElementById('elevation-password-overlay');
    expect(overlay?.textContent).toContain('Confirm with your password');
    expect(document.getElementById('elevation-code')).toBeNull(); // no second-step code here
    /** @type {HTMLInputElement} */ (document.getElementById('elevation-password')).value = 'nope';
    /** @type {HTMLButtonElement} */ (document.getElementById('elevation-allow')).click();
    await tick();
    await tick();
    expect(document.getElementById('elevation-password-overlay')).not.toBeNull();
    /** @type {HTMLInputElement} */ (document.getElementById('elevation-password')).value = 'right';
    /** @type {HTMLButtonElement} */ (document.getElementById('elevation-allow')).click();
    const res = await done;
    expect(res?.status).toBe(200);
    expect(send).toHaveBeenNthCalledWith(1, {});
    expect(send).toHaveBeenLastCalledWith({ current_password: 'right' });
  });

  it('any other answer is passed on, a 409 of another kind too', async () => {
    const exists = reply(409, { error: 'user_exists' });
    await expect(withOwnPassword(() => Promise.resolve(exists))).resolves.toBe(exists);
    const fine = reply(200, {});
    await expect(withOwnPassword(() => Promise.resolve(fine))).resolves.toBe(fine);
  });

  it('a streamed install asks for an admin password and is null when cancelled', async () => {
    const asks = reply(409, { error: 'elevation_needs_password', app: 'WireGuard', reasons: ['cap NET_ADMIN'] });
    const send = vi.fn().mockResolvedValueOnce(asks);
    const done = withElevationPasswordResponse(send);
    await tick();
    expect(document.getElementById('elevation-password-overlay')?.textContent).toContain('cap NET_ADMIN');
    /** @type {HTMLButtonElement} */ (
      document.querySelector('#elevation-password-overlay .btn-pill-toggle:not(.is-danger)')
    ).click();
    await expect(done).resolves.toBeNull();
    expect(send).toHaveBeenCalledTimes(1);
  });
});
