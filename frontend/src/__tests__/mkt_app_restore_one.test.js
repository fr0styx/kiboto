// mkt-a: Restore one app from any backup that holds it: the list, the two ways, the room, the
// sleeping drive, the one confirm for Replace, and the off-site version's apps in Backup.
import { describe, it, expect, vi, beforeEach } from 'vitest';

const calls = [];
const answers = {};
const answer = (key, body) => {
  const a = answers[key];
  if (a instanceof Error) throw a;
  return typeof a === 'function' ? a(body) : a;
};
vi.mock('../api.js', () => ({
  api: {
    get: async (url) => {
      calls.push(['GET', url]);
      const reply = await answer(`GET ${url}`);
      if (!url.includes('/check?') || !reply) return reply;
      const params = new URLSearchParams(url.split('?')[1]);
      return { source: params.get('source'), how: params.get('how'), ...reply };
    },
    post: async (url, body) => {
      calls.push(['POST', url, body]);
      return answer(`POST ${url}`, body);
    },
  },
}));
const confirmed = { yes: true, asked: [] };
const toasts = [];
vi.mock('../toast.js', () => ({
  showToast: (msg, kind) => toasts.push([msg, kind]),
  showConfirmToast: vi.fn(),
  showDangerConfirm: (title, msg, ok) => {
    confirmed.asked.push([title, msg]);
    confirmed.accept = ok;
    if (confirmed.yes) ok();
  },
}));
const bus = [];
vi.mock('../event-bus.js', () => ({ KibotoEventBus: { emit: (...a) => bus.push(a), on: () => {} } }));

const aro = await import('../components/app-restore-one.js');
const { versionAppsHtml, versionsHtml } = await import('../components/offsite-backup.js');

const tick = async (n = 6) => {
  for (let i = 0; i < n; i++) await new Promise((r) => setTimeout(r, 0));
};
const ARCHIVE = {
  id: 'archive:abk_kuma_1',
  kind: 'archive',
  when: 1797336000,
  place: { kind: 'here', name: 'pool' },
  size_bytes: 2048,
  reason: 'on-demand',
  asleep: false,
  missing: false,
};
const OFFSITE = {
  id: 'offsite:nas2:cafe1234',
  kind: 'offsite',
  when: 1797422400,
  place: { kind: 'server', name: '192.0.2.10' },
  size_bytes: null,
  repo_name: 'Other NAS',
  asleep: false,
  missing: false,
};
const sources = (over = {}) => ({
  app: 'kuma',
  folder: '/mnt/pool/appdata/kuma',
  sources: [OFFSITE, ARCHIVE],
  held_back: [],
  replace_offsite: true,
  ...over,
});
const PLAN = {
  fits: true,
  need_bytes: 4400,
  free_bytes: 10_000_000,
  size_bytes: 4000,
  copy_name: 'kuma-restored-15dec',
};
const base = '/api/backup/app-restore/kuma';

beforeEach(() => {
  calls.length = 0;
  toasts.length = 0;
  bus.length = 0;
  confirmed.yes = true;
  confirmed.asked.length = 0;
  for (const k of Object.keys(answers)) delete answers[k];
  document.body.innerHTML = '';
  answers[`GET ${base}/sources?wake=false`] = sources();
  answers[`POST ${base}`] = { status: 'started', job: 'j1', copy_name: 'kuma-restored-15dec' };
});

const checkUrl = (source, how = 'copy', wake = false) =>
  `GET ${base}/check?${new URLSearchParams({ source, how, wake: String(wake) })}`;
const dlg = () => document.getElementById('app-restore-dialog');
const pick = (name, value) => {
  const el = /** @type {HTMLInputElement} */ (dlg().querySelector(`input[name="${name}"][value="${value}"]`));
  el.checked = true;
  el.dispatchEvent(new Event('change', { bubbles: true }));
};
const submit = async () => {
  dlg()
    .querySelector('form')
    .dispatchEvent(new Event('submit', { cancelable: true }));
  await tick();
};

