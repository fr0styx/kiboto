/**
 * appcv-d: App Center → Settings, the rest of the AppsSettings board. Add a source… looks at a
 * catalog before adding it (signed or not) and lists the ones added with Remove; Clean up says what
 * can be freed now (or that the Apps disk sleeps); Advanced opens the Docker address range, the
 * grace time on power loss and the per-app "stop while backing up" switches, each saved to the server.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../toast.js', async (orig) => ({ ...(await orig()), showToast: vi.fn() }));

const { api } = await import('../api.js');
const toast = await import('../toast.js');
const aset = await import('../components/apps-settings.js');
const more = await import('../components/apps-settings-more.js');

let gets = {};
const reload = vi.fn();

beforeEach(() => {
  gets = {};
  vi.spyOn(api, 'get').mockImplementation(async (url) => gets[String(url)] ?? []);
  vi.spyOn(api, 'post').mockResolvedValue({});
  vi.spyOn(api, 'put').mockResolvedValue({});
  vi.spyOn(api, 'delete').mockResolvedValue({});
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.clearAllMocks();
  document.body.innerHTML = '';
});

const page = () => {
  document.body.innerHTML = `<div id="w"><div id="aps-settings">${String(aset.settingsHtml())}</div></div>`;
  const w = /** @type {HTMLElement} */ (document.getElementById('w'));
  aset.bindAppsSettings(w, {
    onBack() {},
    onDetails() {},
    onView() {},
    restore() {},
    prune() {},
    stacks() {},
    reloadCatalog: reload,
  });
  return w;
};
const $ = (w, s) => /** @type {any} */ (w.querySelector(s));
const render = (w, admin = true) =>
  aset.renderAppsSettings(w, { details: false, view: 'table', manage: true, admin, names: [], reloadCatalog: reload });
const settle = () => new Promise((r) => setTimeout(r, 0));
const submit = (form) => form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));

const SEEN = {
  url: 'https://catalog.example/t.json',
  host: 'catalog.example',
  title: 'Den’s apps',
  app_count: 2,
  skipped: 1,
  sample: ['Notes', 'Wiki'],
  signed: false,
  signer: null,
};

describe('Add a source…', () => {
  it('looks at a catalog first, then adds it and lists it with Remove', async () => {
    const w = page();
    const form = $(w, '#aps-set-src-form');
    expect(form.hidden).toBe(true);
    $(w, '[data-aps-addsrc]').click();
    expect(form.hidden).toBe(false);
    $(w, '#aps-src-url').value = ' https://catalog.example/t.json ';
    api.post.mockResolvedValueOnce(SEEN);
    submit(form);
    await settle();
    expect(api.post).toHaveBeenCalledWith('/api/docker/catalog/sources/preview', { url: SEEN.url });
    const seen = $(w, '#aps-set-src-seen');
    expect(seen.hidden).toBe(false);
    expect(seen.textContent).toContain('Apps it lists: 2');
    expect(seen.textContent).toContain('Left out: 1');
    expect(seen.textContent).toContain('Notes, Wiki');
    expect(seen.querySelector('.aps-set-warnbox')).not.toBeNull(); // not signed: the warning
    gets['/api/docker/catalog/sources'] = [
      { id: 'builtin', name: 'Kiboto' },
      { id: 'community_portainer', name: 'Community' },
      { id: 'dens', name: 'Den’s apps', signer: { identity: 'https://github.com/example/apps' }, status: 'ok' },
      { id: 'old', name: 'Old', status: 'error', error: 'HTTP 404' },
    ];
    seen.querySelector('[data-aps-src-add]').click();
    await settle();
    await settle();
    expect(api.post).toHaveBeenCalledWith('/api/docker/catalog/sources', { url: SEEN.url });
    expect(form.hidden).toBe(true);
    expect(reload).toHaveBeenCalled();
    const items = [...w.querySelectorAll('#aps-set-srcs li')].map((li) => li.textContent.replace(/\s+/g, ' '));
    expect(items).toHaveLength(2);
    expect(items[0]).toContain('Signed by https://github.com/example/apps');
    expect(items[1]).toContain('Not signed · HTTP 404');
    $(w, '[data-aps-rmsrc="old"]').click();
    await settle();
    expect(api.delete).toHaveBeenCalledWith('/api/docker/catalog/sources/old');
  });

  it('shows who signed it, and a refusal as the server says it', async () => {
    const w = page();
    api.post.mockResolvedValueOnce({ ...SEEN, signed: true, signer: { identity: 'https://ci.example/x' } });
    submit($(w, '#aps-set-src-form'));
    await settle();
    expect($(w, '#aps-set-src-seen').textContent).toContain('Signed by https://ci.example/x');
    expect($(w, '#aps-set-src-seen .aps-set-warnbox')).toBeNull();
    api.post.mockRejectedValueOnce(new Error('Add a catalog by its https:// address.'));
    submit($(w, '#aps-set-src-form'));
    await settle();
    expect($(w, '#aps-set-src-seen').hidden).toBe(true);
    expect(toast.showToast).toHaveBeenCalledWith('Add a catalog by its https:// address.', 'error');
  });

  it('lists the catalogs added for administrators only', async () => {
    gets['/api/docker/catalog/sources'] = [{ id: 'dens', name: 'Den’s apps' }];
    const w = page();
    await render(w, false);
    expect(w.querySelectorAll('#aps-set-srcs li')).toHaveLength(0);
    await render(w, true);
    expect(w.querySelectorAll('#aps-set-srcs li')).toHaveLength(1);
  });
});

