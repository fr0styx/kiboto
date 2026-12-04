import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), put: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));

import { api } from '../api.js';
import { showToast } from '../toast.js';
import { activityBody, formValue, openShareActivity, whyNot } from '../components/share-activity.js';

const COVERAGE = {
  smb: { ok: false, code: 'unraid', reason: 'x' },
  webdav: { ok: true, code: '', reason: '' },
  sftp: { ok: false, code: 'sftp', reason: '' },
  nfs: { ok: false, code: 'nfs', reason: '' },
};
const INFO = {
  name: 'Docs',
  private: false,
  on: false,
  reads: false,
  ignore: [],
  people: ['ann', 'robot'],
  coverage: COVERAGE,
  retention_days: 90,
};

describe('share activity (Activity, part B)', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    vi.clearAllMocks();
  });

  it('says per protocol whether it is recorded here, and why not', () => {
    const body = activityBody('Docs', INFO);
    const lines = [...body.querySelectorAll('.share-activity-cover li')].map((li) => li.textContent);
    expect(lines[0]).toContain('SMB: Unraid');
    expect(lines[1]).toBe('WebDAV: recorded');
    expect(lines[2]).toContain('SFTP: ');
    expect(lines[3]).toContain('NFS does not say which person');
    expect(lines[4]).toContain('always recorded');
    expect(whyNot('host', '')).toContain('runs beside');
    expect(whyNot('other', 'the server said so')).toBe('the server said so');
    expect(whyNot('other')).toBe('');
  });

  it('keeps reads and the people left out until it is on, with the speed note', () => {
    const body = activityBody('Docs', INFO);
    const form = body.querySelector('form');
    const on = form.querySelector('input[name="on"]');
    const reads = form.querySelector('input[name="reads"]');
    const people = [...form.querySelectorAll('input[name="ignore"]')];
    expect(on.checked).toBe(false);
    expect(reads.disabled).toBe(true);
    expect(people.map((p) => p.value)).toEqual(['ann', 'robot']);
    expect(people.every((p) => p.disabled)).toBe(true);
    expect(body.textContent).toContain('costs some speed');
    expect(body.textContent).toContain('kept 90 days');
    on.checked = true;
    on.dispatchEvent(new Event('change'));
    expect(reads.disabled).toBe(false);
    reads.checked = true;
    people[1].checked = true;
    expect(formValue(form)).toEqual({ on: true, reads: true, ignore: ['robot'] });
    on.checked = false;
    expect(formValue(form)).toEqual({ on: false, reads: false, ignore: [] });
  });

  it('says beside the switch that connected computers are recorded only after they reconnect', () => {
    const form = activityBody('Docs', INFO).querySelector('form');
    const later = form.querySelector('[data-note="reconnect"]');
    expect(later.previousElementSibling.querySelector('input[name="on"]')).not.toBeNull();
    expect(later.textContent).toContain('only after they connect again');
    expect(later.textContent).toContain('15 minutes');
  });

  it('says why SMB is not recorded when Samba is too old, unknown or its file unreadable', () => {
    expect(whyNot('samba_old', '')).toContain('older than Samba 4.14');
    expect(whyNot('samba_unknown', '')).toContain('could not tell which version');
    expect(whyNot('unreadable', '')).toContain("can't read the file");
    expect(whyNot('no_log_folder', '')).toContain('is missing');
    const body = activityBody('Docs', {
      ...INFO,
      coverage: { ...COVERAGE, smb: { ok: false, code: 'unreadable', reason: 'x' } },
    });
    expect(body.querySelector('li[data-protocol="smb"]').textContent).toContain('SMB: Kiboto can');
  });

  it('never offers recording for a private folder', () => {
    const body = activityBody('homes', { ...INFO, private: true });
    expect(body.querySelector('form')).toBeNull();
    expect(body.querySelector('input[name="on"]').disabled).toBe(true);
    expect(body.textContent).toContain('Private folders are never recorded.');
  });

  it('shows who is left out already, and no list when there is nobody', () => {
    const body = activityBody('Docs', { ...INFO, on: true, ignore: ['Robot'] });
    const left = [...body.querySelectorAll('input[name="ignore"]:checked')].map((p) => p.value);
    expect(left).toEqual(['robot']);
    expect(activityBody('Docs', { ...INFO, people: [] }).querySelector('fieldset')).toBeNull();
  });

  it('loads, saves and says what it did', async () => {
    api.get.mockResolvedValue(INFO);
    api.put.mockResolvedValue({ ...INFO, on: true });
    const host = await openShareActivity('My Docs');
    expect(api.get).toHaveBeenCalledWith('/api/storage/shares/My%20Docs/activity');
    expect(host.querySelector('#share-activity-title').textContent).toBe('Activity: My Docs');
    const form = host.querySelector('form');
    form.querySelector('input[name="on"]').checked = true;
    form.dispatchEvent(new Event('submit', { cancelable: true }));
    await vi.waitFor(() => expect(showToast).toHaveBeenCalled());
    expect(api.put).toHaveBeenCalledWith('/api/storage/shares/My%20Docs/activity', {
      on: true,
      reads: false,
      ignore: [],
    });
    expect(showToast.mock.calls[0][0]).toContain('recorded from now on');
    expect(showToast.mock.calls[0][0]).toContain('from their next connection');
    expect(host.querySelector('input[name="on"]').checked).toBe(true);

    api.put.mockResolvedValue({ ...INFO, on: false });
    host.querySelector('form').dispatchEvent(new Event('submit', { cancelable: true }));
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledTimes(2));
    expect(showToast.mock.calls[1][0]).toContain('not recorded any more');

    api.put.mockRejectedValue(new Error('Private folders are never recorded.'));
    host.querySelector('form').dispatchEvent(new Event('submit', { cancelable: true }));
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledTimes(3));
    expect(showToast.mock.calls[2]).toEqual(['Private folders are never recorded.', 'error']);
  });

  it('says why it could not load, and closes with focus back where it was', async () => {
    const opener = document.createElement('button');
    document.body.appendChild(opener);
    opener.focus();
    api.get.mockRejectedValue(new Error('Permission denied'));
    const host = await openShareActivity('Docs');
    expect(host.querySelector('.smart-modal-body').textContent).toBe('Permission denied');
    host.querySelector('[data-close]').click();
    expect(host.style.display).toBe('none');
    expect(document.activeElement).toBe(opener);
    api.get.mockResolvedValue(INFO);
    await openShareActivity('Docs'); // the same dialog again
    expect(document.querySelectorAll('#share-activity').length).toBe(1);
    host.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(host.style.display).toBe('none');
    await openShareActivity('Docs');
    host.click(); // outside the window
    expect(host.style.display).toBe('none');
  });
});
