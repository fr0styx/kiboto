/** A11-QA-5: an app manager's terminal into a plain app asks for an administrator's password too; the
 *  dialog then says "Terminal", not "Open a root terminal?", and the server's sentence says why. */
import { describe, it, expect, vi, beforeEach } from 'vitest';

const asked = [];
let answer = null;
vi.mock('../components/elevation-password.js', async (orig) => {
  const real = await orig();
  return {
    ...real,
    askElevationPassword: vi.fn(async (info, attempt, words) => {
      asked.push({ info, words });
      return answer === null ? null : attempt({ current_password: 'pw', admin_name: 'admin' });
    }),
  };
});
const posts = [];
vi.mock('../api.js', async (orig) => {
  const real = await orig();
  return {
    ...real,
    api: {
      post: vi.fn(async (url, body) => {
        posts.push(body);
        if (!body.current_password) {
          throw Object.assign(new Error('needs'), {
            error: 'elevation_needs_password',
            body: { error: 'elevation_needs_password', reasons: answer?.reasons || [], app: 'web' },
          });
        }
        return { permit: 'pm-1' };
      }),
    },
  };
});

const { terminalPermit } = await import('../components/container-modal.js');

describe('a terminal permit (A11-QA-5)', () => {
  beforeEach(() => {
    asked.length = 0;
    posts.length = 0;
  });

  it('a plain app: the dialog is titled Terminal, and the permit comes after the password', async () => {
    answer = { reasons: [] };
    expect(await terminalPermit('web')).toBe('pm-1');
    expect(asked[0].words.title).toBe('Terminal');
    expect(asked[0].words.serverBody).toBe(true);
    expect(posts[1]).toMatchObject({ current_password: 'pw', admin_name: 'admin' });
  });

  it('an app with host powers keeps the root-shell question', async () => {
    answer = { reasons: ['privileged'] };
    expect(await terminalPermit('web')).toBe('pm-1');
    expect(asked[0].words.title).toBe('Open a root terminal?');
  });

  it('cancelled: no permit', async () => {
    answer = null;
    expect(await terminalPermit('web')).toBe('');
  });
});
