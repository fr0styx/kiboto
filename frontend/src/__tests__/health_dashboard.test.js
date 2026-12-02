// The weekly report's dashboard (tools/health-signal-receiver/dashboard.html): it draws a summary
// with filters, shares of installs with their base, and the receiver's own health.
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it, vi } from 'vitest';

const PAGE = readFileSync(resolve(__dirname, '../../../tools/health-signal-receiver/dashboard.html'), 'utf8');

function week(w, installs, fresh, lastWeek = 0, kept = 0) {
  return { week: w, installs, new: fresh, returning: installs - fresh, last_week: lastWeek, kept_from_last_week: kept };
}

const TOTALS = {
  week: '2026-W49',
  installs: 4,
  version: { '2.1.2': 3, '2.1.1': 1 },
  channel: { release: 4 },
  platform: { generic_linux: 4 },
  arch: { x86_64: 4 },
  variant: { full: 4 },
  edition: { os: 2, companion: 2 },
  drives: { '1-2': 4 },
  age: { '1-4w': 4 },
  features: { containers: 1 },
  features_installs: 2,
  details_installs: 2,
  details: { catalog: { '<img src=x>': 1, jellyfin: 1 }, ram: { '8-16': 2 } },
};
const SUMMARY = {
  generated: '2026-12-02',
  filters: {
    channel: 'release',
    edition: '',
    version: '',
    channels: ['main', 'release'],
    editions: ['companion', 'os'],
    versions: ['2.1.2', '2.1.1'],
  },
  weeks: [week('2026-W48', 2, 2), week('2026-W49', 4, 2, 2, 2)],
  installs_ever: 4,
  this_week: TOTALS,
  last_complete_week: { ...TOTALS, week: '2026-W48', installs: 0 },
  shown_week: '2026-W49',
  adoption: {
    versions: ['2.1.2', '2.1.1', 'other'],
    weeks: [
      { week: '2026-W48', versions: { '2.1.1': 2 } },
      { week: '2026-W49', versions: { '2.1.2': 3, '2.1.1': 1 } },
    ],
  },
  latest_version: '2.1.2',
  behind_latest: { latest: 3, 1: 1 },
  health: { days: [{ day: '2026-12-02', accepted: 5, 'bad field': 1 }], last_report: '2026-12-02 16:00 UTC' },
};

async function open(summary) {
  const fetchMock = vi.fn(() => Promise.resolve({ json: () => Promise.resolve(summary) }));
  vi.stubGlobal('fetch', fetchMock);
  document.open();
  document.write(PAGE.replace(/<script>[\s\S]*<\/script>/, ''));
  document.close();
  const script = PAGE.match(/<script>([\s\S]*)<\/script>/)[1];
  new Function(script)();
  await vi.waitFor(() => expect(document.getElementById('tiles').children.length).toBe(4));
  return fetchMock;
}

describe('Kiboto installs dashboard', () => {
  it('draws the weeks, the versions and shares of installs with their base', async () => {
    const fetchMock = await open(SUMMARY);
    expect(fetchMock.mock.calls[0][0]).toBe('api/summary?channel=release');
    expect(document.getElementById('chart').children.length).toBe(2);
    expect(document.getElementById('adoption-legend').textContent).toContain('2.1.2');
    expect(document.getElementById('breakdowns').textContent).toContain('of 4 installs');
    const details = document.getElementById('details');
    expect(details.textContent).toContain('apps'); // "containers" read as apps
    expect(details.textContent).toContain('of 2 installs');
    expect(details.querySelector('img')).toBeNull(); // what installs sent is text, never markup
    expect(document.getElementById('behind').textContent).toContain('the newest (2.1.2)');
    expect(document.getElementById('retention').textContent).toContain('100%');
    expect(document.getElementById('health').textContent).toContain('bad field');
  });

  it('asks again with the filters chosen', async () => {
    const fetchMock = await open(SUMMARY);
    const form = document.getElementById('filters');
    form.querySelector('[name="channel"]').value = 'main';
    form.querySelector('[name="edition"]').value = 'os';
    form.dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(fetchMock.mock.calls[1][0]).toBe('api/summary?channel=main&edition=os');
  });
});
