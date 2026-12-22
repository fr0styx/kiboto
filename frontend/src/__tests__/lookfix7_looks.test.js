// Apps, the install box, Home's status box and Cameras as their boards (lookfix-7): an app's name in
// words in the household list, the tick boxes of a phone's cards behind "Choose apps", an install whose
// start was not confirmed said in amber, both kinds of rows named in a word, and the Cameras view kept.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../toast.js', async (orig) => ({ ...(await orig()), showToast: vi.fn(), showBottomSheet: vi.fn() }));

const { api } = await import('../api.js');
const { DockManager } = await import('../components/dock.js');
const { friendlyName, titleWords } = await import('../components/app-rows.js');
const cm = await import('../components/containers-manager.js');
const { buildContainerRowInner, clearSelectedContainers, getSelectedContainerIds, toggleContainerSelected } =
  await import('../components/docker-table.js');
const { statusBoxHtml } = await import('../components/management/status-box.js');
const { itemText } = await import('../components/management/overview.js');
const { installCheckLook, bindInstallCheck } = await import('../components/app-installs.js');
const { installChoiceHtml } = await import('../components/sso-app-switch.js');
const { formatSizeWords } = await import('../format.js');

const ctr = (name, image, more = {}) => ({
  id: `${name}-0123456789abcdef`,
  name,
  image,
  stack: '',
  state: 'running',
  status: 'Up 2 days',
  condition: { kind: 'running', text_key: 'apc.cond.running', params: {}, dismissed: false },
  ports: [],
  ...more,
});

describe('an app named in words', () => {
  it('writes a name as words with capitals, without Compose’s number', () => {
    expect(titleWords('home-assistant')).toBe('Home Assistant');
    expect(titleWords('paperless_ngx-1')).toBe('Paperless Ngx');
    expect(titleWords('immich.server')).toBe('Immich Server');
    expect(titleWords('')).toBe('');
    expect(titleWords('---')).toBe('---');
  });

  it('takes the catalog app’s name for its image, else its own name, a stack’s from its parts', () => {
    const names = { 'adguard/adguardhome': 'AdGuard Home', 'ghcr.io/immich-app/immich-server': 'Immich' };
    const catalog = (image) => names[String(image).replace(/:.*$/, '')] || '';
    expect(friendlyName(ctr('adguardhome', 'adguard/adguardhome:latest'), catalog)).toBe('AdGuard Home');
    expect(friendlyName(ctr('home-assistant', 'ghcr.io/home-assistant/home-assistant:stable'), catalog)).toBe(
      'Home Assistant'
    );
    expect(friendlyName(ctr('x', 'y'))).toBe('X'); // no catalog read yet
    const parts = [
      ctr('immich_redis', 'redis:7'),
      ctr('immich_server', 'ghcr.io/immich-app/immich-server:release', { webui_url: 'http://[HOST]:2283' }),
    ];
    expect(friendlyName({ __app: true, stack: 'immich', name: 'immich', parts }, catalog)).toBe('Immich');
    expect(friendlyName({ __app: true, stack: 'media-box', name: 'media-box', parts: [] }, catalog)).toBe('Media Box');
    expect(friendlyName(null)).toBe('');
  });
});

describe('Installed in the household view', () => {
  const LIST = [
    ctr('adguardhome', 'adguard/adguardhome:latest'),
    ctr('home-assistant', 'ghcr.io/home-assistant/home-assistant:stable'),
    ctr('photoprism', 'photoprism/photoprism:latest', {
      state: 'exited',
      condition: { kind: 'oom', text_key: 'apc.cond.oom', params: {}, dismissed: false },
    }),
  ];
  let phone = false;
  const mm = window.matchMedia;

  beforeEach(() => {
    localStorage.clear();
    phone = false;
    window.matchMedia = /** @type {any} */ (
      (q) => ({
        matches: phone && String(q).includes('max-width'),
        media: q,
        addEventListener() {},
        removeEventListener() {},
        addListener() {},
        removeListener() {},
      })
    );
    document.body.innerHTML = '<div id="os-dock-container"><div id="os-dock"></div></div>';
    window._containersManagerInitialized = false;
    window.DockManager = DockManager;
    DockManager.windows = {};
    cm._resetCwAutoRefreshForTesting();
    clearSelectedContainers();
    vi.spyOn(api, 'get').mockResolvedValue({});
    cm.initContainersManager();
    cm.setCwFilter('all');
  });
  afterEach(() => {
    cm.stopCwAutoRefresh();
    cm._resetCwAutoRefreshForTesting();
    vi.restoreAllMocks();
    window.matchMedia = mm;
    localStorage.clear();
  });

  const names = () =>
    [...document.querySelectorAll('#cw-docker-containers-tbody .btn-docker-name-link')].map((b) => b.textContent);

  it('shows each app’s name in words and keeps the container’s name for its actions', () => {
    cm.renderContainersWindowTable(LIST);
    expect(names()).toEqual(['Adguardhome', 'Home Assistant', 'Photoprism']);
    expect(cm.cwLabelOf(LIST[1])).toBe('Home Assistant');
    const btn = /** @type {HTMLElement} */ (
      document.querySelector('#cw-docker-containers-tbody .btn-docker-name-link')
    );
    expect(btn.dataset.name || btn.closest('tr')?.dataset.name || '').not.toBe('Adguardhome');
    // the stop banner says the name in words too
    expect(document.getElementById('aps-inst-banner')?.textContent).toContain('Photoprism stopped by itself');
    // with the Docker details, the names Docker knows
    localStorage.setItem('kiboto_apps_details', '1');
    cm.renderContainersWindowTable([...LIST]);
    expect(cm.cwLabelOf(LIST[1])).toBe('home-assistant');
  });

  it('a phone’s cards get their tick boxes from "Choose apps" in "⋯", and lose them with the last one', () => {
    cm.renderContainersWindowTable(LIST);
    expect(cm.cwMoreItems().find((i) => i.key === 'choose')).toBeUndefined(); // a computer shows them on hover
    phone = true;
    const win = /** @type {HTMLElement} */ (document.getElementById('containers-manager-window'));
    const choose = cm.cwMoreItems().find((i) => i.key === 'choose');
    expect(choose?.label).toBe('Choose apps');
    choose?.onClick();
    expect(win.classList.contains('cw-choosing')).toBe(true);
    expect(cm.cwMoreItems().find((i) => i.key === 'choose')?.label).toBe('Done choosing');
    toggleContainerSelected(LIST[0].id, true);
    cm.updateCwBulkBar();
    expect(win.classList.contains('cw-choosing')).toBe(true);
    clearSelectedContainers();
    cm.updateCwBulkBar(); // the last box unticked ends it
    expect(win.classList.contains('cw-choosing')).toBe(false);
    cm.setChoosing(true);
    toggleContainerSelected(LIST[0].id, true);
    cm.setChoosing(false); // "Done choosing" clears what was ticked
    expect(getSelectedContainerIds()).toEqual([]);
    expect(win.classList.contains('cw-choosing')).toBe(false);
  });
});

