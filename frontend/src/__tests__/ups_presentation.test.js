import { afterEach, describe, expect, it, vi } from 'vitest';
import { observeUpsReading, upsPresentation, upsReading } from '../ups-reading.js';
import { itemText } from '../components/management/overview.js';
import { hardwareLine } from '../components/management/overview-tiles.js';
import { drawUpsWidget } from '../components/ups-widget.js';
import { updateHardwareTelemetry } from '../components/dashboard.js';
import { renderCoolingHardwareCard } from '../components/monitor-app/monitor-app.js';

const mains = {
  available: true,
  status: 'OL',
  model: 'Home UPS',
  protocol: 'nut',
  battery_charge_pct: 43,
  time_left_min: 25.9,
  power_watts: 18,
  power_watts_estimated: true,
};

afterEach(() => {
  observeUpsReading(null);
  vi.useRealTimers();
  document.body.innerHTML = '';
});

describe('UPS source and battery activity', () => {
  it.each([
    ['OL', 'mains', 'mains', 'ok'],
    ['OL CHRG', 'mains', 'charging', 'ok'],
    ['OL DISCHRG', 'mains', 'discharging', 'warn'],
    ['OB DISCHRG', 'battery', 'battery', 'warn'],
    ['ON BATT LB', 'battery', 'low', 'crit'],
    ['OL LB', 'mains', 'low', 'warn'],
    ['OL CHRG LB', 'mains', 'charging', 'warn'],
    ['ONLINE REPLACEBATT', 'mains', 'replace', 'warn'],
    ['OL NOBATT', 'mains', 'fault', 'crit'],
    ['OL CHRG ALARM', 'mains', 'fault', 'crit'],
    ['OL BYPASS', 'mains', 'bypass', 'warn'],
    ['OL TEST', 'mains', 'test', 'warn'],
    ['OB FSD LB', 'battery', 'shutdownRequested', 'crit'],
    ['OL COMMLOST', 'unreadable', 'unreadable', 'warn'],
    ['OFFLINE', 'unreadable', 'unreadable', 'warn'],
    ['CHRG', 'unreadable', 'unreadable', 'warn'],
  ])('%s keeps the source separate from the badge', (status, source, state, tone) => {
    expect(upsPresentation({ ...mains, status })).toMatchObject({ source, state, tone });
  });

  it('never infers mains from voltage, charge, or the absence of an outage flag', () => {
    expect(upsReading({ ...mains, status: '', on_battery: false, line_volts: 230 })).toBe('unreadable');
    expect(upsReading({ ...mains, power_state: 'on_battery', line_volts: 230 })).toBe('battery');
    expect(upsPresentation({ ...mains, stale: true })).toMatchObject({ state: 'unreadable', charge: null });
    expect(upsPresentation({ ...mains, battery_charge_pct: 110 }).charge).toBeNull();
  });

  it('honours explicit device activity and keeps low reserve visible during recovery', () => {
    expect(upsPresentation({ ...mains, battery_state: 'charging', battery_charge_pct: 19 })).toMatchObject({
      state: 'charging',
      low: true,
      tone: 'warn',
    });
    expect(upsPresentation({ ...mains, status: 'OL CHRG DISCHRG', battery_state: 'unknown' }).state).toBe('mains');
    expect(upsPresentation({ ...mains, battery_state: 'discharging' }).state).toBe('discharging');
    expect(upsPresentation({ ...mains, status: 'OB', battery_state: 'charging' }).state).toBe('battery');
    expect(upsPresentation({ ...mains, battery_charge_pct: 15 }).state).toBe('low');
  });

  it('labels an observed rise without asserting charger status and expires it even on repeated refreshes', () => {
    vi.useFakeTimers();
    const next = { ...mains, battery_charge_pct: 44 };
    observeUpsReading(mains);
    expect(upsPresentation(mains).state).toBe('mains');
    observeUpsReading(next);
    vi.advanceTimersByTime(90000);
    observeUpsReading({ ...next });
    expect(upsPresentation(next).label).toBe('Charge rising');
    vi.advanceTimersByTime(31000);
    expect(upsPresentation(next).state).toBe('mains');
  });

  it('never compares across a disconnection, an outage, a stale interval, a different UPS or explicit idle', () => {
    vi.useFakeTimers();
    const next = { ...mains, battery_charge_pct: 44 };
    for (const change of [
      { available: false },
      { status: 'OB' },
      { stale: true },
      { model: 'Another UPS' },
      { protocol: 'usb' },
      { battery_state: 'idle' },
      { battery_charge_pct: null },
      { battery_charge_pct: 100 },
    ]) {
      observeUpsReading({ ...mains, ...change });
      observeUpsReading(next);
      expect(upsPresentation(next).state).toBe('mains');
    }
    observeUpsReading(mains);
    vi.advanceTimersByTime(120001);
    observeUpsReading(next);
    expect(upsPresentation(next).state).toBe('mains');
  });
});

it('keeps the header, widget and Monitor in step and removes stale numbers', () => {
  document.body.innerHTML = `<button id="topbar-ups-pill"><i id="topbar-ups-dot"></i><b id="topbar-ups-text"></b></button>
    <div id="widget-ups-gauge"><span id="w-ups-badge"></span><span id="w-ups-load"></span></div>`;
  const text = (id) => document.getElementById(id)?.textContent;
  const show = (ups) => {
    updateHardwareTelemetry({ ups });
    drawUpsWidget(ups);
    return String(renderCoolingHardwareCard({ ups }));
  };
  const charging = show({ ...mains, battery_state: 'charging' });
  expect(charging).toContain('Charging');
  expect(charging).toContain('≈18 W');
  expect(text('topbar-ups-text')).toBe('Charging 43%');
  expect(text('w-ups-badge')).toBe('Charging');
  expect(text('w-ups-load')).toBe('≈18 W');
  expect(show({ ...mains, status: 'OB LB' })).toContain('On battery · Low battery');
  expect(text('topbar-ups-text')).toBe('⚡ Low battery 43%');
  expect(document.getElementById('widget-ups-gauge')?.dataset.upsTone).toBe('crit');
  for (const status of ['OL LB', 'OB LB']) {
    const ups = { ...mains, status, battery_charge_pct: null };
    show(ups);
    const label = status === 'OB LB' ? 'ON BATT · Low battery' : 'Low battery';
    expect(text('topbar-ups-text')).toBe(label);
    expect(text('w-ups-badge')).toBe(label);
    expect(hardwareLine({ ups })).toContain(status === 'OB LB' ? 'On battery · Low battery' : 'Low battery');
  }
  const stale = show({ ...mains, stale: true });
  expect(stale).toContain('No reading');
  expect(stale).not.toMatch(/43%|18 W|26 min/);
  expect(text('w-ups-load')).toBe('—');
  expect(text('topbar-ups-text')).toBe('No reading');
});

it('distinguishes an unverified host policy from a missing shutdown command on Overview', () => {
  expect(itemText({ kind: 'power_unverified' })).toBe('Automatic shutdown could not be verified.');
  expect(itemText({ kind: 'power_nobody' })).toBe('Nothing can switch this Kiboto off when the UPS battery runs out.');
});
