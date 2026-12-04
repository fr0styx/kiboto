// Drive Health: "Copy to the spare now" (ADR 0018): the offer, the dialog, the copy that runs or
// ended, the setting, and the same copy in the replacement guide and Storage's replace dialog.
import { describe, it, expect, vi, afterEach } from 'vitest';
import { api } from '../api.js';
import { triggerLocateDisk } from '../components/chassis-visualizer.js';

vi.mock('../components/chassis-visualizer.js', () => ({ triggerLocateDisk: vi.fn() }));
import {
  autoHtml,
  dialogHtml,
  mountAutoSetting,
  mountSpare,
  offerHtml,
  openSpareDialog,
  reasonSaid,
} from '../components/drive-health-spare.js';
import { durationSaid, spareSaid, statusSaid, whyNotSaid } from '../components/drive-spare-words.js';
import { bodyHtml as guideHtml, openReplaceGuide } from '../components/drive-replace-guide.js';
import { bodyHtml as replaceHtml } from '../components/drive-replace.js';

const G8 = 8e9;
const CHECKED = {
  kind: 'free',
  dev: 'sdd',
  serial: 'CHK4',
  model: 'New 8T',
  size_bytes: 2 * G8,
  checked: true,
  checked_at: 1796256000,
  bay: { kind: 'bay', slot: 6, label: '', mapped: true },
};
const UNCHECKED = { ...CHECKED, dev: 'sdc', serial: 'NEW3', checked: false, checked_at: null, bay: null };
const OFFER = {
  dev: 'sda',
  serial: 'OLD1',
  model: 'Tired 8T',
  size_bytes: G8,
  bay: { kind: 'bay', slot: 3, label: '', mapped: true },
  verdict: 'soon',
  score: 25,
  reason: { summary: '24 sectors are waiting to be moved', summary_key: '', summary_params: {} },
  offered: true,
  why_not: '',
  pool: { id: 'tank', name: 'tank', fs: 'zfs' },
  redundancy: { key: 'one_left', can_lose: 1, params: { n: 1, missing: 0 } },
  spares: [CHECKED, UNCHECKED],
  estimate_secs: 5 * 3600,
  progress: { running: false, percent: null },
  copy: null,
  auto: false,
};
const COPY = {
  pool: 'tank',
  pool_name: 'tank',
  failing: 'OLD1',
  spare: 'CHK4',
  state: 'running',
  failing_bay: OFFER.bay,
};
const flush = () => new Promise((r) => setTimeout(r, 0));

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
  document.body.innerHTML = '';
});

