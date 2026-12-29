// oslogs-1: Settings › System › Services and logs: what the page says about a service, what it asks before
// a restart, and how the log is folded, searched, paged, followed and saved.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const api = { get: vi.fn(), post: vi.fn(), downloadBlob: vi.fn() };
const asked = [];
const showToast = vi.fn();
const askPower = vi.fn();
const copyText = vi.fn();
vi.mock('../api.js', () => ({ api }));
vi.mock('../components/restart-page.js', () => ({ askPower }));
vi.mock('../utils.js', async (real) => ({ ...(await real()), copyText }));
vi.mock('../toast.js', async (real) => ({
  ...(await real()),
  showToast,
  showConfirmToast: (title, msg, ok, _no, options) => {
    asked.push({ title, msg, ok, options });
    document.body.insertAdjacentHTML('beforeend', '<div id="confirm-toast-msg"></div>');
  },
}));

const { failedHtml, renderServicesPage, servicesHtml } = await import('../components/management/services-page.js');
const log = await import('../components/management/services-log.js');

const M = 1e6;
const NOW = new Date(2026, 5, 15, 16, 20).getTime();
const at = (h, m = 0, s = 0) => new Date(2026, 5, 15, h, m, s).getTime() * 1000;
const service = (id, over = {}) => ({
  id,
  unit: `${id}.service`,
  label: id,
  category: 'core',
  state: 'running',
  since: at(9) / M,
  changed: at(9) / M,
  restarts: 0,
  restartable: true,
  ...over,
});
const seen = (services, over = {}) => ({ managed: true, services, others: [], others_running: 48, ...over });
const line = (text, over = {}) => ({ at: at(14, 14, 6), part: 'docker', who: 'dockerd', level: 4, text, ...over });
const said = (rows, over = {}) => ({ rows, ended: true, before: 0, skip: 0, looked: rows.length, slots: [], ...over });
const words = (markup) => {
  const el = document.createElement('div');
  el.innerHTML = String(markup).replaceAll('><', '> <');
  return el.textContent.replace(/\s+/g, ' ').trim();
};
const $ = (sel) => /** @type {any} */ (document.querySelector(sel));
const body = () => words($('#svl-body').innerHTML);

/** The server: the services, and one answer after another for the log. */
let answers = [];
let questions = [];
const serve = (data) =>
  api.get.mockImplementation(async (url) => {
    if (url.startsWith('/api/system/machine/log?')) {
      questions.push(Object.fromEntries(new URLSearchParams(url.split('?')[1])));
      const next = answers.length > 1 ? answers.shift() : answers[0];
      if (next instanceof Error) throw next;
      return next;
    }
    if (url === '/api/system/machine/services') return data;
    if (url === '/api/samba/sessions') return { available: true, session_count: 3 };
    if (url === '/api/docker/summary') return { available: true, running: 14 };
    return { managed: true, network_name: 'nas.local' };
  });
const openLogs = async (opts = {}) => {
  serve(seen([]));
  const host = $('#svl-body');
  host.dataset.view = 'logs';
  await log.renderLog(host, opts);
  return host;
};
const refusal = (error) => Object.assign(new Error('no'), { error });

beforeEach(() => {
  vi.useFakeTimers({ now: NOW, shouldAdvanceTime: true });
  asked.length = 0;
  answers = [said([])];
  questions = [];
  for (const f of [...Object.values(api), showToast, askPower, copyText]) f.mockReset();
  api.post.mockResolvedValue({});
  document.body.innerHTML =
    '<div class="management-window-body"><div id="services-logs-mount"><div id="svl-body"></div></div></div>';
});
afterEach(() => {
  log.stopLive();
  log.closeLine();
  vi.useRealTimers();
});

