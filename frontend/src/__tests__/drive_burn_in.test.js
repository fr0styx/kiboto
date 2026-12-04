// Drive Health: the full new-drive check (burn-in) and the replacement guide.
import { describe, it, expect, vi, afterEach } from 'vitest';
import { api } from '../api.js';
import {
  bodyHtml,
  certificateText,
  openDriveCheck,
  progressSaid,
  reasonSaid,
  resultSaid,
  whySaid,
} from '../components/drive-burn-in.js';
import {
  bodyHtml as guideHtml,
  openReplaceGuide,
  placeSaid,
  redundancySaid,
} from '../components/drive-replace-guide.js';
import { fullCheckLines } from '../components/drive-check.js';

const TB = 1e12;
const FREE = {
  dev: 'sdc',
  size_bytes: 4 * TB,
  free: true,
  in_use: null,
  check: null,
  last: null,
  serial: 'SER9',
  model: 'Test 4T',
  burn_in: null,
  certificates: [],
  erase: { ok: true, why: '', confirm: 'SER9', confirm_kind: 'serial' },
};
const RUN = {
  key: 'SER9',
  dev: 'sdc',
  serial: 'SER9',
  erase: true,
  steps: ['smart_before', 'test_1', 'read', 'write', 'verify', 'test_2', 'smart_after'],
  step: 2,
  step_pct: 42,
  state: 'running',
  eta_secs: 2 * 86400,
};
const CERT = {
  id: 'SER9-1',
  serial: 'SER9',
  model: 'Test 4T',
  size_bytes: 4 * TB,
  started: 1795000000,
  ended: 1795300000,
  steps: ['smart_before', 'test_1', 'read', 'test_2', 'smart_after'],
  skipped: ['read', 'test_2'],
  result: 'return',
  reasons: [{ key: 'grew_197', params: { before: 0, after: 8 } }],
  notes: [{ key: 'cable', params: { count: 3 } }],
  before: { counts: { 5: 0, 197: 0 } },
  after: { counts: { 5: 0, 197: 8 } },
};
const flush = () => new Promise((r) => setTimeout(r, 0));

afterEach(() => {
  vi.restoreAllMocks();
  document.body.innerHTML = '';
});

describe('the full new-drive check', () => {
  it('says the steps, the progress and the time left', () => {
    expect(progressSaid(RUN)).toMatch(/^Step 3 of 7: Read every part of the drive · 42 % · about 2/);
    expect(whySaid('too_hot', { temp: 58 })).toMatch(/58 °C/);
    expect(whySaid('restart')).toMatch(/restarted/);
    expect(whySaid('still_writing')).toMatch(/still busy/);
    expect(whySaid('something_new')).toMatch(/something_new/);
  });

  it('words every reason and the two results', () => {
    expect(reasonSaid(CERT.reasons[0])).toBe('Sectors waiting to be moved grew from 0 to 8.');
    expect(reasonSaid({ key: 'unreadable', params: { count: 1 } })).toBe('1 place could not be read.');
    expect(reasonSaid({ key: 'verify_errors', params: { count: 4 } })).toMatch(/^4 places did not read back/);
    expect(reasonSaid(CERT.notes[0])).toMatch(/cable or the bay/);
    expect(resultSaid({ result: 'ready' })).toMatch(/^Ready to use/);
    expect(resultSaid(CERT)).toMatch(/^Return it/);
  });

  it('writes a certificate a person can keep', () => {
    const text = certificateText(CERT);
    expect(text).toMatch(/^Kiboto new-drive check\nDrive: Test 4T, serial SER9, 4/);
    expect(text).toContain('Return it');
    expect(text).toContain('- Sectors waiting to be moved grew from 0 to 8.');
    expect(text).toContain('Counter 197: 0 before, 8 after');
    expect(text).toMatch(/Not run, as the result was already clear: Read every part of the drive/);
  });

  it('offers erasing only behind the typed serial, and says why when it is not offered', () => {
    const offered = String(bodyHtml(FREE));
    expect(offered).toContain('data-bi-act="start"');
    expect(offered).toMatch(/data-bi-act="erase" data-confirm="SER9" disabled/);
    expect(offered).toContain('This erases the drive');
    const companion = String(bodyHtml({ ...FREE, erase: { ok: false, why: 'edition' } }));
    expect(companion).not.toContain('data-bi-act="erase"');
    expect(companion).toContain('for Kiboto OS only');
    const used = String(bodyHtml({ ...FREE, free: false, in_use: 'pool', erase: { ok: false, why: 'in_use_pool' } }));
    expect(used).not.toContain('data-bi-act="start"');
  });

  it('a paused check with erasing ahead asks for the serial again', () => {
    const paused = String(bodyHtml({ ...FREE, burn_in: { ...RUN, state: 'paused', why: 'stopped' } }));
    expect(paused).toContain('data-bi-act="resume"');
    expect(paused).toContain('id="bi-confirm"');
    const later = String(bodyHtml({ ...FREE, burn_in: { ...RUN, state: 'paused', why: 'stopped', step: 5 } }));
    expect(later).not.toContain('id="bi-confirm"');
  });

  it('the erase button waits for the exact serial, then sends it', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ drives: [FREE] });
    const post = vi.spyOn(api, 'post').mockResolvedValue({ status: 'started' });
    const dlg = await openDriveCheck('sdc');
    await flush();
    const go = /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-bi-act="erase"]'));
    const input = /** @type {HTMLInputElement} */ (dlg.querySelector('#bi-confirm'));
    input.value = 'ser9';
    input.dispatchEvent(new Event('input'));
    expect(go.disabled).toBe(true);
    input.value = 'SER9';
    input.dispatchEvent(new Event('input'));
    expect(go.disabled).toBe(false);
    go.click();
    await flush();
    expect(post).toHaveBeenCalledWith('/api/drives/sdc/burn-in/erase', { confirm: 'SER9' });
  });

  it('says it is looking at the drive until the first answer, not that the drive is gone', async () => {
    /** @type {(v: any) => void} */
    let answer = () => {};
    vi.spyOn(api, 'get').mockImplementation(() => new Promise((r) => (answer = r)));
    const opening = openDriveCheck('sdc');
    const dlg = /** @type {HTMLElement} */ (document.getElementById('drive-burn-in-dialog'));
    expect(dlg.textContent).toContain('Loading…');
    expect(dlg.textContent).not.toContain('That drive is not connected now.');
    answer({ drives: [] });
    await opening;
    expect(dlg.textContent).toContain('That drive is not connected now.');
  });

  it('shows the last certificate in the Drive Health section', () => {
    const lines = fullCheckLines({ ...FREE, certificates: [CERT] });
    expect(lines.map((n) => n.textContent).join(' ')).toMatch(/Full new-drive check .*: Return it/);
    expect(fullCheckLines({ ...FREE, burn_in: RUN })[0].textContent).toBe(
      'The full new-drive check runs: step 3 of 7.'
    );
  });
});

