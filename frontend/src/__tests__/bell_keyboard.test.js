// Activity finding 25, kept by the Notification Center (notifcv-a): every entry is reached and opened
// by keyboard: its card's buttons are buttons, the groups under Earlier say whether they are open.
import { describe, it, expect } from 'vitest';
import { state } from '../state.js';
import {
  renderNotificationCenter,
  markEventChecked,
  resetCheckedEventsState,
} from '../components/dock/notifications.js';

describe('the bell by keyboard', () => {
  it('cards hold real buttons, and a group under Earlier opens and says so', async () => {
    resetCheckedEventsState();
    document.body.innerHTML =
      '<div id="notif-center-panel" style="display:flex"><div id="notif-center-list"></div></div>';
    const read = { id: 2, ts: 1762800000, level: 'warning', title: 'Fan slow', message: 'fan 2', link: 'power' };
    state.latestStats = {
      events: [
        { id: 1, ts: 1762900000, level: 'critical', title: 'Drive failed', message: 'sda', link: 'drives' },
        read,
      ],
    };
    markEventChecked(read);
    await renderNotificationCenter();
    const buttons = [...document.querySelectorAll('.ncx-card button')];
    expect(buttons.length).toBeGreaterThan(0);
    for (const b of buttons) expect(b.tagName).toBe('BUTTON');
    const grp = /** @type {HTMLElement} */ (document.querySelector('.ncx-grp'));
    expect(grp.getAttribute('aria-expanded')).toBe('false');
    grp.click();
    expect(document.querySelector('.ncx-grp').getAttribute('aria-expanded')).toBe('true');
    expect(document.querySelector('[data-ncx-open]')?.textContent).toContain('Fan slow');
  });
});