describe('the services', () => {
  it('says that all is well, and what each part is for', async () => {
    serve(
      seen([
        service('kiboto'),
        service('smbd', { category: 'shares' }),
        service('docker', { category: 'apps' }),
        service('kiboto-name', { category: 'network' }),
        service('ssh', { category: 'network', state: 'off', restartable: false }),
      ])
    );
    await renderServicesPage($('#services-logs-mount'));
    const text = body();
    for (const part of ['Everything is running.', '48 other parts', '3 devices connected', '14 apps run', 'nas.local'])
      expect(text).toContain(part);
    expect($('[data-svl-row="ssh"]').textContent).toContain('Off');
    expect($('[data-svl-restart="ssh"]')).toBeNull();
    expect($('[data-svl-restart="docker"]').getAttribute('aria-label')).toBe('Restart: Docker');
  });

  it('puts one that keeps stopping first, with why, what is missing and what helps', () => {
    const bad = service('kiboto-name', {
      state: 'stopping',
      restarts: 24,
      why: { since: at(14, 12) / M, help: 'port', lines: [{ at: at(14, 14, 6), text: 'Address already in use' }] },
    });
    const text = words(servicesHtml(seen([bad, service('kiboto')])));
    expect(text.indexOf('Name on the network keeps stopping')).toBe(0);
    expect(text).toMatch(/started again 24 times/);
    expect(text).toContain('Address already in use');
    expect(text).toContain('this then comes back by itself');
    expect(text).not.toContain('Everything is running');
  });

  it('shows a failed part of Debian by its own name, without a button that would be refused', () => {
    const other = {
      id: 'x',
      unit: 'x.service',
      description: 'Rotate <log> files',
      state: 'failed',
      changed: at(3) / M,
    };
    const markup = String(failedHtml(other));
    expect(markup).toContain('Rotate &lt;log&gt; files has stopped');
    expect(markup).not.toContain('data-svl-restart');
    expect(markup).toContain('data-svl-log="x"');
  });

  it('gives no advice it is not sure of', () => {
    const text = words(failedHtml(service('smbd', { state: 'failed', why: { help: '', lines: [], since: 0 } })));
    expect(text).not.toMatch(/Another program|disk is full|drives are connected/);
  });

  it('sends a pool that did not open to a restart of Kiboto', () => {
    const markup = String(failedHtml(service('kiboto-pools', { state: 'failed', restartable: false })));
    expect(markup).toContain('data-svl-restart="kiboto"');
  });

  it('asks before shared folders close, with how many devices are connected', async () => {
    serve(seen([service('smbd', { category: 'shares' })]));
    await renderServicesPage($('#services-logs-mount'));
    $('[data-svl-restart="smbd"]').click();
    await vi.waitFor(() => expect(asked).toHaveLength(1));
    expect(words(asked[0].msg)).toContain('3 devices are connected now');
    expect(api.post).not.toHaveBeenCalled();
    await asked[0].ok();
    expect(api.post).toHaveBeenCalledWith('/api/system/machine/services/smbd/restart');
    expect(showToast).toHaveBeenCalledWith('Windows and Mac was started again.', 'success');
  });

  it('restarts at once what nobody notices, and says when it did not start', async () => {
    serve(seen([service('chrony')]));
    api.post.mockRejectedValue(refusal('service_not_restarted'));
    await renderServicesPage($('#services-logs-mount'));
    $('[data-svl-restart="chrony"]').click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalled());
    expect(asked).toHaveLength(0);
    expect(showToast.mock.calls[0]).toEqual([expect.stringContaining('Its log says why.'), 'error']);
  });

  it('leaves Kiboto’s own restart to its waiting page', async () => {
    serve(seen([service('kiboto', { restartable: false })]));
    await renderServicesPage($('#services-logs-mount'));
    $('[data-svl-restart="kiboto"]').click();
    await vi.waitFor(() => expect(askPower).toHaveBeenCalledWith('kiboto'));
    expect(api.post).not.toHaveBeenCalled();
  });

  it('says so when the services could not be read, and asks again', async () => {
    api.get.mockRejectedValue(new Error('gone'));
    await renderServicesPage($('#services-logs-mount'));
    expect(body()).toContain('Couldn’t look at the services');
    serve(seen([service('kiboto')]));
    $('#svl-body button').click();
    await vi.waitFor(() => expect(body()).toContain('Everything is running.'));
  });

  it('opens one service’s log and comes back to it from a line', async () => {
    serve(seen([service('docker', { category: 'apps' })]));
    answers = [said([line('container will not be restarted')])];
    await renderServicesPage($('#services-logs-mount'));
    $('[data-svl-log="docker"]').click();
    await vi.waitFor(() => expect($('.svl-line')).not.toBeNull());
    expect(questions[0].service).toBe('docker');
    $('.svl-line').click();
    $('[data-line="service"]').click();
    await vi.waitFor(() => expect($('[data-svl-row="docker"]')?.classList.contains('is-here')).toBe(true));
  });
});

