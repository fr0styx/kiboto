// drvcv-i: the replacement guide takes the drive out of use before the pull (asked once, naming the
// drive; refused with a plain reason; Back puts it into use again) and is closed with "Finish
// later"; Drive Health settings: temperature limits per kind, the monthly report's example, the
// spare's state; the home says when the case's layout is unknown.
import { describe, it, expect, vi, afterEach } from 'vitest';
import { api } from '../api.js';
import { bodyHtml, openReplaceGuide, outHtml, outLine, outWhySaid } from '../components/drive-replace-guide.js';
import { limitsHtml, openReportExample } from '../components/drive-health-settings.js';
import { mountAutoSetting, spareOf, spareStatusHtml } from '../components/drive-health-spare.js';
import { baysHtml, limitsOf } from '../components/drive-health-home.js';

vi.mock('../components/drive-burn-in.js', () => ({ openDriveCheck: vi.fn() }));

const SINCE = Date.UTC(2026, 11, 15, 15, 32) / 1000;
const GUIDE = {
  dev: 'sdb',
  serial: 'WD-7Q2SDC',
  model: 'WD Red Plus 8TB',
  size_bytes: 8e12,
  verdict: 'soon',
  bay: { kind: 'bay', slot: 2, label: '', mapped: true },
  pool: { id: 'tank', name: 'Tank' },
  replaceable: true,
  managed: true,
  redundancy: { key: 'one_left', can_lose: 1 },
  others: [{ dev: 'sda', verdict: 'ok', bay: { kind: 'bay', slot: 1, label: '' } }],
  spares: [],
  used_drives: 0,
  progress: { running: false, percent: null },
  out: { out: false, since: null, can: true, why: '', may: true },
  checked_at: 1796256000.5,
};
const flush = async (n = 6) => {
  for (let i = 0; i < n; i += 1) await new Promise((r) => setTimeout(r, 0));
};
const withOut = (out) => ({ ...GUIDE, out: { ...GUIDE.out, ...out } });

afterEach(() => {
  vi.restoreAllMocks();
  document.body.innerHTML = '';
});

describe('taking the drive out of use, on the bay step', () => {
  it('is offered to an administrator, with the pool that keeps working', () => {
    const shown = String(outHtml(GUIDE));
    expect(shown).toContain('Kiboto can stop using Bay 2 first, so it is safe to pull: Tank keeps working');
    expect(shown).toContain('data-rg-out');
    expect(shown).toContain('Stop using Bay 2');
  });

  it('asks once, naming the drive by bay, model and the end of its serial', () => {
    const ask = String(outHtml(GUIDE, true));
    expect(ask).toContain('Stop using Bay 2 · WD Red Plus 8TB · …2SDC?');
    expect(ask).toContain('Nothing is erased.');
    expect(ask).toContain('data-rg-out-yes');
    expect(ask).toContain('data-rg-out-no');
  });

  it('tells someone who may not do it that an administrator can', () => {
    const shown = String(outHtml(withOut({ may: false })));
    expect(shown).toContain('An administrator can stop using Bay 2 before it is pulled.');
    expect(shown).not.toContain('data-rg-out');
  });

  it('says plainly why it is refused, for each refusal', () => {
    for (const [why, words] of [
      ['btrfs', 'shut this Kiboto down before you pull it'],
      ['no_copy', 'keeps no second copy'],
      ['degraded', 'already missing or failing'],
      ['busy', 'rebuilding a drive now'],
      ['system', 'system’s own drive'],
      ['read_only', 'read-only now'],
      ['no_status', 'could not be read'],
    ]) {
      const shown = String(outHtml(withOut({ can: false, why })));
      expect(shown).toContain(words);
      expect(shown).not.toContain('data-rg-out');
    }
    expect(outWhySaid('not_there')).toContain('Check that it is in its bay and plugged in');
    expect(outWhySaid('no_member')).toBe('This drive is not one of this pool’s drives.');
    expect(outWhySaid('not_out')).toBe('That drive is not out of use.');
    expect(outWhySaid('ambiguous')).toContain('same serial number'); // A11-SEC-3
    expect(outWhySaid('elsewhere')).toContain('host system’s own storage settings');
    expect(String(outHtml(withOut({ can: false, why: 'no_member' })))).toBe('');
    expect(outWhySaid('anything')).toBe('');
  });

  it('is not drawn without a pool Kiboto runs', () => {
    expect(outHtml({ ...GUIDE, pool: null })).toBe('');
    expect(outHtml({ ...GUIDE, managed: false })).toBe('');
    expect(outHtml({ ...GUIDE, out: undefined })).toBe('');
  });

  it('once out: the line with its time and what keeps working, and Put it back in use', () => {
    const g = withOut({ out: true, since: SINCE, can: false });
    expect(outLine(g)).toMatch(/^Bay 2 out of use since .*3.?32.* · Tank keeps working from Bay 1$/);
    expect(outLine(withOut({ out: true, since: null }))).toBe('Bay 2 is out of use · Tank keeps working from Bay 1');
    expect(outLine({ ...g, others: [], out: { out: true, since: null } })).toBe('Bay 2 is out of use');
    const shown = String(outHtml(g));
    expect(shown).toContain('data-rg-in');
    expect(shown).toContain('Put it back in use');
    expect(String(outHtml(withOut({ out: true, since: SINCE, may: false })))).not.toContain('data-rg-in');
  });

  it('on the bay step while out: Back puts it into use again and Next says it was pulled', () => {
    const g = withOut({ out: true, since: SINCE });
    const box = document.createElement('div');
    box.innerHTML = String(bodyHtml(g, [], 3, { bays: '' }));
    const back = box.querySelector('.rg-nav [data-rg-step="2"]');
    expect(back.hasAttribute('data-rg-in')).toBe(true);
    expect(box.querySelector('.rg-nav').textContent).toContain('Changed your mind? Back puts Bay 2 into use again.');
    expect(box.querySelector('.rg-nav .is-primary').textContent.trim()).toBe('I’ve pulled it · next');
    // the side says it on every step
    box.innerHTML = String(bodyHtml(g, [], 0, { bays: '' }));
    expect(box.querySelector('.rg-side .rg-card.is-warn').textContent).toContain('Bay 2 out of use since');
    expect(box.querySelector('.rg-nav [data-rg-in]')).toBeNull();
    expect(box.querySelector('.rg-nav .is-primary').textContent.trim()).toBe('Next');
  });
});

