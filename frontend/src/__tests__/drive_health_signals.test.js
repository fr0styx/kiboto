import { describe, it, expect, vi, afterEach } from 'vitest';
import { api } from '../api.js';
import { strictHtml, mountStrictness, STRICT_URL } from '../components/drive-health-strict.js';
import { errorLogHtml, entryKind } from '../components/drive-health-errlog.js';
import { trendLines, summaryCardHtml } from '../components/drive-health-summary.js';
import { counterName } from '../components/drive-health-history.js';
import { kindText, detailHtml, rejudge, _test } from '../components/drive-health.js';

afterEach(() => {
  vi.restoreAllMocks();
  _test.reset();
  document.body.innerHTML = '';
});

const flush = () => new Promise((r) => setTimeout(r, 0));

describe('Drive Health strictness setting', () => {
  it('ticks the saved choice, Home when unknown', () => {
    const div = document.createElement('div');
    div.innerHTML = strictHtml('careful');
    expect(/** @type {HTMLInputElement} */ (div.querySelector('input[value="careful"]')).checked).toBe(true);
    expect(/** @type {HTMLInputElement} */ (div.querySelector('input[value="home"]')).checked).toBe(false);
    div.innerHTML = strictHtml(undefined);
    expect(/** @type {HTMLInputElement} */ (div.querySelector('input[value="home"]')).checked).toBe(true);
    expect(div.textContent).toContain('Warns earlier');
  });

  it('stays hidden on a server without the setting', async () => {
    vi.spyOn(api, 'get').mockRejectedValue(new Error('404'));
    const host = document.createElement('div');
    host.hidden = true;
    await mountStrictness(host, () => {});
    expect(host.hidden).toBe(true);
    expect(host.innerHTML).toBe('');
    await mountStrictness(null, () => {});
  });

  it('saves a change at once and says so', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ mode: 'home' });
    const put = vi.spyOn(api, 'put').mockResolvedValue({ mode: 'careful' });
    const saved = vi.fn();
    const host = document.createElement('div');
    document.body.append(host);
    await mountStrictness(host, saved);
    expect(host.hidden).toBe(false);
    const home = /** @type {HTMLInputElement} */ (host.querySelector('input[value="home"]'));
    home.dispatchEvent(new Event('change')); // the saved choice again: nothing is sent
    const careful = /** @type {HTMLInputElement} */ (host.querySelector('input[value="careful"]'));
    careful.checked = true;
    careful.dispatchEvent(new Event('change'));
    await flush();
    expect(put).toHaveBeenCalledTimes(1);
    expect(put).toHaveBeenCalledWith(STRICT_URL, { mode: 'careful' });
    expect(saved).toHaveBeenCalledWith('careful');
  });

  it('goes back to the saved choice when the server refuses', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ mode: 'home' });
    vi.spyOn(api, 'put').mockRejectedValue(new Error('Permission denied'));
    const saved = vi.fn();
    const host = document.createElement('div');
    document.body.append(host);
    await mountStrictness(host, saved);
    const careful = /** @type {HTMLInputElement} */ (host.querySelector('input[value="careful"]'));
    careful.checked = true;
    careful.dispatchEvent(new Event('change'));
    await flush();
    expect(saved).not.toHaveBeenCalled();
    expect(/** @type {HTMLInputElement} */ (host.querySelector('input[value="home"]')).checked).toBe(true);
  });

  it('judges the drives again after a change', async () => {
    const get = vi.spyOn(api, 'get').mockResolvedValue({ drives: [] });
    await rejudge();
    expect(get).toHaveBeenCalledWith('/api/drives/health?refresh=1');
  });
});

describe('Drive Health trends and error logs', () => {
  const trend = {
    key: 'trend_pending',
    points: 10,
    text: 'Sectors waiting to be replaced grew from 0 to 24 this week',
    text_key: 'dh.tr.pending.week',
    params: { from: 0, to: 24 },
  };

  it('says each trend in one line on the drive page', () => {
    expect(trendLines([trend])).toEqual(['Getting worse: Sectors waiting to be replaced grew from 0 to 24 this week.']);
    expect(trendLines(undefined)).toEqual([]);
    const html = summaryCardHtml({ verdict: 'soon', findings: [], trends: [trend] }, null);
    expect(html).toContain('data-dh-line="trend"');
    expect(html).toContain('grew from 0 to 24 this week');
  });

  const log = {
    total: 1204,
    entries: [
      { count: 1204, sct: 2, sc: 129, status: 'Unrecovered Read Error', lba: 734003200, media: true, harmless: false },
      { count: 1203, sct: 0, sc: 2, status: 'Invalid Field in Command', lba: 0, media: false, harmless: true },
    ],
    new: [{ count: 1204 }],
  };

  it('shows the error log, harmless entries marked and new ones flagged', () => {
    const html = errorLogHtml(log);
    expect(html).toContain('1204 entries logged over its life.');
    expect(html).toContain('1 new error lately.');
    expect(html).toContain('Could not read or write data');
    expect(html).toContain('Harmless: a request the drive doesn&#039;t support');
    expect((html.match(/dh-badge/g) || []).length).toBe(1);
    expect(errorLogHtml(null)).toBe('');
    expect(errorLogHtml({ total: 0, entries: [] })).toContain('No entries.');
    expect(entryKind({ media: false, harmless: false })).toBe('A command failed');
  });

  it('puts the error log on the drive page, the strictness in Drive Health’s Settings', () => {
    const html = detailHtml({ dev: 'nvme0n1', model: 'Example NVMe' }, { drive_health: { nvme_error_log: log } }, null);
    expect(html).toContain('id="dh-errlog"');
    expect(html).not.toContain('id="dh-strict"');
  });

  it('names the new history counters and SAS drives', () => {
    expect(counterName('nonmedium_errors')).toBe('Errors outside the disk surface');
    expect(counterName('nvme_err_entries')).toBe('Entries in the error log');
    expect(counterName('reported_uncorrectable')).toBe('Errors it could not correct');
    expect(kindText({ protocol: 'scsi', rotation_rpm: 7200 })).toBe('SAS hard drive, 7200 rpm');
  });
});
