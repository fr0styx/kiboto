// P1: captions are made on this Kiboto only. A speech server elsewhere gets no sound: the player's
// subtitles menu says captions are off, and Kib's speech card says films get none from it.
import { describe, it, expect, vi } from 'vitest';

vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn(), showPromptToast: vi.fn() }));
const { createCaptions, errorText } = await import('../components/player/captions.js');
const { captionsNote, showCaptionsNote } = await import('../components/management/kib-privacy.js');

function fakeSubs(text = false) {
  const s = { extra: null };
  return Object.assign(s, {
    hasText: () => text,
    addExtra: (x) => (s.extra = x),
    addSidecar: () => {},
    showButton: () => {},
  });
}

describe('captions with a speech server elsewhere', () => {
  it('the menu says captions are off instead of offering them', async () => {
    const subs = fakeSubs(false);
    const P = { path: '/mnt/user/Films/a.mkv', announce: vi.fn() };
    const c = createCaptions(P, subs, { get: async () => ({ available: false, why: 'not_here', job: null }) });
    await c.load();
    expect(c.state.why).toBe('not_here');
    expect(subs.extra.shown()).toBe(true);
    const items = subs.extra.items();
    expect(items.map((i) => i.key)).toEqual(['cap-not-here']);
    expect(items[0].label).toContain('not on this Kiboto');
    items[0].onSelect();
    expect(P.announce).toHaveBeenCalledWith(items[0].label);
    c.destroy();

    const withText = fakeSubs(true);
    const c2 = createCaptions(P, withText, { get: async () => ({ available: false, why: 'not_here', job: null }) });
    await c2.load();
    expect(withText.extra.shown()).toBe(false); // the film has subtitles: nothing to say
    c2.destroy();
  });

  it('a job stopped because the server moved away says why', () => {
    expect(errorText({ error_key: 'captions_not_here', error: 'x' })).toContain('speech server on this Kiboto');
  });

  it("Kib's speech card explains where captions come from and warns when films get none", () => {
    expect(captionsNote('').warn).toBe('');
    expect(captionsNote('no_server').warn).toBe('');
    expect(captionsNote('').help).toContain('on this Kiboto');
    expect(captionsNote('not_here').warn).toContain('no sound of a film is sent');
    const el = document.createElement('p');
    showCaptionsNote(el, 'not_here');
    expect(el.querySelector('.ai-captions-warn')?.textContent).toContain('not on this Kiboto');
    showCaptionsNote(el, '');
    expect(el.querySelector('.ai-captions-warn')).toBeNull();
    expect(el.textContent).toContain('faster-whisper');
    expect(() => showCaptionsNote(null, '')).not.toThrow();
  });
});
