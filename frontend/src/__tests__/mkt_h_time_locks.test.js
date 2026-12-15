/**
 * mkt-h: time-locked snapshots. Settings › Storage has a Locked snapshots card (each pool's "Lock new
 * snapshots for": Off, 7, 30 or 90 days, and what its locked snapshots hold); each shared folder's
 * snapshot settings choose from the same list; a locked snapshot in Backup shows its lock and the
 * day it can be deleted from, and its Delete button is off. The server refuses every delete itself.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { api } from '../api.js';

const locks = await import('../components/snapshot-locks.js');
const { schedulesHtml, fillScheduleForm, renderSnapshotSchedules } = await import('../components/snapshot-browser.js');
const { fetchAndRenderSystemSnapshots } = await import('../components/management.js');
const { itemText } = await import('../components/management/overview.js');
const toast = await import('../toast.js');

const MW = readFileSync(resolve(__dirname, '../windows/management-window.html'), 'utf8');
const SEARCH = readFileSync(resolve(__dirname, '../components/settings-search/settings-extra.js'), 'utf8');
const UNTIL = Date.UTC(2027, 0, 12, 12) / 1000; // 12 Jan 2027
const POOL = {
  id: 'tank',
  name: 'tank',
  fs_type: 'zfs',
  days: 30,
  count: 2,
  bytes: 12 * 1024 ** 3,
  known: true,
  until: UNTIL,
};

afterEach(() => vi.restoreAllMocks());

describe('the choices', () => {
  it('Off, 7, 30 and 90 days; an older number shows as the next choice up, 90 at most', () => {
    expect(locks.LOCK_DAYS).toEqual([0, 7, 30, 90]);
    expect([undefined, 0, -1, 1, 7, 14, 30, 31, 3650].map(locks.lockChoice)).toEqual([0, 0, 0, 7, 7, 30, 30, 90, 90]);
    expect([0, 7, 30, 90].map(locks.lockWords)).toEqual(['Off', '7 days', '30 days', '90 days']);
  });

  it('says what a pool holds, or that none is locked', () => {
    expect(locks.heldText({ count: 0 })).toBe('No snapshot is locked now.');
    expect(locks.heldText(POOL)).toMatch(/^Locked: 2, holding 12(\.0)? GB, until .*2027/);
    expect(locks.heldText({ ...POOL, known: false })).toContain('once btrfs quotas are on');
  });
});

describe('the Locked snapshots card in Settings › Storage', () => {
  beforeEach(() => {
    document.body.innerHTML = '<section id="snapshot-locks-card" hidden></section>';
  });

  it('is drawn in the Storage page below the monthly check, and Find a setting finds it there', () => {
    const doc = new DOMParser().parseFromString(MW, 'text/html');
    expect(doc.getElementById('snapshot-locks-card')).toBeNull(); // not in the first-load markup
    const card = locks.lockCard(doc);
    expect(card?.closest('#mgmt-pane-storage-home')).not.toBeNull();
    expect(card?.previousElementSibling?.id).toBe('sth-snap-h');
    expect(card?.parentElement?.querySelector('#storage-scrub-card')).not.toBeNull();
    expect([card?.hidden, doc.getElementById('sth-snap-h')?.hidden]).toEqual([true, true]);
    expect(locks.lockCard(doc)).toBe(card); // once
    expect(locks.lockCard(new DOMParser().parseFromString('<p></p>', 'text/html'))).toBeNull();
    expect(SEARCH).toContain("['storage-scrub-card', 'snlk.title', 'Locked snapshots'");
  });

  it('an administrator picks a pool’s lock; a shorter one says old locks keep their date', async () => {
    const get = vi.spyOn(api, 'get').mockResolvedValue({ available: true, can_change: true, pools: [POOL] });
    const put = vi.spyOn(api, 'put').mockResolvedValue({ pool_id: 'tank', days: 7, was: 30 });
    const say = vi.spyOn(toast, 'showToast').mockImplementation(() => {});
    const card = /** @type {HTMLElement} */ (document.getElementById('snapshot-locks-card'));
    expect(await locks.renderSnapshotLocksCard()).toBe(true);
    expect(card.hidden).toBe(false);
    expect(card.textContent).toContain('administrators included');
    expect(card.textContent).toContain('root access');
    const select = /** @type {HTMLSelectElement} */ (card.querySelector('[data-lock-pool="tank"]'));
    expect([...select.options].map((o) => o.value)).toEqual(['0', '7', '30', '90']);
    expect(select.value).toBe('30');
    expect(select.closest('label')?.textContent).toContain('Lock new snapshots for');
    select.value = '7';
    select.dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(put).toHaveBeenCalledWith('/api/snapshots/locks', { pool_id: 'tank', days: 7 }));
    await vi.waitFor(() => expect(say).toHaveBeenCalledWith(expect.stringContaining('keep their date'), 'success'));
    await vi.waitFor(() => expect(get).toHaveBeenCalledTimes(2));
  });

  it('a refusal is said and the list goes back to what the server keeps', async () => {
    const get = vi.spyOn(api, 'get').mockResolvedValue({ available: true, can_change: true, pools: [POOL] });
    vi.spyOn(api, 'put').mockRejectedValue(new Error('Sign in as a person'));
    const say = vi.spyOn(toast, 'showToast').mockImplementation(() => {});
    const card = /** @type {HTMLElement} */ (document.getElementById('snapshot-locks-card'));
    await locks.renderSnapshotLocksCard();
    const select = /** @type {HTMLSelectElement} */ (card.querySelector('[data-lock-pool]'));
    select.value = '90';
    select.dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(say).toHaveBeenCalledWith(expect.stringContaining('Sign in as a person'), 'error'));
    await vi.waitFor(() => expect(get).toHaveBeenCalledTimes(2));
    expect(/** @type {HTMLSelectElement} */ (card.querySelector('[data-lock-pool]')).value).toBe('30');
  });

  it('names each of two pools; hidden for someone who may not change it and on a host’s own snapshots', async () => {
    document.body.innerHTML = '<h3 id="sth-snap-h" hidden></h3><section id="snapshot-locks-card" hidden></section>';
    const two = [POOL, { ...POOL, id: 'cold', name: 'cold', days: 0, count: 0 }];
    vi.spyOn(api, 'get').mockResolvedValue({ available: true, can_change: true, pools: two });
    const card = /** @type {HTMLElement} */ (document.getElementById('snapshot-locks-card'));
    const head = /** @type {HTMLElement} */ (document.getElementById('sth-snap-h'));
    expect(await locks.renderSnapshotLocksCard()).toBe(true);
    expect([card.hidden, head.hidden]).toEqual([false, false]);
    const selects = /** @type {NodeListOf<HTMLSelectElement>} */ (card.querySelectorAll('[data-lock-pool]'));
    expect(selects[1].closest('label')?.textContent).toContain('cold: Lock new snapshots for');
    expect(card.textContent).toContain('No snapshot is locked now.');
    vi.spyOn(api, 'get').mockResolvedValue({ available: true, can_change: false, pools: two });
    expect(await locks.renderSnapshotLocksCard()).toBe(false);
    expect([card.hidden, head.hidden]).toEqual([true, true]);
    vi.spyOn(api, 'get').mockResolvedValue({ available: false, can_change: true, pools: [POOL] });
    expect(await locks.renderSnapshotLocksCard()).toBe(false);
    vi.spyOn(api, 'get').mockRejectedValue(new Error('403'));
    expect(await locks.renderSnapshotLocksCard()).toBe(false);
    expect(card.hidden).toBe(true);
    expect(await locks.renderSnapshotLocksCard(null)).toBe(false);
  });
});

