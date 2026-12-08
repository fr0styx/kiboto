import { describe, it, expect } from 'vitest';
import {
  fleetHtml,
  detailHtml,
  kindText,
  aboutHtml,
  historyBody,
  scheduleText,
  shouldPoll,
  findDrive,
  reportCsv,
} from '../components/drive-health.js';
import { scale, lineChart } from '../components/drive-charts.js';

describe('Drive Health revamp', () => {
  it('sums up the fleet', () => {
    const html = fleetHtml([
      { dev: 'sda', capacity_bytes: 4e12, temp: 36, power_on_hours: 17532 },
      { dev: 'sdb', capacity_bytes: 4e12, temp: 41, power_on_hours: 8766, asleep: true },
    ]);
    expect(html).toContain('warmest sdb at 41 °C');
    expect(html).toContain('oldest sda, 2 years on');
    expect(html).toContain('1 asleep');
    expect(fleetHtml([])).toBe('');
  });

  it('names the oldest drive only with a number of years', () => {
    // a disk without SMART reports no hours, only words: "oldest vda, years on" was said of it
    const noHours = fleetHtml([
      { dev: 'vda', capacity_bytes: 24e9, power_on_hours: 'N/A (Flash Media)' },
      { dev: 'vdb', capacity_bytes: 2e9, power_on_hours: null },
    ]);
    expect(noHours).not.toContain('oldest');
    expect(fleetHtml([{ dev: 'sda', power_on_hours: 3 }])).not.toContain('oldest'); // rounds to 0 years
    const mixed = fleetHtml([
      { dev: 'vda', power_on_hours: 'N/A' },
      { dev: 'sda', power_on_hours: '17532' },
    ]);
    expect(mixed).toContain('oldest sda, 2 years on');
  });

  it("offers no self-test on a virtual machine's disk", () => {
    const tests = { history: [], active_test: null };
    const real = detailHtml({ dev: 'sda', model: 'Example HDD' }, { drive_health: {} }, tests);
    expect(real).toContain('data-dh-test="long"');
    expect(real).toContain('data-dh-test="short"');
    const vda = detailHtml({ dev: 'vda', model: 'Virtual disk (24.0 GB)', no_self_test: true }, null, tests);
    expect(vda).not.toContain('data-dh-test=');
    expect(vda).toContain('has no self-tests of its own');
    const fromDetail = detailHtml({ dev: 'vda' }, { drive_health: { no_self_test: true } }, tests);
    expect(fromDetail).not.toContain('data-dh-test=');
  });

  it("shows no test list and no automatic-test schedule on a virtual machine's disk", () => {
    const tests = { history: [], active_test: null };
    const real = detailHtml({ dev: 'sda', model: 'Example HDD' }, { drive_health: {} }, tests);
    expect(real).toContain('id="dh-tests"');
    expect(real).toContain('id="dh-schedule"');
    expect(real).toContain('id="dh-schedule-edit"');
    const vda = detailHtml({ dev: 'vda', no_self_test: true }, null, tests);
    expect(vda).not.toContain('id="dh-tests"');
    expect(vda).not.toContain('id="dh-schedule"');
    expect(vda).not.toContain('id="dh-schedule-edit"');
  });

  it('names the kind of drive', () => {
    expect(kindText({ protocol: 'nvme' })).toBe('NVMe SSD');
    expect(kindText({ protocol: 'ata', rotation_rpm: 0 })).toBe('SATA SSD');
    expect(kindText({ protocol: 'ata', rotation_rpm: 7200 })).toBe('Hard drive, 7200 rpm');
    expect(kindText({})).toBe('');
  });

  it('describes the drive and its outlook', () => {
    const about = aboutHtml(
      { protocol: 'nvme', capacity_bytes: 1e12, firmware: 'F1', power_cycles: 9 },
      { age_years: 1.5, wear_pct: 12, years_left: 3.6 }
    );
    expect(about).toContain('NVMe SSD');
    expect(about).toContain('F1');
    expect(about).toContain('about 3.6 years left');
    expect(aboutHtml({}, { age_years: 1, wear_pct: 5, years_left: null })).toContain('too little change yet');
    expect(aboutHtml({ rotation_rpm: 5400 }, { age_years: 6.2 })).toContain('five years');
    expect(aboutHtml({}, null)).toContain('read while awake');
  });

  it('draws the history', () => {
    const h = (n) => Math.round(Date.now() / 1000) - n * 3600; // n hours ago
    const box = historyBody({
      samples: 3,
      temp: {
        points: [
          [h(3), 30],
          [h(2), 33],
          [h(1), 31],
        ],
        min: 30,
        max: 33,
        avg: 31.3,
      },
      counters: {
        crc_errors: {
          points: [
            [h(3), 0],
            [h(2), 2],
            [h(1), 6],
          ],
          first: 0,
          last: 6,
        },
        pending_sectors: {
          points: [
            [h(3), 2],
            [h(1), 2],
          ],
          first: 2,
          last: 2,
        },
      },
    });
    expect(box.querySelectorAll('svg').length).toBe(3);
    expect(box.textContent).toContain('Temperature: 30–33 °C');
    expect(box.textContent).toContain('Cable transfer errors: rose from 0 to 6');
    expect(box.querySelector('.dh-tchart.is-rising figcaption').textContent).toContain('rose');
    expect(historyBody({ samples: 2, temp: null, counters: {} }).textContent).toContain('No error counter');
    expect(historyBody(null).textContent).toContain('No readings stored yet');
  });

  it('scales and draws a line', () => {
    expect(scale([], 100, 50)).toEqual([]);
    const pts = scale(
      [
        [0, 0],
        [10, 10],
      ],
      100,
      50,
      0
    );
    expect(pts[0]).toEqual([0, 50]);
    expect(pts[1]).toEqual([100, 0]);
    expect(scale([[5, 3]], 100, 50)[0][0]).toBe(50);
    expect(lineChart([[1, 1]]).querySelector('circle')).not.toBeNull();
    expect(
      lineChart(
        [
          [1, 1],
          [2, 2],
        ],
        { label: 'x' }
      ).querySelector('path')
    ).not.toBeNull();
  });

  it('reads the list again only while someone can see it (SET-09)', () => {
    const win = { hidden: false, style: { display: 'flex' } };
    expect(shouldPoll(win, { hidden: false })).toBe(true);
    expect(shouldPoll(win, { hidden: true })).toBe(false); // a background browser tab
    expect(shouldPoll({ hidden: true, style: { display: 'flex' } }, { hidden: false })).toBe(false);
    expect(shouldPoll({ hidden: false, style: { display: 'none' } }, { hidden: false })).toBe(false);
    expect(shouldPoll(null, { hidden: false })).toBe(false);
  });

  it('finds a drive by its light from Drive Health too (SET-09)', async () => {
    const chassis = await import('../components/chassis-visualizer.js');
    const spy = vi.spyOn(chassis, 'triggerLocateDisk').mockResolvedValue(undefined);
    await findDrive('sdb');
    await findDrive('');
    expect(spy).toHaveBeenCalledTimes(1);
    expect(spy).toHaveBeenCalledWith('sdb');
  });

  it('says the schedule', () => {
    expect(scheduleText({ enabled: false })).toContain('off');
    expect(
      scheduleText({ short_test_interval: 'monthly', short_test_hour: 2, extended_test_interval: 'disabled' })
    ).toBe('Automatic tests: Short test on the 1st of each month at 02:00. Sleeping drives are skipped.');
    expect(scheduleText(null)).toBe('');
    // the long test is "extended" in the server's answer; it never showed (SET-09)
    expect(
      scheduleText({ short_test_interval: 'disabled', extended_test_interval: 'monthly', extended_test_hour: 3 })
    ).toBe('Automatic tests: Long test on the 15th of each month at 03:00. Sleeping drives are skipped.');
    expect(scheduleText({ short_test_interval: 'disabled', extended_test_interval: 'disabled' })).toContain('off');
  });

  it('writes a CSV report', () => {
    const csv = reportCsv([
      {
        dev: 'sda',
        model: 'WD "Red"',
        serial: 'S1',
        verdict: 'watch',
        label: 'Keep an eye on it',
        summary: 'x',
        temp: 35,
        findings: [
          { severity: 'watch', title: 'Timeouts' },
          { severity: 'ok', title: 'fine' },
        ],
      },
    ]);
    const lines = csv.trim().split('\n');
    expect(lines[0]).toContain('"device","model"');
    expect(lines[1]).toContain('"WD ""Red"""');
    expect(lines[1]).toContain('"Timeouts"');
    expect(lines[1]).not.toContain('fine');
  });
});
