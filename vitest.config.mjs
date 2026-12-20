import { defineConfig } from 'vitest/config';
import { mgmtSectionsPlugin } from './frontend/scripts/mgmt-sections-build.mjs';
import { settingsIndexPlugin } from './frontend/scripts/settings-index-build.mjs';
import { localePartsPlugin } from './frontend/scripts/build-en-boot.mjs';

// Date fixtures expect UTC. Set it before Vitest starts the vmThreads workers so the
// same timestamps show the same day and time on every developer machine and in CI.
process.env.TZ = 'UTC';

export default defineConfig({
  plugins: [mgmtSectionsPlugin({ iconize: false }), settingsIndexPlugin(), localePartsPlugin()],
  test: {
    environment: 'jsdom',
    globals: true,
    pool: 'vmThreads',
    // A vmThreads worker is recycled once its memory passes this. Vitest's default is the machine's memory
    // divided among the workers, and in a container Node sees the host's (58 GB on the NAS): the point lay
    // far above the worker's 2.1 GB heap limit, so a worker died first ("Worker exited unexpectedly",
    // no test failed) on a different file each time.
    vmMemoryLimit: '1536MB',
    setupFiles: ['./frontend/src/__tests__/setup.js'],
    // A limit against hangs, not a speed check. Tests that parse the whole Settings markup or draw
    // the full time-zone list ran past vitest's 5 s default on a busy machine (gate beside other
    // jobs, CI under load) and failed at random while they pass alone in under a second.
    testTimeout: 20000,
    hookTimeout: 20000,
    coverage: {
      provider: 'v8',
      reporter: ['text', 'json', 'html', 'lcov'],
      include: ['frontend/src/**/*.js'],
      // locale data is loaded by tests but isn't code: counting it inflated the numbers (NARC-4)
      exclude: ['frontend/src/__tests__/**', 'frontend/src/locales/**'],
      // OPS-16, ARC-26: floors a little under today's numbers without locale data (lines / statements /
      // functions / branches 74.1 / 71.5 / 64.2 / 60.2 on 3 Nov 2026); raise them as coverage grows
      thresholds: { lines: 73, statements: 70, functions: 63, branches: 59 },
    },
  },
});
