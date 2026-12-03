// Kiboto health signal receiver (docs/HEALTH_SIGNAL.md). A Cloudflare Worker with a D1
// database; the free plan covers it.
//
//   POST /v1/report  one anonymous report per install per week (schema 1 or 2)
//   GET  /v1/stats   totals for the last complete week, for anyone: release builds only, and no
//                    group of fewer than 5 installs
//
// Stored per report: the random install id, the ISO week and the allow-listed fields below.
// The sender's IP address and headers are never stored. Rows older than 26 weeks are deleted
// by the weekly cron trigger.

export const MAX_BODY_BYTES = 4096;
export const PUBLIC_MIN_GROUP = 5;
export const KEEP_WEEKS = 26;
const FIELDS = {
  id: /^[0-9a-f]{32}$/,
  version: /^[0-9A-Za-z.+-]{1,32}$/,
  platform: /^[a-z0-9_]{1,24}$/,
  arch: /^[A-Za-z0-9_]{1,16}$/,
  variant: /^(full|core)$/,
  drives: /^(0|1-2|3-4|5-8|9-16|17\+)$/,
};
// Sent since 2.0.7; a report from a version before has none, and is kept as "unknown"
const EDITION = /^(os|companion|other)$/;
export const FEATURES = new Set(['containers', 'backups', 'ups', 'lcd', 'leds', 'ai', 'vms', 'sso']);
// Schema 2 (Kiboto 2.1.2): what the build is, the install's age range, and the usage details (only
// when the install turned them on), each from a fixed list or a range
const CHANNEL = /^(release|main|dev)$/;
const AGE = /^(0-1w|1-4w|1-6m|6m\+)$/;
const DETAIL_ONE_OF = {
  language: ['en', 'de', 'es', 'fr', 'zh'],
  ram: ['0-4', '4-8', '8-16', '16-32', '32+'],
  cpu_cores: ['1-2', '3-4', '5-8', '9-16', '17+'],
  gpu: ['none', 'intel', 'amd', 'nvidia', 'other'],
  pools: ['0', '1', '2-3', '4+'],
  capacity: ['0-1', '1-4', '4-16', '16-64', '64+'],
  apps: ['0', '1-5', '6-15', '16-40', '41+'],
  ai: ['none', 'ollama', 'ovms', 'external'],
  users: ['1', '2-5', '6-20', '21+'],
  secure_boot: ['on', 'off', 'waiting'],
};
const DETAIL_SETS = {
  pool_fs: new Set(['zfs', 'btrfs', 'ext4', 'xfs', 'mergerfs', 'unraid', 'other']),
  shares: new Set(['smb', 'nfs', 'webdav', 'sftp', 'iscsi']),
};
const DETAIL_BOOLS = ['npu', 'encrypted', 'tpm', 'boot_copies'];
const CATALOG_ID = /^[a-z0-9][a-z0-9._-]{0,47}$/;
export const MAX_CATALOG_IDS = 60;
const DETAIL_KEYS = [...Object.keys(DETAIL_ONE_OF), ...Object.keys(DETAIL_SETS), ...DETAIL_BOOLS, 'catalog', 'from_version'];

function details(body) {
  const out = {};
  for (const [key, allowed] of Object.entries(DETAIL_ONE_OF)) {
    if (key in body) {
      if (!allowed.includes(body[key])) return { error: `bad ${key}` };
      out[key] = body[key];
    }
  }
  for (const [key, allowed] of Object.entries(DETAIL_SETS)) {
    if (key in body) {
      const v = body[key];
      if (!Array.isArray(v) || v.length > allowed.size || !v.every((x) => allowed.has(x))) return { error: `bad ${key}` };
      out[key] = [...new Set(v)].sort();
    }
  }
  for (const key of DETAIL_BOOLS) {
    if (key in body) {
      if (typeof body[key] !== 'boolean') return { error: `bad ${key}` };
      out[key] = body[key];
    }
  }
  if ('catalog' in body) {
    const ids = body.catalog;
    if (!Array.isArray(ids) || ids.length > MAX_CATALOG_IDS || !ids.every((i) => typeof i === 'string' && CATALOG_ID.test(i))) {
      return { error: 'bad catalog' };
    }
    out.catalog = [...new Set(ids)].sort();
  }
  if ('from_version' in body) {
    const v = body.from_version;
    if (typeof v !== 'string' || (v && !FIELDS.version.test(v))) return { error: 'bad from_version' };
    out.from_version = v;
  }
  return { out };
}

/** "2026-W43" for a date (ISO 8601 week, weeks start on Monday). */
export function isoWeek(date) {
  const d = new Date(Date.UTC(date.getUTCFullYear(), date.getUTCMonth(), date.getUTCDate()));
  const day = d.getUTCDay() || 7;
  d.setUTCDate(d.getUTCDate() + 4 - day);
  const yearStart = new Date(Date.UTC(d.getUTCFullYear(), 0, 1));
  const week = Math.ceil(((d - yearStart) / 86400000 + 1) / 7);
  return `${d.getUTCFullYear()}-W${String(week).padStart(2, '0')}`;
}

