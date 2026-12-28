// ADR 0009: known weaknesses in app images. A badge only for fixable Critical/High, the details in the
// app's window, and the Security card that turns the Trivy scan on.
import { describe, it, expect, vi, beforeEach } from 'vitest';

const calls = [];
let answers = {};
vi.mock('../api.js', () => {
  const reply = (method) => async (url, body) => {
    calls.push([method, url, body]);
    const a = answers[`${method} ${url}`];
    if (a instanceof Error) throw a;
    return a ?? {};
  };
  return { api: { get: reply('GET'), post: reply('POST'), put: reply('PUT'), delete: reply('DELETE') } };
});
const toasts = [];
vi.mock('../toast.js', () => ({
  showToast: (msg, kind) => toasts.push([msg, kind]),
  showConfirmToast: () => {},
  // turning the check off asks first (setui-c): the test says yes
  showDangerConfirm: (_title, _msg, yes) => yes(),
  showBottomSheet: () => {},
}));

const { weaknessBadgeHtml, buildContainerRowInner, computeContainerRowSignature } =
  await import('../components/docker-table.js');
const { cardInner } = await import('../components/apps-cards.js');
const { appOf, weaknessOf } = await import('../components/app-rows.js');
const { weaknessHtml, renderWeakness } = await import('../components/app-weakness.js');
const { appScanHtml, renderAppScan } = await import('../components/management/app-scan.js');

const tick = () => new Promise((r) => setTimeout(r, 0));
const ID = `sha256:${'a'.repeat(64)}`;
const web = { id: 'abc123def456', name: 'web', state: 'running', image: 'nginx:1.25' };
const REC = {
  image_id: ID,
  sbom_at: 1764720000,
  matched_at: 1764720100,
  counts: { CRITICAL: 2, HIGH: 1, MEDIUM: 3, LOW: 0, UNKNOWN: 0 },
  fixable: { CRITICAL: 1, HIGH: 1, MEDIUM: 1, LOW: 0, UNKNOWN: 0 },
  serious: 2,
  findings: [
    { id: 'CVE-2026-0004', pkg: 'curl', installed: '8.1', fixed: '8.9', severity: 'CRITICAL', kev: true },
    { id: 'CVE-2026-0001', pkg: 'openssl', installed: '3.0.1', fixed: '3.0.15', severity: 'HIGH', kev: false },
    { id: 'CVE-2026-0002', pkg: 'glibc', installed: '2.36', fixed: '', severity: 'CRITICAL', kev: false },
    { id: 'CVE-2026-0003', pkg: 'zlib', installed: '1.2', fixed: '1.3', severity: 'MEDIUM', kev: false },
    { id: 'CVE-2026-0005', pkg: 'x', installed: '1', fixed: '', severity: 'ODD', kev: false },
  ],
};

describe('the badge on a row and a card', () => {
  it('shows only when something has a fix, red or amber, and opens the details', () => {
    expect(weaknessBadgeHtml(web)).toBe('');
    expect(weaknessBadgeHtml({ ...web, weakness: { serious: 0, look: '' } })).toBe('');
    const red = weaknessBadgeHtml({ ...web, weakness: { serious: 2, look: 'red' } });
    expect(red).toContain('2 serious, fix available');
    expect(red).toContain('is-red');
    expect(red).toContain('data-action="inspect"');
    const amber = weaknessBadgeHtml({ ...web, weakness: { serious: 1, look: 'amber' } });
    expect(amber).toContain('is-amber');
    // a whole app opens its sheet
    expect(weaknessBadgeHtml({ id: 'app:immich', name: 'immich', weakness: { serious: 1, look: 'amber' } })).toContain(
      'data-action="more-sheet"'
    );
  });

  it('is drawn in the row and the card, and a change redraws the row', () => {
    const marked = { ...web, weakness: { serious: 3, look: 'amber' } };
    expect(buildContainerRowInner(marked, 'nas')).toContain('cw-weak-badge');
    expect(buildContainerRowInner(web, 'nas')).not.toContain('cw-weak-badge');
    expect(String(cardInner(marked, 'nas', null))).toContain('3 serious, fix available');
    expect(computeContainerRowSignature(marked, null)).not.toBe(computeContainerRowSignature(web, null));
  });

  it('adds up the parts of a whole app', () => {
    const parts = [
      { ...web, stack: 'blog', weakness: { serious: 1, look: 'amber' } },
      { ...web, id: 'x2', name: 'db', stack: 'blog', weakness: { serious: 2, look: 'red', kev: true } },
      { ...web, id: 'x3', name: 'cache', stack: 'blog' },
    ];
    expect(weaknessOf(parts)).toEqual({ serious: 3, look: 'red', kev: true });
    expect(weaknessOf([parts[0]])).toEqual({ serious: 1, look: 'amber', kev: false });
    expect(weaknessOf([parts[2]])).toBeNull();
    expect(appOf('blog', parts).weakness.serious).toBe(3);
  });
});

