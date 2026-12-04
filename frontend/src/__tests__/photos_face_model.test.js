/** People in photos: the one-time face model download an administrator agrees to (face-model.js). */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const calls = [];
let answers = {};
const answer = async (method, url, body) => {
  calls.push([method, url, body]);
  const path = url.split('?')[0];
  const found = answers[`${method} ${path}`] ?? answers[path];
  if (found instanceof Error) throw found;
  return typeof found === 'function' ? found(url, body) : found;
};
vi.mock('../api.js', () => ({
  api: {
    get: (url) => answer('GET', url),
    put: (url, body) => answer('PUT', url, body),
    post: (url, body) => answer('POST', url, body),
    delete: (url) => answer('DELETE', url),
  },
}));
const toasts = [];
let agree = true;
vi.mock('../toast.js', () => ({
  showToast: (msg, type) => toasts.push([msg, type]),
  showConfirmToast: vi.fn((title, msg, ok, no) => (agree ? ok() : no?.())),
  showDangerConfirm: vi.fn((title, msg, ok) => ok()),
}));

const fm = await import('../components/photos-app/face-model.js');
const people = await import('../components/photos-app/people.js');
const toast = await import('../toast.js');

const flush = () => new Promise((r) => setTimeout(r, 0));
const sources = [
  { title: 'YuNet face detector', licence: 'MIT', host: 'media.githubusercontent.com', bytes: 232589 },
  { title: 'NumPy 2.5.5', licence: 'BSD-3-Clause', host: 'files.pythonhosted.org', bytes: 15713899 },
];
const fetchOf = (state, extra = {}) => ({ state, download_bytes: 112177006, sources, error: null, ...extra });
const ctxOf = (main) => ({ main, overview: { is_admin: true, can_name: true }, showList: vi.fn() });

beforeEach(() => {
  calls.length = 0;
  toasts.length = 0;
  answers = {};
  agree = true;
  document.body.innerHTML = '';
  toast.showConfirmToast.mockClear();
});
afterEach(() => vi.useRealTimers());

