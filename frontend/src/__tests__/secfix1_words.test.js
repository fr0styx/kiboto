import { describe, it, expect, vi } from 'vitest';

vi.mock('../i18n.js', async (orig) => ({ ...(await orig()), getLanguage: () => 'de' }));

import { explain } from '../error-text.js';
import { signinSentence } from '../components/history-signins.js';

describe('secfix1: the words for two security answers', () => {
  it('removing a phone password reads as a sentence in the security log', () => {
    expect(signinSentence({ event_type: 'api_token.removed', actor_username: 'sam' })).toBe(
      'sam removed an access token'
    );
  });

  it("the Calendar window says why a new event can't be added past the cap", () => {
    const msg = explain('At most 20,000 events and tasks each.', 'calendar_full', { code: 409 });
    expect(msg).toContain('20,000 events and tasks');
    expect(msg).not.toBe(explain('x', 'no_such_slug', { code: 409 }));
  });
});
