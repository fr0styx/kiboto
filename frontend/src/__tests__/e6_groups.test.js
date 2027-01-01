import { describe, it, expect, vi, beforeEach } from 'vitest';

const get = vi.fn();
const put = vi.fn();
const del = vi.fn();
vi.mock('../api.js', () => ({ api: { get, put, delete: del } }));
const showToast = vi.fn();
const showConfirmToast = vi.fn();
vi.mock('../toast.js', () => ({ showToast, showConfirmToast }));

const pg = await import('../components/people-groups.js');
const { buildShareAccessHtml, collectShareAccess, keptEntry, grantShares } =
  await import('../components/share-access.js');
const { savedWith } = await import('../components/share-who.js');

const GROUPS = { groups: [{ name: 'family', members: ['anna', 'ben'] }] };
const USERS = { users: [{ username: 'Anna' }, { username: 'ben' }, { username: 'cleo' }] };
const flush = () => new Promise((r) => setTimeout(r, 0));

describe('Groups on People (E6)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '<section id="sec" hidden><div id="mount"></div></section>';
    get.mockImplementation((url) => Promise.resolve(url.includes('groups') ? GROUPS : USERS));
    put.mockResolvedValue(GROUPS);
    del.mockResolvedValue({ groups: [] });
  });

  it('makes its section once, after Household rules', () => {
    document.body.innerHTML =
      '<section id="hh"><div id="household-mount"></div></section><section id="next"></section>';
    const mount = pg.groupsMount();
    expect(mount?.id).toBe('groups-mount');
    const section = /** @type {HTMLElement} */ (mount?.closest('section'));
    expect(section.previousElementSibling?.id).toBe('hh');
    expect(section.hidden).toBe(true);
    expect(section.querySelector('h3')?.textContent).toBe('Groups'); // a page of its own (setcv-f)
    expect(pg.groupsMount()).toBe(mount);
    document.body.innerHTML = '';
    expect(pg.groupsMount()).toBeNull();
  });

  it('cleans a typed name the way the server keeps it', () => {
    expect(pg.cleanGroupName('  Office Team ')).toBe('office-team');
    expect(pg.GROUP_NAME.test('family')).toBe(true);
    expect(pg.GROUP_NAME.test('-x')).toBe(false);
  });

  it('lists the groups and shows the section', async () => {
    const mount = /** @type {HTMLElement} */ (document.getElementById('mount'));
    await pg.renderGroups(mount);
    expect(/** @type {HTMLElement} */ (document.getElementById('sec')).hidden).toBe(false);
    expect(mount.querySelector('.pg-name')?.textContent).toBe('family');
    expect(mount.querySelector('.pg-members')?.textContent).toBe('anna, ben');
    expect(mount.querySelectorAll('[data-pg-member]')).toHaveLength(3);
    expect(mount.querySelectorAll('[data-pg-member]:checked')).toHaveLength(0);
  });

  it('says so when there are none, and names a group without members', () => {
    expect(pg.groupsHtml([], [])).toContain('No groups yet.');
    expect(pg.groupsHtml([{ name: 'x', members: [] }], [])).toContain('Nobody yet');
  });

  it('hides the section for someone who may not see groups', async () => {
    get.mockRejectedValue(new Error('403'));
    const mount = /** @type {HTMLElement} */ (document.getElementById('mount'));
    document.getElementById('sec')?.removeAttribute('hidden');
    await pg.renderGroups(mount);
    expect(/** @type {HTMLElement} */ (document.getElementById('sec')).hidden).toBe(true);
  });

  it.each(['success', 'failure'])('ignores a late %s from the first of two saves', async (outcome) => {
    const mount = document.getElementById('mount');
    await pg.renderGroups(mount, 'family');
    const first = Promise.withResolvers();
    get.mockReturnValueOnce(first.promise);
    const form = mount.querySelector('[data-pg-form]');
    const member = form.querySelector('[value="cleo"]');
    member.click();
    form.requestSubmit();
    await flush();
    member.click();
    form.requestSubmit();
    await flush();
    expect(put.mock.calls.map(([, body]) => body.members)).toEqual([
      ['anna', 'ben', 'cleo'],
      ['anna', 'ben'],
    ]);
    if (outcome === 'success') first.resolve({ groups: [{ name: 'family', members: ['anna', 'ben', 'cleo'] }] });
    else first.reject(new Error('offline'));
    await flush();
    expect(mount.closest('section').hidden).toBe(false);
    expect(mount.querySelector('.pg-members').textContent).toBe('anna, ben');
  });

  it('keeps a focused group open on a background refresh but allows explicit Cancel', async () => {
    const mount = document.getElementById('mount');
    await pg.renderGroups(mount, 'family');
    const member = mount.querySelector('[value="cleo"]');
    member.focus();
    await pg.renderGroups(mount);
    expect(document.activeElement).toBe(member);
    expect(mount.querySelector('[data-pg-name]').value).toBe('family');
    mount.querySelector('[data-pg-cancel]').click();
    await flush();
    expect(mount.querySelector('[data-pg-cancel]')).toBeNull();
  });

  it('follows the focused person when the roster changes and keeps the group if they leave', async () => {
    const mount = document.getElementById('mount');
    await pg.renderGroups(mount, 'family');
    mount.querySelector('[value="ben"]').focus();
    get.mockResolvedValueOnce(GROUPS).mockResolvedValueOnce({ users: [{ username: 'dana' }, ...USERS.users] });
    await pg.renderGroups(mount);
    expect(mount.querySelector('[data-pg-name]').value).toBe('family');
    expect(mount.querySelector('[value="dana"]')).not.toBeNull();
    expect(document.activeElement).toBe(mount.querySelector('[value="ben"]'));
    expect(document.activeElement.checked).toBe(true);
    get.mockResolvedValueOnce(GROUPS).mockResolvedValueOnce({ users: [{ username: 'Anna' }] });
    await pg.renderGroups(mount);
    expect(mount.querySelector('[value="ben"]')).toBeNull();
    expect(document.activeElement).toBe(mount.querySelector('[data-pg-name]'));
    expect(document.activeElement.value).toBe('family');
  });

  it('keeps an explicit Change or Cancel when a background request overtakes it', async () => {
    const mount = document.getElementById('mount');
    await pg.renderGroups(mount);
    for (const target of ['family', '']) {
      mount.querySelector('[data-pg-name]').focus();
      const first = Promise.withResolvers();
      get.mockReturnValueOnce(first.promise);
      const pending = pg.renderGroups(mount, target);
      await pg.renderGroups(mount);
      first.resolve(GROUPS);
      await pending;
      expect(mount.querySelector('[data-pg-name]').value).toBe(target);
    }
  });

  it('updates clean membership and the Discard baseline without dropping focus', async () => {
    const guard = await import('../components/management/dirty-guard.js');
    document.body.innerHTML = '<div id="management-detail-container"><div id="mount"></div></div>';
    guard.initSettingsDirtyGuard();
    try {
      const mount = document.getElementById('mount');
      await pg.renderGroups(mount, 'family');
      const member = mount.querySelector('[value="cleo"]');
      member.focus();
      get.mockResolvedValueOnce({ groups: [{ name: 'family', members: ['cleo'] }] });
      await pg.renderGroups(mount);
      expect(document.activeElement).toBe(member);
      expect(member.checked).toBe(true);
      expect(mount.querySelector('[value="anna"]').checked).toBe(false);
      member.click();
      expect(guard.isSettingsDirty(mount)).toBe(true);
      guard.discardSettingsChanges({ silent: true });
      expect(member.checked).toBe(true);
      get.mockResolvedValueOnce({ groups: [] });
      member.focus();
      await pg.renderGroups(mount);
      expect(mount.querySelector('[data-pg-cancel]')).toBeNull();
    } finally {
      guard._resetDirtyGuardForTesting();
    }
  });

  it('does not unhide a denied section on late success or cancel a separate mount', async () => {
    const mount = document.getElementById('mount');
    const other = document.createElement('div');
    const first = Promise.withResolvers();
    get.mockReturnValueOnce(first.promise);
    const stale = pg.renderGroups(mount);
    const independent = pg.renderGroups(other);
    get.mockRejectedValueOnce(new Error('403'));
    await pg.renderGroups(mount);
    first.resolve(GROUPS);
    await Promise.all([stale, independent]);
    expect(mount.closest('section').hidden).toBe(true);
    expect(other.querySelector('.pg-name').textContent).toBe('family');
  });

  it('guards changed membership and only clears it on a successful manual save', async () => {
    const guard = await import('../components/management/dirty-guard.js');
    document.body.innerHTML =
      '<div id="management-detail-container"><section class="mgmt-tab-pane"><button type="submit">Other form</button><div id="mount"></div></section></div>';
    guard.initSettingsDirtyGuard();
    try {
      const mount = document.getElementById('mount');
      await pg.renderGroups(mount, 'family');
      const member = /** @type {HTMLInputElement} */ (mount.querySelector('[data-pg-member][value="ben"]'));
      member.click();
      expect(guard.isSettingsDirty()).toBe(true);
      await pg.renderGroups(mount);
      expect(member.isConnected).toBe(true);
      expect(member.checked).toBe(false);
      mount.querySelector('[data-pg-delete]').click();
      expect(showConfirmToast.mock.calls[0][0]).toContain('unsaved changes');
      expect(del).not.toHaveBeenCalled();
      guard.discardSettingsChanges({ silent: true });
      expect(member.checked).toBe(true);
      member.click();
      put.mockRejectedValueOnce(new Error('offline'));
      guard.applySettingsChanges();
      await flush();
      expect(guard.isSettingsDirty()).toBe(true);
      guard.applySettingsChanges();
      await flush();
      expect(put).toHaveBeenCalledWith('/api/groups/family', { members: ['anna'] });
      expect(guard.isSettingsDirty()).toBe(false);
    } finally {
      guard._resetDirtyGuardForTesting();
    }
  });

  it('blocks edits and duplicate submissions during a save, then allows retry on failure', async () => {
    const guard = await import('../components/management/dirty-guard.js');
    document.body.innerHTML = '<div id="management-detail-container"><div id="mount"></div></div>';
    guard.initSettingsDirtyGuard();
    try {
      const result = Promise.withResolvers();
      put.mockReturnValueOnce(result.promise);
      await pg.renderGroups(document.getElementById('mount'), 'family');
      const member = document.querySelector('[data-pg-member][value="cleo"]');
      member.click();
      guard.applySettingsChanges();
      guard.applySettingsChanges();
      member.click();
      expect(put).toHaveBeenCalledExactlyOnceWith('/api/groups/family', { members: ['anna', 'ben', 'cleo'] });
      expect(member.checked).toBe(true);
      result.reject(new Error('offline'));
      await flush();
      expect(guard.isSettingsDirty()).toBe(true);
      expect(member.disabled).toBe(false);
      guard.applySettingsChanges();
      await flush();
      expect(put).toHaveBeenCalledTimes(2);
      expect(guard.isSettingsDirty()).toBe(false);
    } finally {
      guard._resetDirtyGuardForTesting();
    }
  });

  it('reconciles a pending save after Discard before the follow-up refresh finishes', async () => {
    const guard = await import('../components/management/dirty-guard.js');
    document.body.innerHTML = '<div id="management-detail-container"><div id="mount"></div></div>';
    guard.initSettingsDirtyGuard();
    try {
      const save = Promise.withResolvers();
      const refresh = Promise.withResolvers();
      put.mockReturnValueOnce(save.promise);
      await pg.renderGroups(document.getElementById('mount'), 'family');
      get.mockReturnValueOnce(refresh.promise);
      const member = document.querySelector('[data-pg-member][value="cleo"]');
      member.click();
      guard.applySettingsChanges();
      guard.discardSettingsChanges({ silent: true });
      save.resolve({});
      await flush();
      expect(member.checked).toBe(true);
      expect(guard.isSettingsDirty()).toBe(false);
      member.click();
      expect(guard.isSettingsDirty()).toBe(true);
      refresh.resolve({ groups: [{ name: 'family', members: ['anna', 'ben', 'cleo'] }] });
      await flush();
      expect(member.isConnected && !member.checked).toBe(true);
      expect(document.querySelector('.pg-members').textContent).toBe('anna, ben, cleo');
      guard.discardSettingsChanges({ silent: true });
      expect(member.checked).toBe(true);
    } finally {
      guard._resetDirtyGuardForTesting();
    }
  });

  it('restores a hidden Groups draft only after a successful refresh', async () => {
    const guard = await import('../components/management/dirty-guard.js');
    document.body.innerHTML = '<div id="management-detail-container"><section><div id="mount"></div></section></div>';
    guard.initSettingsDirtyGuard();
    try {
      const mount = document.getElementById('mount');
      await pg.renderGroups(mount, 'family');
      const member = mount.querySelector('[data-pg-member][value="cleo"]');
      member.click();
      get.mockRejectedValueOnce(new Error('403'));
      await pg.renderGroups(mount);
      expect(mount.closest('section').hidden).toBe(true);
      await pg.renderGroups(mount);
      expect(mount.closest('section').hidden).toBe(false);
      expect(member.isConnected && member.checked).toBe(true);
      expect(guard.isSettingsDirty(mount)).toBe(true);
    } finally {
      guard._resetDirtyGuardForTesting();
    }
  });

  it('keeps a newer draft protected when an earlier Groups save completes', async () => {
    const guard = await import('../components/management/dirty-guard.js');
    document.body.innerHTML =
      '<div id="management-detail-container"><div id="mount"></div><div class="mgmt-tab-pane"><input id="other"><button type="submit">Save</button></div></div>';
    guard.initSettingsDirtyGuard();
    try {
      const result = Promise.withResolvers();
      put.mockReturnValueOnce(result.promise);
      await pg.renderGroups(document.getElementById('mount'), 'family');
      document.querySelector('[data-pg-member]').click();
      guard.applySettingsChanges();
      expect(put).toHaveBeenCalledOnce();
      guard.discardSettingsChanges({ silent: true });
      const other = document.getElementById('other');
      other.value = 'new draft';
      other.dispatchEvent(new Event('input', { bubbles: true }));
      expect(guard.isSettingsDirty()).toBe(true);
      result.resolve(GROUPS);
      await flush();
      expect(guard.isSettingsDirty()).toBe(true);
    } finally {
      guard._resetDirtyGuardForTesting();
    }
  });

  it('changes a group: its members are ticked and its name is fixed', async () => {
    const mount = /** @type {HTMLElement} */ (document.getElementById('mount'));
    await pg.renderGroups(mount);
    /** @type {HTMLElement} */ (mount.querySelector('[data-pg-edit="family"]')).click();
    await flush();
    const name = /** @type {HTMLInputElement} */ (mount.querySelector('[data-pg-name]'));
    expect(name.value).toBe('family');
    expect(name.readOnly).toBe(true);
    const ticked = [...mount.querySelectorAll('[data-pg-member]:checked')].map(
      (b) => /** @type {HTMLInputElement} */ (b).value
    );
    expect(ticked).toEqual(['anna', 'ben']);
    /** @type {HTMLInputElement} */ (mount.querySelector('[data-pg-member][value="ben"]')).checked = false;
    /** @type {HTMLFormElement} */ (mount.querySelector('[data-pg-form]')).requestSubmit();
    await flush();
    expect(put).toHaveBeenCalledWith('/api/groups/family', { members: ['anna'] });
    expect(showToast).toHaveBeenCalledWith('Group saved.', 'success');
    /** @type {HTMLElement} */ (mount.querySelector('[data-pg-edit="family"]')).click();
    await flush();
    /** @type {HTMLElement} */ (mount.querySelector('[data-pg-cancel]')).click();
    await flush();
    expect(mount.querySelector('[data-pg-cancel]')).toBeNull();
  });

  it('makes a new group, and refuses a name it cannot keep', async () => {
    const mount = /** @type {HTMLElement} */ (document.getElementById('mount'));
    await pg.renderGroups(mount);
    const form = /** @type {HTMLFormElement} */ (mount.querySelector('[data-pg-form]'));
    const name = /** @type {HTMLInputElement} */ (form.querySelector('[data-pg-name]'));
    name.value = '-bad';
    form.requestSubmit();
    await flush();
    expect(put).not.toHaveBeenCalled();
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('letters, digits'), 'error');
    name.value = 'The Office';
    /** @type {HTMLInputElement} */ (form.querySelector('[data-pg-member][value="cleo"]')).checked = true;
    put.mockRejectedValueOnce(new Error('No such person: cleo.'));
    form.requestSubmit();
    await flush();
    expect(put).toHaveBeenCalledWith('/api/groups/the-office', { members: ['cleo'] });
    expect(showToast).toHaveBeenCalledWith('No such person: cleo.', 'error');
  });

  it('asks before removing a group, then removes it', async () => {
    const mount = /** @type {HTMLElement} */ (document.getElementById('mount'));
    await pg.renderGroups(mount);
    /** @type {HTMLElement} */ (mount.querySelector('[data-pg-delete="family"]')).click();
    expect(showConfirmToast).toHaveBeenCalledWith(
      'Remove the group family?',
      expect.stringContaining('keep their own access'),
      expect.any(Function)
    );
    expect(del).not.toHaveBeenCalled();
    await showConfirmToast.mock.calls[0][2]();
    expect(del).toHaveBeenCalledWith('/api/groups/family');
    expect(showToast).toHaveBeenCalledWith('Group removed.', 'success');
    del.mockRejectedValueOnce(new Error('No such group.'));
    await showConfirmToast.mock.calls[0][2]();
    expect(showToast).toHaveBeenCalledWith('No such group.', 'error');
  });
});

