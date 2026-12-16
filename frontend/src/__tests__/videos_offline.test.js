// Copies to watch offline (Videos P3-5): hidden while off, Save for offline in a film page's ⋯ menu
// (vidui-b), the job's words under the page's buttons (waiting for the disk), Stop, the Download of
// the small copy and Delete; the household's room and the person's copies in Video settings.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const calls = [];
let answers = {};
const reply = (key) => {
  const found = answers[key];
  if (found instanceof Error) throw found;
  return typeof found === 'function' ? found() : found;
};
vi.mock('../api.js', () => ({
  api: {
    get: async (url) => (calls.push(['GET', url]), reply(url)),
    post: async (url, body) => (calls.push(['POST', url, body]), reply(`POST ${url}`)),
    put: async (url, body) => (calls.push(['PUT', url, body]), reply(`PUT ${url}`) ?? {}),
    delete: async (url) => (calls.push(['DELETE', url]), reply(`DELETE ${url}`)),
  },
}));
const toasts = [];
vi.mock('../toast.js', () => ({
  showToast: (msg, kind) => toasts.push([kind, msg]),
  showDangerConfirm: (_t, _m, ok) => ok(),
  showPromptToast: vi.fn(),
  showConfirmToast: vi.fn(),
}));

const off = await import('../components/videos/videos-offline.js');
const homeMod = await import('../components/videos/videos-home.js');
const settingsMod = await import('../components/videos/videos-settings.js');

const FILM = '/mnt/user/media/Films/Amber.mkv';
const enc = encodeURIComponent;
const job = (over = {}) => ({
  id: 'job:1',
  path: FILM,
  status: 'queued',
  waiting: '',
  error: null,
  error_key: null,
  ...over,
});
const copy = { path: FILM, name: 'Amber.mkv', bytes: 350 * 1024 * 1024, made_at: 1 };

const box = (o) => {
  const el = document.createElement('div');
  el.innerHTML = String(off.offlineLine(o));
  return el;
};
const acts = (o) => off.offlineEntries(o).map((e) => e.act);

