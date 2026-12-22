// fed-7: a friend's folder kept in step here (friends-sync.js), inside each friend's folder of the Shared
// folders with friends section: setting it up, the dry run with files kept twice, start, run, stop, and why
// it stopped or waits.
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
}));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showDangerConfirm: vi.fn() }));

import { api } from '../api.js';
import { showDangerConfirm, showToast } from '../toast.js';
import { renderFolders } from '../components/friends-folders.js';
import {
  drawSync,
  formHtml,
  formValues,
  goneHtml,
  placeText,
  resultHtml,
  stoppedText,
  syncHtml,
  syncLine,
  waitText,
} from '../components/friends-sync.js';

const SAM = 'dddddddddddddddd';
const FOLDER = {
  id: 'b2b2b2b2b2b2b2b2',
  peer: SAM,
  name: 'Holiday',
  box: "Sam's Kiboto",
  level: 'write',
  remote: 'Holiday-Sam_s_Kiboto',
  away_since: null,
  people: 1,
  everyone: false,
};
const KEPT = { path: 'report.odt', copy: "report (Sam's Kiboto, 2026-12-20).odt" };
const SYNC = {
  share: FOLDER.id,
  name: 'Holiday',
  box: "Sam's Kiboto",
  target: 'Photos',
  sub: "Holiday (Sam's Kiboto)",
  direction: 'two-way',
  every_hours: 6,
  max_delete: 25,
  limit_mb_s: 0,
  state: 'previewed',
  stopped: '',
  waits: '',
  running: false,
  can_two_way: false,
  last_run: 0,
  last_result: '',
  last: null,
  preview: { at: 1_800_000_000, ok: true, first_run: true, to_local: 3, to_remote: 1, conflicts: 1, kept_both: [KEPT] },
};
const STATUS = {
  on: true,
  friends: [{ id: SAM, name: "Sam's Kiboto", sharing: false }],
  shareable: [{ name: 'Photos' }, { name: 'Music' }],
  shares: [],
  incoming: [FOLDER],
  syncs: [SYNC],
};

function mount() {
  document.body.innerHTML = '<div id="m"><div class="nsv-col-box" id="friends-folders" hidden></div></div>';
  return /** @type {HTMLElement} */ (document.getElementById('m'));
}

let status = STATUS;
beforeEach(() => {
  vi.clearAllMocks();
  status = STATUS;
  api.get.mockImplementation(async () => status);
  for (const fn of [api.post, api.put, api.patch, api.delete]) fn.mockResolvedValue({});
});

describe('the words', () => {
  it('says where, how often, why it stopped or waits', () => {
    expect(placeText(SYNC)).toBe("Photos › Holiday (Sam's Kiboto)");
    expect(placeText({ target: 'Photos', sub: '' })).toBe('Photos');
    expect(syncLine(SYNC)).toBe("Kept in step both ways with Photos › Holiday (Sam's Kiboto) · Every 6 hours");
    expect(syncLine({ ...SYNC, direction: 'pull', every_hours: 24 })).toContain('Copied one way into');
    expect(syncLine({ ...SYNC, every_hours: 168 })).toContain('Once a week');
    expect(syncLine({ ...SYNC, every_hours: 1 })).toContain('Every hour');
    expect(stoppedText({ ...SYNC, stopped: 'read_only' })).toContain('only to read');
    expect(stoppedText({ ...SYNC, stopped: 'unpaired' })).toContain('was unpaired');
    expect(stoppedText({ ...SYNC, stopped: 'blocked' })).toContain('was blocked');
    expect(stoppedText({ ...SYNC, stopped: 'unshared' })).toContain('no longer shares');
    expect(stoppedText({ ...SYNC, stopped: 'moved' })).toContain('was moved, replaced or made a link');
    expect(waitText({ ...SYNC, waits: 'off' })).toContain('is off');
    expect(waitText({ ...SYNC, waits: 'away' })).toContain("until Sam's Kiboto answers");
    expect(waitText(SYNC)).toBe('');
  });

  it('shows the dry run: counts, the files kept twice under the box’s name, and why it stops', () => {
    const out = String(resultHtml(SYNC.preview, SYNC));
    expect(out).toContain('3 files to copy here');
    expect(out).toContain('1 file to send to Sam&#039;s Kiboto');
    expect(out).toContain('report.odt changed on both boxes: both are kept');
    expect(out).toContain('report (Sam&#039;s Kiboto, 2026-12-20).odt');
    expect(out).toContain('same name and size');
    const many = { ok: false, too_many_deletes: true, delete_local: 9, delete_remote: 2, conflicts: 8, kept_both: [] };
    const bad = String(resultHtml(many, SYNC));
    expect(bad).toContain('More than 25% of the files');
    expect(bad).toContain('9 files to delete here');
    expect(bad).toContain('Recycle Bin');
    expect(bad).toContain('and 8 more files');
    expect(String(resultHtml({ ok: true, kept_both: [] }, SYNC))).toContain('both are the same');
    expect(String(resultHtml({ ok: false, error: 'no answer' }, SYNC))).toContain('It did not work: no answer');
  });
});

