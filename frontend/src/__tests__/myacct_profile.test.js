// My account, step 4: the profile card and the Edit profile dialog. Adults change their name, their
// e-mail address (with their current password) and their picture; kids their name and picture;
// a guest account changes nothing. The picture is an upload or a photo cut to a circle (mouse,
// touch and keys), a ready-made one, or none; the initial's colour is one of the theme's.
import { describe, it, expect, beforeEach, vi } from 'vitest';

const calls = [];
const replies = {};
vi.mock('../api.js', () => {
  class ApiError extends Error {
    constructor(message, body = {}) {
      super(message);
      this.body = body;
    }
    static async from(res) {
      return new ApiError('refused', await res.json());
    }
  }
  const rec = (method) =>
    vi.fn(async (url, body) => {
      calls.push([method, url, body]);
      const r = replies[`${method} ${url.split('?')[0]}`];
      if (r instanceof Error) throw r;
      return r ?? {};
    });
  const api = {
    get: rec('GET'),
    post: rec('POST'),
    put: rec('PUT'),
    delete: rec('DELETE'),
    postRaw: vi.fn(async (url, body, opts) => {
      calls.push(['RAW', url, body, opts]);
      return { ok: true, json: async () => ({ avatar_url: '/api/auth/avatar/u1?v=9' }) };
    }),
  };
  return { api, default: api, ApiError, signedUrl: (u) => u, apiFetch: vi.fn(), setSessionUserProvider: vi.fn() };
});

const session = await import('../components/session.js');
const cropper = await import('../components/avatar-cropper.js');
const card = await import('../components/my-profile.js');
const dialog = await import('../components/my-profile-dialog.js');

const ADULT = {
  id: 'u1',
  username: 'robin',
  display_name: 'Robin',
  email: 'robin@example.org',
  role_id: 'share_user',
  created_at: 1767225600,
  avatar_color: 'teal',
};

beforeEach(() => {
  calls.length = 0;
  for (const k of Object.keys(replies)) delete replies[k];
  document.body.innerHTML = `<section id="acc-profile-card"><span id="acc-card-avatar"></span>
    <h3 id="acc-card-name"></h3><div id="acc-card-user"></div><div id="acc-card-meta"></div>
    <button id="acc-edit-profile" hidden>Edit profile</button><p id="acc-card-guest" hidden></p></section>`;
});

describe('the cropper keeps the square inside the picture', () => {
  const img = { w: 400, h: 200 };

  it('starts with the biggest square in the middle', () => {
    const sq = cropper.centredSquare(img);
    expect(sq).toEqual({ side: 200, left: 100, top: 0 });
    expect(cropper.cropOf(img, sq)).toEqual({ x: 0.25, y: 0, s: 1 });
  });

  it('never leaves the picture, never zooms past five times', () => {
    expect(cropper.clampSquare(img, { side: 500, left: -20, top: 40 })).toEqual({ side: 200, left: 0, top: 0 });
    expect(cropper.clampSquare(img, { side: 1, left: 399, top: 199 }).side).toBe(40);
    const z = cropper.zoomSquare(img, { side: 200, left: 100, top: 0 }, 100);
    expect(z).toEqual({ side: 100, left: 150, top: 50 }); // around the same middle
  });

  it('moves with the arrows, zooms with + and -, and Home starts again', () => {
    const sq = { side: 100, left: 150, top: 50 };
    expect(cropper.keyStep(img, sq, 'ArrowRight', false)).toEqual({ side: 100, left: 152, top: 50 });
    expect(cropper.keyStep(img, sq, 'ArrowUp', true)).toEqual({ side: 100, left: 150, top: 40 });
    expect(cropper.keyStep(img, sq, '+', false).side).toBeLessThan(100);
    expect(cropper.keyStep(img, sq, '-', false).side).toBeGreaterThan(100);
    expect(cropper.keyStep(img, sq, 'Home', false)).toEqual(cropper.centredSquare(img));
    expect(cropper.keyStep(img, sq, 'a', false)).toBeNull();
  });

  it('works with a finger, the keys and the slider on the drawn picture', async () => {
    const box = document.createElement('div');
    document.body.appendChild(box);
    const preview = document.createElement('span');
    const opening = cropper.openCropper(box, 'blob:x', preview);
    const img = box.querySelector('img');
    Object.defineProperty(img, 'naturalWidth', { value: 400 });
    Object.defineProperty(img, 'naturalHeight', { value: 200 });
    img.onload();
    const c = await opening;
    const stage = box.querySelector('.avc-stage');
    expect(stage.getAttribute('aria-label')).toMatch(/arrow keys/);
    const pointer = (type, x, id = 1) => {
      const e = new Event(type, { bubbles: true });
      Object.assign(e, { pointerId: id, clientX: x, clientY: 0 });
      stage.dispatchEvent(e);
    };
    pointer('pointerdown', 100);
    pointer('pointermove', 30); // dragged left: the picture moves left, the square right
    pointer('pointerup', 30);
    expect(c.crop().x).toBe(0.375); // 70 px on a 280 px circle over a 200 px square: 50 px of 400
    stage.dispatchEvent(new KeyboardEvent('keydown', { key: 'Home', bubbles: true }));
    expect(c.crop()).toEqual({ x: 0.25, y: 0, s: 1 });
    const slider = box.querySelector('input[type="range"]');
    slider.value = '100';
    slider.dispatchEvent(new Event('input'));
    expect(c.crop().s).toBe(0.2);
    // the preview circle shows what will be kept, five times zoomed: 400 px wide over a 40 px square
    expect(preview.querySelector('.avc-mini img').style.width).toBe('960px');
    c.destroy();
  });

  it('a picture the browser cannot show leaves the middle to the server', async () => {
    const box = document.createElement('div');
    const opening = cropper.openCropper(box, 'blob:heic');
    box.querySelector('img').onerror();
    expect(await opening).toBeNull();
    expect(box.innerHTML).toBe('');
  });
});

