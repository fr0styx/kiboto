// Kiboto OS: deleting an administrator takes your own password, which the root service checks
// itself before it forgets that administrator's password (ADR 0006).
import { describe, it, expect, vi } from 'vitest';

const reply = (status, body) => ({
  status,
  ok: status < 300,
  json: async () => body,
  clone: () => reply(status, body),
});
const calls = [];
vi.mock('../api.js', async (importOriginal) => {
  const real = /** @type {any} */ (await importOriginal());
  return {
    ...real,
    apiFetch: vi.fn(async (url, options = {}) => {
      calls.push([url, options]);
      if (options.method !== 'DELETE') return reply(200, []);
      const sent = JSON.parse(options.body || '{}');
      return sent.current_password
        ? reply(200, { files: { files: 'kept' } })
        : reply(409, { error: 'admin_password_needed', detail: 'Type your own password' });
    }),
  };
});

const { deletePerson } = await import('../components/users.js');
const tick = () => new Promise((r) => setTimeout(r, 0));

describe('deleting an administrator', () => {
  it('asks for your own password and sends it with the delete', async () => {
    const m = { deleteQuery: () => '?files=keep', filesDoneText: () => '', unfinishedText: () => '' };
    const done = deletePerson('u2', 'ann', 'keep', m);
    await tick();
    await tick();
    expect(document.getElementById('elevation-password-overlay')?.textContent).toContain('Confirm with your password');
    /** @type {HTMLInputElement} */ (document.getElementById('elevation-password')).value = 'mine';
    /** @type {HTMLButtonElement} */ (document.getElementById('elevation-allow')).click();
    await done;
    const deletes = calls.filter(([, o]) => o.method === 'DELETE');
    expect(deletes.map(([url]) => url)).toEqual(['/api/users/u2?files=keep', '/api/users/u2?files=keep']);
    expect(JSON.parse(deletes[0][1].body)).toEqual({});
    expect(JSON.parse(deletes[1][1].body)).toEqual({ current_password: 'mine' });
  });

  it('cancelling deletes nobody', async () => {
    calls.length = 0;
    const done = deletePerson('u3', 'bob', 'keep', {
      deleteQuery: () => '',
      filesDoneText: () => '',
      unfinishedText: () => '',
    });
    await tick();
    await tick();
    /** @type {HTMLElement} */ (
      document.querySelector('#elevation-password-overlay .btn-pill-toggle:not(.is-danger)')
    ).click();
    await done;
    expect(calls.filter(([, o]) => o.method === 'DELETE')).toHaveLength(1);
  });
});