describe("a shared folder's snapshot settings", () => {
  const form = () => /** @type {HTMLFormElement} */ (document.querySelector('[data-snap-form]'));
  const lock = () => /** @type {HTMLSelectElement} */ (form().elements.namedItem('time_lock_days'));

  it('choose the lock from the same list', () => {
    const schedules = [{ share: 'photos', every: 'daily', keep: 14, immutable_days: 0, time_lock_days: 30 }];
    document.body.innerHTML = schedulesHtml(schedules, ['photos']);
    expect(lock().tagName).toBe('SELECT');
    expect([...lock().options].map((o) => o.value)).toEqual(['0', '7', '30', '90']);
    fillScheduleForm(form(), schedules);
    expect(lock().value).toBe('30');
    expect(document.body.textContent).toContain('locked 30 days');
    expect(lock().closest('label')?.getAttribute('title')).toContain('the longer one applies');
  });

  it('an older lock shows as it is, beside the list, until a choice replaces it', async () => {
    const schedules = [
      { share: 'photos', every: 'daily', keep: 14, immutable_days: 45 },
      { share: 'docs', every: 'daily', keep: 14, immutable_days: 0 },
    ];
    document.body.innerHTML = schedulesHtml(schedules, ['photos', 'docs']);
    expect(document.body.textContent).toContain('Older lock: 45 days (administrators can delete with a reason)');
    fillScheduleForm(form(), schedules);
    expect([...lock().options].map((o) => o.value)).toEqual(['', '0', '7', '30', '90']);
    expect(lock().value).toBe('');
    expect(lock().options[0].textContent).toContain('Older lock: 45 days');
    /** @type {HTMLSelectElement} */ (form().elements.namedItem('share')).value = 'docs';
    fillScheduleForm(form(), schedules);
    expect([...lock().options].map((o) => o.value)).toEqual(['0', '7', '30', '90']);
  });

  it('saving leaves an older lock out; a choice is sent', async () => {
    const schedules = [{ share: 'photos', every: 'daily', keep: 14, immutable_days: 45 }];
    const get = vi.spyOn(api, 'get').mockResolvedValue({ schedules, shares: [{ name: 'photos' }] });
    const put = vi.spyOn(api, 'put').mockResolvedValue({});
    vi.spyOn(toast, 'showToast').mockImplementation(() => {});
    const mount = document.createElement('div');
    document.body.replaceChildren(mount);
    await renderSnapshotSchedules(mount);
    const f = /** @type {HTMLFormElement} */ (mount.querySelector('[data-snap-form]'));
    f.requestSubmit();
    await vi.waitFor(() => expect(put).toHaveBeenCalledTimes(1));
    expect(put.mock.calls[0][1]).not.toHaveProperty('time_lock_days');
    expect(put.mock.calls[0][1]).not.toHaveProperty('immutable_days');
    await vi.waitFor(() => expect(get.mock.calls.length).toBeGreaterThanOrEqual(2)); // drawn again
    await new Promise((r) => setTimeout(r, 0));
    const f2 = /** @type {HTMLFormElement} */ (mount.querySelector('[data-snap-form]'));
    /** @type {HTMLSelectElement} */ (f2.elements.namedItem('time_lock_days')).value = '30';
    f2.requestSubmit();
    await vi.waitFor(() => expect(put).toHaveBeenCalledTimes(2));
    expect(put.mock.calls[1][1]).toMatchObject({ share: 'photos', time_lock_days: 30 });
  });
});

