import fs from 'node:fs';
import path from 'node:path';
import zlib from 'node:zlib';
import { describe, it, expect } from 'vitest';

// A11-PERF-12: German, Chinese, French and Spanish download their whole language after sign-in, and no
// window opens before it is in. English is held to its budgets (en-boot, en-late, the first load); these
// files had none. Each is held at its size of 15 Dec 2026 (rounded up to the next 10 kB): a bigger one
// is a choice to make (split it per window, as the audit proposes), not something that just happens.
const BUDGET = { de: 270_000, fr: 270_000, es: 260_000, zh: 250_000 };

describe('the languages loaded after sign-in stay within their budget', () => {
  for (const [lang, most] of Object.entries(BUDGET)) {
    it(`${lang}.js is under ${most / 1000} kB brotli`, { timeout: 30_000 }, () => {
      const raw = fs.readFileSync(path.join(process.cwd(), `frontend/src/locales/${lang}.js`));
      expect(zlib.brotliCompressSync(raw).length).toBeLessThan(most);
    });
  }
});
