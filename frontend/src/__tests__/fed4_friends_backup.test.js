// fed-4: friends' backups inside the Friends' Kiboto card (friends-backup.js): the space given, its
// changes, pause, put back, disks, stop; this box's backups on friends' boxes, their terms and warnings.
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showDangerConfirm: vi.fn() }));

import { api } from '../api.js';
import { showDangerConfirm, showToast } from '../toast.js';
import {
  alertText,
  formValues,
  givenHtml,
  hoursText,
  renderBackups,
  sectionHtml,
  speedText,
  startFormHtml,
  toHtml,
  usedPct,
} from '../components/friends-backup.js';

const GB = 1024 ** 3;
const JO = 'cccccccccccccccc';
const SAM = 'dddddddddddddddd';
const ALEX = 'aaaaaaaaaaaaaaaa';
const GIVEN = {
  peer: JO,
  name: "Jo's Kiboto",
  pool: 'tank',
  folder: 'kiboto-friend-cccccccc',
  quota: 500 * GB,
  used: 312 * GB,
  window: { from: 1, to: 6 },
  mbit: 50,
  paused: false,
  snapshots: true,
  last_tidy: 1_800_000_000,
  ends_at: null,
  seeded_at: null,
  copying: '',
  locked: false,
};
const TO = {
  peer: SAM,
  name: "Sam's Kiboto",
  paths: ['/mnt/user/Family'],
  apps: false,
  last_backup: 1_800_000_000,
  last_result: 'ok',
  running: false,
  window: { from: 1, to: 6 },
  mbit: 20,
  runs_window: { from: 1, to: 6 },
  runs_mbit: 20,
  terms: { quota: 300 * GB, used: 250 * GB, window: { from: 0, to: 7 }, mbit: 50 },
  seeding: false,
  seed_folder: '',
  alerts: ['space'],
  checked_at: 1_800_000_000,
  ended_until: null,
};
const ST = {
  on: true,
  friends: [
    { id: JO, name: "Jo's Kiboto", backups_here: true },
    { id: SAM, name: "Sam's Kiboto", backups_here: false },
    { id: ALEX, name: "Alex's Kiboto", backups_here: true },
  ],
  given: [GIVEN],
  to: [TO],
  pools: [{ id: 'tank', name: 'tank', free_bytes: 3 * 1024 * GB, snapshots: true }],
  disks: [{ path: '/mnt/disks/usb1', name: 'usb1', free_bytes: GB }],
};

function mount() {
  const m = document.createElement('div');
  m.innerHTML = '<div id="friends-backup" hidden></div>';
  document.body.append(m);
  return m;
}

const settle = () => new Promise((r) => setTimeout(r, 0));
const click = (m, sel) => /** @type {HTMLElement} */ (m.querySelector(sel)).click();