describe('the face model part', () => {
  it('names every file with its licence, size and source', () => {
    const text = fm.sourcesText(fetchOf('absent'));
    expect(text).toContain('YuNet face detector (MIT, 232.6 KB, media.githubusercontent.com)');
    expect(text).toContain('NumPy 2.5.5 (BSD-3-Clause, 15.7 MB, files.pythonhosted.org)');
    expect(fm.sourcesText(null)).toBe('');
  });

  it('says each failure plainly', () => {
    const say = (code, params = {}) => fm.fetchErrorText({ code, params });
    expect(say('face_model_mismatch', { name: 'x.onnx' })).toMatch(/x\.onnx was not the file Kiboto expects/);
    expect(say('face_model_network', { reason: 'timed out' })).toMatch(/stopped \(timed out\)/);
    expect(say('face_model_space', { mb: 400 })).toMatch(/400 MB free/);
    expect(say('face_model_platform')).toMatch(/x86-64 or ARM64/);
    expect(say('face_model_package')).toMatch(/unpacked safely/);
    expect(say('face_model_load', { reason: 'libGL' })).toMatch(/could not start.*libGL/);
    expect(say('face_model_disk')).toMatch(/could not write/);
    expect(fm.fetchErrorText({ code: 'other', message: 'Odd' })).toBe('Odd');
    expect(fm.fetchErrorText(null)).toMatch(/went wrong/);
  });

  it('draws each state', () => {
    expect(fm.modelHtml({})).toBe('');
    const absent = String(fm.modelHtml({ fetch: fetchOf('absent') }));
    expect(absent).toContain('data-fm-fetch');
    expect(absent).toMatch(/downloaded once: about 112 MB/);
    const failed = String(fm.modelHtml({ fetch: fetchOf('failed', { error: { code: 'face_model_disk' } }) }));
    expect(failed).toMatch(/Try the download again/);
    expect(failed).toContain('role="alert"');
    const going = String(
      fm.modelHtml({ fetch: fetchOf('downloading', { percent: 42.7, done_bytes: 47000000, total_bytes: 112177006 }) })
    );
    expect(going).toContain('value="42"');
    expect(going).toContain('data-fm-cancel');
    expect(going).toMatch(/47 MB of 112 MB/);
    expect(String(fm.modelHtml({ fetch: fetchOf('ready') }))).toContain('data-fm-delete');
    const stuck = String(
      fm.modelHtml({ fetch: fetchOf('ready', { error: { code: 'face_model_load', params: { reason: 'x' } } }) })
    );
    expect(stuck).toMatch(/could not start/);
    const no = String(fm.modelHtml({ fetch: { state: 'unsupported', error: { code: 'face_model_platform' } } }));
    expect(no).toMatch(/not offered on this NAS/);
    expect(no).not.toContain('<button');
  });

  it('asks before turning People on and downloading, and turns it on only on a yes', async () => {
    answers['/api/photos/faces'] = { enabled: false, model: null, fetch: fetchOf('absent') };
    answers['PUT /api/photos/faces'] = {};
    answers['POST /api/photos/faces/model'] = {};
    const main = document.createElement('div');
    document.body.appendChild(main);
    await people.renderPeople(ctxOf(main));

    agree = false;
    const on = main.querySelector('[data-faces-on]');
    on.checked = true;
    on.dispatchEvent(new Event('change'));
    await flush();
    expect(on.checked).toBe(false);
    expect(calls.some((c) => c[0] !== 'GET')).toBe(false); // nothing changed and nothing downloads
    const [title, text, , , opts] = toast.showConfirmToast.mock.calls[0];
    expect(title).toBe('Download the face model?');
    expect(text).toMatch(/about 112 MB/);
    expect(text).toMatch(/MIT/);
    expect(text).toMatch(/never sent/);
    expect(opts.okText).toBe('Download and turn on');

    agree = true;
    on.checked = true;
    on.dispatchEvent(new Event('change'));
    await flush();
    await flush();
    const writes = calls.filter((c) => c[0] !== 'GET').map((c) => `${c[0]} ${c[1]}`);
    expect(writes).toEqual(['PUT /api/photos/faces', 'POST /api/photos/faces/model']);
  });

  it('turns on without asking when the model is already here', async () => {
    answers['/api/photos/faces'] = { enabled: false, model: 'm', fetch: fetchOf('ready') };
    answers['PUT /api/photos/faces'] = {};
    const main = document.createElement('div');
    await people.renderPeople(ctxOf(main));
    const on = main.querySelector('[data-faces-on]');
    on.checked = true;
    on.dispatchEvent(new Event('change'));
    await flush();
    expect(toast.showConfirmToast).not.toHaveBeenCalled();
    expect(calls.find((c) => c[0] === 'PUT')[2]).toEqual({ enabled: true });
  });

  it('says why the server refused the download', async () => {
    answers['POST /api/photos/faces/model'] = Object.assign(new Error('x'), {
      body: { error: 'face_model_space', params: { mb: 300 } },
    });
    expect(await fm.startDownload()).toBe(false);
    expect(toasts.at(-1)).toEqual(["Kiboto's data folder needs about 300 MB free for the face model.", 'error']);
    answers['POST /api/photos/faces/model'] = new Error('offline');
    await fm.startDownload();
    expect(toasts.at(-1)).toEqual(['offline', 'error']);
  });

  it('retries, cancels and deletes from the buttons', async () => {
    answers['POST /api/photos/faces/model'] = {};
    answers['POST /api/photos/faces/model/cancel'] = new Error('gone');
    answers['DELETE /api/photos/faces/model'] = {};
    const redraw = vi.fn();
    const box = document.createElement('div');
    box.innerHTML = String(fm.modelHtml({ fetch: fetchOf('failed', { error: { code: 'face_model_network' } }) }));
    fm.bindModel(box, redraw);
    box.querySelector('[data-fm-fetch]').click();
    await flush();
    expect(calls.at(-1).slice(0, 2)).toEqual(['POST', '/api/photos/faces/model']);

    box.innerHTML = String(fm.modelHtml({ fetch: fetchOf('downloading', { percent: 5 }) }));
    fm.bindModel(box, redraw);
    box.querySelector('[data-fm-cancel]').click();
    await flush();
    expect(calls.at(-1)[1]).toBe('/api/photos/faces/model/cancel');
    expect(toasts.at(-1)[0]).toBe('gone');

    box.innerHTML = String(fm.modelHtml({ fetch: fetchOf('ready') }));
    fm.bindModel(box, redraw);
    box.querySelector('[data-fm-delete]').click();
    await flush();
    expect(calls.at(-1).slice(0, 2)).toEqual(['DELETE', '/api/photos/faces/model']);
    expect(redraw).toHaveBeenCalledTimes(3);
  });

  it('follows a running download and draws People again when it ends', async () => {
    vi.useFakeTimers();
    const box = document.createElement('div');
    document.body.appendChild(box);
    box.innerHTML = String(fm.modelHtml({ fetch: fetchOf('downloading', { percent: 10 }) }));
    const redraw = vi.fn();
    answers['/api/photos/faces'] = { fetch: fetchOf('downloading', { percent: 55 }) };
    fm.followDownload(box, { fetch: fetchOf('downloading') }, redraw);
    await vi.advanceTimersByTimeAsync(fm.POLL_MS);
    expect(box.querySelector('progress').getAttribute('value')).toBe('55');
    answers['/api/photos/faces'] = { fetch: fetchOf('ready') };
    await vi.advanceTimersByTimeAsync(fm.POLL_MS);
    expect(redraw).toHaveBeenCalledTimes(1);
    fm.followDownload(box, { fetch: fetchOf('ready') }, redraw); // nothing to follow
    box.remove();
    await fm.pollOnce(box, redraw); // a closed window asks nothing
    expect(redraw).toHaveBeenCalledTimes(1);
  });

  it('forgets the downloaded model too only when ticked', async () => {
    answers['/api/photos/faces'] = { enabled: true, model: 'm', fetch: fetchOf('ready') };
    answers['/api/photos/people'] = { people: [] };
    answers['POST /api/photos/faces/forget'] = {};
    const main = document.createElement('div');
    await people.renderPeople(ctxOf(main));
    main.querySelector('[data-faces-forget]').click();
    await flush();
    expect(calls.find((c) => c[1] === '/api/photos/faces/forget')[2]).toEqual({ delete_model: false });
    calls.length = 0;
    await flush();
    main.querySelector('[data-fm-forget-model]').checked = true;
    main.querySelector('[data-faces-forget]').click();
    await flush();
    expect(calls.find((c) => c[1] === '/api/photos/faces/forget')[2]).toEqual({ delete_model: true });
  });
});
