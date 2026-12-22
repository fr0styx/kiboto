// fed-6: folders shared live with friends' boxes, inside the Friends' Kiboto card (friends-folders.js):
// sharing a folder, changing how, stopping; friends' folders here and who may open them.
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
}));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showDangerConfirm: vi.fn() }));

import { api } from '../api.js';
import { showDangerConfirm, showToast } from '../toast.js';
import {
  accessHtml,
  accessValues,
  incomingHtml,
  lastText,
  levelText,
  peopleText,
  renderFolders,
  sectionHtml,
  shareFormHtml,
  shareHtml,
} from '../components/friends-folders.js';

const JO = 'cccccccccccccccc';
const SAM = 'dddddddddddddddd';
const SHARE = {
  id: 'a1a1a1a1a1a1a1a1',
  folder: 'Holiday',
  peer: JO,
  box: "Jo's Kiboto",
  level: 'write',
  allowed: true,
  gone: false,
  last: { who: "Den at Jo's Kiboto", what: 'write', at: 1_800_000_000 },
};
const INCOMING = {
  id: 'b2b2b2b2b2b2b2b2',
  peer: SAM,
  name: 'Recipes',
  box: "Sam's Kiboto",
  level: 'read',
  remote: 'Recipes-Sam_s_Kiboto',
  away_since: null,
  people: 0,
  everyone: false,
};
const STATUS = {
  on: true,
  friends: [
    { id: JO, name: "Jo's Kiboto", sharing: true },
    { id: SAM, name: "Sam's Kiboto", sharing: false },
  ],
  shareable: [{ name: 'Holiday' }, { name: 'Music' }],
  shares: [SHARE],
  incoming: [INCOMING],
};

function mount() {
  document.body.innerHTML = '<div id="m"><div class="nsv-col-box" id="friends-folders" hidden></div></div>';
  return /** @type {HTMLElement} */ (document.getElementById('m'));
}

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockImplementation(async (url) => {
    if (url.includes('/access'))
      return {
        access: { users: { jo: 'write' }, groups: {}, default: 'none' },
        people: [
          { username: 'jo', role_id: 'share_user' },
          { username: 'root', role_id: 'superadmin' },
        ],
        groups: ['family'],
        auto_mount: false,
        read_only: true,
      };
    return STATUS;
  });
  for (const fn of [api.post, api.put, api.patch, api.delete]) fn.mockResolvedValue({});
});

describe('the words', () => {
  it('says the level, the last change and who may open it', () => {
    expect(levelText('write')).toBe('to read and change');
    expect(levelText('read')).toBe('to read');
    expect(lastText(SHARE)).toContain("Den at Jo's Kiboto");
    expect(lastText({ ...SHARE, last: null })).toBe("No change from Jo's Kiboto yet.");
    expect(peopleText({ people: 0 })).toContain('Nobody here');
    expect(peopleText({ people: 2 })).toContain('2 people or groups');
    expect(peopleText({ people: 1 })).toContain('1 person or group');
    expect(peopleText({ everyone: true })).toBe('Everyone here can open it.');
  });
});

describe('the section', () => {
  it('lists shares with their warnings, and friends folders', () => {
    const one = String(shareHtml({ ...SHARE, allowed: false, gone: true }));
    expect(one).toContain('Holiday with Jo');
    expect(one).toContain('fedbk-warn');
    expect(one).toContain('no longer one of the shared folders');
    expect(one).toContain('data-level="read"');
    expect(String(shareHtml({ ...SHARE, level: 'read' }))).toContain('Allow changes');
    const inc = String(incomingHtml({ ...INCOMING, away_since: 1_800_000_000 }));
    expect(inc).toContain('Recipes from Sam');
    expect(inc).toContain('has not answered since');
    const all = String(sectionHtml(STATUS));
    expect(all).toContain('data-fedfold-new');
    const none = String(
      sectionHtml({ ...STATUS, friends: [{ id: SAM, name: 'x', sharing: false }], shares: [], incoming: [] })
    );
    expect(none).toContain('Tick See what is shared with it');
    expect(none).toContain('No folder is shared with a friend&#039;s box.');
    expect(none).toContain('No friend&#039;s box shares a folder');
  });

  it('offers only boxes allowed Sharing in the form', () => {
    const form = String(shareFormHtml(STATUS));
    expect(form).toContain(`value="${JO}"`);
    expect(form).not.toContain(`value="${SAM}"`);
    expect(form).toContain('value="Music"');
  });

  it('never offers more than the friend gives', () => {
    const el = document.createElement('div');
    el.innerHTML = accessHtml(
      {
        access: { users: { jo: 'write' }, groups: { family: 'read' }, default: 'none' },
        people: [{ username: 'jo', role_id: 'x' }],
        groups: ['family'],
      },
      'read'
    );
    expect(el.innerHTML).not.toContain('value="write"');
    expect(accessValues(el)).toEqual({ users: { jo: 'read' }, groups: { family: 'read' }, default: 'none' });
  });
});