describe('what can be freed now', () => {
  it('says the size from the server, or that the Apps disk sleeps', async () => {
    gets['/api/docker/app-center/space'] = { asleep: false, freeable_bytes: 1932735283 };
    const w = page();
    await render(w);
    const line = $(w, '#aps-set-free');
    expect(line.hidden).toBe(false);
    expect(line.textContent).toMatch(/^1\.8 GB can be freed now$/);
    more.showFreeable(w, { asleep: true, freeable_bytes: null });
    expect(line.textContent).toContain('sleeps');
    more.showFreeable(w, { asleep: false, freeable_bytes: null });
    expect(line.hidden).toBe(true);
  });
});

describe('the Advanced rows', () => {
  it('open their cards, which Find a setting leaves out', () => {
    const w = page();
    for (const key of ['range', 'grace', 'stop']) {
      const row = $(w, `[data-aps-more="${key}"]`);
      expect($(w, `#aps-set-${key}-card`).hidden).toBe(true);
      row.click();
      expect($(w, `#aps-set-${key}-card`).hidden).toBe(false);
      expect(row.getAttribute('aria-expanded')).toBe('true');
    }
    expect(aset.findSetting(w, 'Grace time')).toBe(1); // the Advanced card, not the card it opened
  });

  it('show the range and the grace time from the server, Automatic and the battery by default', async () => {
    gets['/api/docker/app-center/settings'] = { registries: [], power_grace: 0, docker_range: '' };
    const w = page();
    await render(w);
    expect($(w, '#aps-set-range-v').textContent).toBe('Automatic');
    expect($(w, '#aps-set-grace-v').textContent).toBe('Off');
    expect([...$(w, '#aps-set-grace').options].map((o) => o.textContent)).toEqual([
      'When the battery runs low',
      '30 s',
      '1 min',
      '2 min',
      '5 min',
      '10 min',
    ]);
    more.showMore(w, { power_grace: 300, docker_range: '10.200.0.0/16' });
    expect($(w, '#aps-set-range-v').textContent).toBe('10.200.0.0/16');
    expect($(w, '#aps-set-range').value).toBe('10.200.0.0/16');
    expect($(w, '#aps-set-grace').value).toBe('300');
  });

  it('saves the grace time as a number and the range as written', async () => {
    const w = page();
    const grace = $(w, '#aps-set-grace');
    grace.value = '120';
    grace.dispatchEvent(new Event('change', { bubbles: true }));
    await settle();
    expect(api.put).toHaveBeenCalledWith('/api/docker/app-center/settings', { power_grace: 120 });
    expect($(w, '#aps-set-grace-v').textContent).toBe('2 min');
    api.put.mockResolvedValueOnce({ docker_range: '10.200.0.0/16' });
    $(w, '#aps-set-range').value = ' 10.200.5.0/16 ';
    submit($(w, '#aps-set-range-form'));
    await settle();
    expect(api.put).toHaveBeenCalledWith('/api/docker/app-center/settings', { docker_range: '10.200.5.0/16' });
    expect($(w, '#aps-set-range-v').textContent).toBe('10.200.0.0/16');
    api.put.mockRejectedValueOnce(new Error('That range overlaps the home network (192.168.1.0/24).'));
    submit($(w, '#aps-set-range-form'));
    await settle();
    expect(toast.showToast).toHaveBeenCalledWith('That range overlaps the home network (192.168.1.0/24).', 'error');
  });

  it('switch each app to stop while backing up, and put a refused switch back', async () => {
    gets['/api/docker/app-center/backup-stop'] = { names: ['notes', 'wiki'], stop: ['wiki'] };
    const w = page();
    await render(w);
    expect($(w, '#aps-set-stop-v').textContent).toBe('1');
    const notes = $(w, '[data-aps-stop="notes"]');
    expect(notes.checked).toBe(false);
    expect($(w, '[data-aps-stop="wiki"]').checked).toBe(true);
    expect(notes.getAttribute('aria-label')).toBe('Stop notes while backing up');
    api.put.mockResolvedValueOnce({ names: ['notes', 'wiki'], stop: ['notes', 'wiki'] });
    notes.checked = true;
    notes.dispatchEvent(new Event('change', { bubbles: true }));
    await settle();
    expect(api.put).toHaveBeenCalledWith('/api/docker/app-center/backup-stop/notes', { stop: true });
    expect($(w, '#aps-set-stop-v').textContent).toBe('2');
    const again = $(w, '[data-aps-stop="notes"]');
    api.put.mockRejectedValueOnce(new Error('no'));
    again.checked = false;
    again.dispatchEvent(new Event('change', { bubbles: true }));
    await settle();
    expect(again.checked).toBe(true);
    more.showStops(w, { names: [], stop: [] });
    expect($(w, '#aps-set-stop-v').textContent).toBe('Off');
    expect($(w, '#aps-set-stops').textContent).toContain('None yet.');
  });
});
