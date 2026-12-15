import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { titleIconOf } from '../components/management.js';

describe('Kib shown as itself in Settings', () => {
  it('the window title icon follows the page', () => {
    document.body.innerHTML = `
      <div id="management-window-header"><svg class="mgmt-title-ic"><use href="#i-management"/></svg></div>
      <button class="mgmt-sidebar-item" data-mgmt-target="mgmt-sec-ai"><svg><use href="#i-kib"/></svg></button>`;
    const use = document.querySelector('.mgmt-title-ic use');
    titleIconOf('mgmt-sec-ai');
    expect(use.getAttribute('href')).toBe('#i-kib');
    titleIconOf('mgmt-sec-nowhere');
    expect(use.getAttribute('href')).toBe('#i-management');
    titleIconOf('mgmt-sec-ai');
    titleIconOf('');
    expect(use.getAttribute('href')).toBe('#i-management');
  });

  it('Settings → Kib opens Kib’s own settings, so its old page has no face of its own (kibcv-d)', () => {
    const html = readFileSync(resolve(__dirname, '..', 'windows/management-window.html'), 'utf8');
    const mgmt = readFileSync(resolve(__dirname, '..', 'components/management.js'), 'utf8');
    expect(html).not.toContain('class="kib-hero"');
    expect(mgmt).toContain('openKibWindow?.(ask)');
  });
});