describe('the list', () => {
  it.each([false, true])(
    'does not switch from an unavailable version to another backup (listed: %s)',
    async (listed) => {
      const backups = listed ? [{ ...OFFSITE, missing: true }, ARCHIVE] : [ARCHIVE];
      answers[`GET ${base}/sources?wake=false`] = sources({ sources: backups });
      await aro.openAppRestoreOne('kuma', { source: OFFSITE.id });
      await tick();
      expect(dlg().textContent).toContain('selected backup version is unavailable');
      expect(dlg().querySelector('#aro-go')).toBeNull();
      expect(calls).toHaveLength(1);
    }
  );

  it('shows every backup newest first with when, where and size; the newest is picked and checked', async () => {
    answers[checkUrl(OFFSITE.id)] = PLAN;
    await aro.openAppRestoreOne('kuma');
    await tick();
    const rows = [...dlg().querySelectorAll('.aro-src')];
    expect(rows).toHaveLength(2);
    expect(rows[0].textContent).toContain('Backup server 192.0.2.10 · Other NAS · size shown once picked');
    expect(rows[1].textContent).toContain('This pool · 2 KB');
    expect(dlg().querySelector('input[value="copy"]').checked).toBe(true); // a copy is the default
    expect(dlg().textContent).toContain('The copy will be called kuma-restored-15dec.');
    expect(dlg().querySelector('#aro-go').disabled).toBe(false);
  });

  it('says when no backup holds the app, and why an off-site backup was not read', async () => {
    answers[`GET ${base}/sources?wake=false`] = sources({
      sources: [],
      held_back: [
        { repo: 'usb1', name: 'USB disk', why: 'asleep' },
        { repo: 'b2', name: 'Cloud', why: 'unreadable' },
      ],
    });
    answers[`GET ${base}/sources?wake=true`] = sources();
    answers[checkUrl(OFFSITE.id)] = PLAN;
    await aro.openAppRestoreOne('kuma');
    await tick();
    expect(dlg().textContent).toContain('No backup holds kuma yet.');
    expect(dlg().textContent).toContain('USB disk: the backup drive is asleep');
    expect(dlg().textContent).toContain('Cloud: could not be read just now');
    dlg().querySelector('#aro-wake-look').click();
    await tick();
    expect(calls).toContainEqual(['GET', `${base}/sources?wake=true`]);
    expect(dlg().querySelectorAll('.aro-src')).toHaveLength(2);
  });

  it('a backup whose file is gone cannot be picked; a source given is picked', async () => {
    answers[`GET ${base}/sources?wake=false`] = sources({ sources: [{ ...OFFSITE, missing: true }, ARCHIVE] });
    answers[checkUrl(ARCHIVE.id)] = PLAN;
    await aro.openAppRestoreOne('kuma', { source: ARCHIVE.id });
    await tick();
    const gone = dlg().querySelector(`input[value="${OFFSITE.id}"]`);
    expect(gone.disabled).toBe(true);
    expect(gone.closest('label').title).toBe('Its file is not there right now');
    expect(dlg().querySelector(`input[value="${ARCHIVE.id}"]`).checked).toBe(true);
  });

  it('says where each kind of place is', () => {
    expect(aro.placeWords({ kind: 'usb', name: 'BACKUP' })).toBe('USB disk BACKUP');
    expect(aro.placeWords({ kind: 'other_pool', name: 'fast' })).toBe('Pool fast');
    expect(aro.placeWords({ kind: 'network', name: 'office' })).toBe('Network share office');
    expect(aro.placeWords({ kind: 'cloud', name: 'b2' })).toBe('Cloud b2');
  });
});

