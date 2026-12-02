import { describe, expect, it } from 'vitest';
import worker, { isoWeek, validate } from '../../../tools/health-signal-worker/src/index.js';

const GOOD = {
  schema: 1,
  id: 'a'.repeat(32),
  version: '1.10.3',
  platform: 'unraid',
  arch: 'x86_64',
  variant: 'full',
  drives: '5-8',
  features: ['ups', 'containers'],
};

const V2 = {
  schema: 2,
  id: 'f'.repeat(32),
  version: '2.1.2',
  channel: 'release',
  platform: 'generic_linux',
  arch: 'x86_64',
  variant: 'full',
  edition: 'os',
  age: '1-4w',
  drives: '3-4',
};

function fakeDb() {
  const rows = new Map();
  return {
    rows,
    prepare(sql) {
      return {
        bind(...args) {
          return {
            async run() {
              if (sql.startsWith('INSERT')) {
                const [
                  id,
                  week,
                  version,
                  platform,
                  arch,
                  variant,
                  drives,
                  features,
                  edition,
                  channel,
                  age,
                  schema,
                  details,
                ] = args;
                rows.set(`${id}|${week}`, {
                  id,
                  week,
                  version,
                  platform,
                  arch,
                  variant,
                  drives,
                  features,
                  edition,
                  channel,
                  age,
                  schema,
                  details,
                });
              } else if (sql.startsWith('DELETE')) {
                for (const [k, r] of rows) if (r.week < args[0]) rows.delete(k);
              }
            },
            async all() {
              return { results: [...rows.values()].filter((r) => r.week === args[0]) };
            },
          };
        },
      };
    },
  };
}

const post = (body, extra = {}) =>
  new Request('https://h.example/v1/report', {
    method: 'POST',
    body: typeof body === 'string' ? body : JSON.stringify(body),
    ...extra,
  });

describe('health signal receiver', () => {
  it('numbers ISO weeks', () => {
    expect(isoWeek(new Date(Date.UTC(2026, 9, 26)))).toBe('2026-W44');
    expect(isoWeek(new Date(Date.UTC(2021, 0, 3)))).toBe('2020-W53');
  });

  it('accepts only the allow-listed fields', () => {
    expect(validate(GOOD).row.features).toBe('containers,ups');
    expect(validate({ ...GOOD, hostname: 'nas' }).error).toBe('unknown field hostname');
    expect(validate({ ...GOOD, id: 'not-hex' }).error).toBe('bad id');
    expect(validate({ ...GOOD, features: ['keylogger'] }).error).toBe('bad features');
    expect(validate({ ...GOOD, schema: 3 }).error).toBe('unknown schema');
    expect(validate({ ...GOOD, schema: 2 }).error).toBe('bad channel');
    expect(validate([1]).error).toBe('not an object');
  });

  it('takes the edition, and a report from a version that does not send one', () => {
    expect(validate(GOOD).row.edition).toBe('unknown');
    for (const edition of ['os', 'companion', 'other'])
      expect(validate({ ...GOOD, edition }).row.edition).toBe(edition);
    expect(validate({ ...GOOD, edition: 'windows' }).error).toBe('bad edition');
    expect(validate({ ...GOOD, edition: 7 }).error).toBe('bad edition');
  });

  it('stores one row per install per week and reports last week, without small groups or main builds', async () => {
    const env = { DB: fakeDb() };
    const monday = new Date(Date.UTC(2026, 9, 19));
    expect((await worker.fetch(post(GOOD), env, {}, monday)).status).toBe(204);
    expect((await worker.fetch(post(GOOD), env, {}, monday)).status).toBe(204); // same week: replaced
    for (const c of 'bcdef') await worker.fetch(post({ ...GOOD, id: c.repeat(32), edition: 'os' }), env, {}, monday);
    await worker.fetch(post({ ...GOOD, id: '1'.repeat(32), platform: 'truenas' }), env, {}, monday);
    await worker.fetch(post({ ...V2, id: '2'.repeat(32), channel: 'main' }), env, {}, monday);
    expect(env.DB.rows.size).toBe(8);
    const res = await worker.fetch(new Request('https://h.example/v1/stats'), env, {}, new Date(Date.UTC(2026, 9, 27)));
    const stats = await res.json();
    expect(stats.installs).toBe(7); // the main build is not counted
    expect(stats.platform).toEqual({ unraid: 6 });
    expect(stats.edition).toEqual({ os: 5 });
    expect(stats.hidden).toEqual({ platform: 1, edition: 2 });
    expect(stats.features).toEqual({ containers: 7, ups: 7 });
  });

  it('takes schema 2 with the usage details, each from its fixed list', () => {
    const { row, error } = validate({ ...V2, language: 'de', catalog: ['jellyfin'], tpm: true, shares: ['smb'] });
    expect(error).toBeUndefined();
    expect(row.channel).toBe('release');
    expect(JSON.parse(row.details)).toEqual({ catalog: ['jellyfin'], language: 'de', shares: ['smb'], tpm: true });
    expect(validate({ ...V2, ram: '64' }).error).toBe('bad ram');
    expect(validate({ ...V2, catalog: ['../x'] }).error).toBe('bad catalog');
    expect(validate({ ...V2, tpm: 'yes' }).error).toBe('bad tpm');
    expect(validate({ ...V2, hostname: 'nas' }).error).toBe('unknown field hostname');
    expect(validate({ ...V2, age: '2y' }).error).toBe('bad age');
  });

  it('refuses junk, oversized bodies and other paths', async () => {
    const env = { DB: fakeDb() };
    expect((await worker.fetch(post('{nope'), env)).status).toBe(400);
    expect((await worker.fetch(post({ ...GOOD, id: 'x' }), env)).status).toBe(400);
    expect((await worker.fetch(post('x'.repeat(5000)), env)).status).toBe(413);
    expect((await worker.fetch(new Request('https://h.example/'), env)).status).toBe(404);
  });

  it('forgets reports older than 26 weeks', async () => {
    const env = { DB: fakeDb() };
    await worker.fetch(post(GOOD), env, {}, new Date(Date.UTC(2026, 0, 5)));
    await worker.fetch(post({ ...GOOD, id: 'c'.repeat(32) }), env, {}, new Date(Date.UTC(2026, 9, 19)));
    await worker.scheduled({}, env, {}, new Date(Date.UTC(2026, 9, 26)));
    expect([...env.DB.rows.values()].map((r) => r.id)).toEqual(['c'.repeat(32)]);
  });
});