describe('the offer on the drive page', () => {
  it('shows the button beside the reason and the spare', () => {
    const out = String(offerHtml(OFFER));
    expect(out).toContain('Copy to the spare now');
    expect(out).toContain('24 sectors are waiting to be moved');
    expect(out).toMatch(/The spare in bay 6 passed its check on/);
  });

  it("prefers the score's first reason, a trend, when Drive Health found one", () => {
    const health = { score_reasons: [{ text: 'Sectors waiting to be moved grew from 0 to 24 this week' }] };
    expect(reasonSaid(OFFER, health)).toBe('Sectors waiting to be moved grew from 0 to 24 this week');
    expect(reasonSaid(OFFER, null)).toBe('24 sectors are waiting to be moved');
  });

  it('says why not, only where it helps', () => {
    expect(String(offerHtml({ ...OFFER, offered: false, why_not: 'no_spare' }))).toMatch(/Put in an empty drive/);
    for (const [why, said] of [
      ['busy_scrub', /Pool tank is being checked/],
      ['busy_balance', /Pool tank is being rebalanced/],
      ['busy_rebuild', /A drive of pool tank is being rebuilt/],
      ['hot', /too hot/],
      ['needs_key', /Pool tank asks for its recovery key at every start/],
      ['busy_key', /A new recovery key for pool tank waits/],
      ['incomplete', /Pool tank is missing a drive/],
      ['gone', /no longer reads/],
      ['read_only', /Pool tank is locked or read-only/],
      ['locked', /Pool tank is locked or read-only/],
      ['no_copy', /Pool tank keeps no second copy/],
    ])
      expect(whyNotSaid({ ...OFFER, why_not: why })).toMatch(said);
    expect(String(offerHtml({ ...OFFER, offered: false, why_not: 'healthy' }))).toBe('');
    expect(whyNotSaid({ ...OFFER, why_not: 'unmanaged' })).toBe('');
  });

  it('names an unchecked spare as such, by serial when its bay is unknown', () => {
    expect(spareSaid(UNCHECKED)).toBe('The empty drive NEW3 has not been checked yet.');
    expect(spareSaid({ ...UNCHECKED, bay: CHECKED.bay })).toBe('The empty drive in bay 6 has not been checked yet.');
    expect(spareSaid({ ...CHECKED, bay: null })).toMatch(/^The spare CHK4 passed its check on/);
    expect(spareSaid(null)).toBe('');
  });

  it('says the time in plain words', () => {
    expect(durationSaid(5 * 3600)).toBe('about 5 hours');
    expect(durationSaid(60)).toBe('about 1 minute');
    expect(durationSaid(3 * 86400)).toBe('about 3 days');
  });

  it('follows a copy that runs, then says which bay to empty', () => {
    const running = {
      ...OFFER,
      offered: false,
      why_not: 'busy_rebuild',
      copy: COPY,
      progress: { running: true, percent: 41.7 },
    };
    expect(statusSaid(running)).toMatch(/^Copying to the spare CHK4: 41% done\. Keep the server on/);
    expect(statusSaid({ ...running, progress: { running: true, percent: null } })).toMatch(
      /^Copying to the spare CHK4\./
    );
    expect(statusSaid({ ...running, serial: 'CHK4' })).toMatch(/being filled with the data of drive OLD1/);
    expect(String(offerHtml(running))).not.toContain('data-spc-open');
    const done = { ...running, copy: { ...COPY, state: 'done' } };
    expect(statusSaid(done)).toBe('The data of this drive is on the spare CHK4. Take this drive out of bay 3.');
    expect(statusSaid({ ...done, copy: { ...COPY, state: 'done', failing_bay: null } })).toMatch(
      /Take this drive out\.$/
    );
    expect(statusSaid({ ...done, serial: 'CHK4' })).toMatch(/joined pool tank in the place of drive OLD1/);
    expect(statusSaid({ ...done, copy: { ...COPY, state: 'done', kind: 'hot_spare' } })).toMatch(/hot spare CHK4/);
    expect(statusSaid({ ...done, copy: { ...COPY, state: 'stopped' } })).toMatch(/stopped before it finished/);
    expect(statusSaid({ ...done, serial: 'CHK4', copy: { ...COPY, state: 'stopped' } })).toBe('');
    expect(statusSaid(OFFER)).toBe('');
  });

  it('mounts into its slot, stays hidden for a healthy drive and follows a running copy', async () => {
    const host = document.createElement('div');
    document.body.append(host);
    expect(await mountSpare(null, 'sda')).toBeNull();
    vi.spyOn(api, 'get').mockResolvedValue({ ...OFFER, offered: false, why_not: 'healthy' });
    await mountSpare(host, 'sdb');
    expect(host.hidden).toBe(true);
    vi.spyOn(api, 'get').mockResolvedValue(OFFER);
    await mountSpare(host, 'sda');
    expect(api.get).toHaveBeenCalledWith('/api/drives/sda/copy-to-spare');
    expect(host.hidden).toBe(false);
    /** @type {HTMLElement} */ (host.querySelector('[data-spc-open]')).click();
    expect(document.getElementById('drive-spare-dialog')).not.toBeNull();
    vi.useFakeTimers();
    const get = vi.spyOn(api, 'get').mockResolvedValue({ ...OFFER, offered: false, copy: COPY });
    await mountSpare(host, 'sda');
    get.mockClear();
    await vi.advanceTimersByTimeAsync(15000);
    expect(get).toHaveBeenCalledTimes(1);
  });
});

