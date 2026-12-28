// Restarting and turning off from Kiboto's own page: it says only what it knows and comes back by itself.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

let post;
let get;
vi.mock('../api.js', () => ({
  api: { get: (...a) => get(...a), post: (...a) => post(...a) },
}));
vi.mock('../route-access.js', () => ({ currentUser: () => ({ scopes: ['system:power'] }), hasScope: () => true }));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn() }));

import { showConfirmToast, showToast } from '../toast.js';
import { _resetStaleBuildForTesting, noteServerBuild, offerReload } from '../stale-build.js';
import { answerLost, askHealth, askPower, nav, pageSteps, pageWords, POLL_MS } from '../components/restart-page.js';
import { renderPowerSwitch } from '../components/management/power-switch.js';
import { baysFrom, machinePicture } from '../components/kiboto-machine.js';

const UP = { status: 'ok', build: 'aaaaaaaaaaaa', run: 'r1', version: '2.2.0' };
const TB = 1000 ** 4;
let health;
let reload;
const page = () => document.querySelector('dialog.rpage');
const stage = () => page()?.dataset.stage;
const buttons = () => [...page().querySelectorAll('.rpage-acts button')].map((b) => b.textContent);
const later = (ms) => vi.advanceTimersByTimeAsync(ms);
/** Asks, with the person saying yes: the page opens, then the server's answer comes. */
const said = (result) => async (_url, _body, opts) => {
  opts.onConfirmed();
  if (result instanceof Error) throw result;
  return result || { status: 'ok' };
};
const err = (error, message = error, extra = {}) => Object.assign(new Error(message), { error, ...extra });

beforeEach(() => {
  vi.useFakeTimers();
  vi.clearAllMocks();
  _resetStaleBuildForTesting();
  document.body.innerHTML = '';
  health = UP;
  window.fetch = vi.fn(async () => {
    if (!health) throw new TypeError('Failed to fetch');
    return { ok: true, status: 200, json: async () => health };
  });
  get = vi.fn(async () => ({ bays: [{ disk: { size_bytes: 8 * TB } }, { disk: null }], nvme_slots: [] }));
  post = vi.fn(said());
  reload = vi.fn();
  nav.reload = reload;
});
afterEach(() => {
  vi.useRealTimers();
});

