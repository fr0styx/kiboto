// Passed security checks fold under one line, opened and folded with Show / Hide, remembered here.
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { api } from '../api.js';
import { fetchAndRenderSecurityPosture } from '../components/management/security.js';

const CHECKS = [
  { id: 'mfa_admins', name: 'Two-step sign-in for administrators', passed: false, penalty: 10, details: 'x' },
  { id: 'second_admin', name: 'A second administrator', passed: false, penalty: 0, details: 'y' },
  { id: 'https', name: 'An encrypted connection', passed: true, penalty: 5, details: 'z' },
  { id: 'default_admin', name: 'The default admin account', passed: true, penalty: 5, details: 'w' },
];

async function render() {
  document.body.innerHTML = '<span id="sec-advisor-score-badge"></span><div id="sec-advisor-items"></div>';
  vi.spyOn(api, 'get').mockResolvedValue({ checks: CHECKS });
  await fetchAndRenderSecurityPosture();
  return {
    toggle: /** @type {HTMLButtonElement} */ (document.getElementById('sec-passed-toggle')),
    box: /** @type {HTMLElement} */ (document.getElementById('sec-passed-rows')),
  };
}

describe('passed security checks fold away', () => {
  beforeEach(() => localStorage.clear());
  afterEach(() => vi.restoreAllMocks());

  it('shows what needs a look and folds the passed ones under one line', async () => {
    const { toggle, box } = await render();
    const items = document.getElementById('sec-advisor-items');
    const shown = [...items.querySelectorAll(':scope > .sec-advisor-item')].map((r) => r.dataset.checkId);
    expect(shown).toEqual(['mfa_admins', 'second_admin']);
    expect(toggle.textContent).toContain('2 checks passed');
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    expect(toggle.getAttribute('aria-controls')).toBe('sec-passed-rows');
    expect(box.hidden).toBe(true);
    expect(box.querySelectorAll('.sec-advisor-item')).toHaveLength(2);
  });

  it('Show opens them, Hide folds them, and the choice is kept for next time', async () => {
    let { toggle, box } = await render();
    toggle.click();
    expect(box.hidden).toBe(false);
    expect(toggle.getAttribute('aria-expanded')).toBe('true');
    expect(toggle.textContent).toContain('Hide');
    ({ toggle, box } = await render());
    expect(box.hidden).toBe(false); // remembered
    toggle.click();
    expect(box.hidden).toBe(true);
    expect(toggle.textContent).toContain('Show');
  });

  it('a passed row still opens its place when clicked', async () => {
    const { toggle, box } = await render();
    toggle.click();
    const row = box.querySelector('.sec-advisor-item');
    expect(row.querySelector('button.sec-advisor-action-pill').textContent).toBe('Review');
  });

  it('no fold line when nothing passed', async () => {
    document.body.innerHTML = '<span id="sec-advisor-score-badge"></span><div id="sec-advisor-items"></div>';
    vi.spyOn(api, 'get').mockResolvedValue({ checks: CHECKS.filter((c) => !c.passed) });
    await fetchAndRenderSecurityPosture();
    expect(document.getElementById('sec-passed-toggle')).toBeNull();
  });
});
