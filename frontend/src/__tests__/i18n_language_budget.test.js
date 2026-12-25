import zlib from 'node:zlib';
import { describe, it, expect } from 'vitest';
import { collectLocaleParts, partSource } from '../../scripts/build-en-boot.mjs';

// A11-PERF-12: German, Chinese, French and Spanish download the shell's words of their language after
// sign-in, and no window opens before they are in. English is held to its budgets (en-boot, en-late, the
// first load); these had none. Each is held at the size of the whole language on 15 Dec 2026 (rounded up
// to the next 10 kB); since then each window brings its own words (langsplit-a, budgets in
// i18n_locale_parts.test.js), so what loads after sign-in is the shell's part, measured as the browser gets it.
const BUDGET = { en: 140_000, de: 150_000, fr: 150_000, es: 145_000, zh: 140_000 };

describe('the languages loaded after sign-in stay within their budget', () => {
  for (const [lang, most] of Object.entries(BUDGET)) {
    it(`${lang}-shared is under ${most / 1000} kB brotli`, { timeout: 30_000 }, async () => {
      const parts = await collectLocaleParts(process.cwd());
      const raw = Buffer.from(partSource(parts[`${lang}-shared`]));
      expect(zlib.brotliCompressSync(raw).length).toBeLessThan(most);
    });
  }
});
