/** NFEAT-7: Calendar (an app since D2) shows the family calendar as a link, and the family card says how to add it. */
import { describe, it, expect, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn() },
  auth: { getToken: () => '' },
  pageHeaders: () => ({}),
}));

import { settingsHtml } from '../components/calendar-app/cal-settings.js';
import { navHtml } from '../components/calendar-app/cal-views.js';
import { familyCalendarBody } from '../components/family-calendar.js';

const state = {
  day: '2026-12-10',
  mini: '2026-12-10',
  view: 'week',
  settingsTab: 'me',
  data: { calendars: [], prefs: {}, me: { id: 'u', name: 'Sam', kind: 'adult', admin: false }, deleted: 0 },
  feedList: [
    { id: 'a', name: 'Familie', provider: 'family', color: 'amber' },
    { id: 'b', name: 'Work', provider: 'google', error: 'Not reachable' },
  ],
  hidden: new Set(),
};

describe('the family calendar on the desktop (NFEAT-7)', () => {
  it('lists the links in Settings and among the calendars to show, read only', () => {
    document.body.innerHTML = `<div>${settingsHtml(state)}</div><nav>${navHtml(state, '2026-12-10')}</nav>`;
    const rows = [...document.querySelectorAll('[data-calx-card~="calendars"] .calx-srow')].map((r) =>
      r.textContent.replace(/\s+/g, ' ').trim()
    );
    expect(rows[0]).toMatch(/^Familie ?Subscribed link$/);
    expect(rows[1]).toMatch(/^Work ?Subscribed link · could not be read$/);
    expect(document.querySelector('[data-calx-delfeed="a"]').getAttribute('aria-label')).toBe('Remove Familie');
    expect(document.querySelector('[data-calx-show="feed:a"]').textContent).toContain('Subscribed · read only');
    expect(document.querySelector('[data-calx-show="feed:a"] .calx-box').classList.contains('calc-amber')).toBe(true);
  });

  it('tells how to show it on the desktop', () => {
    const box = familyCalendarBody(
      { installed: true, running: true, server: 's:8093', caldav: 'http://s:8093/remote.php/dav' },
      () => {}
    );
    expect(box.textContent).toContain('in Kiboto’s Calendar app, open the gear, choose Add a link… and paste it');
  });
});