describe('a locked snapshot in Backup', () => {
  it('shows its lock and the day it can be deleted from; its Delete is off', async () => {
    const snaps = [
      { name: 'docs@auto-1', pool_id: 'tank', is_immutable: true, worm_mode: 'compliance', retention_until: UNTIL },
      { name: 'docs@auto-2', pool_id: 'tank', is_immutable: false },
      // an older (governance) lock: as before, its row is unchanged
      { name: 'docs@auto-3', pool_id: 'tank', is_immutable: true, worm_mode: 'governance', retention_until: UNTIL },
    ];
    vi.spyOn(api, 'get').mockResolvedValue({ snapshots: snaps });
    const mount = document.createElement('div');
    document.body.append(mount);
    await fetchAndRenderSystemSnapshots(mount);
    const buttons = /** @type {NodeListOf<HTMLButtonElement>} */ (mount.querySelectorAll('.btn-sys-delete-snap'));
    expect([...buttons].map((b) => b.disabled)).toEqual([true, false, false]);
    expect(mount.textContent).toMatch(/Locked: can be deleted from .*2027/);
    expect(buttons[0].title).toMatch(/can be deleted from/);
    mount.remove();
  });
});

describe('the Storage notice', () => {
  it('names what locked snapshots hold and until when', () => {
    const text = itemText({ kind: 'locked_snapshots', subject: 'tank', detail: '120 GB', until: '12 Jan 2027' });
    expect(text).toBe("Locked snapshots hold 120 GB of tank until 12 Jan 2027. They can't be deleted before then.");
  });
});