describe('keeping the checked backup', () => {
  it.each(['copy', 'replace'])('discards a late wake check after switching sources in %s', async (how) => {
    answers[`GET ${base}/sources?wake=false`] = sources({ sources: [{ ...ARCHIVE, asleep: true }, OFFSITE] });
    let release;
    answers[checkUrl(ARCHIVE.id, how, true)] = () =>
      new Promise((resolve) => {
        release = resolve;
      });
    answers[checkUrl(OFFSITE.id, how)] = { ...PLAN, copy_name: 'chosen' };
    await aro.openAppRestoreOne('kuma', { source: ARCHIVE.id });
    if (how === 'replace') pick('aro-how', how);
    await submit();
    expect(release).toBeTypeOf('function');
    pick('aro-src', OFFSITE.id);
    await vi.waitFor(() => expect(dlg().textContent).toContain('chosen'));
    release(PLAN);
    await tick();
    expect(dlg().textContent).toContain('chosen');
    expect(confirmed.asked).toEqual([]);
    expect(calls.filter(([method]) => method === 'POST')).toEqual([]);
    await submit();
    expect(calls).toContainEqual(['POST', base, { source: OFFSITE.id, how, wake: false }]);
  });

  it('discards a delayed confirmation even after switching mode away and back', async () => {
    answers[checkUrl(ARCHIVE.id)] = PLAN;
    answers[checkUrl(ARCHIVE.id, 'replace')] = PLAN;
    await aro.openAppRestoreOne('kuma', { source: ARCHIVE.id });
    pick('aro-how', 'replace');
    await vi.waitFor(() => expect(dlg().querySelector('#aro-go').disabled).toBe(false));
    confirmed.yes = false;
    await submit();
    const accept = confirmed.accept;
    pick('aro-how', 'copy');
    pick('aro-how', 'replace');
    await vi.waitFor(() => expect(dlg().querySelector('#aro-go').disabled).toBe(false));
    accept();
    expect(calls.some(([method]) => method === 'POST')).toBe(false);
  });

  it('rejects mismatched checks and late failures from a previous selection', async () => {
    let fail;
    answers[checkUrl(OFFSITE.id)] = () =>
      new Promise((_, reject) => {
        fail = reject;
      });
    answers[checkUrl(ARCHIVE.id)] = { ...PLAN, source: OFFSITE.id };
    await aro.openAppRestoreOne('kuma');
    pick('aro-src', ARCHIVE.id);
    await tick();
    expect(dlg().querySelector('#aro-go').disabled).toBe(true);
    await submit();
    fail(new Error('stale'));
    await tick();
    expect(dlg().textContent).not.toContain('stale');
    expect(dlg().textContent).toContain('selected backup version is unavailable');
    expect(calls.some(([m]) => m === 'POST')).toBe(false);
  });

  it('does not submit after the dialog closes during a wake check', async () => {
    answers[`GET ${base}/sources?wake=false`] = sources({ sources: [{ ...ARCHIVE, asleep: true }] });
    let release;
    answers[checkUrl(ARCHIVE.id, 'copy', true)] = () =>
      new Promise((resolve) => {
        release = resolve;
      });
    await aro.openAppRestoreOne('kuma');
    await submit();
    dlg().remove();
    release(PLAN);
    await tick();
    expect(calls.some(([m]) => m === 'POST')).toBe(false);
  });
});

