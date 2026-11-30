import { describe, it, expect } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';
import { showHardwareTabs, SUBPANE_MAP } from '../components/management.js';
import { hardwareFacts, hardwarePresent, renderHardwareOverview } from '../components/hw-overview.js';

const HTML = fs.readFileSync(path.resolve(__dirname, '../windows/management-window.html'), 'utf8');

describe('Hardware: Overview first, then a tab for each kind of hardware found', () => {
  it('opens on the Overview; Fans, Front screen, LED bar and Copy button wait until they are found', () => {
    const start = HTML.indexOf('id="mgmt-sec-hardware"');
    const part = HTML.slice(start, HTML.indexOf('id="mgmt-pane-unraid"', start));
    expect(part).toContain('<div class="mgmt-sticky-subnav">');
    expect(part).toMatch(/class="mgmt-inner-tab active"[^>]*data-tab-target="mgmt-pane-hardware-overview"/);
    for (const id of ['fans', 'lcd', 'led', 'copy']) expect(part).toMatch(new RegExp(`id="mgmt-tab-hw-${id}" hidden`));
    expect(part).toContain('data-tab-panes="mgmt-pane-unraid mgmt-pane-hardware-fans"');
    expect(part).toContain('data-tab-panes="mgmt-pane-hardware-copy mgmt-pane-copy"');
    expect(part).toContain('id="general-front-panel"'); // the front panel switches are on the Overview
  });

  it('shows the tabs of what was found; a section opened from a link stays open', () => {
    document.body.innerHTML = `
      <button id="mgmt-tab-hw-overview"></button>
      <button id="mgmt-tab-hw-fans" hidden></button>
      <button id="mgmt-tab-hw-led" class="active"></button>
      <button id="mgmt-tab-hw-lcd" hidden></button>
      <button id="mgmt-tab-hw-copy"></button>`;
    let back = 0;
    document.getElementById('mgmt-tab-hw-overview').addEventListener('click', () => back++);
    showHardwareTabs({ fans: true, led: false, lcd: true, copy: false });
    expect(document.getElementById('mgmt-tab-hw-fans').hidden).toBe(false);
    expect(document.getElementById('mgmt-tab-hw-led').hidden).toBe(true);
    expect(document.getElementById('mgmt-tab-hw-lcd').hidden).toBe(false);
    expect(document.getElementById('mgmt-tab-hw-copy').hidden).toBe(true);
    expect(back).toBe(0); // the open section is not taken away
    showHardwareTabs({ nothing: true }); // an unknown kind is ignored
    expect(SUBPANE_MAP['mgmt-pane-hardware-overview'].pane).toBe('mgmt-pane-hardware-overview'); // a link to it opens it
  });
});

describe('Hardware -> Overview', () => {
  const STATS = {
    mem: { total_gb: 31.6 },
    motherboard: { vendor: 'Zettlab', board: 'D6' },
    npu: { name: 'Intel AI Boost' },
    disks: [{ is_nvme: false }, { is_nvme: false }, { is_nvme: true }],
    fans: [1450, 1460],
    fan_control: { driver_mode: 'mmio' },
    hardware: { has_mcu: true, has_lcd: true },
    media_slots: { sd: { dev: '' } },
  };

  it('lists the basics in words', () => {
    const facts = Object.fromEntries(
      hardwareFacts(STATS, { processor: 'Intel Core Ultra 5', graphics: 'Intel Arc' }).map(([id, , v]) => [id, v])
    );
    expect(facts).toEqual({
      processor: 'Intel Core Ultra 5',
      memory: '32 GB',
      board: 'Zettlab D6',
      graphics: 'Intel Arc',
      npu: 'Intel AI Boost',
      drives: '2 drives · 1 fast drive (NVMe)',
    });
    expect(hardwareFacts(null)).toEqual([]);
  });

  it('knows what hardware is there', () => {
    expect(hardwarePresent(STATS)).toEqual({ fans: true, lcd: true, led: true, copy: false });
    expect(hardwarePresent({ fans: [0], fan_control: { driver_mode: 'none' } }).fans).toBe(false);
    expect(hardwarePresent({ media_slots: { tf: { dev: '/dev/sdx' } } }).copy).toBe(true);
    expect(hardwarePresent({ hardware: { is_zettlabs: true } }).led).toBe(true); // the Front panel shows its light too
  });

  it('draws the facts and what was found, or says nothing was', () => {
    document.body.innerHTML = '<ul id="hw-overview-facts"></ul><ul id="hw-overview-found"></ul>';
    expect(renderHardwareOverview(STATS, { processor: 'Intel Core Ultra 5' })).toBe(true);
    expect(document.querySelectorAll('.hwo-fact').length).toBe(5);
    expect([...document.querySelectorAll('.hwo-chip')].map((c) => c.textContent)).toEqual([
      'Fans',
      'Front screen',
      'LED bar',
    ]);
    renderHardwareOverview({}, {}, { fans: false, lcd: false, led: false, copy: false });
    expect(document.querySelector('.hwo-none').textContent).toContain('No fans');
    document.body.innerHTML = '';
    expect(renderHardwareOverview(STATS)).toBe(false);
  });
});