describe('the dialog', () => {
  it('shows the pool, both drives with a light for each bay, the time and keep the server on', () => {
    const out = String(dialogHtml(OFFER, CHECKED));
    expect(out).toContain('tank');
    expect(out).toMatch(/keeps every file if this drive fails/);
    expect(out).toContain('The failing drive');
    expect(out).toContain('data-spc-locate="sda"');
    expect(out).toContain('data-spc-locate="sdd"');
    expect(out).toContain('about 5 hours');
    expect(out).toMatch(/Keep the server on until it has finished/);
    expect(out).toMatch(/backup is up to date/);
    expect(out).not.toMatch(/data-spc-go[^>]*disabled/);
    expect(String(dialogHtml({ ...OFFER, spares: [CHECKED] }, CHECKED))).not.toContain('spc-spare');
  });

  it('warns about an unchecked spare and waits for "Use it anyway"', () => {
    const out = String(dialogHtml(OFFER, UNCHECKED));
    expect(out).toMatch(/has not passed the full new-drive check/);
    expect(out).toMatch(/data-spc-go[^>]*disabled/);
    expect(String(dialogHtml(OFFER, UNCHECKED, true))).not.toMatch(/data-spc-go[^>]*disabled/);
  });

  it('starts the copy with both serials; an unchecked spare only after the warning was confirmed', async () => {
    const post = vi.spyOn(api, 'post').mockResolvedValue({ started: true });
    const done = vi.fn();
    const dlg = openSpareDialog(OFFER, done);
    const second = /** @type {HTMLInputElement} */ (dlg.querySelector('input[value="NEW3"]'));
    second.checked = true;
    second.dispatchEvent(new Event('change', { bubbles: true }));
    expect(/** @type {HTMLButtonElement} */ (dlg.querySelector('[data-spc-go]')).disabled).toBe(true);
    const anyway = /** @type {HTMLInputElement} */ (dlg.querySelector('[data-spc-anyway]'));
    anyway.checked = true;
    anyway.dispatchEvent(new Event('change', { bubbles: true }));
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-spc-go]')).click();
    await flush();
    expect(post).toHaveBeenCalledWith('/api/drives/copy-to-spare', {
      pool_id: 'tank',
      failing: 'OLD1',
      spare: 'NEW3',
      unchecked: true,
    });
    expect(done).toHaveBeenCalled();
    expect(document.getElementById('drive-spare-dialog')).toBeNull();
  });

  it('stays open with the reason when the server refuses, and when the confirmation is cancelled', async () => {
    const err = Object.assign(new Error('Something was written on the spare'), { error: 'spare_not_empty' });
    vi.spyOn(api, 'post').mockRejectedValueOnce(err).mockRejectedValueOnce({ error: 'cancelled' });
    const dlg = openSpareDialog(OFFER);
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-spc-go]')).click();
    await flush();
    expect(dlg.querySelector('[role="alert"]')?.textContent).toContain('Something was written');
    const go = /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-spc-go]'));
    go.click();
    await flush();
    expect(go.disabled).toBe(false);
    expect(document.getElementById('drive-spare-dialog')).not.toBeNull();
  });

  it('lights a bay, closes on Close and on Escape', async () => {
    let dlg = openSpareDialog(OFFER);
    /** @type {HTMLElement} */ (dlg.querySelector('[data-spc-locate="sdd"]')).click();
    await flush();
    expect(triggerLocateDisk).toHaveBeenCalledWith('sdd', expect.anything());
    /** @type {HTMLElement} */ (dlg.querySelector('[data-spc-close]')).click();
    expect(document.getElementById('drive-spare-dialog')).toBeNull();
    dlg = openSpareDialog(OFFER);
    dlg.dispatchEvent(new Event('cancel', { cancelable: true }));
    expect(document.getElementById('drive-spare-dialog')).toBeNull();
  });
});

