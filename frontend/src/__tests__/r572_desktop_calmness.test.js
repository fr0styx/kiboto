import fs from 'node:fs';
import { describe, it, expect, beforeEach } from 'vitest';
import { applyAdvancedEverywhere } from '../advanced.js';

describe('Batch 2.2b (r572): Default consumer desktop calmness', () => {
  beforeEach(() => {
    document.documentElement.classList.remove('kb-advanced-off');
    document.body.innerHTML = `
      <div id="topbar-ai-accel-pill" class="suite-pill" data-advanced-only></div>
      <div id="unraid-array-pill" class="suite-pill is-alert" data-advanced-only></div>
      <button id="hw-drawer-btn" data-advanced-only hidden></button>
      <div id="management-desktop-icon"></div>
      <div id="fm-desktop-icon"></div>
      <div id="containers-desktop-icon" data-advanced-only></div>
      <div id="dh-desktop-icon" data-advanced-only></div>
      <div id="chassis-desktop-icon" data-advanced-only></div>
    `;
  });

  it('marks technical desktop icons and topbar telemetry pills with data-advanced-only in index.html', () => {
    const html = fs.readFileSync('frontend/index.html', 'utf8');
    for (const id of [
      'unraid-array-pill',
      'unraid-parity-pill',
      'unraid-mover-pill',
      'topbar-ai-accel-pill',
      'containers-desktop-icon',
      'dh-desktop-icon',
      'chassis-desktop-icon',
    ]) {
      const m = html.match(new RegExp(`<[^>]*id="${id}"[^>]*>`));
      expect(m?.[0] || '').toContain('data-advanced-only');
    }
  });

  it('keeps the Hardware button out of the Advanced-only set', () => {
    const html = fs.readFileSync('frontend/index.html', 'utf8');
    const m = html.match(/<[^>]*id="hw-drawer-btn"[^>]*>/);
    expect(m?.[0] || '').not.toContain('data-advanced-only');
  });

  it('hides non-alert advanced desktop items when Advanced is off and keeps alerts + consumer essentials visible', () => {
    applyAdvancedEverywhere(false);
    expect(document.documentElement.classList.contains('kb-advanced-off')).toBe(true);
    expect(document.getElementById('containers-desktop-icon').hidden).toBe(true);
    expect(document.getElementById('dh-desktop-icon').hidden).toBe(true);
    expect(document.getElementById('chassis-desktop-icon').hidden).toBe(true);
    expect(document.getElementById('topbar-ai-accel-pill').hidden).toBe(true);
    // Alerting pill stays visible even in consumer mode
    expect(document.getElementById('unraid-array-pill').hidden).toBe(false);
    // Core consumer icons stay visible
    expect(document.getElementById('management-desktop-icon').hidden).toBe(false);
    expect(document.getElementById('fm-desktop-icon').hidden).toBe(false);
    // Hardware drawer hidden by hardware detection stays untouched
    expect(document.getElementById('hw-drawer-btn').hidden).toBe(true);

    applyAdvancedEverywhere(true);
    expect(document.documentElement.classList.contains('kb-advanced-off')).toBe(false);
    expect(document.getElementById('containers-desktop-icon').hidden).toBe(false);
    expect(document.getElementById('dh-desktop-icon').hidden).toBe(false);
    expect(document.getElementById('chassis-desktop-icon').hidden).toBe(false);
    expect(document.getElementById('topbar-ai-accel-pill').hidden).toBe(false);
    // Still hidden because it was hidden before Advanced mode toggled
    expect(document.getElementById('hw-drawer-btn').hidden).toBe(true);
  });
});