describe('restoring', () => {
  it('as a copy: starts the job and points to Jobs', async () => {
    answers[checkUrl(OFFSITE.id)] = PLAN;
    await aro.openAppRestoreOne('kuma');
    await tick();
    await submit();
    expect(calls).toContainEqual(['POST', base, { source: OFFSITE.id, how: 'copy', wake: false }]);
    expect(confirmed.asked).toEqual([]); // a copy touches nothing: no question
    expect(dlg().textContent).toContain('Restoring kuma. Follow it in Tasks');
    dlg().querySelector('#aro-jobs').click();
    expect(bus).toEqual([['jobs:open', {}]]);
    expect(dlg()).toBeNull();
  });

  it('replace: one plain confirm naming the app and the date', async () => {
    answers[checkUrl(ARCHIVE.id)] = PLAN;
    answers[checkUrl(ARCHIVE.id, 'replace')] = { ...PLAN, copy_name: '' };
    await aro.openAppRestoreOne('kuma', { source: ARCHIVE.id });
    await tick();
    pick('aro-how', 'replace');
    await tick();
    expect(dlg().textContent).not.toContain('The copy will be called');
    confirmed.yes = false;
    await submit();
    expect(confirmed.asked[0][0]).toBe('Replace kuma?');
    expect(confirmed.asked[0][1]).toMatch(/^kuma is stopped and goes back to the backup of .+2026/);
    expect(calls.filter(([m]) => m === 'POST')).toEqual([]);
    confirmed.yes = true;
    await submit();
    expect(calls).toContainEqual(['POST', base, { source: ARCHIVE.id, how: 'replace', wake: false }]);
  });

  it('an off-site version comes back only as a copy where the system says so', async () => {
    answers[`GET ${base}/sources?wake=false`] = sources({ replace_offsite: false });
    answers[checkUrl(OFFSITE.id)] = PLAN;
    answers[checkUrl(ARCHIVE.id)] = PLAN;
    await aro.openAppRestoreOne('kuma');
    await tick();
    const replace = dlg().querySelector('input[value="replace"]');
    expect(replace.disabled).toBe(true);
    expect(replace.closest('label').title).toContain('comes back from an off-site backup as a copy');
    pick('aro-src', ARCHIVE.id);
    await tick();
    expect(dlg().querySelector('input[value="replace"]').disabled).toBe(false);
  });

  it('no room: the numbers are said and Restore says why it is off', async () => {
    answers[checkUrl(OFFSITE.id)] = { ...PLAN, fits: false, need_bytes: 5 * 1024 ** 3, free_bytes: 1024 ** 3 };
    await aro.openAppRestoreOne('kuma');
    await tick();
    expect(dlg().querySelector('[role="alert"]').textContent).toBe(
      'Not enough room: it needs 5 GB and 1 GB is free. Make room first.'
    );
    const go = dlg().querySelector('#aro-go');
    expect(go.disabled).toBe(true);
    expect(go.title).toBe('Pick a backup that fits first');
  });

  it('a sleeping drive is woken only by Wake and restore', async () => {
    answers[`GET ${base}/sources?wake=false`] = sources({ sources: [{ ...ARCHIVE, asleep: true }] });
    answers[checkUrl(ARCHIVE.id, 'copy', true)] = PLAN;
    await aro.openAppRestoreOne('kuma');
    await tick();
    expect(calls.some(([, url]) => url.includes('/check'))).toBe(false);
    expect(dlg().textContent).toContain('The backup drive is asleep');
    const go = dlg().querySelector('#aro-go');
    expect(go.textContent).toBe('Wake and restore');
    expect(go.disabled).toBe(false);
    await submit();
    expect(calls).toContainEqual(['GET', checkUrl(ARCHIVE.id, 'copy', true).slice(4)]);
    expect(calls).toContainEqual(['POST', base, { source: ARCHIVE.id, how: 'copy', wake: true }]);
  });

  it('says why the server refused', async () => {
    answers[checkUrl(OFFSITE.id)] = Object.assign(new Error('x'), { body: { error: 'not_in_backup' } });
    answers[checkUrl(ARCHIVE.id)] = PLAN;
    await aro.openAppRestoreOne('kuma');
    await tick();
    expect(dlg().querySelector('#aro-msg').textContent).toBe('That backup does not hold kuma.');
    pick('aro-src', ARCHIVE.id);
    await tick();
    answers[`POST ${base}`] = Object.assign(new Error('x'), { body: { error: 'busy' } });
    await submit();
    expect(toasts.at(-1)).toEqual(['Not restored: kuma is being restored already.', 'error']);
    expect(aro.refusedWords({ body: { error: 'no_room', need: 2048, free: 1024 } }, 'kuma')).toBe(
      'Not enough room: it needs 2 KB and 1 KB is free. Make room first.'
    );
    expect(aro.refusedWords({ body: { error: 'asleep' } }, 'kuma')).toBe('The backup drive is asleep');
    expect(aro.refusedWords(new Error('boom'), 'kuma')).toBe('boom');
  });

  it('a list that cannot be read says so', async () => {
    answers[`GET ${base}/sources?wake=false`] = Object.assign(new Error('Not allowed'), { body: {} });
    await aro.openAppRestoreOne('kuma');
    await tick();
    expect(dlg().querySelector('[role="alert"]').textContent).toBe('Not allowed');
  });
});

describe('Backup › an off-site version', () => {
  it('shows gaps from the chosen version before offering a restore', () => {
    document.body.innerHTML = versionAppsHtml({
      apps: [{ name: 'kuma', in_version: true, volumes: ['<img>'], outside: ['/other'] }],
      database_exports: [{ name: 'wiki-db', ok: false }],
    });
    expect(document.body.textContent).toContain('Database export failed for wiki-db');
    expect(document.body.textContent).toContain('Their data may be missing. <img>');
    expect(document.body.textContent).toContain('Also uses /other');
    expect(document.querySelector('img')).toBeNull();
  });

  it('lists the apps it holds, each restorable on its own', () => {
    document.body.innerHTML = versionAppsHtml({
      apps: [
        { name: 'kuma', in_version: true },
        { name: 'old', in_version: false },
      ],
    });
    expect([...document.querySelectorAll('[data-aro]')].map((b) => b.dataset.aro)).toEqual(['kuma']);
    expect(versionAppsHtml({ found: false, apps: [] })).toContain('No matching app list');
    expect(versionAppsHtml({ apps: [] })).toContain('This version holds no apps.');
    expect(versionsHtml([{ id: 'cafe1234', full_id: 'a'.repeat(64), paths: ['/mnt'] }])).toContain(
      `data-apps="${'a'.repeat(64)}"`
    );
    expect(versionsHtml([{ id: 'cafe1234', time: '2026-12-12T03:00:00Z', paths: ['/mnt'] }])).toContain(
      'data-apps="cafe1234"'
    );
  });
});
