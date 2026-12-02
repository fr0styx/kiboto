import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '../api.js';
import { withElevationPassword } from '../components/elevation-password.js';

const asks = () =>
  new ApiError('needs', {
    status: 409,
    error: 'elevation_needs_password',
    body: { app: 'portainer', reasons: ['bind /var/run/docker.sock'], code_needed: true },
  });

const tick = () => new Promise((r) => setTimeout(r, 0));

describe('full control of the machine only with an admin password (Kiboto OS)', () => {
  afterEach(() => document.getElementById('elevation-password-overlay')?.remove());

  it('asks for the password (and code), says what the app asks for, then sends it again', async () => {
    const send = vi
      .fn()
      .mockRejectedValueOnce(asks())
      .mockRejectedValueOnce(new ApiError('wrong', { status: 403, error: 'reauth_failed', body: {} }))
      .mockResolvedValueOnce({ job: 'j1' });
    const done = withElevationPassword(send);
    await tick();
    const overlay = document.getElementById('elevation-password-overlay');
    expect(overlay).not.toBeNull();
    expect(overlay.textContent).toContain('portainer');
    expect(overlay.textContent).toContain('/var/run/docker.sock');
    /** @type {HTMLInputElement} */ (document.getElementById('elevation-password')).value = 'nope';
    /** @type {HTMLInputElement} */ (document.getElementById('elevation-code')).value = ' 123456 ';
    /** @type {HTMLButtonElement} */ (document.getElementById('elevation-allow')).click();
    await tick();
    await tick();
    expect(document.getElementById('elevation-password-overlay')).not.toBeNull(); // a wrong one: asked again
    expect(overlay.querySelector('[role="alert"]').hidden).toBe(false);
    /** @type {HTMLInputElement} */ (document.getElementById('elevation-password')).value = 'right';
    /** @type {HTMLButtonElement} */ (document.getElementById('elevation-allow')).click();
    await expect(done).resolves.toEqual({ job: 'j1' });
    expect(send).toHaveBeenNthCalledWith(1, {});
    expect(send).toHaveBeenLastCalledWith({ current_password: 'right', mfa_code: '123456' });
    expect(document.getElementById('elevation-password-overlay')).toBeNull();
  });

  it('cancelling sends nothing more', async () => {
    const send = vi.fn().mockRejectedValueOnce(asks());
    const done = withElevationPassword(send);
    await tick();
    const cancel = /** @type {HTMLButtonElement} */ (
      document.querySelector('#elevation-password-overlay .btn-pill-toggle:not(.is-danger)')
    );
    cancel.click();
    await expect(done).rejects.toMatchObject({ error: 'cancelled' });
    expect(send).toHaveBeenCalledTimes(1);
  });

  it('any other answer is passed on as it was', async () => {
    const other = new ApiError('boom', { status: 500, error: 'internal' });
    await expect(withElevationPassword(() => Promise.reject(other))).rejects.toBe(other);
    await expect(withElevationPassword(() => Promise.resolve(7))).resolves.toBe(7);
  });
});