describe('renderFolders', () => {
  it('hides itself while off or when the answer fails', async () => {
    const m = mount();
    api.get.mockResolvedValueOnce({ on: false });
    await renderFolders(m);
    expect(m.querySelector('#friends-folders').hidden).toBe(true);
    api.get.mockRejectedValueOnce(new Error('x'));
    expect(await renderFolders(m)).toBe(null);
    expect(await renderFolders(document.createElement('div'))).toBe(null);
  });

  it('shares a folder', async () => {
    const m = mount();
    await renderFolders(m);
    m.querySelector('[data-fedfold-new]').click();
    const panel = m.querySelector('[data-fedfold-panel="new"]');
    expect(panel.hidden).toBe(false);
    panel.querySelector('[data-fedfold-field="folder"]').value = 'Music';
    panel.querySelector('[data-fedfold-field="level"]').value = 'write';
    panel.querySelector('[data-fedfold-go]').click();
    await vi.waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/api/federation/folders/shares', {
        folder: 'Music',
        peer: JO,
        level: 'write',
      })
    );
    await vi.waitFor(() => expect(showToast).toHaveBeenCalled());
  });

  it('changes the level, stops after asking and checks again', async () => {
    const m = mount();
    await renderFolders(m);
    m.querySelector('[data-fedfold-level]').click();
    await vi.waitFor(() =>
      expect(api.patch).toHaveBeenCalledWith(`/api/federation/folders/shares/${SHARE.id}`, { level: 'read' })
    );
    m.querySelector('[data-fedfold-stop]').click();
    expect(showDangerConfirm).toHaveBeenCalled();
    expect(showDangerConfirm.mock.calls[0][1]).toContain('Holiday');
    showDangerConfirm.mock.calls[0][2]();
    await vi.waitFor(() => expect(api.delete).toHaveBeenCalledWith(`/api/federation/folders/shares/${SHARE.id}`));
    m.querySelector('[data-fedfold-sync]').click();
    await vi.waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/federation/folders/sync', {}));
  });

  it('picks who may open a friends folder', async () => {
    const m = mount();
    await renderFolders(m);
    m.querySelector('[data-fedfold-who]').click();
    const panel = m.querySelector(`[data-fedfold-panel="${INCOMING.remote}"]`);
    await vi.waitFor(() => expect(panel.hidden).toBe(false));
    expect(panel.innerHTML).not.toContain('root');
    panel.querySelector('[data-fedfold-access="g:family"]').value = 'read';
    panel.querySelector('[data-fedfold-save]').click();
    await vi.waitFor(() =>
      expect(api.put).toHaveBeenCalledWith(`/api/cloud/folders/${INCOMING.remote}/access`, {
        access: { users: { jo: 'read' }, groups: { family: 'read' }, default: 'none' },
        auto_mount: false,
        read_only: true,
      })
    );
  });

  it('says what failed', async () => {
    const m = mount();
    const fail = vi.fn();
    await renderFolders(m, fail);
    api.patch.mockRejectedValueOnce(new Error('no'));
    m.querySelector('[data-fedfold-level]').click();
    await vi.waitFor(() => expect(fail).toHaveBeenCalled());
    api.get.mockRejectedValueOnce(new Error('no'));
    m.querySelector('[data-fedfold-who]').click();
    await vi.waitFor(() => expect(fail).toHaveBeenCalledTimes(2));
  });
});
