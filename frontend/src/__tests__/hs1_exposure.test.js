/** Headscale H1: the exposure line names this NAS's own remote access server when it runs. */
import { describe, it, expect, vi } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn() } }));
const ex = await import('../components/exposure-line.js');

describe('the own remote access server in the exposure line', () => {
  it('is named first among what is on the internet', () => {
    expect(ex.publicParts({ own_server: true })).toBe(
      'the sign-in server for your private network (ports 443 and 3478)'
    );
    expect(ex.publicParts({ own_server: true, share_links: true })).toBe(
      'the sign-in server for your private network (ports 443 and 3478), share links'
    );
    expect(ex.exposureText({ level: 'public', own_server: true }).sentence).toBe(
      'On the internet: the sign-in server for your private network (ports 443 and 3478).'
    );
    expect(ex.publicParts({ own_server: false })).toBe('');
  });
});
