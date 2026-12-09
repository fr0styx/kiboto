// CI runs the frontend tests in parts side by side (frontend/scripts/test-shards.mjs): every test file
// runs in exactly one part, and the parts take about the same time by the committed timings.
import { describe, it, expect, vi, afterEach } from 'vitest';
import {
  listTestFiles,
  readTimings,
  parseShard,
  planShards,
  otherShardsFiles,
  timingsFromModules,
  TimingsReporter,
  ROOT,
  TIMINGS,
} from '../../scripts/test-shards.mjs';

const CI_PARTS = 3; // .github/workflows/ci.yml, job frontend-tests

describe('frontend test parts', () => {
  const files = listTestFiles();
  const timings = readTimings();

  it('finds every test file, this one included', () => {
    expect(files.length).toBeGreaterThan(300);
    expect(files).toContain('frontend/src/__tests__/ci_test_shards.test.js');
    expect(new Set(files).size).toBe(files.length);
  });

  it('puts every test file in exactly one part', () => {
    for (const count of [1, 2, CI_PARTS, 4]) {
      const seen = planShards(files, timings, count).flatMap((s) => s.files);
      expect(seen.length).toBe(files.length);
      expect([...seen].sort()).toEqual(files);
    }
  });

  it("leaves out exactly the other parts' files", () => {
    const plan = planShards(files, timings, CI_PARTS);
    for (let i = 1; i <= CI_PARTS; i++) {
      const others = otherShardsFiles(i, CI_PARTS, files, timings);
      expect(others.filter((f) => plan[i - 1].files.includes(f))).toEqual([]);
      expect(others.length + plan[i - 1].files.length).toBe(files.length);
    }
  });

  it('keeps the parts within 25% of each other by the committed timings', () => {
    const recorded = files.filter((f) => typeof timings[f] === 'number');
    expect(recorded.length / files.length).toBeGreaterThan(0.9); // refresh: npm run test:timings
    const seconds = planShards(files, timings, CI_PARTS).map((s) => s.seconds);
    expect(Math.max(...seconds) / Math.min(...seconds)).toBeLessThanOrEqual(1.25);
  });
});

describe('planShards', () => {
  it('puts the longest file on the lightest part first', () => {
    const t = { a: 10, b: 6, c: 5, d: 4, e: 1 };
    const plan = planShards(Object.keys(t), t, 2);
    expect(plan).toEqual([
      { files: ['a', 'd'], seconds: 14 },
      { files: ['b', 'c', 'e'], seconds: 12 },
    ]);
  });

  it('counts a file without a recorded time as the median, and is the same every time', () => {
    const t = { a: 1, b: 3, c: 9 };
    const plan = planShards(['new', 'c', 'b', 'a', 'a'], t, 2);
    expect(plan.map((s) => s.seconds)).toEqual([9, 7]);
    expect(plan[1].files).toEqual(['a', 'b', 'new']);
    expect(planShards(['a', 'b', 'c', 'new'], t, 2)).toEqual(plan);
    expect(planShards(['x', 'y'], {}, 2).map((s) => s.seconds)).toEqual([1, 1]);
  });
});

describe('parseShard', () => {
  it('reads part/parts and refuses anything else', () => {
    expect(parseShard('2/3')).toEqual({ index: 2, count: 3 });
    expect(parseShard(' 1/1 ')).toEqual({ index: 1, count: 1 });
    for (const bad of [undefined, '', '0/3', '4/3', '1/0', '2', 'a/b', '1-3']) {
      expect(() => parseShard(bad)).toThrow(/KIBOTO_TEST_SHARD/);
    }
  });
});

describe('timings', () => {
  afterEach(() => vi.restoreAllMocks());

  it('adds up what each file cost a worker, rounded, by repository path', () => {
    const mod = (name, d) => ({ moduleId: `${ROOT}/frontend/src/__tests__/${name}`, diagnostic: () => d });
    const out = timingsFromModules([
      mod('b.test.js', {
        environmentSetupDuration: 100,
        prepareDuration: 5,
        collectDuration: 400,
        setupDuration: 20,
        duration: 1234,
      }),
      mod('a.test.js', { duration: 4 }),
    ]);
    expect(out).toEqual({ 'frontend/src/__tests__/a.test.js': 0, 'frontend/src/__tests__/b.test.js': 1.76 });
    expect(Object.keys(out)).toEqual(['frontend/src/__tests__/a.test.js', 'frontend/src/__tests__/b.test.js']);
  });

  it('leaves the committed timings alone after a run that did not pass', () => {
    const err = vi.spyOn(console, 'error').mockImplementation(() => {});
    new TimingsReporter().onTestRunEnd([], [], 'failed');
    expect(err).toHaveBeenCalledWith(expect.stringContaining('left as it was'));
  });

  it('reads no timings from a missing file', () => {
    expect(readTimings(`${TIMINGS}.missing`)).toEqual({});
  });
});

describe('vitest.shard.config.mjs', () => {
  afterEach(() => vi.unstubAllEnvs());

  it('runs one part and checks the coverage floors only on the merged whole', async () => {
    vi.stubEnv('KIBOTO_TEST_SHARD', `2/${CI_PARTS}`);
    const { default: shard } = await import('../../../vitest.shard.config.mjs');
    const { default: base } = await import('../../../vitest.config.mjs');
    const plan = planShards(listTestFiles(), readTimings(), CI_PARTS);
    expect(shard.test.exclude).toEqual(expect.arrayContaining([...plan[0].files, ...plan[2].files]));
    expect(shard.test.exclude).not.toContain(plan[1].files[0]);
    expect(shard.test.exclude).toContain('**/node_modules/**');
    expect(shard.test.coverage.thresholds).toEqual({});
    expect(shard.test.coverage.include).toEqual(base.test.coverage.include);
    expect(shard.test.coverage.exclude).toEqual(base.test.coverage.exclude);
    // the floors themselves stay where npm run test:coverage and the merge read them
    expect(Object.keys(base.test.coverage.thresholds).sort()).toEqual(['branches', 'functions', 'lines', 'statements']);
  });
});
