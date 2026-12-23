/** Contacts' "Use a photo from Photos" (the ContactsFacePhoto boards, later-contacts): the people a person
 *  may open photos of, one person's faces, the square photo saved with the contact, and its optional link
 *  to the person in Photos, which then opens their photos. */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const apiGet = vi.fn();
const apiPost = vi.fn();
const apiPut = vi.fn();
const openPhotos = vi.fn();

vi.mock('../api.js', () => ({ api: { get: apiGet, post: apiPost, put: apiPut, delete: vi.fn() } }));
vi.mock('../signed-url.js', () => ({ SHORT_URL_SECS: 600, signedUrl: (u) => `${u}&kv=sig` }));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showDangerConfirm: vi.fn((_t, _m, cb) => cb?.()) }));
vi.mock('../route-access.js', () => ({
  currentUser: () => ({ id: 'u1', username: 'alice', role_id: 'admin', scopes: ['*'] }),
  canOpen: () => true,
}));
vi.mock('../components/dock.js', () => ({
  applyWindowSnap: vi.fn(),
  bringToFront: vi.fn(),
  makeDraggable: vi.fn(),
  restoreWindowSnap: vi.fn(),
}));
vi.mock('../components/photos-app/photos-app.js', () => ({ openPhotos }));

const face = await import('../components/contacts-app/contact-face-photo.js');

const PIC = 'data:image/jpeg;base64,/9j/4AAQ';
const PEOPLE = {
  enabled: true,
  people: [
    { person_id: 7, name: 'Sam', count: 12, cover: { file_id: 3, box: [0.4, 0.2, 0.2, 0.3] } },
    { person_id: 8, name: '', count: 2, cover: { file_id: 4, box: [0.1, 0.1, 0.2, 0.2] } },
  ],
};
const FACES = {
  faces: [
    { file_id: 3, box: [0.4, 0.2, 0.2, 0.3] },
    { file_id: 9, box: [0.5, 0.5, 0.1, 0.1] },
  ],
};
const answerGets = () =>
  apiGet.mockImplementation((url) => {
    if (url === '/api/contacts/photo-people') return Promise.resolve(PEOPLE);
    if (url === '/api/contacts/photo-people/7') return Promise.resolve(FACES);
    return Promise.resolve(overview());
  });
const click = (el) => el.dispatchEvent(new MouseEvent('click', { bubbles: true }));

function overview(photoPeople = true, link = 0) {
  return {
    books: [
      { id: 'contacts', count: 1, can_edit: true, deleted_count: 0 },
      { id: 'household', count: 0, can_edit: true, deleted_count: 0 },
    ],
    contacts: [
      {
        name: 'sam.vcf',
        book: 'contacts',
        uid: 'sam-1',
        etag: '"e1"',
        fn: 'Sam Rivera',
        first_name: 'Sam',
        last_name: 'Rivera',
        nickname: '',
        org: '',
        title: '',
        emails: [],
        phones: [],
        addresses: [],
        urls: [],
        birthday: '',
        notes: '',
        groups: [],
        has_photo: false,
        photo_data_url: '',
        photos_person: link,
        favorite: false,
      },
    ],
    groups: [],
    upcoming_birthdays: [],
    carddav_enabled: false,
    carddav_url: '/dav/addressbooks/u-sam/',
    carddav_user: 'sam',
    me: { kind: 'adult', admin: false },
    photo_people: photoPeople,
  };
}

