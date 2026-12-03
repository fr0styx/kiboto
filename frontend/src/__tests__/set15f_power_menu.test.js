import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { applyAdvancedEverywhere, isAdvancedRoute, isAdvancedSection } from '../advanced.js';

const html = readFileSync(resolve(__dirname, '..', 'windows/management-window.html'), 'utf8');

describe('Power is for every admin, Advanced or not', () => {
  it('Power is never an advanced place; VMs, Network and Hardware still are', () => {
    expect(isAdvancedRoute('power')).toBe(false);
    expect(isAdvancedSection('mgmt-sec-ups')).toBe(false);
    expect(isAdvancedRoute('vms')).toBe(true);
    expect(isAdvancedSection('mgmt-sec-network')).toBe(true);
  });

  it('Advanced off hides the advanced places but leaves Power', () => {
    document.body.innerHTML =
      '<div data-advanced-section="mgmt-sec-ups" id="p"></div><div data-advanced-section="mgmt-sec-vms" id="v"></div>';
    applyAdvancedEverywhere(false);
    expect(document.getElementById('p').hidden).toBe(false);
    expect(document.getElementById('v').hidden).toBe(true);
  });

  it("Power's sidebar entry is outside the folded Advanced group", () => {
    const btn = html.match(/<button class="mgmt-sidebar-item" data-mgmt-target="mgmt-sec-ups"[^>]*>/)[0];
    expect(btn).not.toContain('data-group="advanced"');
    expect(html.indexOf('data-mgmt-target="mgmt-sec-ups"')).toBeLessThan(html.indexOf('id="mgmt-advanced-group"'));
  });
});
