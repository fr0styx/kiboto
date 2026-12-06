// A deletion that could not remove everything (Kiboto's root service stopped half-way) says so in a
// warning, not a plain success.
import { describe, it, expect, vi } from 'vitest';

const reply = (status, body) => ({
  status,
  ok: status < 300,
  json: async () => body,
  clone: () => reply(status, body),
});
const answer = { body: {} };
vi.mock('../api.js', async (importOriginal) => {
  const real = /** @type {any} */ (await importOriginal());
  return {
    ...real,
    apiFetch: vi.fn(async (url, options = {}) =>
      options.method === 'DELETE' ? reply(200, answer.body) : reply(200, [])
    ),
  };
});
const showToast = vi.fn();
vi.mock('../toast.js', async (importOriginal) => {
  const real = /** @type {any} */ (await importOriginal());
  return { ...real, showToast };
});

const { deletePerson } = await import('../components/users.js');
const m = await import('../components/management/delete-person.js');

describe('the toast after deleting a person', () => {
  it('warns when something of them is left', async () => {
    answer.body = { files: { files: 'none' }, unfinished: ['machine_account'] };
    await deletePerson('u4', 'cy', { files: 'keep' }, m);
    const [said, tone] = showToast.mock.calls.at(-1);
    expect(said).toContain('User @cy deleted.');
    expect(said).toContain('The security log lists what.');
    expect(tone).toBe('warning');
  });

  it('is a success when everything went', async () => {
    answer.body = { files: { files: 'none' } };
    await deletePerson('u5', 'di', { files: 'keep' }, m);
    const [said, tone] = showToast.mock.calls.at(-1);
    expect(said).toBe('User @di deleted.');
    expect(tone).toBe('success');
  });
});
