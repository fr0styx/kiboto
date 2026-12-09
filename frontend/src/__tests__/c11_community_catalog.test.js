// App Center's Settings tab: the community catalog's switch (C11/D5): off by default, says the apps are not reviewed.
import { describe, it, expect, vi, afterEach } from 'vitest';
import { api } from '../api.js';
import { showToast } from '../toast.js';
import { renderCommunitySwitch, COMMUNITY_ID } from '../components/catalog-community.js';

vi.mock('../toast.js', async (orig) => ({ ...(await orig()), showToast: vi.fn() }));

const flush = () => new Promise((r) => setTimeout(r, 0));
const page = () =>
  (document.body.innerHTML =
    '<section id="aps-settings"><h3 class="aps-set-title">Household</h3><div id="aps-community-mount"></div></section>');
const SRC = { id: COMMUNITY_ID, enabled: false, status: 'not_synced', item_count: 0 };

describe('community catalog switch', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.mocked(showToast).mockClear();
    document.body.innerHTML = '';
  });

  it('sits on the Settings tab (appui-a), off, and says the apps are not reviewed', async () => {
    page();
    vi.spyOn(api, 'get').mockResolvedValue([{ id: 'builtin', enabled: true }, SRC]);
    expect(await renderCommunitySwitch()).toBe(true);
    const row = document.getElementById('cw-community-switch');
    expect(row.parentElement?.id).toBe('aps-community-mount');
    expect(row.querySelector('input[role="switch"]').checked).toBe(false);
    expect(row.textContent).toContain('Community apps');
    expect(row.textContent).toContain('not reviewed by Kiboto');
  });

  it('turning it on fetches the apps the first time and reloads the catalog', async () => {
    page();
    vi.spyOn(api, 'get').mockResolvedValue([SRC]);
    const post = vi
      .spyOn(api, 'post')
      .mockResolvedValueOnce({ status: 'ok' })
      .mockResolvedValueOnce({ status: 'ok', source: { status: 'ok', item_count: 790 } });
    const reload = vi.fn();
    await renderCommunitySwitch(reload);
    const input = document.querySelector('#cw-community-switch input');
    input.checked = true;
    input.dispatchEvent(new Event('change'));
    await flush();
    await flush();
    expect(post.mock.calls[0]).toEqual([`/api/docker/catalog/sources/${COMMUNITY_ID}/toggle`, { enabled: true }]);
    expect(post.mock.calls[1][0]).toBe(`/api/docker/catalog/sources/${COMMUNITY_ID}/sync`);
    expect(reload).toHaveBeenCalledTimes(1);
    expect(vi.mocked(showToast).mock.calls.at(-1)[1]).toBe('success');
  });

  it('a fetch that fails puts the switch back and says why', async () => {
    page();
    vi.spyOn(api, 'get').mockResolvedValue([SRC]);
    vi.spyOn(api, 'post')
      .mockResolvedValueOnce({ status: 'ok' })
      .mockResolvedValueOnce({ status: 'ok', source: { status: 'error', error: 'HTTP 404' } });
    const reload = vi.fn();
    await renderCommunitySwitch(reload);
    const input = document.querySelector('#cw-community-switch input');
    input.checked = true;
    input.dispatchEvent(new Event('change'));
    await flush();
    await flush();
    expect(input.checked).toBe(false);
    expect(reload).not.toHaveBeenCalled();
    expect(vi.mocked(showToast).mock.calls.at(-1)).toEqual(["Couldn't change it: HTTP 404", 'error']);
  });

  it('is hidden when the sources cannot be read or the community one is gone', async () => {
    page();
    vi.spyOn(api, 'get').mockRejectedValue(new Error('403'));
    expect(await renderCommunitySwitch()).toBe(false);
    expect(document.getElementById('cw-community-switch').hidden).toBe(true);
    document.body.innerHTML = '';
    expect(await renderCommunitySwitch()).toBe(false); // no Settings tab on the page: nothing to draw in
  });
});