describe("Friends' backups", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
    vi.mocked(api.get).mockImplementation(async (url) => {
      if (url === '/api/storage/shares') return { shares: [{ name: 'Family', mountpoint: '/mnt/user/Family' }] };
      if (url.endsWith('/snapshots'))
        return { snapshots: [{ name: 'kiboto-friend-cccccccc@friend-1', at: 1_800_000_000 }] };
      return ST;
    });
    vi.mocked(api.post).mockResolvedValue({});
    vi.mocked(api.put).mockResolvedValue({});
    vi.mocked(api.delete).mockResolvedValue({});
    vi.mocked(showDangerConfirm).mockImplementation((_t, _m, ok) => ok());
  });

  it('says hours, speeds and how full a space is in words', () => {
    expect(hoursText(null)).toBe('any time');
    expect(hoursText({ from: 1, to: 6 })).toBe('01:00 to 06:00');
    expect(speedText(0)).toBe('no speed limit');
    expect(speedText(50)).toBe('at most 50 Mbit/s');
    expect(usedPct(85, 100)).toBe(85);
    expect(usedPct(5, 0)).toBe(0);
    expect(usedPct(200, 100)).toBe(100);
    for (const k of ['no_backup', 'away', 'check_failed', 'rollback', 'space', 'ended'])
      expect(alertText(k, 'Sam', '1 Jan')).toMatch(/Sam/);
  });

  it('shows a given space with its terms, a warning when nearly full, and its buttons', () => {
    const box = document.createElement('div');
    box.innerHTML = givenHtml(GIVEN);
    expect(box.textContent).toContain("Jo's Kiboto keeps its backups here");
    expect(box.textContent).toContain('01:00 to 06:00, at most 50 Mbit/s');
    expect(box.querySelector('progress')?.getAttribute('value')).toBe('62');
    for (const sel of [
      '[data-fedbk-change]',
      '[data-fedbk-pause]',
      '[data-fedbk-putback]',
      '[data-fedbk-takein]',
      '[data-fedbk-end]',
    ])
      expect(box.querySelector(sel)).not.toBeNull();
    box.innerHTML = givenHtml({
      ...GIVEN,
      ends_at: 1_900_000_000,
      paused: true,
      locked: true,
      copying: 'out',
      used: 450 * GB,
    });
    expect(box.querySelectorAll('.fedbk-warn').length).toBe(4);
    expect(box.querySelector('[data-fedbk-copyout]')).not.toBeNull();
    expect(box.querySelector('[data-fedbk-change]')).toBeNull();
    expect(box.querySelector('progress')?.classList.contains('is-warn')).toBe(true);
  });

  it('shows a backup on a friend’s box with both terms and what needs a look in the warning colour', () => {
    const box = document.createElement('div');
    box.innerHTML = toHtml(TO);
    expect(box.textContent).toContain("Your backup on Sam's Kiboto");
    expect(box.textContent).toContain("Sam's Kiboto takes 00:00 to 07:00, at most 50 Mbit/s");
    expect(box.querySelector('.fedbk-warn')?.textContent).toMatch(/most of the space/);
    box.innerHTML = toHtml({
      ...TO,
      seeding: true,
      seed_folder: '/mnt/disks/usb1/kiboto-friend-seed-x',
      last_backup: null,
    });
    expect(box.querySelector('[data-fedbk-seeded]')).not.toBeNull();
    expect(box.textContent).toContain('/mnt/disks/usb1/kiboto-friend-seed-x');
    box.innerHTML = toHtml({ ...TO, ended_until: 1_900_000_000, alerts: ['ended'], last_result: 'failed: no route' });
    expect(box.querySelector('[data-fedbk-now]')).toBeNull();
    expect(box.querySelectorAll('.fedbk-warn').length).toBe(2);
    box.innerHTML = toHtml({ ...TO, last_backup: null, terms: {}, running: true, checked_at: null });
    expect(box.textContent).toContain('No backup yet.');
    expect(/** @type {HTMLButtonElement} */ (box.querySelector('[data-fedbk-now]')).disabled).toBe(true);
  });

  it('offers space only to boxes allowed to keep backups here and not given yet', () => {
    const box = document.createElement('div');
    box.innerHTML = sectionHtml(ST);
    expect([...box.querySelectorAll('[data-fedbk-offer]')].map((b) => b.getAttribute('data-fedbk-offer'))).toEqual([
      ALEX,
    ]);
    expect([...box.querySelectorAll('[data-fedbk-begin]')].map((b) => b.getAttribute('data-fedbk-begin'))).toEqual([
      JO,
      ALEX,
    ]);
    box.innerHTML = sectionHtml({ on: true, friends: [] });
    expect(box.textContent).toContain("No friend's box keeps its backups here.");
  });

  it('reads a form into what the server takes', () => {
    const box = document.createElement('div');
    box.innerHTML = startFormHtml(
      { id: SAM, name: 'Sam' },
      [{ name: 'Family', path: '/mnt/user/Family' }],
      ST.disks,
      TO
    );
    const v = formValues(box);
    expect(v.paths).toEqual(['/mnt/user/Family']);
    expect(v.window).toEqual({ from: 1, to: 6 });
    expect(v.mbit).toBe(20);
    expect(box.querySelector('[data-fedbk-field="seed"]')).toBeNull(); // a running backup has its first copy
  });

  it('stays hidden while Friends’ Kiboto is off or the server cannot be asked', async () => {
    const m = mount();
    vi.mocked(api.get).mockResolvedValueOnce({ on: false });
    await renderBackups(m);
    expect(/** @type {HTMLElement} */ (m.querySelector('#friends-backup')).hidden).toBe(true);
    vi.mocked(api.get).mockRejectedValueOnce(new Error('no'));
    expect(await renderBackups(m)).toBeNull();
    expect(await renderBackups(document.createElement('div'))).toBeNull();
  });

  it('gives a friend space with the form', async () => {
    const m = mount();
    await renderBackups(m);
    click(m, `[data-fedbk-offer="${ALEX}"]`);
    const form = /** @type {HTMLElement} */ (m.querySelector(`[data-fedbk-giveform="${ALEX}"]`));
    /** @type {HTMLInputElement} */ (form.querySelector('[data-fedbk-field="gb"]')).value = '200';
    /** @type {HTMLInputElement} */ (form.querySelector('[data-fedbk-field="mbit"]')).value = '30';
    click(form, '[data-fedbk-give]');
    await settle();
    expect(api.put).toHaveBeenCalledWith(`/api/federation/backups/given/${ALEX}`, {
      gb: 200,
      pool: 'tank',
      window: { from: 1, to: 6 },
      mbit: 30,
      untidy_ok: false,
    });
  });

  it('changes, pauses, puts back, takes in a disk and stops a given space', async () => {
    const m = mount();
    await renderBackups(m);
    click(m, `[data-fedbk-change="${JO}"]`);
    expect(m.querySelector(`[data-fedbk-giveform="${JO}"] [data-fedbk-field="pool"]`)).toBeNull();
    click(m, `[data-fedbk-giveform="${JO}"] [data-fedbk-give]`);
    await settle();
    expect(api.put).toHaveBeenCalledWith(`/api/federation/backups/given/${JO}`, expect.objectContaining({ gb: 500 }));
    await renderBackups(m);
    click(m, `[data-fedbk-pause="${JO}"]`);
    await settle();
    expect(api.post).toHaveBeenCalledWith(`/api/federation/backups/given/${JO}/pause`, { on: true });
    await renderBackups(m);
    click(m, `[data-fedbk-putback="${JO}"]`);
    await settle();
    click(m, '[data-fedbk-snapgo]');
    await settle();
    expect(api.post).toHaveBeenCalledWith(`/api/federation/backups/given/${JO}/put-back`, {
      snapshot: 'kiboto-friend-cccccccc@friend-1',
    });
    await renderBackups(m);
    click(m, `[data-fedbk-takein="${JO}"]`);
    click(m, '[data-fedbk-diskgo]');
    await settle();
    expect(api.post).toHaveBeenCalledWith(`/api/federation/backups/given/${JO}/take-in`, { path: '/mnt/disks/usb1' });
    expect(showToast).toHaveBeenCalledWith('The copy started: see Jobs.', 'success');
    await renderBackups(m);
    click(m, `[data-fedbk-end="${JO}"]`);
    await settle();
    expect(api.delete).toHaveBeenCalledWith(`/api/federation/backups/given/${JO}`);
  });

  it('copies out and deletes a kept backup', async () => {
    vi.mocked(api.get).mockImplementation(async () => ({
      ...ST,
      given: [{ ...GIVEN, ends_at: 1_900_000_000 }],
      disks: [],
    }));
    const m = mount();
    await renderBackups(m);
    click(m, `[data-fedbk-copyout="${JO}"]`);
    expect(m.textContent).toContain('Plug in a USB disk first');
    click(m, `[data-fedbk-delete="${JO}"]`);
    await settle();
    expect(api.post).toHaveBeenCalledWith(`/api/federation/backups/given/${JO}/delete`, {});
  });

  it('starts, runs, tidies and stops a backup on a friend’s box', async () => {
    const m = mount();
    const fail = vi.fn();
    await renderBackups(m, fail);
    click(m, `[data-fedbk-begin="${ALEX}"]`);
    await settle();
    await settle();
    const form = /** @type {HTMLElement} */ (m.querySelector(`[data-fedbk-startform="${ALEX}"]`));
    /** @type {HTMLInputElement} */ (form.querySelector('[data-fedbk-path]')).checked = true;
    /** @type {HTMLSelectElement} */ (form.querySelector('[data-fedbk-field="seed"]')).value = '/mnt/disks/usb1';
    click(form, '[data-fedbk-start]');
    await settle();
    expect(api.put).toHaveBeenCalledWith(`/api/federation/backups/to/${ALEX}`, {
      paths: ['/mnt/user/Family'],
      apps: false,
      window: { from: 1, to: 6 },
      mbit: 0,
      seed_disk: '/mnt/disks/usb1',
    });
    await renderBackups(m, fail);
    click(m, `[data-fedbk-now="${SAM}"]`);
    await settle();
    expect(api.post).toHaveBeenCalledWith(`/api/federation/backups/to/${SAM}/now`, {});
    await renderBackups(m, fail);
    vi.mocked(api.post).mockRejectedValueOnce(new Error('The next tidy here is from 2026-12-30.'));
    click(m, `[data-fedbk-tidy="${SAM}"]`);
    await settle();
    expect(fail).toHaveBeenCalled();
    click(m, `[data-fedbk-edit="${SAM}"]`);
    await settle();
    await settle();
    expect(m.querySelector(`[data-fedbk-startform="${SAM}"]`)).not.toBeNull();
    click(m, `[data-fedbk-stop="${SAM}"]`);
    await settle();
    expect(api.delete).toHaveBeenCalledWith(`/api/federation/backups/to/${SAM}`);
  });

  it('says the first copy was taken in', async () => {
    vi.mocked(api.get).mockImplementation(async () => ({ ...ST, to: [{ ...TO, seeding: true }] }));
    const m = mount();
    await renderBackups(m);
    click(m, `[data-fedbk-seeded="${SAM}"]`);
    await settle();
    expect(api.post).toHaveBeenCalledWith(`/api/federation/backups/to/${SAM}/seeded`, {});
  });
});