describe('a restart that was asked for', () => {
  it('shows nothing until the person agreed, and nothing when they did not', async () => {
    post = vi.fn(async () => {
      expect(page()).toBeNull();
      throw err('cancelled');
    });
    expect(await askPower('reboot')).toBe(false);
    expect(page()).toBeNull();
    expect(showToast).not.toHaveBeenCalled();
  });

  it('says what it sees, step by step, and carries on when the same version is back', async () => {
    noteServerBuild(UP.build);
    const online = vi.fn();
    window.addEventListener('kiboto:online', online);
    expect(await askPower('reboot')).toBe(true);
    expect(post).toHaveBeenCalledWith('/api/system/reboot', {}, expect.objectContaining({ confirmed: false }));
    expect(stage()).toBe('closing');
    health = null;
    await later(POLL_MS * 3);
    expect(stage()).toBe('away');
    expect(page().querySelector('.is-done').textContent).toContain('Closing down');
    expect(page().querySelector('[aria-current="step"]').textContent).toContain('Starting up');
    expect(offerReload(window)).toBe(false); // no "Kiboto was updated" over it
    health = { ...UP, run: 'r2' };
    await later(POLL_MS * 2);
    expect(page()).toBeNull();
    expect(reload).not.toHaveBeenCalled();
    expect(online).toHaveBeenCalled();
    expect(showToast).toHaveBeenCalledWith('Kiboto is back.', 'success');
    expect(showConfirmToast).not.toHaveBeenCalled();
    window.removeEventListener('kiboto:online', online);
  });

  it('notices a restart so quick that no look found it away', async () => {
    await askPower('kiboto');
    expect(page().textContent).toContain('Apps and shared folders keep running, except WebDAV');
    health = { ...UP, run: 'r2' };
    await later(POLL_MS + 10);
    expect(page()).toBeNull();
  });

  it('loads the page again when another version answers', async () => {
    noteServerBuild(UP.build);
    await askPower('reboot');
    health = { ...UP, run: 'r2', build: 'bbbbbbbbbbbb' };
    await later(POLL_MS + 10);
    expect(reload).toHaveBeenCalledTimes(1);
    expect(showConfirmToast).not.toHaveBeenCalled();
  });

  it('one lost answer is no restart', async () => {
    await askPower('reboot');
    health = null;
    await later(POLL_MS + 10);
    health = UP;
    await later(POLL_MS);
    expect(stage()).toBe('closing');
  });

  it('says that it takes long, keeps trying, and Try again looks at once', async () => {
    await askPower('reboot');
    health = null;
    await later(260000);
    expect(stage()).toBe('long');
    expect(page().textContent).toContain('This takes longer than usual');
    expect(buttons()).toEqual(['Try again', 'Load the page again']);
    health = { ...UP, run: 'r2' };
    page().querySelector('.rpage-acts button').click();
    await later(10);
    expect(page()).toBeNull();
  });

  it('says so when Kiboto never went down, and Try again asks the person again', async () => {
    await askPower('reboot');
    await later(130000);
    expect(stage()).toBe('stuck');
    expect(buttons()).toEqual(['Try again', 'Back to Kiboto']);
    // the page is dark in every theme: a plain button turns solid white in the light one
    expect(document.querySelector('.rpage-acts button:last-child').classList.contains('is-ghost')).toBe(true);
    page().querySelector('.rpage-acts button').click();
    await later(10);
    expect(post).toHaveBeenCalledTimes(2);
    expect(post.mock.calls[1][2].confirmed).toBe(false);
    expect(stage()).toBe('closing');
  });

  it('says why when the restart did not start, and goes back', async () => {
    post = vi.fn(said(err('', 'exit 1', { status: 502, body: { error: 'error', detail: 'exit 1', code: 502 } })));
    expect(await askPower('reboot')).toBe(false);
    expect(stage()).toBe('failed');
    expect(page().textContent).toContain('The restart did not start');
    expect(page().textContent).toContain('exit 1');
    page().querySelectorAll('.rpage-acts button')[1].click();
    expect(page()).toBeNull();
    noteServerBuild('aaaaaaaaaaaa');
    expect(noteServerBuild('cccccccccccc')).toBe(true); // the offer works again
  });

  it('a lost answer means it is going down, not that it failed', async () => {
    post = vi.fn(async (_u, _b, opts) => {
      opts.onConfirmed();
      health = null;
      throw new TypeError('Failed to fetch');
    });
    expect(await askPower('reboot')).toBe(true);
    await later(POLL_MS * 3);
    expect(stage()).toBe('away');
  });

  it('a refusal before anything started is a short message', async () => {
    post = vi.fn(async () => {
      throw err('power_not_here', 'No host command is mounted.');
    });
    expect(await askPower('reboot')).toBe(false);
    expect(page()).toBeNull();
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('No host command is mounted.'), 'error');
  });

  it('waits until a start that is not well yet has settled', async () => {
    await askPower('reboot');
    health = { ...UP, run: 'r2', status: 'degraded' };
    await later(POLL_MS * 3);
    expect(page()).not.toBeNull();
    await later(40000);
    expect(page()).toBeNull();
  });
});

describe('a proxy in between', () => {
  const gave502 = (body = null, status = 502) => err('error', `HTTP ${status}`, { status, body });

  it('knows an answer that is not Kiboto’s own', () => {
    for (const status of [502, 504, 520, 522, 524]) expect(answerLost(gave502(null, status))).toBe(true);
    expect(answerLost(gave502({ status: 502, error: 'Bad gateway' }))).toBe(true);
    expect(answerLost(gave502({ error: 'error', detail: 'exit 1', code: 502 }))).toBe(false);
    expect(answerLost(gave502(null, 500))).toBe(false);
  });

  it('that gave up waiting is no refusal: one request, and the desktop at the end', async () => {
    post = vi.fn(said(gave502(null, 504)));
    expect(await askPower('reboot', { machines: 1 })).toBe(true);
    await later(400000); // a virtual machine that ignores the request is given minutes
    expect(stage()).toBe('closing');
    health = null;
    await later(POLL_MS * 3);
    expect(stage()).toBe('away');
    health = { ...UP, run: 'r2' };
    await later(POLL_MS * 2);
    expect(page()).toBeNull();
    expect(post).toHaveBeenCalledTimes(1);
  });

  it('answering health itself is not Kiboto; a Kiboto that is not well is', async () => {
    health = { status: 502, message: 'Bad gateway' };
    expect(await askHealth()).toBeNull();
    health = { status: 'degraded', version: '2.2.0', run: 'r1' };
    expect((await askHealth()).run).toBe('r1');
  });

  it('“did not start” goes away when Kiboto goes down or comes back after all', async () => {
    const no = err('error', 'exit 1', { status: 502, body: { error: 'error', detail: 'exit 1', code: 502 } });
    post = vi.fn(said(no));
    await askPower('reboot');
    expect(stage()).toBe('failed');
    await later(POLL_MS * 5);
    expect(stage()).toBe('failed'); // still the same start
    health = null;
    await later(POLL_MS * 3);
    expect(stage()).toBe('away');
    health = UP; // only slow to answer: what Kiboto said still holds
    await later(POLL_MS * 2);
    expect(stage()).toBe('failed');
    expect(page().textContent).toContain('exit 1');
    health = { ...UP, run: 'r2' };
    await later(POLL_MS * 2);
    expect(page()).toBeNull();
  });
});