describe('the profile card', () => {
  it('shows the picture or initial, both names, the role and since when', () => {
    session.setCurrentUser({ ...ADULT, scopes: [] });
    card.renderProfileCard();
    expect(document.getElementById('acc-card-name').textContent).toBe('Robin');
    expect(document.getElementById('acc-card-user').textContent).toBe('@robin');
    expect(document.getElementById('acc-card-meta').textContent).toMatch(/^Family member · member since /);
    expect(document.getElementById('acc-card-avatar').textContent).toBe('R');
    expect(document.getElementById('acc-card-avatar').dataset.avatarColor).toBe('teal');
    expect(document.getElementById('acc-edit-profile').hidden).toBe(false);
  });

  it('a guest gets no Edit profile, only a note', () => {
    session.setCurrentUser({ ...ADULT, role_id: 'guest', scopes: [] });
    card.renderProfileCard();
    expect(document.getElementById('acc-edit-profile').hidden).toBe(true);
    expect(document.getElementById('acc-card-guest').hidden).toBe(false);
  });

  it('Edit profile opens the dialog; Cancel closes it, a save draws the card again', async () => {
    const { apiFetch } = await import('../api.js');
    session.setCurrentUser({ ...ADULT, scopes: [] });
    card.renderProfileCard();
    const edit = document.getElementById('acc-edit-profile');
    edit.click();
    await vi.waitFor(() => expect(document.querySelector('dialog.myac-dialog')).not.toBeNull());
    document.querySelector('#myac-cancel').click();
    expect(document.querySelector('dialog.myac-dialog')).toBeNull();
    apiFetch.mockResolvedValue({ ok: true, json: async () => ({ ...ADULT, display_name: 'Robin B', scopes: [] }) });
    edit.click();
    await vi.waitFor(() => expect(document.querySelector('dialog.myac-dialog')).not.toBeNull());
    document.getElementById('myac-name').value = 'Robin B';
    document.querySelector('form').dispatchEvent(new Event('submit', { cancelable: true }));
    await vi.waitFor(() => expect(document.getElementById('acc-card-name').textContent).toBe('Robin B'));
    expect(calls[0]).toEqual(['PUT', '/api/auth/me/profile', { display_name: 'Robin B' }]);
  });
});

