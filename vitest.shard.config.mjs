// One part of the frontend tests, for CI's side-by-side test jobs (KIBOTO_TEST_SHARD=2/3; see
// frontend/scripts/test-shards.mjs). Everything is as in vitest.config.mjs except:
// - the test files of the other parts are left out (a file the plan does not know runs in every part);
// - coverage is only collected here, into the blob report: the thresholds are checked once, on the
//   merged coverage of every part (npm run test:merge reads vitest.config.mjs unchanged).
import { configDefaults, defineConfig } from 'vitest/config';
import base from './vitest.config.mjs';
import { otherShardsFiles, parseShard } from './frontend/scripts/test-shards.mjs';

const { index, count } = parseShard(process.env.KIBOTO_TEST_SHARD);

export default defineConfig({
  ...base,
  test: {
    ...base.test,
    exclude: [...(base.test.exclude || configDefaults.exclude), ...otherShardsFiles(index, count)],
    coverage: { ...base.test.coverage, reporter: ['text-summary'], thresholds: {} },
  },
});