describe('the guide in the Drive Health window', () => {
  function windowed() {
    const win = document.createElement('div');
    win.id = 'drive-health-window';
    win.innerHTML = '<div class="dh-body"></div>';
    document.body.append(win);
    return win;
  }

  it('takes the drive out after the question, then reads the guide again', async () => {
    windowed();
    let guide = GUIDE;
    vi.spyOn(api, 'get').mockImplementation(async (url) => (url.includes('/replace-guide') ? guide : { drives: [] }));
    const post = vi.spyOn(api, 'post').mockImplementation(async () => {
      guide = withOut({ out: true, since: SINCE, can: false });
      return { out: true, since: SINCE, pool: 'tank' };
    });
    const dlg = await openReplaceGuide('sdb');
    expect(dlg.querySelector('[data-rg-close]:not(.dh-ibtn)').textContent).toBe('Finish later');
    dlg.querySelector('[data-rg-step="3"]').click();
    await flush();
    dlg.querySelector('[data-rg-out]').click();
    await flush();
    expect(document.activeElement).toBe(dlg.querySelector('[data-rg-out-yes]'));
    dlg.querySelector('[data-rg-out-no]').click();
    await flush();
    expect(dlg.querySelector('[data-rg-out-yes]')).toBeNull();
    dlg.querySelector('[data-rg-out]').click();
    await flush();
    dlg.querySelector('[data-rg-out-yes]').click();
    await flush();
    expect(post).toHaveBeenCalledWith('/api/drives/sdb/out-of-use', {}, { confirmed: true });
    expect(dlg.querySelector('.rg-out.is-out').textContent).toContain('Bay 2 out of use since');
    // Back puts it into use again and goes to the step before
    post.mockImplementation(async () => {
      guide = GUIDE;
      return { out: false, since: null, pool: 'tank' };
    });
    dlg.querySelector('.rg-nav [data-rg-in]').click();
    await flush();
    expect(post).toHaveBeenLastCalledWith('/api/drives/sdb/back-in-use', {}, { confirmed: true });
    expect(dlg.querySelector('.rg-step:not([hidden])').dataset.rgKey).toBe('size');
    // Finish later closes it
    dlg.querySelector('[data-rg-close]:not(.dh-ibtn)').click();
    expect(document.getElementById('drive-replace-guide-dialog')).toBeNull();
  });

  it('shows the plain reason when the server refuses, and the message when it has no reason', async () => {
    windowed();
    vi.spyOn(api, 'get').mockResolvedValue(GUIDE);
    const post = vi
      .spyOn(api, 'post')
      .mockRejectedValueOnce(Object.assign(new Error('refused'), { error: 'drive_out_degraded' }))
      .mockRejectedValueOnce(new Error('The pool’s tool refused.'));
    const dlg = await openReplaceGuide('sdb');
    dlg.querySelector('[data-rg-step="3"]').click();
    dlg.querySelector('[data-rg-out]').click();
    await flush();
    dlg.querySelector('[data-rg-out-yes]').click();
    await flush();
    expect(dlg.querySelector('#rg-error').hidden).toBe(false);
    expect(dlg.querySelector('#rg-error').textContent).toContain('already missing or failing');
    dlg.querySelector('[data-rg-out-yes]').click();
    await flush();
    expect(dlg.querySelector('#rg-error').textContent).toBe('The pool’s tool refused.');
    expect(post).toHaveBeenCalledTimes(2);
    // another step clears it
    dlg.querySelector('[data-rg-step="2"]').click();
    expect(dlg.querySelector('#rg-error').hidden).toBe(true);
  });
});