describe('the dialog', () => {
  it('an adult sees the e-mail address; a new one asks for the current password', () => {
    dialog.openProfileDialog(ADULT);
    const email = document.getElementById('myac-email');
    expect(email.value).toBe('robin@example.org');
    expect(document.getElementById('myac-pwd-row').hidden).toBe(true);
    email.value = 'new@example.org';
    email.dispatchEvent(new Event('input'));
    expect(document.getElementById('myac-pwd-row').hidden).toBe(false);
    expect(document.querySelectorAll('input[name="myac-color"]')).toHaveLength(9);
    expect(document.querySelector('input[name="myac-color"]:checked').value).toBe('teal');
  });

  it('a kid has no e-mail field', () => {
    document.body.innerHTML = dialog.dialogHtml({ ...ADULT, role_id: 'kid' }).toString();
    expect(document.getElementById('myac-email')).toBeNull();
    expect(document.getElementById('myac-name').value).toBe('Robin');
  });

  it('saves only what changed: the name, the address with the password, the colour', async () => {
    const done = vi.fn();
    await dialog.saveProfile(
      ADULT,
      { name: ' Robin B ', email: 'new@example.org', password: 'pw', color: 'gold' },
      null,
      done
    );
    expect(calls).toEqual([
      ['PUT', '/api/auth/me/profile', { display_name: 'Robin B', email: 'new@example.org', current_password: 'pw' }],
      ['PUT', '/api/auth/me/preferences', { avatar_color: 'gold' }],
    ]);
    expect(done).toHaveBeenCalledTimes(2);
    calls.length = 0;
    await dialog.saveProfile(ADULT, { name: 'Robin', email: 'robin@example.org', password: '', color: 'teal' }, null);
    expect(calls).toEqual([]);
  });

  it('sends each kind of picture the way the server takes it', async () => {
    const crop = { crop: () => ({ x: 0.1, y: 0.2, s: 0.5 }) };
    const file = new File(['x'], 'me.jpg', { type: 'image/jpeg' });
    await dialog.sendPicture({ kind: 'upload', file, cropper: crop });
    expect(calls.at(-1)[1]).toBe('/api/auth/me/avatar?x=0.1&y=0.2&s=0.5');
    expect(calls.at(-1)[3].headers['Content-Type']).toBe('image/jpeg');
    // a file that says it is JSON is still sent as a picture, never read as a choice
    await dialog.sendPicture({ kind: 'upload', file: new File(['{}'], 'x', { type: 'application/json' }) });
    expect(calls.at(-1)[3].headers['Content-Type']).toBe('application/octet-stream');
    await dialog.sendPicture({ kind: 'photo', path: '/mnt/pool/robin/a.jpg', cropper: null });
    expect(calls.at(-1)).toEqual(['POST', '/api/auth/me/avatar', { photo_path: '/mnt/pool/robin/a.jpg' }]);
    await dialog.sendPicture({ kind: 'preset', id: 'owl' });
    expect(calls.at(-1)).toEqual(['POST', '/api/auth/me/avatar', { preset: 'owl' }]);
    await dialog.sendPicture({ kind: 'remove' });
    expect(calls.at(-1)[0]).toBe('DELETE');
    expect(await dialog.sendPicture(null)).toBeNull();
  });

  it('says the server refusal in words, and stays open', async () => {
    const { ApiError } = await import('../api.js');
    replies['PUT /api/auth/me/profile'] = new ApiError('x', { error: 'invalid_credentials' });
    const open = dialog.openProfileDialog(ADULT);
    document.getElementById('myac-name').value = 'Robin B';
    document.querySelector('form').dispatchEvent(new Event('submit', { cancelable: true }));
    await vi.waitFor(() => expect(document.getElementById('myac-error').hidden).toBe(false));
    expect(document.getElementById('myac-error').textContent).toMatch(/current password/);
    expect(document.querySelector('dialog.myac-dialog')).not.toBeNull();
    delete replies['PUT /api/auth/me/profile'];
    document.querySelector('form').dispatchEvent(new Event('submit', { cancelable: true }));
    await expect(open).resolves.toBe(true);
    expect(document.querySelector('dialog.myac-dialog')).toBeNull();
  });

  it('an empty name is refused before anything is sent', () => {
    dialog.openProfileDialog(ADULT);
    document.getElementById('myac-name').value = '   ';
    document.querySelector('form').dispatchEvent(new Event('submit', { cancelable: true }));
    expect(document.getElementById('myac-error').hidden).toBe(false);
    expect(calls).toEqual([]);
  });

  it('a ready-made picture shows in the preview, Remove goes back to the initial', async () => {
    replies['GET /api/auth/avatar-presets'] = { presets: [{ id: 'owl', url: '/api/auth/avatar-presets/owl' }] };
    dialog.openProfileDialog(ADULT);
    document.querySelector('[data-pick="presets"]').click();
    await vi.waitFor(() => expect(document.querySelector('[data-avatar-preset="owl"]')).not.toBeNull());
    document.querySelector('[data-avatar-preset="owl"]').click();
    expect(document.querySelector('#myac-preview img').getAttribute('src')).toBe('/api/auth/avatar-presets/owl');
    expect(document.querySelector('[data-avatar-preset="owl"]').getAttribute('aria-pressed')).toBe('true');
    document.querySelector('[data-pick="remove"]').click();
    expect(document.getElementById('myac-preview').textContent).toBe('R');
  });

  it('From Photos lists the person’s own photos, and a too large upload is refused at once', async () => {
    replies['GET /api/photos/timeline'] = {
      days: [{ items: [{ path: '/p/a.jpg', name: 'a.jpg', file_id: 4, thumb: true }] }],
    };
    dialog.openProfileDialog(ADULT);
    document.querySelector('[data-pick="photos"]').click();
    await vi.waitFor(() => expect(document.querySelector('[data-photo="0"] img')).not.toBeNull());
    document.querySelector('[data-photo="0"]').click();
    await vi.waitFor(() => expect(document.querySelector('.avc-stage img')).not.toBeNull());
    expect(document.querySelector('.avc-stage img').getAttribute('src')).toBe(
      '/api/fs/preview/image?path=%2Fp%2Fa.jpg&max_dim=1024'
    );
    const input = document.getElementById('myac-file');
    const big = new File(['x'], 'big.jpg', { type: 'image/jpeg' });
    Object.defineProperty(big, 'size', { value: dialog.MAX_UPLOAD + 1 });
    Object.defineProperty(input, 'files', { value: [big] });
    input.dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(document.getElementById('myac-error').textContent).toMatch(/20 MB/));
  });

  it('rejects unsafe image URLs and SVG uploads, and revokes blob URLs on close', async () => {
    expect(cropper.safeImageSrc('blob:http://localhost/abc')).toBe('blob:http://localhost/abc');
    expect(cropper.safeImageSrc('/api/fs/preview/image?path=a')).toBe('/api/fs/preview/image?path=a');
    expect(cropper.safeImageSrc('javascript:alert(1)')).toBe('');
    expect(cropper.safeImageSrc('//evil.example/a.png')).toBe('');
    expect(cropper.safeImageSrc('data:image/svg+xml,<svg/>')).toBe('');
    expect(cropper.safeImageSrc(null)).toBe('');

    const box = document.createElement('div');
    await expect(cropper.openCropper(box, 'javascript:alert(1)', null)).resolves.toBeNull();

    const revoke = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
    const create = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:http://localhost/new-1');
    try {
      const open = dialog.openProfileDialog(ADULT);
      const input = document.getElementById('myac-file');
      const svg = new File(['<svg/>'], 'x.svg', { type: 'image/svg+xml' });
      Object.defineProperty(input, 'files', { value: [svg], configurable: true });
      input.dispatchEvent(new Event('change'));
      await vi.waitFor(() => expect(document.getElementById('myac-error').textContent).toMatch(/picture/));

      const jpg = new File(['abc'], 'me.jpg', { type: 'image/jpeg' });
      Object.defineProperty(input, 'files', { value: [jpg], configurable: true });
      input.dispatchEvent(new Event('change'));
      await vi.waitFor(() => expect(create).toHaveBeenCalledWith(jpg));
      document.getElementById('myac-cancel').click();
      await open;
      expect(revoke).toHaveBeenCalledWith('blob:http://localhost/new-1');
    } finally {
      create.mockRestore();
      revoke.mockRestore();
    }
  });

  it('names the reasons it knows', () => {
    expect(dialog.problemText({ body: { error: 'bad_email' } })).toMatch(/e-mail/);
    expect(dialog.problemText({ error: 'not_a_picture' })).toMatch(/picture/);
    expect(dialog.problemText({ message: 'Other' })).toBe('Other');
  });
});
