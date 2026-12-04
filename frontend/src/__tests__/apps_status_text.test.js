import { describe, it, expect, afterEach } from 'vitest';
import { statusLine, statusText } from '../components/app-condition.js';
import { setLanguage } from '../i18n.js';

afterEach(async () => {
  await setLanguage('en');
});

describe("Docker's status line in the person's language", () => {
  it('says when an app started and how long ago one stopped', () => {
    expect(statusText('Up 9 minutes')).toBe('Started 9 minutes ago');
    expect(statusText('Up About an hour')).toBe('Started 1 hour ago');
    expect(statusText('Up Less than a second')).toBe('Started 1 second ago');
    expect(statusText('Up 2 days (healthy)')).toBe('Started 2 days ago · health check OK');
    expect(statusText('Up 3 hours (Paused)')).toBe('Started 3 hours ago');
    expect(statusText('Up 5 seconds (health: starting)')).toBe('Started 5 seconds ago');
    expect(statusText('Exited (1) 2 hours ago')).toBe('2 hours ago');
    expect(statusText('Exited (0) About a minute ago')).toBe('1 minute ago');
    expect(statusText('Created')).toBe('');
    expect(statusText('')).toBe('');
  });

  it("never shows Docker's own English: a restart's time is said, anything else is left out", () => {
    expect(statusText('Restarting (1) 5 seconds ago')).toBe('5 seconds ago');
    expect(statusText('Removal In Progress')).toBe('');
    expect(statusText('Dead')).toBe('');
    expect(statusText('Up forever')).toBe('');
  });

  it("says a whole app's own line as it is, and a part's Docker line in words", () => {
    expect(statusLine({ __app: true, status: '2 of 3 parts running.' })).toBe('2 of 3 parts running.');
    expect(statusLine({ status: 'Up 9 minutes' })).toBe('Started 9 minutes ago');
    expect(statusLine(null)).toBe('');
  });

  it('is grammatical in German', async () => {
    await setLanguage('de');
    expect(statusText('Up 2 days')).toBe('Gestartet vor 2 Tagen');
    expect(statusText('Exited (1) 2 hours ago')).toBe('vor 2 Stunden');
    expect(statusText('Restarting (1) 5 seconds ago')).toBe('vor 5 Sekunden');
    expect(statusText('Removal In Progress')).toBe('');
  });
});

describe("Docker's line is only a tooltip", () => {
  it('a row and a card keep the raw line in the title, never in the text', async () => {
    const { buildContainerRowInner } = await import('../components/docker-table.js');
    const c = { id: 'abc', name: 'old', state: 'removing', status: 'Removal In Progress', ports: [] };
    const tr = document.createElement('tr');
    tr.innerHTML = buildContainerRowInner(c, 'nas.local');
    expect(tr.querySelector('.docker-condition').getAttribute('title')).toBe('Removal In Progress');
    expect(tr.querySelector('.docker-status-text').textContent).toBe('');
    expect(tr.textContent).not.toContain('Removal In Progress');
  });
});

describe('a card keeps the raw line in its tooltip', () => {
  it('says the state in words with Docker’s line in the title', async () => {
    const { cardInner } = await import('../components/apps-cards.js');
    const el = document.createElement('div');
    el.innerHTML = String(
      cardInner({ id: 'x', name: 'helper', state: 'running', status: 'Up 2 hours' }, 'nas.local', null)
    );
    expect(el.querySelector('.docker-condition').getAttribute('title')).toBe('Up 2 hours');
    expect(el.querySelector('.cw-card-why').textContent).toBe('Started 2 hours ago');
  });
});