const GUIDE = {
  dev: 'sda',
  serial: 'S-A',
  model: 'Old',
  size_bytes: 4 * TB,
  verdict: 'soon',
  system: false,
  bay: { kind: 'bay', slot: 3, label: '', mapped: true },
  platform: 'generic_linux',
  managed: true,
  pool: { id: 'tank', name: 'tank', fs: 'zfs', profile: 'raidz1', members: 3, missing: 0 },
  replaceable: true,
  redundancy: { key: 'one_left', can_lose: 1, params: { n: 1, missing: 0 } },
  spares: [{ dev: 'sde', model: 'New', serial: 'S-E', size_bytes: 4 * TB }],
  used_drives: 0,
  progress: { running: false, percent: null },
  edition: 'check',
};

describe('the replacement guide', () => {
  it('says the place and what the copies mean now', () => {
    expect(placeSaid(GUIDE.bay)).toBe('Bay 3');
    expect(placeSaid({ kind: 'm2', slot: 1 })).toBe('M.2 slot 1');
    expect(redundancySaid(GUIDE)).toMatch(/not if a second drive fails/);
    expect(redundancySaid({ redundancy: { key: 'none_left' } })).toMatch(/one more failure loses files/);
    expect(redundancySaid({ redundancy: { key: 'more_left', can_lose: 2 } })).toMatch(/lose 2 drives/);
    expect(redundancySaid({ redundancy: { key: 'no_pool' } })).toMatch(/in no pool/);
  });

  it('where Kiboto runs the pool, its own Replace a drive does the work', () => {
    const body = String(guideHtml(GUIDE));
    expect(body).toContain('should be replaced soon');
    expect(body).toContain('data-rg-replace');
    expect(body).toContain('data-rg-check="sde"');
    expect(body).toContain('still being checked');
  });

  it('beside Unraid the steps are Unraid’s, and a missing spare is said', () => {
    const body = String(
      guideHtml({ ...GUIDE, platform: 'unraid', managed: false, replaceable: false, spares: [], edition: 'host' })
    );
    expect(body).not.toContain('data-rg-replace');
    expect(body).toContain('In Unraid, open Main and stop the array.');
    expect(body).toMatch(/No empty drive at least as large/);
  });

  it('a rebuild under way shows its progress', () => {
    expect(String(guideHtml({ ...GUIDE, progress: { running: true, percent: 40 } }))).toContain('40% done');
  });

  it('opens with the pool’s replace dialog one press away', async () => {
    vi.spyOn(api, 'get').mockResolvedValue(GUIDE);
    const dlg = await openReplaceGuide('sda');
    await flush();
    expect(api.get).toHaveBeenCalledWith('/api/drives/sda/replace-guide');
    expect(dlg.querySelector('#rg-title')?.textContent).toBe('Replace this drive');
  });
});