describe('a page that did not see how it began', () => {
  /** The look before the question gets no answer; the ones after it do. */
  const blindStart = () => {
    const answers = window.fetch;
    let first = true;
    window.fetch = vi.fn(async (...a) => {
      if (first) {
        first = false;
        throw new TypeError('Failed to fetch');
      }
      return answers(...a);
    });
  };

  it('does not offer a second restart after it slept through the first', async () => {
    blindStart();
    await askPower('reboot');
    vi.setSystemTime(Date.now() + 300000); // the phone sleeps: no timer runs
    health = { ...UP, run: 'r2' };
    await later(POLL_MS + 10);
    expect(stage()).toBe('unsure');
    expect(page().textContent).toContain('cannot tell');
    expect(buttons()).toEqual(['Load the page again']);
    await later(300000);
    expect(buttons()).toEqual(['Load the page again']);
  });

  it('learns which start it is while the request is still being answered', async () => {
    blindStart();
    let answer;
    post = vi.fn(
      (_u, _b, opts) =>
        new Promise((resolve) => {
          opts.onConfirmed();
          answer = resolve;
        })
    );
    const asked = askPower('reboot');
    await later(POLL_MS * 2);
    answer({ status: 'ok' });
    await asked;
    health = { ...UP, run: 'r2' }; // so quick that no look found it away
    await later(POLL_MS + 10);
    expect(page()).toBeNull();
  });
});

describe('turning off', () => {
  it('says it is off and promises no return', async () => {
    await askPower('shutdown', { machines: 2 });
    expect(page().textContent).toContain('The virtual machines are closed first');
    expect(page().querySelector('.km-light.is-off')).not.toBeNull();
    health = null;
    await later(POLL_MS * 7);
    expect(stage()).toBe('off');
    expect(page().textContent).toContain('Turned off');
    expect(page().textContent).toContain('power button');
    expect(page().textContent).not.toMatch(/opens again|by itself/);
    expect(buttons()).toEqual(['Load the page again']);
    page().querySelector('.rpage-acts button').click();
    expect(reload).toHaveBeenCalledTimes(1);
  });
});

describe('restart only Kiboto', () => {
  it('names the work it would cut off, and goes on only when told to', async () => {
    post = vi.fn(async (_u, body, opts) => {
      if (!body.anyway) throw err('busy_jobs', 'busy', { body: { busy: [{ name: 'Backing up Photos' }] } });
      opts.onConfirmed();
      return { status: 'ok' };
    });
    showConfirmToast.mockImplementationOnce((_t, _m, _yes, no) => no());
    expect(await askPower('kiboto')).toBe(false);
    expect(showConfirmToast.mock.calls[0][1]).toContain('Backing up Photos');
    showConfirmToast.mockImplementationOnce((_t, _m, yes) => yes());
    expect(await askPower('kiboto')).toBe(true);
    expect(post).toHaveBeenLastCalledWith('/api/system/restart-kiboto', { anyway: true }, expect.anything());
  });
});

describe('work that is running', () => {
  const busy = () => err('busy_jobs', 'busy', { status: 409, body: { busy: [{ name: 'Backing up Photos' }] } });

  it('asks about the machine once the page is open, over Kiboto, and goes on without asking twice', async () => {
    post = vi.fn(async (_u, body, opts) => {
      opts.onConfirmed();
      if (!body.anyway) throw busy();
      return { status: 'ok' };
    });
    showConfirmToast.mockImplementationOnce((_t, msg, yes, _no, o) => {
      expect(page()).toBeNull();
      expect(msg).toBe('Still running: Backing up Photos. Restart this machine anyway?');
      expect(o.okText).toBe('Restart anyway');
      yes();
    });
    expect(await askPower('reboot')).toBe(true);
    expect(post).toHaveBeenLastCalledWith(
      '/api/system/reboot',
      { anyway: true },
      expect.objectContaining({ confirmed: true })
    );
    expect(stage()).toBe('closing');
  });

  it('has its own words for turning off', async () => {
    post = vi.fn(said(busy()));
    showConfirmToast.mockImplementationOnce((_t, msg, _yes, no, o) => {
      expect(msg).toContain('Turn this machine off anyway?');
      expect(o.okText).toBe('Turn off anyway');
      no();
    });
    expect(await askPower('shutdown')).toBe(false);
    expect(page()).toBeNull();
  });

  it('package work is not offered “anyway”: the page says why it waits', async () => {
    const why = 'This machine is installing updates or system software.';
    post = vi.fn(said(err('package_work', why, { status: 409, body: { error: 'package_work', detail: why } })));
    expect(await askPower('reboot')).toBe(false);
    expect(showConfirmToast).not.toHaveBeenCalled();
    expect(stage()).toBe('failed');
    expect(page().textContent).toContain(why);
    expect(buttons()).toEqual(['Try again', 'Back to Kiboto']);
  });
});

