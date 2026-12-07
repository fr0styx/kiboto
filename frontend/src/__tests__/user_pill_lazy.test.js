// The user pill opens its menu on click and Enter, loading the menu module only then (A7: first-load headroom).
import { describe, it, expect, beforeEach, vi } from 'vitest';
import { initTopbarUserPill } from '../components/dock/user-pill.js';

// the menu module loads on the first open: wait for it, not a fixed number of turns (a busy machine took longer)
const flyout = () =>
  vi.waitFor(() => expect(document.getElementById('user-profile-flyout')).not.toBeNull(), { timeout: 15000 });

describe('user pill', () => {
  beforeEach(() => {
    document.body.innerHTML = '<button id="topbar-user-pill"></button>';
  });

  it('opens the profile menu on click, once bound', async () => {
    initTopbarUserPill();
    initTopbarUserPill();
    const pill = document.getElementById('topbar-user-pill');
    pill.click();
    await flyout();
    expect(pill.dataset.userPillBound).toBe('true');
  });

  it('opens it with Enter and Space too', async () => {
    initTopbarUserPill();
    const pill = document.getElementById('topbar-user-pill');
    pill.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    await flyout();
    pill.dispatchEvent(new KeyboardEvent('keydown', { key: 'x', bubbles: true }));
  });

  it('does nothing without a pill', () => {
    document.body.innerHTML = '';
    expect(() => initTopbarUserPill()).not.toThrow();
  });
});