describe('the details in the app window', () => {
  beforeEach(() => {
    calls.length = 0;
    answers = {};
    document.body.innerHTML = '<div id="ci-weak" hidden></div>';
  });

  it('lists the fixable serious ones first and folds the rest', () => {
    const out = weaknessHtml(REC);
    expect(out).toContain('2 serious weaknesses have a fix in a newer image.');
    const list = out.slice(0, out.indexOf('<details'));
    expect(list).toContain('CVE-2026-0004');
    expect(list).toContain('Being exploited');
    expect(list).toContain('openssl 3.0.1, fixed in 3.0.15');
    expect(list).not.toContain('CVE-2026-0002');
    expect(out).toContain('1 serious without a fix yet, 3 lower');
    expect(out).toContain('glibc 2.36, no fix yet');
    expect(out).toContain('Unknown');
    expect(out).toContain('can&#039;t tell whether the app uses the weak part');
    expect(weaknessHtml({ ...REC, serious: 0, findings: [], matched_at: 0 })).toContain(
      'No serious weakness with a fix.'
    );
    expect(weaknessHtml({ image_id: ID, error: 'Not enough room' })).toContain('could not be read: Not enough room');
    expect(weaknessHtml(null)).toContain('has not been read yet');
  });

  it('stays hidden while the scan is off and fills in for a listed app', async () => {
    const el = /** @type {HTMLElement} */ (document.getElementById('ci-weak'));
    await renderWeakness(null, 'web'); // no block: nothing to do
    answers['GET /api/docker/scan'] = { on: false, apps: [] };
    await renderWeakness(el, 'web');
    expect(el.hidden).toBe(true);
    answers['GET /api/docker/scan'] = { on: true, apps: [{ name: 'web', image_id: ID, sbom_at: 1 }] };
    answers[`GET /api/docker/scan/${encodeURIComponent(ID)}`] = REC;
    await renderWeakness(el, 'web');
    expect(el.hidden).toBe(false);
    expect(el.innerHTML).toContain('CVE-2026-0004');
    answers['GET /api/docker/scan'] = new Error('gone');
    await renderWeakness(el, 'web');
    expect(el.hidden).toBe(true);
  });
});