describe('the part of a friend’s folder', () => {
  it('offers to keep it in step when it isn’t', () => {
    const out = String(syncHtml(FOLDER, undefined));
    expect(out).toContain('Keep it in step here…');
    expect(out).toContain(`data-fedsync-panel="${FOLDER.id}"`);
  });

  it('after the dry run: its result and Start; before: only the dry run', () => {
    const shown = String(syncHtml(FOLDER, SYNC));
    expect(shown).toContain('Start keeping it in step');
    expect(shown).toContain('Run the dry run again');
    expect(shown).toContain('changed on both boxes');
    const fresh = String(syncHtml(FOLDER, { ...SYNC, state: 'new', preview: null }));
    expect(fresh).toContain('Nothing runs before you start it.');
    expect(fresh).not.toContain('Start keeping');
    const bad = String(syncHtml(FOLDER, { ...SYNC, state: 'new', preview: { ok: false, error: 'x' } }));
    expect(bad).toContain('It did not work: x');
  });

  it('once started: Run now, the last run, waits and can-be-two-way', () => {
    const on = { ...SYNC, state: 'active', last_run: 1_800_000_000, last_result: 'ok', last: { kept_both: [KEPT] } };
    const out = String(syncHtml(FOLDER, { ...on, waits: 'away', running: true, can_two_way: true }));
    expect(out).toContain('Run now');
    expect(out).toContain('done. 1 file was kept twice.');
    expect(out).toContain('the copy here stays usable');
    expect(out).toContain('Running now; follow it in Jobs.');
    expect(out).toContain('both ways');
    expect(out).toContain('goes to the shared folder’s Recycle Bin.');
    expect(String(syncHtml(FOLDER, { ...on, last_result: 'stopped' }))).toContain(': stopped.');
    expect(String(syncHtml(FOLDER, { ...on, last_result: 'no answer' }))).toContain('fedbk-warn');
    expect(String(syncHtml(FOLDER, { ...on, last_run: 0 }))).not.toContain('Last run');
  });

  it('stopped: says why, and offers set up again or remove', () => {
    const out = String(syncHtml(FOLDER, { ...SYNC, state: 'stopped', stopped: 'read_only' }));
    expect(out).toContain('only to read');
    expect(out).toContain('Set it up again…');
    expect(out).toContain('data-fedsync-stop');
    const gone = String(goneHtml({ ...SYNC, stopped: 'blocked' }));
    expect(gone).toContain('Holiday from Sam&#039;s Kiboto');
    expect(gone).toContain('was blocked');
  });

  it('the form: shared folders here, a folder named after the friend’s, the warning on who sees it', () => {
    document.body.innerHTML = `<div id="f">${formHtml(FOLDER, undefined, STATUS.shareable)}</div>`;
    const el = /** @type {HTMLElement} */ (document.getElementById('f'));
    expect(el.innerHTML).toContain('report (Sam');
    expect(el.innerHTML).toContain('Everyone who can open the folder here');
    expect(el.innerHTML).toContain('Recycle Bin');
    expect(formValues(el)).toEqual({
      target: 'Photos',
      sub: "Holiday (Sam's Kiboto)",
      every_hours: 6,
      max_delete: 25,
      limit_mb_s: 0,
    });
    const pull = formHtml({ ...FOLDER, level: 'read' }, { ...SYNC, target: 'Music', limit_mb_s: 5 }, STATUS.shareable);
    document.body.innerHTML = `<div id="f">${pull}</div>`;
    expect(document.body.innerHTML).toContain('what is deleted there is deleted here too');
    expect(formValues(/** @type {HTMLElement} */ (document.getElementById('f')))).toMatchObject({
      target: 'Music',
      limit_mb_s: 5,
    });
    expect(formValues(document.createElement('div'))).toEqual({
      target: '',
      sub: '',
      every_hours: 6,
      max_delete: 25,
      limit_mb_s: 0,
    });
  });
});