describe('the film page part', () => {
  it('shows nothing while an administrator has the copies off', () => {
    expect(String(off.offlineLine(null))).toBe('');
    expect(off.offlineEntries(null)).toEqual([]);
  });

  it('says what the job is doing, in words; the ⋯ menu holds what can be done', () => {
    expect(off.offlineEntries({ copy: null, job: null })).toEqual([{ act: 'off-save', label: 'Save for offline' }]);
    expect(box({ copy: null, job: null }).textContent.trim()).toBe('');
    const asleep = box({ copy: null, job: job({ waiting: 'disk' }) });
    expect(asleep.textContent).toContain('Waiting for the disk to wake up. The copy starts then.');
    expect(acts({ copy: null, job: job({ waiting: 'disk' }) })).toEqual(['off-cancel']);
    expect(box({ copy: null, job: job() }).textContent).toContain('Waiting for its turn…');
    expect(box({ copy: null, job: job({ status: 'running' }) }).textContent).toContain('Making a phone-sized copy…');
    const failed = { copy: null, job: job({ status: 'error', error_key: 'offline_too_big' }) };
    expect(box(failed).textContent).toContain('This copy would not fit in the space left for offline copies.');
    expect(acts(failed)).toEqual(['off-save']); // try again
    expect(box({ copy: null, job: job({ status: 'cancelled' }) }).textContent).toContain('The copy was cancelled.');
    const ready = { copy, job: job({ status: 'done' }) };
    expect(off.offlineEntries(ready)[0].label).toMatch(/^Download the phone copy \(350/);
    expect(acts(ready)).toEqual(['off-download', 'off-delete']);
    expect(box(ready).textContent).toMatch(/The phone copy is ready \(350.*⋯ menu/);
    expect(off.offlineActive({ job: job({ status: 'running' }) })).toBe(true);
    expect(off.offlineActive({ job: job({ status: 'done' }) })).toBe(false);
    expect(off.offlineActive(null)).toBe(false);
  });

  it('a refusal is worded by its slug, anything else with the NAS’s words', () => {
    expect(off.errorText('offline_full')).toBe('The space for offline copies is full. Delete a copy first.');
    expect(off.errorText('offline_busy')).toContain('three copies');
    expect(off.errorText('offline_encrypted')).toContain('encrypted');
    expect(off.errorText('offline_off')).toBe('Offline copies are turned off.');
    expect(off.errorText('offline_failed')).toBe('The copy could not be made.');
    expect(off.errorText('nope', 'boom')).toBe('Could not do that: boom');
  });

  it('the download names the film, never where its copy is kept', () => {
    let href = '';
    const spy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function () {
      href = this.getAttribute('href') || '';
    });
    off.downloadCopy(FILM);
    expect(href.startsWith(`/api/videos/offline/file?path=${enc(FILM)}`)).toBe(true);
    spy.mockRestore();
  });
});

function makeHost() {
  const root = document.createElement('div');
  root.innerHTML = `<button data-back hidden></button><h2></h2><input class="s"><button data-set></button><nav></nav><div class="body"></div>`;
  document.body.append(root);
  return {
    root,
    body: /** @type {HTMLElement} */ (root.querySelector('.body')),
    heading: /** @type {HTMLElement} */ (root.querySelector('h2')),
    back: /** @type {HTMLElement} */ (root.querySelector('[data-back]')),
    search: /** @type {HTMLInputElement} */ (root.querySelector('.s')),
    tabs: /** @type {HTMLElement} */ (root.querySelector('nav')),
    settings: /** @type {HTMLElement} */ (root.querySelector('[data-set]')),
    open: vi.fn(),
    files: vi.fn(),
    download: vi.fn(),
  };
}

describe('Save for offline on a film’s page', () => {
  let host;
  let h;
  const itemUrl = `/api/videos/item?path=${enc(FILM)}`;
  const page = (offline) => ({
    item: { path: FILM, name: 'Amber.mkv', kind: 'film', title: 'Amber', year: 2000, progress: null },
    folder: '/mnt/user/media/Films',
    known: true,
    lists: [],
    asleep: true, // nothing of the file is read
    details: {},
    offline,
  });
  const q = (sel) => /** @type {HTMLElement} */ (host.body.querySelector(sel));
  const shown = () => vi.waitFor(() => expect(host.body.getAttribute('aria-busy')).toBe('false'));
  /** Opens the page's ⋯ and picks an entry (null when the menu has no such entry). */
  const pick = (act) => {
    q('[data-vapp-detail-more]').click();
    const entry = /** @type {HTMLElement | null} */ (host.root.querySelector(`[data-vmenu="${act}"]`));
    entry?.click();
    host.root.querySelector('.vapp-menu')?.remove();
    return entry;
  };

  beforeEach(() => {
    calls.length = 0;
    toasts.length = 0;
    answers = { '/api/videos/lists': { lists: [] } };
    document.body.innerHTML = '';
    host = makeHost();
    h = homeMod.createHome(host);
  });
  afterEach(() => {
    h.destroy();
    vi.useRealTimers();
  });

  it('is not there while the copies are off', async () => {
    answers[itemUrl] = page(null);
    await h.detail(FILM);
    await shown();
    expect(q('[data-vapp-offline-slot]')).toBeNull();
    q('[data-vapp-detail-more]').click();
    expect(host.root.querySelector('[data-vmenu^="off-"]')).toBeNull();
  });

  it('starts the job, follows it until the copy is ready, downloads and deletes it', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    answers[itemUrl] = page({ copy: null, job: null });
    await h.detail(FILM);
    await shown();
    answers['POST /api/videos/offline'] = { copy: null, job: job({ waiting: 'disk' }) };
    expect(pick('off-save')).not.toBeNull();
    await vi.waitFor(() => expect(host.body.textContent).toContain('Waiting for the disk to wake up'));
    expect(calls).toContainEqual(['POST', '/api/videos/offline', { path: FILM }]);
    answers[`/api/videos/offline/item?path=${enc(FILM)}`] = { copy, job: job({ status: 'done' }) };
    await vi.advanceTimersByTimeAsync(off.POLL_MS);
    await vi.waitFor(() => expect(host.body.textContent).toContain('The phone copy is ready'));
    const asked = calls.filter((c) => c[1].startsWith('/api/videos/offline/item')).length;
    await vi.advanceTimersByTimeAsync(off.POLL_MS * 2);
    expect(calls.filter((c) => c[1].startsWith('/api/videos/offline/item')).length).toBe(asked); // done: no more asking
    const spy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    expect(pick('off-download')).not.toBeNull();
    expect(spy).toHaveBeenCalled();
    spy.mockRestore();
    answers[`DELETE /api/videos/offline?path=${enc(FILM)}`] = { copy: null, job: job({ status: 'done' }) };
    expect(pick('off-delete')).not.toBeNull();
    await vi.waitFor(() => expect(host.body.textContent).not.toContain('The phone copy is ready'));
    expect(calls).toContainEqual(['DELETE', `/api/videos/offline?path=${enc(FILM)}`]);
    expect(pick('off-save')).not.toBeNull(); // the menu offers a new copy again
  });

  it('a refusal says why', async () => {
    answers[itemUrl] = page({ copy: null, job: null });
    await h.detail(FILM);
    await shown();
    answers['POST /api/videos/offline'] = Object.assign(new Error('full'), { error: 'offline_full', status: 507 });
    pick('off-save');
    await vi.waitFor(() =>
      expect(toasts).toContainEqual(['error', 'The space for offline copies is full. Delete a copy first.'])
    );
  });
});