describe('a row with a new version', () => {
  it('says it in its line when named in words, and keeps the Update badge with the Docker details', () => {
    const upd = { has_update: true };
    const words = buildContainerRowInner({ ...ctr('jellyfin', 'jellyfin/jellyfin'), label: 'Jellyfin' }, '', upd);
    expect(words).not.toContain('btn-docker-update-badge');
    expect(words).toContain('Jellyfin');
    expect(buildContainerRowInner(ctr('jellyfin', 'jellyfin/jellyfin'), '', upd)).toContain('btn-docker-update-badge');
  });
});

describe('the install box', () => {
  it('colours the health answer’s dot by what the check found', () => {
    expect(installCheckLook(null)).toBe('muted');
    expect(
      installCheckLook({ overview: { state: 'running', running: true }, condition: { health: { status: 'healthy' } } })
    ).toBe('ok');
    expect(
      installCheckLook({ overview: { state: 'running', running: true }, condition: { health: { status: 'starting' } } })
    ).toBe('warn');
    expect(installCheckLook({ overview: { state: 'exited', running: false } })).toBe('crit');
  });

  it('says the answer of a health check with its dot', async () => {
    const box = document.createElement('div');
    box.innerHTML = '<button data-install-check></button><div id="adm-success-msg"></div>';
    const get = vi.fn().mockResolvedValue({
      overview: { state: 'running', running: true },
      condition: { health: { status: 'starting' } },
    });
    bindInstallCheck(box, 'mealie', get);
    const msg = /** @type {HTMLElement} */ (box.querySelector('#adm-success-msg'));
    expect(msg.dataset.look).toBe('muted');
    await /** @type {any} */ (box.querySelector('[data-install-check]')).onclick();
    expect(msg.textContent).toBe('Still starting. Check again shortly.');
    expect(msg.dataset.look).toBe('warn');
  });

  it('offers Sign in with Kiboto as a row: the box, its name in bold and what it does', () => {
    const el = document.createElement('div');
    el.innerHTML = String(installChoiceHtml('Mealie'));
    const box = /** @type {HTMLInputElement} */ (el.querySelector('input[name="ssoc-install"]'));
    expect(box.checked).toBe(true);
    expect(el.querySelector(`label[for="${box.id}"] .adm-offer-name`)?.textContent).toBe('Sign in with Kiboto');
    expect(box.getAttribute('aria-describedby')).toBe('ssoc-install-hint');
    expect(el.querySelector('#ssoc-install-hint')?.textContent).toContain('People sign in to Mealie');
  });
});

describe("Home's status box", () => {
  it('names each row’s kind in a word when both kinds are in it, not in colour alone', () => {
    const rows = [
      { level: 'critical', text: 'Last night’s backup did not finish.' },
      { level: 'warning', text: 'The security check has findings.' },
    ];
    const el = document.createElement('div');
    el.innerHTML = statusBoxHtml({ level: 'problem', rows, unchecked: 0 });
    expect([...el.querySelectorAll('.ov-item .ov-word')].map((w) => w.textContent)).toEqual(['Problem', 'Check']);
    el.innerHTML = statusBoxHtml({ level: 'attention', rows: [rows[1]], unchecked: 0 });
    expect(el.querySelector('.ov-item .ov-word')).toBeNull(); // the heading says it already
  });

  it('says a row in the server’s own sentence when the page has none for its kind', () => {
    const said = 'Last night’s backup to the USB drive did not finish.';
    expect(itemText({ kind: 'some_new_kind', subject: 'USB drive', detail: said })).toBe(said);
    expect(itemText({ kind: 'some_new_kind', subject: 'USB drive' })).toBe('Something needs attention: USB drive.');
    expect(itemText({ kind: 'backup_overdue', subject: 'USB drive' })).toBe(
      'Backup "USB drive" has not finished lately.'
    );
  });
});

describe("phone Home's storage", () => {
  it('spells the server’s sizes with a space, as the shared formatter does, and leaves odd text alone', () => {
    expect(formatSizeWords('113GB')).toBe('113 GB');
    expect(formatSizeWords('2TB')).toBe('2 TB');
    expect(formatSizeWords('2.1 TB')).toBe('2.1 TB');
    expect(formatSizeWords('0GB')).toBe('0 GB');
    expect(formatSizeWords('lots')).toBe('lots');
    expect(formatSizeWords(undefined)).toBe('');
  });
});