describe('the picker', () => {
  beforeEach(() => {
    apiGet.mockReset();
    apiPost.mockReset();
    document.body.innerHTML = '<div id="host"></div>';
  });

  it('fits a face in its round picture', () => {
    expect(face.faceFit(null)).toEqual({ size: 'cover', pos: '50% 50%' });
    const fit = face.faceFit([0.4, 0.2, 0.2, 0.3]);
    expect(fit.size).toBe('208%');
    expect(fit.pos).toMatch(/^\d+% \d+%$/);
    expect(face.faceFit([0, 0, 1, 1]).size).toBe('100%');
  });

  it('lists the people, then their faces, and gives back the photo and the link', async () => {
    answerGets();
    apiPost.mockResolvedValue({ photo_data_url: PIC });
    const onPick = vi.fn();
    const picker = face.openPicker({ linked: 0, onPick, onClose: vi.fn() });
    const host = document.getElementById('host');
    picker.mount(host);
    expect(host.textContent).toContain('Looking for people');
    await vi.waitFor(() => expect(host.querySelectorAll('[data-cf-person]').length).toBe(2));
    expect(host.textContent).toContain('Unnamed');
    const pic = host.querySelector('[data-cf-pic="3"]');
    expect(pic.style.backgroundImage).toContain('/api/media/thumbnail/3');
    click(host.querySelector('[data-cf-person="7"]'));
    await vi.waitFor(() => expect(host.querySelectorAll('[data-cf-face]').length).toBe(2));
    expect(host.querySelector('.ct-cf-title').textContent).toBe('Sam');
    const link = host.querySelector('[data-cf-link]');
    expect(link.checked).toBe(false); // off unless ticked
    link.checked = true;
    link.dispatchEvent(new Event('change'));
    click(host.querySelector('[data-cf-face="9"]'));
    await vi.waitFor(() => expect(onPick).toHaveBeenCalledWith(PIC, 7));
    expect(apiPost).toHaveBeenCalledWith('/api/contacts/photo-people/7/photo', { file_id: 9 });
    click(host.querySelector('[data-cf-back]'));
    expect(host.querySelectorAll('[data-cf-person]').length).toBe(2);
  });

  it('takes a link out when it is unticked, says when nobody is there, and when a photo fails', async () => {
    answerGets();
    apiPost
      .mockResolvedValueOnce({ photo_data_url: PIC })
      .mockRejectedValueOnce(new Error('That face can’t be used here.'));
    const onPick = vi.fn();
    const host = document.getElementById('host');
    face.openPicker({ linked: 7, onPick, onClose: vi.fn() }).mount(host);
    await vi.waitFor(() => expect(host.querySelector('[data-cf-person="7"]')).toBeTruthy());
    click(host.querySelector('[data-cf-person="7"]'));
    await vi.waitFor(() => expect(host.querySelector('[data-cf-link]')?.checked).toBe(true));
    const link = host.querySelector('[data-cf-link]');
    link.checked = false;
    link.dispatchEvent(new Event('change'));
    click(host.querySelector('[data-cf-face="3"]'));
    await vi.waitFor(() => expect(onPick).toHaveBeenCalledWith(PIC, 0));
    click(host.querySelector('[data-cf-face="3"]'));
    await vi.waitFor(() => expect(host.querySelector('[role="alert"]')?.textContent).toContain('can’t be used'));

    apiGet.mockResolvedValue({ enabled: true, people: [] });
    const empty = document.createElement('div');
    document.body.append(empty);
    const onClose = vi.fn();
    face.openPicker({ onPick, onClose }).mount(empty);
    await vi.waitFor(() => expect(empty.textContent).toContain('No people in photos'));
    click(empty.querySelector('[data-cf-close]'));
    expect(onClose).toHaveBeenCalled();
  });
});

describe('in a contact', () => {
  let app;
  beforeEach(async () => {
    document.body.innerHTML = '';
    apiGet.mockReset();
    apiPost.mockReset();
    apiPut.mockReset();
    openPhotos.mockReset();
    app = await import('../components/contacts-app/contacts-app.js');
  });
  afterEach(() => app.closeContactsApp?.());

  it('offers no photos while people grouping is off', async () => {
    apiGet.mockResolvedValue(overview(false, 7));
    await app.openContactsApp();
    const win = document.getElementById(app.WIN_ID);
    expect(win.querySelector('[data-ct-act="open-photos-person"]')).toBeNull();
    click(win.querySelector('[data-ct-act="edit"]'));
    expect(win.querySelector('[data-ct-act="pick-photo"]')).toBeTruthy();
    expect(win.querySelector('[data-ct-act="photo-from-photos"]')).toBeNull();
  });

  it('uses a face as the photo, saves the link, and opens the linked person in Photos', async () => {
    answerGets();
    apiGet.mockImplementation((url) => {
      if (url === '/api/contacts/photo-people') return Promise.resolve(PEOPLE);
      if (url === '/api/contacts/photo-people/7') return Promise.resolve(FACES);
      return Promise.resolve(overview(true, 0));
    });
    apiPost.mockResolvedValue({ photo_data_url: PIC });
    await app.openContactsApp();
    const win = document.getElementById(app.WIN_ID);
    click(win.querySelector('[data-ct-act="edit"]'));
    const open = win.querySelector('[data-ct-act="photo-from-photos"]');
    expect(open.getAttribute('aria-expanded')).toBe('false');
    click(open);
    await vi.waitFor(() => expect(win.querySelector('#ct-face-pick [data-cf-person="7"]')).toBeTruthy());
    click(win.querySelector('[data-cf-person="7"]'));
    await vi.waitFor(() => expect(win.querySelector('[data-cf-link]')).toBeTruthy());
    const link = win.querySelector('[data-cf-link]');
    link.checked = true;
    link.dispatchEvent(new Event('change'));
    click(win.querySelector('[data-cf-face="3"]'));
    await vi.waitFor(() => expect(win.querySelector('#ct-face-pick')).toBeNull());
    apiPut.mockResolvedValueOnce({ contact: { ...overview().contacts[0], photos_person: 7, photo_data_url: PIC } });
    win.querySelector('#ct-edit-form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(apiPut).toHaveBeenCalled());
    const [url, body] = apiPut.mock.calls[0];
    expect(url).toBe('/api/contacts/contacts/sam.vcf');
    expect(body).toMatchObject({ photo_action: 'set', photo_data_url: PIC, photos_person: 7 });
  });

  it('opens their photos from a linked contact', async () => {
    apiGet.mockResolvedValue(overview(true, 7));
    await app.openContactsApp();
    const win = document.getElementById(app.WIN_ID);
    click(win.querySelector('[data-ct-act="open-photos-person"]'));
    await vi.waitFor(() => expect(openPhotos).toHaveBeenCalledWith({ view: 'people', person: 7, name: 'Sam Rivera' }));
  });
});