describe('Share access keeps groups (E6)', () => {
  beforeEach(() => vi.clearAllMocks());

  it('shows a column per group and collects its levels', () => {
    const root = document.createElement('div');
    root.innerHTML = buildShareAccessHtml(
      { shares: [{ name: 'media', path: '/m', users: {}, groups: { family: 'write' } }] },
      [{ username: 'anna' }],
      [{ name: 'family' }, { name: 'office' }]
    );
    expect(root.querySelector('thead, tr')?.textContent).toContain('Group: family');
    const fam = /** @type {HTMLSelectElement} */ (
      root.querySelector('select[data-share="media"][data-group="family"]')
    );
    expect(fam.value).toBe('write');
    /** @type {HTMLSelectElement} */ (root.querySelector('select[data-share="media"][data-group="office"]')).value =
      'read';
    expect(collectShareAccess(root).shares.media).toEqual({ users: {}, groups: { family: 'write', office: 'read' } });
  });

  it('checks the revision when adding a person or saving the Share access table', async () => {
    const { openShareAccessModal } = await import('../components/share-access.js');
    const revision = '"older"';
    const options = { headers: { 'If-Match': revision } };
    const access = { revision, shares: [{ name: 'media', users: { anna: 'read' } }, { name: 'work' }] };
    get.mockResolvedValueOnce(access);
    await grantShares('ben', { media: 'write' });
    expect(put).toHaveBeenCalledWith(
      '/api/storage/share-access',
      { shares: { media: { users: { anna: 'read', ben: 'write' } } } },
      options
    );
    get.mockResolvedValueOnce(access).mockResolvedValueOnce(USERS).mockResolvedValueOnce(GROUPS);
    put.mockRejectedValueOnce({ status: 412 });
    await openShareAccessModal();
    document.querySelector('#share-access-save').click();
    await flush();
    expect(put).toHaveBeenLastCalledWith('/api/storage/share-access', expect.any(Object), options);
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('Permissions changed'), 'error');
    expect(document.querySelector('#share-access-modal')).toBeNull();
  });

  it('keeps groups when one person or one folder is saved', async () => {
    const access = {
      shares: [{ name: 'media', users: { anna: 'read' }, groups: { family: 'write' }, default: 'none' }],
    };
    expect(keptEntry(access.shares[0])).toEqual({
      users: { anna: 'read' },
      groups: { family: 'write' },
      default: 'none',
    });
    expect(keptEntry({ users: {}, groups: {} })).toEqual({ users: {} });
    expect(savedWith(access, 'media', { ben: 'write' }).shares.media.groups).toEqual({ family: 'write' });
    get.mockResolvedValue(access);
    put.mockResolvedValue({});
    await grantShares('ben', { media: 'write' });
    expect(put.mock.calls[0][1].shares.media.groups).toEqual({ family: 'write' });
  });
});