/** The report as a database row, or an error. Unknown fields are refused, not stored. */
export function validate(body) {
  if (!body || typeof body !== 'object' || Array.isArray(body)) return { error: 'not an object' };
  if (body.schema !== 1 && body.schema !== 2) return { error: 'unknown schema' };
  const allowed = new Set([...Object.keys(FIELDS), 'schema', 'features', 'edition']);
  if (body.schema === 2) for (const k of ['channel', 'age', ...DETAIL_KEYS]) allowed.add(k);
  for (const key of Object.keys(body)) if (!allowed.has(key)) return { error: `unknown field ${key}` };
  const row = {};
  for (const [key, pattern] of Object.entries(FIELDS)) {
    if (typeof body[key] !== 'string' || !pattern.test(body[key])) return { error: `bad ${key}` };
    row[key] = body[key];
  }
  if (body.edition !== undefined && (typeof body.edition !== 'string' || !EDITION.test(body.edition))) {
    return { error: 'bad edition' };
  }
  row.edition = body.edition ?? 'unknown';
  const features = body.features ?? [];
  if (!Array.isArray(features) || features.length > FEATURES.size || !features.every((f) => FEATURES.has(f))) {
    return { error: 'bad features' };
  }
  row.features = [...new Set(features)].sort().join(',');
  row.schema = body.schema;
  row.channel = 'unknown';
  row.age = '';
  row.details = '';
  if (body.schema === 2) {
    if (typeof body.channel !== 'string' || !CHANNEL.test(body.channel)) return { error: 'bad channel' };
    if (typeof body.age !== 'string' || !AGE.test(body.age)) return { error: 'bad age' };
    const { out, error } = details(body);
    if (error) return { error };
    row.channel = body.channel;
    row.age = body.age;
    const keys = Object.keys(out).sort();
    row.details = keys.length ? JSON.stringify(Object.fromEntries(keys.map((k) => [k, out[k]]))) : '';
  }
  return { row };
}

const json = (data, status = 200, extra = {}) =>
  new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json', ...extra } });

async function handleReport(request, env, now) {
  const length = Number(request.headers.get('Content-Length') || 0);
  if (length < 0 || length > MAX_BODY_BYTES) return json({ error: 'too large' }, 413);
  const text = await request.text();
  if (text.length > MAX_BODY_BYTES) return json({ error: 'too large' }, 413);
  let body;
  try {
    body = JSON.parse(text);
  } catch {
    return json({ error: 'not JSON' }, 400);
  }
  const { row, error } = validate(body);
  if (error) return json({ error }, 400);
  await env.DB.prepare(
    `INSERT OR REPLACE INTO reports (id, week, version, platform, arch, variant, drives, features, edition, channel, age, schema, details)
     VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`
  )
    .bind(
      row.id,
      isoWeek(now),
      row.version,
      row.platform,
      row.arch,
      row.variant,
      row.drives,
      row.features,
      row.edition,
      row.channel,
      row.age,
      row.schema,
      row.details
    )
    .run();
  return new Response(null, { status: 204 });
}

async function handleStats(env, now) {
  const lastWeek = isoWeek(new Date(now.getTime() - 7 * 86400000));
  const { results } = await env.DB.prepare(
    "SELECT version, platform, arch, variant, drives, features, edition, channel FROM reports WHERE week = ? AND channel IN ('release', 'unknown')"
  )
    .bind(lastWeek)
    .all();
  const rows = results.filter((r) => (r.channel ?? 'unknown') === 'release' || (r.channel ?? 'unknown') === 'unknown');
  const hidden = {};
  const keep = (key, counts) => {
    const kept = {};
    let gone = 0;
    for (const [k, n] of Object.entries(counts)) {
      if (n >= PUBLIC_MIN_GROUP) kept[k] = n;
      else gone += n;
    }
    if (gone) hidden[key] = gone;
    return kept;
  };
  const count = (key) => {
    const out = {};
    for (const r of rows) out[r[key]] = (out[r[key]] || 0) + 1;
    return keep(key, out);
  };
  const features = {};
  for (const r of rows) for (const f of (r.features || '').split(',').filter(Boolean)) features[f] = (features[f] || 0) + 1;
  const body = {
    week: lastWeek,
    installs: rows.length,
    version: count('version'),
    platform: count('platform'),
    arch: count('arch'),
    variant: count('variant'),
    edition: count('edition'),
    drives: count('drives'),
    features: keep('features', features),
  };
  if (Object.keys(hidden).length) body.hidden = hidden;
  return json(
    body,
    200,
    { 'Cache-Control': 'public, max-age=3600', 'Access-Control-Allow-Origin': '*' }
  );
}

export default {
  async fetch(request, env, ctx, now = new Date()) {
    const { pathname } = new URL(request.url);
    if (pathname === '/v1/report' && request.method === 'POST') return handleReport(request, env, now);
    if (pathname === '/v1/stats' && request.method === 'GET') return handleStats(env, now);
    return json({ error: 'not found' }, 404);
  },
  async scheduled(event, env, ctx, now = new Date()) {
    const oldest = isoWeek(new Date(now.getTime() - KEEP_WEEKS * 7 * 86400000));
    await env.DB.prepare('DELETE FROM reports WHERE week < ?').bind(oldest).run();
  },
};
