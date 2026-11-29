import fs from 'node:fs';
import path from 'node:path';
import zlib from 'node:zlib';
import { describe, it, expect } from 'vitest';
import enBoot from '../locales/en-boot.js';
import { collectEnBootOverrides } from '../../scripts/build-en-boot.mjs';

describe('en-boot.js stays in sync and compact', () => {
  it('matches the computed English boot overrides and stays under 25 kB brotli', async () => {
    const expected = await collectEnBootOverrides(process.cwd());
    expect(enBoot).toEqual(expected);
    const raw = fs.readFileSync(path.join(process.cwd(), 'frontend/src/locales/en-boot.js'));
    const br = zlib.brotliCompressSync(raw);
    expect(br.length).toBeLessThan(25_000);
  });
});