describe('the Security card', () => {
  const OFF = { on: false, pinned: true, hour: 4, java: false, apps: [] };
  const ON = {
    on: true,
    pinned: true,
    hour: 4,
    java: false,
    db_updated_at: 1764720000,
    db_built_at: 1764700000,
    last_error: '',
    job: null,
    waiting: false,
    apps: [
      { name: 'web', serious: 2, sbom_at: 1 },
      { name: 'db', serious: 0, sbom_at: 1 },
      { name: 'big', serious: 0, sbom_at: null, error: 'Not enough room' },
    ],
  };

  beforeEach(() => {
    calls.length = 0;
    toasts.length = 0;
    answers = {};
    document.body.innerHTML = '<div id="sec-advisor-card"></div>';
  });

  it('says what it downloads before it is on, and refuses without a recorded Trivy', () => {
    const off = appScanHtml(OFF);
    expect(off).toContain('160 MB, 2 GB on disk');
    expect(off).toContain('data-ascan="on"');
    expect(off).not.toContain('disabled');
    const unpinned = appScanHtml({ ...OFF, pinned: false });
    expect(unpinned).toContain('no tested Trivy image');
    expect(unpinned).toContain('disabled');
  });

  it('shows the apps with a fix, the unread ones, the hour and the Java switch', () => {
    const on = appScanHtml(ON);
    expect(on).toContain('1 app has serious weaknesses with a fix.');
    expect(on).toContain('<strong>web</strong>');
    expect(on).not.toContain('<strong>db</strong>');
    expect(on).toContain('1 app is not read yet');
    expect(on).toContain('<option value="4" selected>04:00</option>');
    expect(on).toContain('data-ascan-java');
    expect(appScanHtml({ ...ON, java: true })).toContain('data-ascan-java checked');
    expect(appScanHtml({ ...ON, apps: [] })).toContain('No app has a serious weakness with a fix.');
    expect(appScanHtml({ ...ON, last_error: 'no network' })).toContain('The last database download failed: no network');
    const full = {
      last_error: 'server words',
      last_error_id: 'ascan.no_room',
      last_error_params: { need: 5, free: 3 },
    };
    expect(appScanHtml({ ...ON, ...full })).toContain('the download needs 5 GB and 3 GB is free');
    expect(appScanHtml({ ...ON, waiting: true })).toContain('Waiting for the drive');
    expect(appScanHtml({ ...ON, job: 'job:1' })).toContain('data-ascan="now" disabled');
  });

  it('turns on, changes the hour and Java, starts a scan and turns off through the API', async () => {
    answers['GET /api/docker/scan'] = OFF;
    await renderAppScan();
    const card = /** @type {HTMLElement} */ (document.getElementById('sec-app-scan'));
    expect(card.textContent).toContain('Known weaknesses in app images');
    answers['GET /api/docker/scan'] = ON;
    /** @type {HTMLElement} */ (card.querySelector('[data-ascan="on"]')).click();
    await tick();
    await tick();
    expect(calls).toContainEqual(['PUT', '/api/docker/scan/settings', { on: true }]);
    const hour = /** @type {HTMLSelectElement} */ (card.querySelector('[data-ascan-hour]'));
    hour.value = '2';
    hour.dispatchEvent(new Event('change', { bubbles: true }));
    await tick();
    expect(calls).toContainEqual(['PUT', '/api/docker/scan/settings', { hour: 2 }]);
    await tick();
    const java = /** @type {HTMLInputElement} */ (card.querySelector('[data-ascan-java]'));
    java.checked = true;
    java.dispatchEvent(new Event('change', { bubbles: true }));
    await tick();
    expect(calls).toContainEqual(['PUT', '/api/docker/scan/settings', { java: true }]);
    await tick();
    /** @type {HTMLElement} */ (card.querySelector('[data-ascan="now"]')).click();
    await tick();
    expect(calls).toContainEqual(['POST', '/api/docker/scan/now', {}]);
    expect(toasts[0][1]).toBe('success');
    await tick();
    answers['PUT /api/docker/scan/settings'] = Object.assign(new Error('A scan is running already.'), { status: 409 });
    /** @type {HTMLElement} */ (card.querySelector('[data-ascan="off"]')).click();
    await tick();
    expect(calls).toContainEqual(['PUT', '/api/docker/scan/settings', { on: false }]);
    expect(toasts.at(-1)).toEqual(['A scan is running already.', 'error']);
  });

  it('says why when the card cannot load', async () => {
    answers['GET /api/docker/scan'] = new Error('Docker did not answer');
    await renderAppScan();
    expect(document.getElementById('sec-app-scan')?.textContent).toContain('Docker did not answer');
    document.body.innerHTML = '';
    await renderAppScan(); // no Security page: nothing added
    expect(document.getElementById('sec-app-scan')).toBeNull();
  });
});
