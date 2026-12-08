// A person's private folder on a managed host with no pool yet: it waits for the first pool, and the
// People rows and the person's page say so; one made on the system disk earlier says where it is.
import { describe, it, expect, vi } from 'vitest';

vi.mock('../api.js', async (orig) => ({
  ApiError: (await orig()).ApiError,
  api: { get: vi.fn() },
  apiFetch: vi.fn(),
  setSessionUserProvider: vi.fn(),
}));

const { personMarks } = await import('../components/people-rows.js');
const { personPageHtml } = await import('../components/person-page.js');

const sam = {
  id: 'u3',
  username: 'sam',
  display_name: 'Sam',
  role_id: 'share_user',
  status: 'active',
  mfa_enabled: false,
  storage_quota_bytes: 0,
};

describe('private folder place', () => {
  it('a mark in the row', () => {
    expect(personMarks({ ...sam, home_place: 'waits' }, '')).toEqual(['Folder comes with the first pool']);
    expect(personMarks({ ...sam, home_place: 'system_disk' }, '')).toEqual(['Folder on the system disk']);
    expect(personMarks({ ...sam, home_place: '' }, '')).toEqual([]);
    expect(personMarks(sam, '')).toEqual([]);
  });

  it('a plain line on the person page', () => {
    const opts = { me: { id: 'u1' }, roleName: 'Family member' };
    document.body.innerHTML = personPageHtml({ ...sam, home_place: 'waits' }, opts);
    const line = document.querySelector('[data-pp-home]');
    expect(line?.textContent).toContain('comes with the first storage pool');
    expect(line?.getAttribute('role')).toBe('status');
    document.body.innerHTML = personPageHtml({ ...sam, home_place: 'system_disk' }, opts);
    expect(document.querySelector('[data-pp-home]')?.textContent).toContain('on the system disk');
    document.body.innerHTML = personPageHtml(sam, opts);
    expect(document.querySelector('[data-pp-home]')).toBeNull();
  });
});