describe('the words and the drawing', () => {
  it('names only steps it can see', () => {
    expect(pageSteps('reboot', 'away', 2).map((s) => s.name)).toEqual([
      'Closing virtual machines',
      'Starting up',
      'Ready',
    ]);
    expect(pageSteps('shutdown', 'closing').map((s) => s.name)).toEqual(['Closing down', 'Off']);
    expect(pageSteps('kiboto', 'ready', 2).every((s) => s.state === 'done')).toBe(true);
    for (const kind of ['reboot', 'shutdown', 'kiboto'])
      for (const at of ['closing', 'away', 'long', 'stuck', 'off'])
        expect(pageWords(kind, at).join(' ')).not.toMatch(/\d|minute|second/);
  });

  it('draws the drives this machine reports, and plain bays otherwise', () => {
    const bays = baysFrom({
      bays: [{ disk: { size_bytes: 8 * TB } }, { disk: null }],
      nvme_slots: [{ disk: { role: 'os', size_bytes: TB } }, { disk: { role: 'data' } }],
    });
    expect(bays).toEqual([
      { kind: 'drive', text: '8 TB' },
      { kind: 'empty', text: 'Free' },
      { kind: 'system', text: 'Kiboto' },
    ]);
    expect(baysFrom(null).every((b) => b.kind === 'empty' && !b.text)).toBe(true);
    expect(baysFrom({ bays: Array.from({ length: 24 }, () => ({ disk: null })) })).toHaveLength(5);
    document.body.innerHTML = machinePicture('sleep', bays, 'wait');
    expect(document.querySelectorAll('.km-bay')).toHaveLength(3);
    expect(document.querySelector('.km').textContent).toContain('8 TB');
    document.body.innerHTML = machinePicture(
      'happy',
      Array.from({ length: 8 }, () => ({ kind: 'drive', text: '16 TB' }))
    );
    expect(document.querySelector('.km-bay').querySelectorAll('tspan')).toHaveLength(2);
    // eight narrow bays: sizes fit, a longer word would run over the sides and is left out
    const eight = [
      ...Array.from({ length: 6 }, () => ({ kind: 'drive', text: '8 TB' })),
      { kind: 'empty', text: 'Libre' },
    ];
    document.body.innerHTML = machinePicture('happy', [...eight, { kind: 'system', text: 'Kiboto' }]);
    expect(document.querySelector('.km').textContent).toContain('TB');
    expect(document.querySelector('.km').textContent).not.toMatch(/Libre|Kiboto/);
    expect(document.querySelectorAll('.km-bay')).toHaveLength(8);
  });
});

describe('the buttons under System', () => {
  const drawn = async (kiboto) => {
    get = vi.fn(async (url) =>
      url === '/api/system/power-actions'
        ? { reboot: { ok: true }, shutdown: { ok: true }, kiboto: { ok: kiboto }, machines: 0 }
        : {}
    );
    document.body.innerHTML = '<section id="ps"></section>';
    await renderPowerSwitch(document.getElementById('ps'));
    return [...document.querySelectorAll('[data-power-action]')].map((b) => b.dataset.powerAction);
  };

  it('open the page: the machine, only Kiboto, or turning off', async () => {
    expect(await drawn(true)).toEqual(['reboot', 'kiboto', 'shutdown']);
    document.querySelector('[data-power-action="kiboto"]').click();
    await vi.waitFor(() => expect(page()).not.toBeNull());
    expect(post).toHaveBeenCalledWith('/api/system/restart-kiboto', expect.anything(), expect.anything());
    expect(page().textContent).toContain('Apps and shared folders keep running, except WebDAV.');
  });

  it('offer Restart only Kiboto on Kiboto OS alone', async () => {
    expect(await drawn(false)).toEqual(['reboot', 'shutdown']);
  });
});