describe('the log', () => {
  it('folds the same problem over several looks, at its last time and with its first', () => {
    const one = { ...line('retry 4 of 9'), n: 3, first: at(14, 10) };
    const two = { ...line('retry 1 of 9', { at: at(13), level: 3 }), n: 2, first: at(12) };
    const rows = log.mergeFolded([one], [two, { ...line('other', { at: at(15) }), n: 1, first: at(15) }]);
    expect(rows.map((r) => r.text)).toEqual(['other', 'retry 4 of 9']);
    expect(rows[1]).toMatchObject({ n: 5, first: at(12), at: at(14, 14, 6), level: 3 });
  });

  it('counts problems into bars and names the busiest part', () => {
    const { from, step, values, busiest } = log.barsOf(
      [
        [at(14, 10) / M, 40],
        [at(3) / M, 2],
      ],
      at(0),
      at(16, 20)
    );
    expect(values.reduce((a, b) => a + b)).toBe(42);
    expect(values.length).toBeLessThanOrEqual(43);
    const start = from + busiest * step;
    expect(start <= at(14, 10) / M && at(14, 10) / M < start + step).toBe(true);
  });

  it('marks the word as text, whatever it holds', () => {
    const shown = log.marked('a <b> (x) A <B>', '<b>').map(String).join('');
    expect(shown.match(/<mark/g)).toHaveLength(2);
    expect(shown).toContain('&lt;b&gt;');
  });

  it('starts with today’s problems and says when there are none', async () => {
    await openLogs();
    expect(questions[0]).toMatchObject({ level: 'problems', since: String(at(0)) });
    expect(body()).toContain('No problems since midnight');
    $('[data-svl-do="all"]').click();
    await vi.waitFor(() => expect(questions.at(-1).level).toBe('all'));
  });

  it('looks on by itself until something is found, from where the server stopped', async () => {
    const not = (before) => said([], { ended: false, before, skip: 2 });
    answers = [not(900), not(800), not(700), said([{ ...line('found'), n: 1, first: at(14) }])];
    await openLogs();
    expect(body()).toContain('No problems back to');
    $('[data-svl-do="more"]').click();
    await vi.waitFor(() => expect(body()).toContain('found'));
    expect(questions.slice(1).map((q) => [q.before, q.skip])).toEqual([
      ['900', '2'],
      ['800', '2'],
      ['700', '2'],
    ]);
  });

  it('drops the answer to an older question', async () => {
    await openLogs();
    let late;
    api.get.mockImplementationOnce(() => new Promise((resolve) => (late = resolve)));
    $('#svl-find').value = 'one';
    $('#svl-find').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
    answers = [said([{ ...line('second'), n: 1, first: at(14) }])];
    $('#svl-find').value = 'two';
    $('#svl-find').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
    await vi.waitFor(() => expect(body()).toContain('second'));
    late(said([{ ...line('first'), n: 1, first: at(14) }]));
    await vi.advanceTimersByTimeAsync(10);
    expect(body()).not.toContain('first');
  });

  it('waits a moment while the log is being read by others, then says so', async () => {
    answers = [refusal('log_busy'), said([])];
    await openLogs();
    expect(body()).toContain('No problems since midnight');
    answers = [refusal('log_busy')];
    $('[data-svl-do="all"]').click();
    await vi.advanceTimersByTimeAsync(4000);
    await vi.waitFor(() => expect(body()).toContain('is being read already'));
  });

  it('shows one bar’s time and then all of it again', async () => {
    const slots = [[at(14, 10) / M, 40]];
    answers = [said([{ ...line('x'), n: 40, first: at(14, 10) }], { slots })];
    await openLogs();
    $('[data-svl-do="busiest"]').click();
    await vi.waitFor(() => expect($('.svl-only')).not.toBeNull());
    expect(Number(questions[1].since)).toBeGreaterThan(at(13));
    expect(Number(questions[1].before)).toBeLessThan(at(15));
    $('.svl-only').click();
    await vi.waitFor(() => expect(questions[2]?.since).toBe(String(at(0))));
  });

  it('puts each time of the bars under its own bar', async () => {
    answers = [said([line('x', { at: at(12, 30) })], { slots: [[at(12, 30) / M, 3]] })];
    await openLogs();
    const bars = [...document.querySelectorAll('.svl-chart > span')];
    const slot = (at(12, 30) - at(0)) / M / 60 / bars.findIndex((bar) => bar.dataset.n !== '0'); // minutes a bar
    const minutes = (text) => {
      const [, h, m, half] = /(\d+):(\d+)\s*([AP]M)?/.exec(text);
      return (half ? (Number(h) % 12) + (half === 'PM' ? 12 : 0) : Number(h)) * 60 + Number(m);
    };
    const marks = [...document.querySelectorAll('.svl-axis > span')].slice(0, -1);
    expect(marks.length).toBe(3);
    for (const mark of marks) {
      const under = (parseFloat(mark.style.left) / 100) * bars.length * slot;
      expect(Math.abs(under - minutes(mark.textContent))).toBeLessThan(2);
    }
    expect(minutes(marks[2].textContent)).toBeGreaterThan(300);
  });

  it('never shows a piece of its own markup as text', async () => {
    const near = [
      line('exit', { at: at(14, 14, 5), n: 3, first: at(14, 12) }),
      line('before it', { level: 6, part: '', who: 'cron' }),
    ];
    answers = [said(near, { slots: [[at(14, 10) / M, 3]] })];
    await openLogs();
    expect($('.svl-line')).not.toBeNull();
    expect($('#services-logs-mount').textContent).not.toMatch(/[<>]/);
    $('[data-svl-do="all"], [data-svl-level="all"]').click();
    await vi.waitFor(() => expect(questions.at(-1).level).toBe('all'));
    await vi.waitFor(() => expect($('.svl-line')).not.toBeNull());
    expect($('#services-logs-mount').textContent).not.toMatch(/[<>]/);
    $('.svl-line').click();
    await vi.waitFor(() => expect($('.svl-near-head')).not.toBeNull());
    expect($('.svl-sheet').textContent).toContain('before it');
    expect($('.svl-sheet').textContent).not.toMatch(/[<>]/);
  });

  it('leaves the core out where the server gives only the listed services', async () => {
    await openLogs({ services: { ...seen([service('docker')]), whole_log: false } });
    expect($('option[value="docker"]')).not.toBeNull();
    expect($('option[value="kernel"]')).toBeNull();
  });

  it('writes a line’s time as text, and shows no bars for the first minutes of a day', async () => {
    vi.setSystemTime(new Date(2026, 5, 15, 0, 12).getTime());
    answers = [said([line('early', { at: at(0, 5, 9), n: 3, first: at(0, 2) })], { slots: [[at(0) / M, 3]] })];
    await openLogs();
    expect($('.svl-at').textContent).toMatch(/^\d+:05:09( AM)?$/);
    expect($('.svl-secs').textContent).toBe(':09');
    expect($('#svl-bars').hidden).toBe(true);
  });

  it('opens a line with what happened around it, and gives the keyboard back', async () => {
    answers = [said([{ ...line('exit <1>'), n: 24, first: at(14, 12) }])];
    await openLogs();
    answers = [said([line('exit <1>'), line('before it', { at: at(14, 14, 5), level: 6 })])];
    $('.svl-line').focus();
    $('.svl-line').click();
    await vi.waitFor(() => expect($('.svl-near-first')).not.toBeNull());
    const sheet = $('.svl-sheet');
    expect(words(sheet.innerHTML)).toContain('24 times');
    expect(sheet.querySelector('.is-this').textContent).toContain('exit <1>');
    sheet.querySelector('[data-line="copy"]').click();
    await vi.waitFor(() => expect(copyText).toHaveBeenCalledWith(expect.stringContaining('exit <1> (24 times)')));
    sheet.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect($('.svl-sheet')).toBeNull();
    expect(document.activeElement).toBe($('.svl-line'));
  });

  it('adds new lines on top while live, and stops when the page is gone', async () => {
    answers = [said([line('old', { level: 6 })])];
    await openLogs();
    $('#svl-live').click();
    await vi.waitFor(() => expect($('#svl-status').hidden).toBe(false));
    answers = [said([line('new', { at: at(16, 21), level: 6 })])];
    await vi.advanceTimersByTimeAsync(5100);
    await vi.waitFor(() => expect($('.svl-line.is-new')?.textContent).toContain('new'));
    expect(questions.at(-1).since).toBe(String(at(14, 14, 6) + 1));
    const before = questions.length;
    $('#svl-body').remove();
    await vi.advanceTimersByTimeAsync(20000);
    expect(questions).toHaveLength(before);
  });

  it('stops being live by itself after a quarter of an hour', async () => {
    await openLogs();
    $('#svl-live').click();
    await vi.waitFor(() => expect($('#svl-status').hidden).toBe(false));
    await vi.advanceTimersByTimeAsync(15 * 60 * 1000 + 6000);
    expect($('#svl-live').getAttribute('aria-pressed')).toBe('false');
    const before = questions.length;
    await vi.advanceTimersByTimeAsync(20000);
    expect(questions).toHaveLength(before);
  });

  it('saves what is shown, or everything of the time, after saying what is in the file', async () => {
    await openLogs();
    $('#svl-find').value = 'disk';
    $('#svl-find').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
    await vi.waitFor(() => expect(questions.at(-1).find).toBe('disk'));
    $('#svl-save').click();
    expect($('.svl-careful').textContent).toContain('Read the file before you give it to someone');
    await asked[0].ok();
    expect(api.downloadBlob.mock.calls[0][0]).toContain('level=problems&find=disk');
    const all = $('input[value="all"]');
    all.checked = true;
    all.dispatchEvent(new Event('change', { bubbles: true }));
    await asked[0].ok();
    expect(api.downloadBlob.mock.calls[1][0]).toMatch(/level=all$/);
  });
});
