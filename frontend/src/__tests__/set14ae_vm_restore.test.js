import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';

describe('restoring a machine backup (SET-14, VMs 13)', () => {
  it('the page passes on the confirmation it asked for', () => {
    const src = readFileSync('frontend/src/components/vm/backups.js', 'utf8').replace(/\s+/g, ' ');
    expect(src).toMatch(/backups\/\$\{encodeURIComponent\(id\)\}\/restore`, \{\}, \{ confirmed: true \}/);
    // restore as a new machine passes it on too
    expect(src).toMatch(/restore`, \{ as_new: true, name \}, \{ confirmed: true \}/);
  });
});
