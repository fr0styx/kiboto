/** Photos' "Keep my edits in a file beside each photo" (the PhotosViewerEdits boards, later-xmp): the
 *  setting's card, the viewer's title, caption, keywords, stars and colour, and where the edits go. */
import { describe, it, expect, vi, beforeEach } from 'vitest';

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
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showActionToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
  showDangerConfirm: vi.fn(),
}));

const ed = await import('../components/photos-app/edits-beside.js');
const marksApi = await import('../components/photos-app/marks-api.js');
const info = await import('../components/photos-app/viewer-info.js');
const settings = await import('../components/photos-app/settings.js');

const click = (el) => el.dispatchEvent(new MouseEvent('click', { bubbles: true }));

beforeEach(() => {
  calls.length = 0;
  answers = {};
  document.body.innerHTML = '';
});

describe('the edits of one photo', () => {
  it('reads keywords as typed, each once', () => {
    expect(ed.keywordsOf(' beach, Ana & Tom ,beach,, ')).toEqual(['beach', 'Ana & Tom']);
    expect(ed.keywordsOf('')).toEqual([]);
  });

  it('says where the edits go, in the warning colour for a folder the person cannot change', () => {
    const file = document.createElement('div');
    file.innerHTML = ed.whereHtml({ kept_in: 'file' });
    expect(file.querySelector('.pa-ed-note').classList.contains('is-warn')).toBe(false);
    const own = document.createElement('div');
    own.innerHTML = ed.whereHtml({ kept_in: 'kiboto' });
    expect(own.querySelector('.pa-ed-note.is-warn').getAttribute('role')).toBe('note');
    expect(own.textContent).toContain('kept in Kiboto');
  });

  it('saves a field when it is left and a star or a colour at once', () => {
    const slot = document.createElement('div');
    document.body.append(slot);
    const save = vi.fn();
    const marks = { title: 'Lake', caption: '', tags: ['jo'], rating: 2, label: 'red', kept_in: 'file' };
    ed.drawMarks(slot, { marks, canMark: true }, save);
    expect(slot.querySelector('[data-ed="title"]').value).toBe('Lake');
    expect(slot.querySelector('[data-ed="tags"]').value).toBe('jo');
    expect([...slot.querySelectorAll('.pa-ed-star.is-on')].length).toBe(2);
    expect(slot.querySelector('[data-ed-label="red"]').getAttribute('aria-pressed')).toBe('true');
    const tags = slot.querySelector('[data-ed="tags"]');
    tags.value = 'jo, sam , jo';
    tags.dispatchEvent(new Event('change'));
    expect(save).toHaveBeenLastCalledWith({ tags: ['jo', 'sam'] });
    const title = slot.querySelector('[data-ed="title"]');
    title.value = '  Evening ';
    title.dispatchEvent(new Event('change'));
    expect(save).toHaveBeenLastCalledWith({ title: 'Evening' });
    click(slot.querySelector('[data-ed-rate="4"]'));
    expect(save).toHaveBeenLastCalledWith({ rating: 4 });
    expect([...slot.querySelectorAll('.pa-ed-star.is-on')].length).toBe(4);
    click(slot.querySelector('.pa-ed-clear'));
    expect(save).toHaveBeenLastCalledWith({ rating: 0 });
    expect(slot.querySelector('.pa-ed-star.is-on')).toBeNull();
    click(slot.querySelector('[data-ed-label="blue"]'));
    expect(save).toHaveBeenLastCalledWith({ label: 'blue' });
    click(slot.querySelector('[data-ed-label=""]'));
    expect(save).toHaveBeenLastCalledWith({ label: null });
    expect(slot.querySelector('[data-ed-label=""]').getAttribute('aria-pressed')).toBe('true');
  });

  it('shows the edits as words to someone who may not mark', () => {
    const slot = document.createElement('div');
    ed.drawMarks(slot, { marks: { title: 'Lake', rating: 3, tags: ['jo'] }, canMark: false }, vi.fn());
    expect(slot.querySelector('input')).toBeNull();
    expect(slot.textContent).toContain('Lake');
    expect(slot.textContent).toContain('★★★');
    const none = document.createElement('div');
    ed.drawMarks(none, { marks: null, canMark: true });
    expect(none.querySelector('input')).toBeNull(); // nothing to save with
  });

  it('asks the marks route for a photo', async () => {
    answers['GET /api/fs/photo/marks'] = { keeps: true };
    answers['PUT /api/fs/photo/marks'] = (url, body) => body;
    expect(await marksApi.getMarks('/mnt/user/Photos/a b.jpg')).toEqual({ keeps: true });
    expect(await marksApi.putMarks('/mnt/user/Photos/a b.jpg', { rating: 1 })).toEqual({ rating: 1 });
    expect(calls.map((c) => c[1])).toEqual([
      '/api/fs/photo/marks?path=%2Fmnt%2Fuser%2FPhotos%2Fa%20b.jpg',
      '/api/fs/photo/marks?path=%2Fmnt%2Fuser%2FPhotos%2Fa%20b.jpg',
    ]);
  });
});

describe("the viewer's Details", () => {
  const panel = () => {
    const box = document.createElement('aside');
    box.innerHTML = String(info.infoHtml());
    document.body.append(box);
    return box;
  };
  const on = () => ({ onCaption: vi.fn(), onNamed: vi.fn(), onFiles: vi.fn(), onMarks: vi.fn() });

  it('keeps the caption alone while the setting is off', () => {
    const box = panel();
    info.drawInfo(box, { item: { path: '/p/a.jpg', name: 'a.jpg' }, canMark: true, marks: { caption: 'Hi' } }, on(), [
      'caption',
    ]);
    expect(box.querySelector('.pa-vi-caption').value).toBe('Hi');
    expect(box.querySelector('.pa-ed')).toBeNull();
  });

  it('gives a title, keywords, stars and colour while it is on', async () => {
    const box = panel();
    const handlers = on();
    const d = { item: { path: '/p/a.jpg', name: 'a.jpg' }, canMark: true, marks: { keeps: true, kept_in: 'kiboto' } };
    info.drawInfo(box, d, handlers, ['caption']);
    await vi.waitFor(() => expect(box.querySelector('.pa-ed')).toBeTruthy());
    expect(box.querySelector('.pa-ed-note.is-warn')).toBeTruthy();
    click(box.querySelector('[data-ed-rate="5"]'));
    expect(handlers.onMarks).toHaveBeenCalledWith({ rating: 5 });
  });
});

describe('the setting', () => {
  it('is a card of its own in For me, off until turned on', async () => {
    const me = { people: false, hidden_people: [], skip_dates: [], sidecar: false };
    answers['/api/photos/settings'] = { me, is_admin: false };
    answers['PUT /api/photos/settings/me'] = (url, body) => ({ me: { ...me, ...body } });
    const win = document.createElement('div');
    document.body.append(win);
    await settings.openSettings(win, { tab: 'me' });
    const box = await vi.waitFor(() => {
      const found = win.querySelector('[data-pref="sidecar"]');
      expect(found).toBeTruthy();
      return found;
    });
    expect(win.querySelector('[data-sec="edits"]').textContent).toContain('My edits');
    expect(box.checked).toBe(false);
    box.checked = true;
    box.dispatchEvent(new Event('change'));
    await vi.waitFor(() =>
      expect(calls.find((c) => c[0] === 'PUT' && c[1] === '/api/photos/settings/me')?.[2]).toEqual({ sidecar: true })
    );
  });
});