describe('Video settings', () => {
  const OV = {
    enabled: true,
    cap_bytes: 2048 * 1048576,
    used_bytes: 350 * 1048576,
    can_set: true,
    choices_mb: [0, 2048, 5120],
    copies: [copy],
    jobs: [],
  };
  const LIB = { folders: [], can_set_online: false, can_set_limits: false, adult: true };

  beforeEach(() => {
    calls.length = 0;
    toasts.length = 0;
    answers = {};
    document.body.innerHTML = '';
  });

  it('asks for the copies only while they are on, or for an administrator', async () => {
    answers['/api/videos/library'] = LIB;
    expect((await settingsMod.loadSettings((u) => (calls.push(['GET', u]), reply(u)))).offline).toBeNull();
    expect(calls.map((c) => c[1])).toEqual([
      '/api/videos/library',
      '/api/media/online',
      '/api/videos/tv',
      '/api/music/phone',
      '/api/music/own',
    ]);
    answers['/api/videos/library'] = { ...LIB, offline_on: true };
    answers['/api/videos/offline'] = OV;
    expect((await settingsMod.loadSettings(reply)).offline).toEqual(OV);
    answers['/api/videos/offline'] = new Error('down');
    expect((await settingsMod.loadSettings(reply)).offline).toBeNull();
  });

  it('the household’s room and the person’s copies, with Download and Delete', async () => {
    const body = document.createElement('div');
    document.body.append(body);
    const d = { lib: LIB, online: null, ratings: null, offline: OV };
    body.innerHTML = String(settingsMod.settingsHtml(d));
    const sel = /** @type {HTMLSelectElement} */ (body.querySelector('[data-voff-cap]'));
    expect([...sel.options].map((o) => o.textContent)).toEqual(['Off', '2 GB', '5 GB']);
    expect(sel.value).toBe('2048');
    expect(sel.closest('[data-vset-sec="sharing"]')?.textContent).toContain('350 MB used');
    // the person's copies wait behind Manage, under "Saved for offline"
    expect(body.querySelector('[data-vset-sec="browse"]')?.textContent).toContain('Phone copies: 1 · 350 MB');
    expect(body.querySelector('#vset-copies[hidden]')?.textContent).toContain('Amber.mkv');
    const reload = vi.fn();
    const bound = settingsMod.bindSettings({ body, get: vi.fn(), data: d, reload });
    sel.value = '0';
    sel.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(calls).toContainEqual(['PUT', '/api/videos/offline/settings', { cap_mb: 0 }]));
    await vi.waitFor(() => expect(reload).toHaveBeenCalled());
    answers[`DELETE /api/videos/offline?path=${enc(FILM)}`] = { copy: null, job: null };
    /** @type {HTMLElement} */ (body.querySelector(`[data-voff-del="${FILM}"]`)).click();
    await vi.waitFor(() => expect(toasts).toContainEqual(['success', 'Copy deleted.']));
    const spy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    /** @type {HTMLElement} */ (body.querySelector(`[data-voff-dl="${FILM}"]`)).click();
    expect(spy).toHaveBeenCalled();
    spy.mockRestore();
    answers['PUT /api/videos/offline/settings'] = Object.assign(new Error('x'), { error: 'other', message: 'nope' });
    sel.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(toasts).toContainEqual(['error', 'Could not do that: nope']));
    bound.destroy();
  });

  it('nobody but an administrator sees the room; an empty list says how to add one', () => {
    const body = document.createElement('div');
    body.innerHTML = String(settingsMod.settingsHtml({ lib: LIB, offline: { ...OV, can_set: false, copies: [] } }));
    expect(body.querySelector('[data-voff-cap]')).toBeNull();
    expect(body.textContent).toContain('None yet. Use “Save for offline” on a film’s page.');
  });
});
