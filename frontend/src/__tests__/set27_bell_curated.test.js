/** SET-27 rest, kept by the Notification Center (notifcv-a): the bell is the curated view (what needs
 *  a look), and a way to all of it (Activity). */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { state } from '../state.js';
import { renderNotificationCenter, resetCheckedEventsState } from '../components/dock/notifications.js';

const open = () => {
  resetCheckedEventsState();
  document.body.innerHTML =
    '<div id="notif-center-panel" style="display:flex"><div id="notif-center-list"></div></div>';
};

describe('the bell (SET-27 rest)', () => {
  it('with nothing to look at, it says so and where everything else is', async () => {
    open();
    state.latestStats = { events: [{ id: 'a', ts: 1, level: 'info', title: 'Zip made' }] };
    await renderNotificationCenter();
    expect(document.getElementById('notif-center-list')?.textContent).toContain(
      'Nothing needs a look. Everything that happened is in Activity.'
    );
  });

  it('lists a problem, and has no filter code left without buttons', async () => {
    open();
    state.latestStats = { events: [{ id: 'b', ts: 2, level: 'error', title: 'Backup failed' }] };
    await renderNotificationCenter();
    expect(document.getElementById('notif-center-list')?.textContent).toContain('Backup failed');
    const src = readFileSync(resolve(__dirname, '../components/dock/notifications.js'), 'utf8');
    expect(src).not.toContain('notif-filter-btn');
  });

  it('the footer opens Activity, where everything that happened is', async () => {
    open();
    state.latestStats = { events: [] };
    await renderNotificationCenter();
    expect(document.querySelector('[data-ncx="activity"]')?.textContent).toBe('Open Activity ›');
    const html = readFileSync(resolve(__dirname, '../../index.html'), 'utf8');
    expect(html).not.toContain('Everything that happened: the Event Log');
  });
});
