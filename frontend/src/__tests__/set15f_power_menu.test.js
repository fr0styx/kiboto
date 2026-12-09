import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const html = readFileSync(resolve(__dirname, '..', 'windows/management-window.html'), 'utf8');

describe('Power is for every admin', () => {
  it('Power is a page of Hardware & power, and no sidebar group folds behind Advanced (setui-a)', () => {
    const btn = html.match(/<button [^>]*data-mgmt-target="mgmt-sec-ups"[^>]*>/)[0];
    expect(btn).toContain('data-settings-page="hardware/power"');
    expect(html).not.toContain('id="mgmt-advanced-group"');
    expect(html).not.toContain('data-group="advanced"');
  });
});
