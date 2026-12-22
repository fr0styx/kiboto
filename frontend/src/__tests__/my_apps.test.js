// My apps (ADR 0010): each person sees only the apps shared with them; those they look after get
// Restart, Logs and Update; the server decides, the window only shows what it was told.
import { describe, it, expect, vi, beforeEach } from 'vitest';

const calls = [];
let answers = {};
vi.mock('../api.js', () => ({
  api: {
    get: async (url) => {
      calls.push(['GET', url]);
      const found = answers[url];
      if (found instanceof Error) throw found;
      return typeof found === 'function' ? found() : found;
    },
    post: async (url, body) => {
      calls.push(['POST', url, body]);
      const found = answers[`POST ${url}`];
      if (found instanceof Error) throw found;
      return found;
    },
  },
}));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));
vi.mock('../components/dock.js', () => ({ makeDraggable: vi.fn(), bringToFront: vi.fn() }));

const app = (over = {}) => ({
  name: 'jellyfin',
  state: 'running',
  url: 'http://[HOST]:8096/',
  public_url: '',
  sign_in: false,
  level: 'open',
  can: ['open'],
  ...over,
});
const flush = () => new Promise((r) => setTimeout(r, 0));

describe('My apps', () => {
  beforeEach(() => {
    calls.length = 0;
    answers = {};
    document.body.innerHTML = '';
    delete (/** @type {any} */ (window).DockManager);
    try {
      localStorage.clear();
    } catch {
      /* no storage in this run */
    }
  });

  it('shows only what the server sent, with Open on this host and no care buttons for Open only', async () => {
    const { openMyApps } = await import('../components/my-apps.js');
    answers['/api/apps/mine'] = {
      apps: [app({ sign_in: true, public_url: 'https://nas.example.ts.net:10000/', label: 'Jellyfin' })],
    };
    const dm = { windows: {}, register: vi.fn(), restore: vi.fn(), minimize: vi.fn(), closeWindow: vi.fn() };
    /** @type {any} */ (window).DockManager = dm;
    const win = await openMyApps();
    expect(dm.register).toHaveBeenCalledWith('myapps', win, '#i-chip', 'My Apps');
    expect(win.querySelectorAll('.ma-card').length).toBe(1);
    // every button outlined (the board): none filled
    expect(win.querySelector('.is-primary')).toBeNull();
    const open = /** @type {HTMLAnchorElement} */ (win.querySelector('a.btn-pill-toggle'));
    expect(open.getAttribute('aria-label')).toBe('Open Jellyfin');
    expect(win.querySelector('.ma-name')?.textContent).toBe('Jellyfin');
    expect(open.getAttribute('href')).toBe(`http://${window.location.hostname}:8096/`);
    expect(open.getAttribute('rel')).toBe('noopener noreferrer');
    expect(win.textContent).toContain('Open from anywhere');
    expect(win.textContent).toContain('It asks for your Kiboto account first.');
    expect(win.textContent).toContain('Running');
    expect(win.querySelector('[data-ma-act]')).toBeNull();
    /** @type {HTMLElement} */ (win.querySelector('[data-maw="min"]')).click();
    expect(dm.minimize).toHaveBeenCalledWith('myapps');
    /** @type {HTMLElement} */ (win.querySelector('[data-maw="close"]')).click();
    expect(dm.closeWindow).toHaveBeenCalledWith('myapps');
    expect(win.style.display).toBe('none');
  });

  it('an app that does not run has no Open: it says who can start it, or offers Restart to who looks after it', async () => {
    const { openMyApps, refresh } = await import('../components/my-apps.js');
    answers['/api/apps/mine'] = {
      apps: [
        app({ name: 'navidrome', sign_in: true, public_url: 'https://nas.example.ts.net:10000/', state: 'exited' }),
      ],
    };
    const win = await openMyApps();
    expect(win.querySelector('a')).toBeNull();
    expect(win.textContent).toContain('Not running');
    expect(win.textContent).toContain('The person who runs this Kiboto can start it.');
    expect(win.textContent).not.toContain('It asks for your Kiboto account first.');
    expect(win.querySelector('.ma-name')?.textContent).toBe('navidrome');
    answers['/api/apps/mine'] = {
      apps: [
        app({ name: 'navidrome', state: 'exited', level: 'look_after', can: ['open', 'restart', 'logs', 'update'] }),
      ],
    };
    await refresh();
    expect(win.querySelector('a')).toBeNull();
    expect(win.querySelector('[data-ma-act="restart"]')).not.toBeNull();
    expect(win.textContent).not.toContain('can start it');
  });

  it('says so when nothing is shared yet, and when the list cannot be read', async () => {
    const { openMyApps, refresh } = await import('../components/my-apps.js');
    answers['/api/apps/mine'] = { apps: [] };
    const win = await openMyApps();
    expect(win.textContent).toContain('No apps are shared with you yet.');
    answers['/api/apps/mine'] = new Error('Network down');
    await refresh();
    expect(win.querySelector('[role="alert"]')?.textContent).toBe('Network down');
  });

  it('looking after it: restart, logs and an update followed to its end', async () => {
    const m = await import('../components/my-apps.js');
    answers['/api/apps/mine'] = { apps: [app({ level: 'look_after', can: ['open', 'restart', 'logs', 'update'] })] };
    answers['POST /api/apps/jellyfin/restart'] = { restarted: [], failed: ['jellyfin'] };
    answers['/api/apps/jellyfin/logs?tail=200'] = { lines: [{ ts: '2026-12-03T10:00:00Z', msg: 'ready' }, 'plain'] };
    answers['POST /api/apps/jellyfin/update'] = { status: 'up_to_date' };
    const win = await m.openMyApps();
    const msg = () => win.querySelector('[data-ma-msg]')?.textContent;
    /** @type {HTMLElement} */ (win.querySelector('[data-ma-act="restart"]')).click();
    await flush();
    expect(calls).toContainEqual(['POST', '/api/apps/jellyfin/restart', {}]);
    expect(msg()).toBe('It did not restart.');
    /** @type {HTMLElement} */ (win.querySelector('[data-ma-act="logs"]')).click();
    await flush();
    const pre = /** @type {HTMLElement} */ (win.querySelector('[data-ma-logs]'));
    expect(pre.hidden).toBe(false);
    expect(pre.textContent).toBe('2026-12-03T10:00:00Z ready\nplain');
    /** @type {HTMLElement} */ (win.querySelector('[data-ma-act="update"]')).click();
    await flush();
    expect(msg()).toBe('It is up to date.');
    answers['POST /api/apps/jellyfin/update'] = Object.assign(new Error('There is no app of that name for you.'), {
      body: { text: { msg_key: 'srv.app_use_not_found', params: {} } },
    });
    /** @type {HTMLElement} */ (win.querySelector('[data-ma-act="update"]')).click();
    await flush();
    expect(msg()).toBe('There is no app of that name for you.');
    let asks = 0;
    answers['/api/apps/jellyfin/update/j1'] = () =>
      ++asks < 2
        ? { finished: false, apps: [{ status: 'waiting' }] }
        : { finished: true, apps: [{ status: 'skipped' }] };
    const done = await m.followUpdate('jellyfin', 'j1', async () => {});
    expect(done).toBe('skipped');
    expect(msg()).toContain('This update needs an administrator.');
  });

  it('words every way an update can go', async () => {
    const { updateText, stateText } = await import('../components/my-apps.js');
    for (const s of ['started', 'already_updating', 'updated', 'rolled_back', 'failed'])
      expect(updateText(s)).not.toBe('');
    expect(updateText('nonsense')).toBe('');
    expect(stateText('restarting')).toBe('Restarting');
    expect(stateText('running')).toBe('Running');
  });

  it('never makes a link of anything but http or https', async () => {
    const { openUrl, listHtml } = await import('../components/my-apps.js');
    expect(openUrl('javascript:alert(1)')).toBe('');
    expect(openUrl('http://[HOST]:80/', 'fd00::5')).toBe('http://[fd00::5]:80/');
    expect(listHtml([app({ url: 'javascript:x', public_url: 'http://not-https.example/' })])).not.toContain('href');
  });

  it('puts My apps in the dock once, when an app is shared', async () => {
    const { offerMyApps } = await import('../components/my-apps.js');
    const pinApp = vi.fn();
    /** @type {any} */ (window).DockManager = { pinApp };
    answers['/api/apps/mine'] = { apps: [] };
    expect(await offerMyApps()).toBe(false);
    answers['/api/apps/mine'] = { apps: [app()] };
    expect(await offerMyApps()).toBe(true);
    expect(await offerMyApps()).toBe(false);
    expect(pinApp).toHaveBeenCalledTimes(1);
    expect(pinApp).toHaveBeenCalledWith('myapps');
  });

  it('someone who does not manage every app is sent to My apps from the Apps window', async () => {
    const { managesApps } = await import('../components/containers-manager.js');
    expect(managesApps(null)).toBe(true);
    expect(managesApps({ scopes: ['containers:read'] })).toBe(true);
    expect(managesApps({ scopes: ['*'] })).toBe(true);
    expect(managesApps({ scopes: ['files:read', 'shares:read'] })).toBe(false);
  });

  it('the dock knows My apps and opens it', async () => {
    const { KNOWN_APPS } = await import('../components/dock/apps.js');
    answers['/api/apps/mine'] = { apps: [] };
    expect(KNOWN_APPS.myapps.getTitle()).toBe('My Apps');
    await KNOWN_APPS.myapps.launch();
    await flush();
    expect(document.getElementById('my-apps-window')).not.toBeNull();
  });
});
