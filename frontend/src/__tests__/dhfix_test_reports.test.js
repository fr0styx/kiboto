// Drive Health: each stored self-test report opens from its row in the test list and is part of the
// printed report; the drive's own text never becomes markup.
import { describe, it, expect } from 'vitest';
import { mergeTests, testRowsHtml, reportHtml } from '../components/drive-health-tests.js';
import { reportPageHtml } from '../components/drive-health-print.js';

const REPORT = [
  '# S.M.A.R.T. Diagnostic Report: /dev/sdb',
  '**Execution Status**: ✓ **PASSED** (Completed)',
  '',
  '## Device Identification',
  '- **Device Node**: `/dev/sdb`',
  '- **Drive Model**: <img src=x onerror=alert(1)>',
  '',
  'Drive passed.',
].join('\n');

const RUNS = [
  { ts: 1765000000, test_type: 'short', status: 'PASSED', passed: true, power_on_hours: 900, report_markdown: REPORT },
  { ts: 1764000000, test_type: 'long', status: 'PASSED', passed: true, power_on_hours: 800 },
];

describe('test reports', () => {
  it('renders headings, lists, bold and code, and escapes everything else', () => {
    const html = reportHtml(REPORT);
    expect(html).toContain('<h5>S.M.A.R.T. Diagnostic Report: /dev/sdb</h5>');
    expect(html).toContain('<strong>PASSED</strong>');
    expect(html).toContain('<li><strong>Device Node</strong>: <code>/dev/sdb</code></li>');
    expect(html).toContain('<p>Drive passed.</p>');
    expect(html).not.toContain('<img');
    expect(html).toContain('&lt;img src=x onerror=alert(1)&gt;');
    const box = document.createElement('div');
    box.innerHTML = html;
    expect(box.querySelector('img')).toBe(null);
    expect(box.querySelectorAll('ul')).toHaveLength(1);
    expect(reportHtml('')).toBe('');
    expect(reportHtml(null)).toBe('');
  });

  it('a row with a stored report opens it; a row without one stays plain', () => {
    const rows = mergeTests(RUNS, []);
    expect(rows[0].report).toBe(REPORT);
    expect(rows[1].report).toBe('');
    const list = document.createElement('ul');
    list.innerHTML = testRowsHtml(rows);
    const items = list.querySelectorAll('li.dh-test');
    expect(items).toHaveLength(2);
    const details = items[0].querySelector('details.dh-test-report');
    expect(details).not.toBe(null);
    expect(details.querySelector('summary .dh-test-open').textContent).toBe('Test report');
    expect(details.querySelector('.dh-report h5').textContent).toContain('Diagnostic Report');
    expect(details.open).toBe(false);
    expect(items[1].querySelector('details')).toBe(null);
    expect(items[0].classList.contains('has-report')).toBe(true);
  });

  it('the printed report carries each run report', () => {
    const html = reportPageHtml({
      drive: { dev: 'sdb', model: 'Den Disk' },
      detail: { drive_health: { verdict: 'ok', label_key: 'ok', findings: [] } },
      tests: { history: RUNS },
    });
    expect(html).toContain('<div class="report"><h5>S.M.A.R.T. Diagnostic Report: /dev/sdb</h5>');
    expect(html).not.toContain('<img src=x');
    expect(html.match(/class="report"/g)).toHaveLength(1);
  });
});
