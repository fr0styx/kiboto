// The frontend tests in CI run in parts side by side (CI speed-up, 7 Dec 2026), balanced by each test
// file's recorded time, not by file count: a few files take far longer than the rest.
//
// frontend/test-timings.json holds the seconds each test file took (environment, import, setup and
// tests). The longest file goes onto the lightest part first (greedy LPT); a file with no recorded time
// counts as the median recorded time. vitest.shard.config.mjs leaves out the files of the other parts
// (it never lists what to run), so a test file this planner does not know runs in every part: nothing
// is ever left untested by a stale plan.
//
//   node frontend/scripts/test-shards.mjs 2 3      prints the files of part 2 of 3
//   npm run test:timings                           runs every test and writes the timings again
import { readdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join, relative, sep } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

export const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..', '..');
export const TIMINGS = join(ROOT, 'frontend', 'test-timings.json');
export const TEST_DIR = join(ROOT, 'frontend', 'src');
// vitest's own default include (**/*.{test,spec}.?(c|m)[jt]s?(x)) as one regular expression
export const TEST_FILE = /\.(test|spec)\.[cm]?[jt]sx?$/;

const posix = (p) => p.split(sep).join('/');

/** Every test file under frontend/src, as repository-relative paths with forward slashes, sorted. */
export function listTestFiles(dir = TEST_DIR, root = ROOT) {
  const out = [];
  const walk = (d) => {
    for (const ent of readdirSync(d, { withFileTypes: true })) {
      const p = join(d, ent.name);
      if (ent.isDirectory()) {
        if (ent.name !== 'node_modules') walk(p);
      } else if (TEST_FILE.test(ent.name)) {
        out.push(posix(relative(root, p)));
      }
    }
  };
  walk(dir);
  return out.sort();
}

/** The recorded seconds per file ({} when the file is missing or unreadable). */
export function readTimings(path = TIMINGS) {
  try {
    const data = JSON.parse(readFileSync(path, 'utf8'));
    return data && typeof data === 'object' ? data : {};
  } catch {
    return {};
  }
}

/** "2/3" → {index: 2, count: 3}; throws on anything else, so a typo never runs a wrong part. */
export function parseShard(text) {
  const m = /^(\d+)\/(\d+)$/.exec(String(text || '').trim());
  const index = m ? Number(m[1]) : 0;
  const count = m ? Number(m[2]) : 0;
  if (!m || count < 1 || index < 1 || index > count) {
    throw new Error(`KIBOTO_TEST_SHARD must look like 2/3 (part/parts), got ${JSON.stringify(text)}`);
  }
  return { index, count };
}

/**
 * Splits the files into `count` parts of about equal recorded time.
 * @param {string[]} files
 * @param {Record<string, number>} timings seconds per file
 * @param {number} count
 * @returns {{files: string[], seconds: number}[]}
 */
export function planShards(files, timings, count) {
  const known = files.map((f) => timings[f]).filter((s) => typeof s === 'number' && s > 0);
  known.sort((a, b) => a - b);
  const fallback = known.length ? known[Math.floor(known.length / 2)] : 1;
  const weight = (f) => (typeof timings[f] === 'number' && timings[f] > 0 ? timings[f] : fallback);
  const order = [...new Set(files)].sort((a, b) => weight(b) - weight(a) || (a < b ? -1 : a > b ? 1 : 0));
  const shards = Array.from({ length: count }, () => ({ files: [], seconds: 0 }));
  for (const f of order) {
    let light = shards[0];
    for (const s of shards) if (s.seconds < light.seconds) light = s;
    light.files.push(f);
    light.seconds += weight(f);
  }
  for (const s of shards) s.files.sort();
  return shards;
}

/** The files of the other parts: what part `index` of `count` leaves out. */
export function otherShardsFiles(index, count, files = listTestFiles(), timings = readTimings()) {
  return planShards(files, timings, count)
    .filter((_, i) => i !== index - 1)
    .flatMap((s) => s.files);
}

/**
 * Seconds per test file from vitest's finished test modules (environment, prepare, import, setup and
 * the tests themselves: what the file costs a worker), rounded to hundredths, sorted by name.
 */
export function timingsFromModules(testModules, root = ROOT) {
  const out = {};
  for (const mod of testModules) {
    const d = mod.diagnostic();
    const ms =
      (d.environmentSetupDuration || 0) +
      (d.prepareDuration || 0) +
      (d.collectDuration || 0) +
      (d.setupDuration || 0) +
      (d.duration || 0);
    out[posix(relative(root, mod.moduleId))] = Math.round(ms / 10) / 100;
  }
  return Object.fromEntries(Object.entries(out).sort(([a], [b]) => (a < b ? -1 : 1)));
}

/** A vitest reporter that writes frontend/test-timings.json after a full run (npm run test:timings). */
export class TimingsReporter {
  onTestRunEnd(testModules, unhandledErrors, reason) {
    if (reason !== 'passed') {
      console.error(`test-timings: the run ended "${reason}"; ${TIMINGS} is left as it was`);
      return;
    }
    writeFileSync(TIMINGS, JSON.stringify(timingsFromModules(testModules), null, 2) + '\n');
    console.log(`test-timings: wrote ${testModules.length} files to ${posix(relative(ROOT, TIMINGS))}`);
  }
}
export default TimingsReporter;

if (import.meta.url === pathToFileURL(process.argv[1] || '').href) {
  const { index, count } = parseShard(`${process.argv[2]}/${process.argv[3]}`);
  const shards = planShards(listTestFiles(), readTimings(), count);
  process.stdout.write(shards[index - 1].files.join('\n') + '\n');
  console.error(
    `part ${index} of ${count}: ${shards[index - 1].files.length} files, ~${Math.round(shards[index - 1].seconds)} s recorded`
  );
}