describe('Drive Health settings', () => {
  it('temperature limits: three kinds with Warning and Too hot, choosers for those who may', () => {
    const limits = { hdd: [50, 55], ssd: [50, 55], nvme: [70, 75] };
    const box = document.createElement('div');
    box.innerHTML = String(limitsHtml(limits, true));
    expect([...box.querySelectorAll('tbody th')].map((th) => th.textContent)).toEqual(['Hard drives', 'SSDs', 'NVMe']);
    expect([...box.querySelectorAll('thead th')].map((th) => th.textContent.trim())).toEqual([
      'Kind of drive',
      'Warning',
      'Too hot',
    ]);
    const hot = box.querySelector('[data-dh-temp="ssd"][data-dh-temp-i="1"]');
    expect([hot.getAttribute('max'), hot.getAttribute('aria-label')]).toEqual(['80', 'SSDs: Too hot']);
    expect(box.querySelector('[data-dh-temp="hdd"][data-dh-temp-i="1"]').getAttribute('max')).toBe('65');
    box.innerHTML = String(limitsHtml(limits, false));
    expect(box.querySelector('input')).toBeNull();
    expect(box.textContent).toContain('75 °C');
  });

  it('the monthly report: an example in a sheet, nothing sent', async () => {
    const get = vi
      .spyOn(api, 'get')
      .mockResolvedValue({ title: 'Kiboto monthly drive report', message: 'All drives look fine.\n\n- sda: Healthy' });
    const dlg = await openReportExample();
    expect(get).toHaveBeenCalledWith('/api/drives/report-example');
    expect(dlg.querySelector('#dh-rx-title').textContent).toBe('Kiboto monthly drive report');
    expect(dlg.querySelector('.dh-report-text').textContent).toContain('- sda: Healthy');
    expect(dlg.textContent).toContain('Nothing is sent.');
    dlg.querySelector('[data-dh-rx-close]').click();
    expect(document.getElementById('dh-report-example')).toBeNull();
    get.mockRejectedValueOnce(new Error('Forbidden'));
    const again = await openReportExample();
    expect(again.querySelector('[role="alert"]').textContent).toBe('Forbidden');
    again.dispatchEvent(new Event('cancel', { cancelable: true }));
    expect(document.getElementById('dh-report-example')).toBeNull();
  });

  it('copy to a spare: "No spare yet" with Check a new drive…, or the spare that is ready', async () => {
    expect(spareOf(null)).toBeNull();
    expect(spareOf({ auto: true })).toBeNull();
    const free = { dev: 'sdf', free: true, certificates: [] };
    const ready = {
      dev: 'sdg',
      free: true,
      model: 'IronWolf Pro 12TB',
      serial: 'ZL0ABC12',
      size_bytes: 12e12,
      certificates: [{ result: 'ready' }],
    };
    expect(spareOf({ drives: [free] })).toEqual({ free: 'sdf' });
    expect(spareOf({ drives: [{ dev: 'sda', free: false }] })).toEqual({ free: '' });
    expect(String(spareStatusHtml(spareOf({ drives: [free, ready] }), true))).toContain(
      'Spare ready: IronWolf Pro 12TB · …BC12 · 12 TB'
    );
    const none = String(spareStatusHtml({ free: '' }, true));
    expect(none).toContain('No spare yet');
    expect(none).toMatch(/title="Put a new drive in first\."[^>]*disabled/);
    expect(String(spareStatusHtml({ free: 'sdf' }, false))).not.toContain('data-spc-check');
    const host = document.createElement('div');
    document.body.append(host);
    vi.spyOn(api, 'get').mockImplementation(async (url) =>
      url.includes('spare-copy') ? { auto: false, may_change: true } : { drives: [free] }
    );
    await mountAutoSetting(host, true);
    host.querySelector('[data-spc-check]').click();
    await flush();
    const { openDriveCheck } = await import('../components/drive-burn-in.js');
    expect(openDriveCheck).toHaveBeenCalledWith('sdf');
  });
});