describe('in the Friends’ Kiboto card', () => {
  it('draws it inside the friend’s folder, and a stopped one whose folder is gone', async () => {
    status = { ...STATUS, syncs: [SYNC, { ...SYNC, share: 'eeeeeeeeeeeeeeee', name: 'Old', stopped: 'unshared' }] };
    const m = mount();
    await renderFolders(m);
    const inside = m.querySelector(`[data-fedfold-in="${FOLDER.id}"] .fedsync-box`);
    expect(inside?.textContent).toContain('Kept in step here');
    expect(m.querySelector('[data-fedsync-gone="eeeeeeeeeeeeeeee"]')?.textContent).toContain('Old from');
  });

  it('puts Keep it in step here beside Who can open it when it is not kept in step', async () => {
    status = { ...STATUS, syncs: [] };
    const m = mount();
    await renderFolders(m);
    const acts = m.querySelector(`[data-fedfold-in="${FOLDER.id}"] > .ddns-actions`);
    expect(acts?.querySelector('[data-fedfold-who]')).not.toBe(null);
    expect(acts?.querySelector('[data-fedsync-setup]')).not.toBe(null);
  });

  it('draws nothing of it when no friend shares a folder', async () => {
    status = { ...STATUS, incoming: [], syncs: [] };
    const m = mount();
    await renderFolders(m);
    expect(m.querySelector('[data-fedsync-setup]')).toBe(null);
  });

  it('sets it up and runs the dry run, then starts, runs and stops it', async () => {
    status = { ...STATUS, syncs: [] };
    const m = mount();
    await renderFolders(m);
    /** @type {HTMLElement} */ (m.querySelector('[data-fedsync-setup]')).click();
    const panel = /** @type {HTMLElement} */ (m.querySelector(`[data-fedsync-panel="${FOLDER.id}"]`));
    expect(panel.hidden).toBe(false);
    /** @type {HTMLElement} */ (panel.querySelector('[data-fedsync-cancel]')).click();
    expect(panel.hidden).toBe(true);
    /** @type {HTMLElement} */ (m.querySelector('[data-fedsync-setup]')).click();
    /** @type {HTMLElement} */ (panel.querySelector('[data-fedsync-save]')).click();
    await vi.waitFor(() =>
      expect(api.post).toHaveBeenCalledWith(`/api/federation/folders/in/${FOLDER.id}/sync/preview`, {})
    );
    expect(api.put.mock.calls[0][0]).toBe(`/api/federation/folders/in/${FOLDER.id}/sync`);
    expect(api.put.mock.calls[0][1].sub).toBe("Holiday (Sam's Kiboto)");
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Dry run done. Check it, then start.', 'success'));

    status = STATUS;
    await renderFolders(m);
    /** @type {HTMLElement} */ (m.querySelector('[data-fedsync-start]')).click();
    await vi.waitFor(() =>
      expect(api.post).toHaveBeenCalledWith(`/api/federation/folders/in/${FOLDER.id}/sync/start`, {})
    );
    /** @type {HTMLElement} */ (m.querySelector('[data-fedsync-dry]')).click();

    status = { ...STATUS, syncs: [{ ...SYNC, state: 'active' }] };
    await renderFolders(m);
    /** @type {HTMLElement} */ (m.querySelector('[data-fedsync-run]')).click();
    await vi.waitFor(() =>
      expect(api.post).toHaveBeenCalledWith(`/api/federation/folders/in/${FOLDER.id}/sync/run`, {})
    );
    /** @type {HTMLElement} */ (m.querySelector('[data-fedsync-stop]')).click();
    expect(showDangerConfirm.mock.calls[0][1]).toContain('no longer kept in step with Photos');
    showDangerConfirm.mock.calls[0][2]();
    await vi.waitFor(() => expect(api.delete).toHaveBeenCalledWith(`/api/federation/folders/in/${FOLDER.id}/sync`));
  });

  it('shows what failed and draws the section again', async () => {
    document.body.innerHTML = `<div id="b"><div data-fedfold-in="${FOLDER.id}"></div></div>`;
    const box = /** @type {HTMLElement} */ (document.getElementById('b'));
    const fail = vi.fn();
    const again = vi.fn(async () => {});
    drawSync(box, STATUS, again, fail);
    api.post.mockRejectedValueOnce(new Error('sync_preview'));
    /** @type {HTMLElement} */ (box.querySelector('[data-fedsync-start]')).click();
    await vi.waitFor(() => expect(fail).toHaveBeenCalled());
    await vi.waitFor(() => expect(again).toHaveBeenCalled());
    // a button for a folder no longer listed does nothing
    box.innerHTML = '<button data-fedsync-setup="zzzz"></button>';
    drawSync(box, { ...STATUS, incoming: [], syncs: [] }, again, fail);
    /** @type {HTMLElement} */ (box.querySelector('[data-fedsync-setup]')).click();
    expect(box.querySelector('[data-fedsync-panel]')).toBe(null);
  });
});