it('explains saved access and edits only the selected rule, leaving inherited levels live', async () => {
  const { openWhoWindow, whoSentence } = await import('../components/share-who.js');
  const people = [
    { username: 'anna', source: 'person', level: 'none', inherited: 'write' },
    { username: 'ben', source: 'group', level: 'write', inherited: 'write' },
    { username: 'guest', role: 'guest', source: 'folder', level: 'write', inherited: 'write' },
  ];
  const access = { shares: [{ name: 'media', users: { anna: 'none', other: 'read' }, groups: { family: 'write' } }] };
  get.mockResolvedValueOnce(access).mockResolvedValueOnce({ shares: [{ name: 'media', people }] });
  put.mockReset().mockResolvedValue({});
  const pending = openWhoWindow('media');
  await vi.waitFor(() => expect(document.getElementById('who-anna')).not.toBeNull());
  const select = document.getElementById('who-anna');
  expect(select.closest('li').textContent).toContain('Personal rule');
  expect(document.getElementById('why-ben').textContent).toContain('groups');
  expect(document.getElementById('who-guest').textContent).not.toContain('change');
  expect(whoSentence([people[2]])).toContain('can view');
  select.value = 'inherit';
  select.dispatchEvent(new Event('change', { bubbles: true }));
  expect(document.getElementById('why-anna').textContent).toContain('removes');
  document.querySelector('[data-who-save]').click();
  expect(await pending).toBe(true);
  expect(put.mock.calls[0][1].shares.media).toEqual({ users: { other: 'read' }, groups: { family: 'write' } });
});