describe('the home', () => {
  it('says when Kiboto does not know the case’s layout, with the way to set it for those who may', () => {
    const drives = [{ dev: 'sda', kind: 'hdd', model: 'IronWolf 8TB', verdict: 'ok', capacity_bytes: 8e12 }];
    const box = document.createElement('div');
    box.innerHTML = String(baysHtml(drives, null, new Map(), { canSet: true }));
    expect(box.querySelector('.dhf-unknown').textContent).toContain('Kiboto doesn’t know this case’s layout yet.');
    expect(box.querySelector('.dhf-unknown [data-dh-open="bays"]').textContent).toBe('Set the bay order ›');
    box.innerHTML = String(baysHtml(drives, null, new Map(), {}));
    expect(box.querySelector('.dhf-unknown [data-dh-open]')).toBeNull();
    box.innerHTML = String(baysHtml([], null, new Map(), { canSet: true }));
    expect(box.querySelector('.dhf-unknown')).toBeNull();
  });

  it('an SSD is judged on the SSD limits', () => {
    const limits = { hdd: [50, 55], ssd: [60, 70], nvme: [70, 75] };
    expect(limitsOf({ dev: 'sdc', kind: 'ssd' }, limits, {})).toEqual([60, 70]);
    expect(limitsOf({ dev: 'sdc', kind: 'ssd' }, { hdd: [50, 55] }, {})).toEqual([50, 55]);
    expect(limitsOf({ dev: 'sda', kind: 'hdd' }, limits, {})).toEqual([50, 55]);
  });
});

describe('a drive taken out of use on the Overview', () => {
  it('says where it is and since when, and the pool says why; Open leads to its guide', async () => {
    const { itemText } = await import('../components/management/overview.js');
    const { ROUTES, routeFromHash } = await import('../router.js');
    const item = {
      kind: 'drive_out_of_use',
      subject: 'Bay 2 (WDC)',
      detail: '08:00',
      bay: 2,
      m2: false,
      model: 'WDC',
      dev: 'sdb',
    };
    expect(itemText(item)).toBe('Bay 2 (WDC) is out of use since 08:00. Finish the replacement in Drive Health.');
    expect(itemText({ ...item, bay: 1, m2: true, model: '' })).toMatch(/^M\.2 slot 1 is out of use since 08:00/);
    expect(itemText({ ...item, bay: null, subject: 'sdb' })).toMatch(/^sdb is out of use/);
    expect(itemText({ kind: 'pool_degraded', subject: 'tank', because: 'out_of_use' })).toMatch(
      /^Storage pool tank is degraded because a drive was taken out of use/
    );
    expect(itemText({ kind: 'pool_degraded', subject: 'tank' })).toBe(
      'Storage pool tank is degraded: your data has less protection.'
    );
    expect(typeof ROUTES['drives/out']).toBe('function');
    expect(routeFromHash('#/drives/out')).toBe('drives/out');
  });

  it('the guide without a drive opens the one the status names, in Drive Health', async () => {
    const { api } = await import('../api.js');
    const { KibotoEventBus } = await import('../event-bus.js');
    const guide = await import('../components/drive-replace-guide.js');
    const asked = [];
    const spy = vi.spyOn(api, 'get').mockImplementation(async (url) => {
      asked.push(url);
      if (url === '/api/system/status-summary') return { items: [{ kind: 'pool_degraded' }] };
      throw new Error('not here');
    });
    const opened = [];
    const off = (e) => opened.push(/** @type {CustomEvent} */ (e).detail);
    KibotoEventBus.addEventListener('modal:smart:open', off);
    expect(await guide.openReplaceGuide(null)).toBe(null); // none out of use: Drive Health alone
    expect(opened).toEqual([null]);
    KibotoEventBus.removeEventListener('modal:smart:open', off);
    spy.mockRestore();
    expect(asked).toEqual(['/api/system/status-summary']);
  });
});
