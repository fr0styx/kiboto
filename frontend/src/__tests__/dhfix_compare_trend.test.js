// Drive Health's compare table: a 30-day trend column (better / same / worse) from each drive's
// stored timeline, with an arrow screen readers skip and words they read; no drive is read for it.
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), request: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn() }));
vi.mock('../components/dock.js', () => ({ bringToFront: vi.fn(), makeDraggable: vi.fn() }));
vi.mock('../components/drive-check.js', () => ({ mountDriveCheck: vi.fn(async () => false) }));

const { api } = await import('../api.js');
const CMP = await import('../components/drive-health-compare.js');
const dh = await import('../components/drive-health.js');

const verdict = (ts, was, now) => ({ ts, kind: 'verdict', params: { was, label_key: now } });

describe('trendOf', () => {
  it('compares the verdict now with the one the window began with', () => {
    expect(
      CMP.trendOf({ label_key: 'soon_replace' }, [verdict(10, 'ok', 'watch'), verdict(20, 'watch', 'soon_replace')])
    ).toBe('worse');
    expect(CMP.trendOf({ label_key: 'ok' }, [verdict(10, 'watch', 'ok')])).toBe('better');
    expect(
      CMP.trendOf({ label_key: 'watch' }, [verdict(10, 'watch', 'soon_other'), verdict(20, 'soon_other', 'watch')])
    ).toBe('same');
    expect(CMP.trendOf({ label_key: 'ok' }, [])).toBe('same');
    expect(CMP.trendOf({ verdict: 'unknown' }, [verdict(10, '', 'watch')])).toBe('same');
  });

  it('a first error in the window is worse; no timeline is no trend', () => {
    expect(CMP.trendOf({ label_key: 'ok' }, [{ ts: 5, kind: 'first_error' }])).toBe('worse');
    expect(CMP.trendOf({ label_key: 'ok' }, null)).toBe(null);
    expect(CMP.trendWords(null)).toBe(null);
    expect(CMP.trendWords('same')).toEqual({ arrow: '→', word: 'Same' });
  });
});

const DRIVES = [
  { dev: 'sda', model: 'Alpha', serial: 'A', verdict: 'ok', label_key: 'ok' },
  { dev: 'sdb', model: 'Beta', serial: 'B', verdict: 'soon', label_key: 'soon_replace' },
  { dev: 'sdc', model: 'Gamma', serial: 'C', verdict: 'watch', label_key: 'watch' },
];

describe('the trend column', () => {
  it('shows words with an arrow screen readers skip, and sorts worse first', () => {
    const timelines = { A: [verdict(1, 'watch', 'ok')], B: [verdict(1, 'ok', 'soon_replace')], C: [] };
    const box = CMP.compareTable(DRIVES, {}, vi.fn(), 'trend', false, { timelines });
    const heads = [...box.querySelectorAll('thead th')].map((th) => th.textContent.replace(/ [↓↑]$/, ''));
    expect(heads).toContain('30-day trend');
    const col = heads.indexOf('30-day trend');
    const rows = [...box.querySelectorAll('tbody tr')];
    expect(rows.map((r) => r.querySelector('th strong').textContent)).toEqual(['Beta', 'Gamma', 'Alpha']);
    const cell = rows[0].children[col];
    expect(cell.querySelector('[aria-hidden="true"]').textContent.trim()).toBe('↘');
    expect(cell.querySelector('.sr-only').textContent).toBe('Compared with 30 days ago:');
    expect(cell.textContent).toContain('Worse');
    expect(cell.title).toBe('Compared with 30 days ago: Worse');
    expect(rows[2].children[col].textContent).toContain('Better');
  });

  it('is left out when no drive has a timeline', () => {
    const box = CMP.compareTable(DRIVES, {}, vi.fn());
    expect([...box.querySelectorAll('thead th')].map((th) => th.textContent)).not.toContain('30-day trend');
  });
});

describe('opening the compare view', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    vi.clearAllMocks();
    dh._test.reset();
  });

  it('reads each drive’s stored 30-day timeline, not the drives', async () => {
    api.get.mockImplementation(async (url) => {
      if (url.startsWith('/api/drives/health')) return { drives: DRIVES, counts: {} };
      if (url === '/api/drives/B/timeline?days=30') return { events: [verdict(1, 'ok', 'soon_replace')] };
      if (url.includes('/timeline')) return { events: [] };
      if (url.startsWith('/api/drives/attributes')) return { attributes: {} };
      throw Object.assign(new Error('Not Found'), { status: 404 });
    });
    await dh.openDriveHealth();
    const before = api.get.mock.calls.length;
    await dh.showCompare();
    await vi.waitFor(() => expect(document.querySelector('.dh-trend.is-worse')).not.toBe(null));
    expect(api.get).toHaveBeenCalledWith('/api/drives/A/timeline?days=30');
    const opened = api.get.mock.calls.slice(before).map((c) => c[0]);
    expect(opened.filter((u) => u.startsWith('/api/disk'))).toEqual([]);
  });
});