it('keeps helper accounts out and shows only what each role can actually do', async () => {
  const { whoRowsHtml, whoSentence } = await import('../components/share-who.js');
  const people = [
    { username: 'helper', role: 'helper', level: 'write' },
    { username: 'viewer', cap: 'read', source: 'person', level: 'read', inherited: 'read' },
    { username: 'blocked', cap: 'none', level: 'none' },
  ];
  const rows = whoRowsHtml(people);
  expect(rows).not.toContain('helper');
  expect(rows).not.toContain('value="write"');
  expect(rows).not.toContain('data-who-user="blocked"');
  expect(rows).toContain('This role cannot open shared folders');
  expect(rows).toContain('Inherited · Can view');
  expect(whoSentence(people)).toBe('viewer can view it.');
});

it('skips untouched rules and rejects saves from an out-of-date permission dialog', async () => {
  const { openWhoWindow } = await import('../components/share-who.js');
  const revision = '"abc"';
  const access = {
    revision,
    shares: [
      { name: 'media', users: { anna: 'read' } },
      { name: 'work', users: { ben: 'write' } },
    ],
  };
  const who = {
    revision,
    shares: [{ name: 'media', people: [{ username: 'anna', source: 'person', level: 'read', inherited: 'none' }] }],
  };
  put.mockReset().mockRejectedValueOnce({ status: 412 });
  get.mockResolvedValueOnce(access).mockResolvedValueOnce({ ...who, revision: '"other"' });
  expect(await openWhoWindow('media')).toBe(false);
  for (const edit of [false, true]) {
    get.mockResolvedValueOnce(access).mockResolvedValueOnce(who);
    const pending = openWhoWindow('media');
    await vi.waitFor(() => expect(document.getElementById('who-anna')).not.toBeNull());
    if (edit) document.getElementById('who-anna').value = 'none';
    document.querySelector('[data-who-save]').click();
    expect(await pending).toBe(false);
    if (!edit) expect(put).not.toHaveBeenCalled();
  }
  expect(put).toHaveBeenCalledExactlyOnceWith(
    '/api/storage/share-access',
    { shares: { media: { users: { anna: 'none' } } } },
    { headers: { 'If-Match': revision } }
  );
});