describe('the setting', () => {
  it('is a switch for administrators and a line for everyone else', () => {
    expect(String(autoHtml({ auto: false, may_change: true }))).not.toMatch(/<input[^>]*(disabled|checked)/);
    const other = String(autoHtml({ auto: true, may_change: false }));
    expect(other).toMatch(/<input[^>]*checked/);
    expect(other).toMatch(/<input[^>]*disabled/);
    expect(other).toMatch(/Only an administrator/);
  });

  it('turns on through the server (which asks to confirm) and goes back when cancelled or refused', async () => {
    const host = document.createElement('div');
    document.body.append(host);
    vi.spyOn(api, 'get').mockResolvedValue({ auto: false, may_change: true });
    const put = vi
      .spyOn(api, 'put')
      .mockRejectedValueOnce({ error: 'cancelled' })
      .mockResolvedValueOnce({ auto: true })
      .mockRejectedValueOnce(new Error('nope'));
    await mountAutoSetting(host);
    const box = /** @type {HTMLInputElement} */ (host.querySelector('[data-spc-auto]'));
    box.checked = true;
    box.dispatchEvent(new Event('change'));
    await flush();
    expect(put).toHaveBeenCalledWith('/api/drives/spare-copy/settings', { auto: true });
    expect(box.checked).toBe(false);
    box.checked = true;
    box.dispatchEvent(new Event('change'));
    await flush();
    expect(box.checked).toBe(true);
    box.checked = false;
    box.dispatchEvent(new Event('change'));
    await flush();
    expect(box.checked).toBe(true);
  });

  it('stays hidden on a server without it', async () => {
    const host = document.createElement('div');
    await mountAutoSetting(null);
    vi.spyOn(api, 'get').mockRejectedValue(new Error('404'));
    await mountAutoSetting(host);
    expect(host.hidden).toBe(true);
  });
});

describe('the same copy elsewhere', () => {
  const GUIDE = {
    dev: 'sda',
    serial: 'OLD1',
    model: 'Tired 8T',
    size_bytes: G8,
    verdict: 'soon',
    bay: OFFER.bay,
    pool: { id: 'tank', name: 'tank' },
    replaceable: true,
    managed: true,
    redundancy: OFFER.redundancy,
    spares: [],
    used_drives: 0,
    progress: { running: false, percent: null },
  };

  it('the replacement guide offers it first and then follows it', () => {
    expect(String(guideHtml({ ...GUIDE, copy_offer: OFFER }))).toContain('data-rg-copy');
    expect(String(guideHtml({ ...GUIDE, copy_offer: { ...OFFER, offered: false } }))).not.toContain('data-rg-copy');
    const copy = { ...COPY, state: 'done' };
    expect(String(guideHtml({ ...GUIDE, copy_offer: { ...OFFER, offered: false, copy } }))).toMatch(
      /Take this drive out of bay 3/
    );
  });

  it("the guide's button opens the copy dialog", async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ ...GUIDE, copy_offer: OFFER });
    const dlg = await openReplaceGuide('sda');
    await flush();
    /** @type {HTMLElement} */ (dlg.querySelector('[data-rg-copy]')).click();
    await flush();
    await flush();
    expect(document.getElementById('drive-spare-dialog')).not.toBeNull();
  });

  it("Storage's replace dialog names both drives while it runs", () => {
    const plan = {
      can: true,
      progress: { running: true, percent: 12 },
      spare_copy: { failing: 'OLD1', spare: 'CHK4' },
    };
    const out = String(replaceHtml(plan));
    expect(out).toMatch(/The failing drive OLD1 is being copied onto the spare CHK4/);
    expect(out).toMatch(/12% done/);
    expect(String(replaceHtml({ ...plan, spare_copy: null }))).not.toMatch(/being copied onto the spare/);
  });
});
