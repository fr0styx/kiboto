/** notifui-3: Notification settings › Alerts. Which alerts tell the household, from which level and where, and the
 *  household's own; drawn from the server's answer, which every change replaces. What was off before stays off and
 *  is not called "always"; a name is text; a critical level under the first one is refused with a reason. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';

const API = '/api/notifications/alerts';
let page;
let would;
const api = {
  get: vi.fn(async (path) => {
    if (path === API) return structuredClone(page);
    if (path.endsWith('/silenced')) return { items: [] };
    return {};
  }),
  put: vi.fn(async (_path, _body) => structuredClone(page)),
  post: vi.fn(async (path) => (path.endsWith('/would-tell') ? { times: would } : structuredClone(page))),
  delete: vi.fn(async () => structuredClone(page)),
};
vi.mock('../api.js', async (orig) => ({ ...(await orig()), api, default: api }));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showDangerConfirm: vi.fn(), showConfirmToast: vi.fn() }));
vi.mock('../components/push-card.js', () => ({ renderPushCard: vi.fn(), deviceName: () => '' }));

const alerts = await import('../components/notif-center/alerts.js');
const settings = await import('../components/notif-center/settings.js');

const SPEC = {
  cpu_temp: { unit: '°C', below: false, lo: 30, hi: 110 },
  drive_temp: { unit: '°C', below: false, lo: 20, hi: 100 },
  cpu_load: { unit: '%', below: false, lo: 1, hi: 100 },
  memory: { unit: '%', below: false, lo: 1, hi: 100 },
  pool_full: { unit: '%', below: false, lo: 1, hi: 100 },
  fan: { unit: 'RPM', below: true, lo: 0, hi: 20000 },
};
const row = (id, more = {}) => ({
  id, on: true, where: 'tell', news: false, keeps: false, send: true, send_held: '', told: 0, reading: '', ...more,
}); // prettier-ignore
const lv = (warn, crit, minutes, own = false) => ({ warn, crit, minutes, own });
const OWN = {
  id: 'ab12', on: true, name: 'Mine', reading: 'memory', target: '', target_name: '', below: false,
  level: 90, minutes: 10, where: 'tell', push: true, email: false, told: 1,
}; // prettier-ignore

const $ = (sel) => /** @type {any} */ (document.querySelector(sel));
const $$ = (sel) => /** @type {any[]} */ ([...document.querySelectorAll(sel)]);
const text = (sel) => $(sel).textContent.replace(/\s+/g, ' ').trim();
const inRow = (id, sel) => $(`[data-nal-id="${id}"] ${sel}`);
const type = (el, value) => {
  el.value = value;
  el.dispatchEvent(new Event('input', { bubbles: true }));
  el.dispatchEvent(new Event('change', { bubbles: true }));
};
const settled = async () => {
  await new Promise((r) => setTimeout(r, 0));
  await $('#box')?._saving;
  await new Promise((r) => setTimeout(r, 0));
};
async function draw() {
  document.body.innerHTML = '<div id="box"></div>';
  await alerts.drawAlerts($('#box'));
}

beforeEach(() => {
  HTMLDialogElement.prototype.showModal = vi.fn(function () {
    this.open = true;
  });
  HTMLDialogElement.prototype.close = vi.fn(function () {
    this.open = false;
    this.dispatchEvent(new Event('close'));
  });
  vi.clearAllMocks();
  would = null;
  page = {
    alerts: [
      row('cpu_temp', { reading: 'cpu_temp', levels: lv(75, 85, 1), told: 2 }),
      row('drive_temp', { reading: 'drive_temp', levels: lv(null, null, 0) }),
      row('fan_stop', { keeps: true }),
      row('app_trouble'),
      row('backup_ok', { news: true }),
      row('backup_failed', { keeps: true }),
      row('memory', { on: false, reading: 'memory', levels: lv(78, 90, 5) }),
    ],
    always: ['drive_failing', 'pool_trouble', 'signin', 'power_cut', 'too_hot'].map((id) => ({ id, send: true })),
    own: [OWN],
    drives: [
      { id: 'S1', dev: 'sda', name: 'HDD 1', warn: 50, crit: 55 },
      { id: 'S2', dev: 'nvme0', name: 'NVMe 1', warn: 70, crit: 75 },
    ],
    specs: SPEC,
    targets: { drive_temp: [{ id: 'S1', name: 'HDD 1' }], pool_full: [{ id: 'media', name: 'media' }], fan: [] },
    minutes_max: 120,
    own_max: 20,
    name_max: 60,
  };
});
afterEach(() => {
  delete (/** @type {any} */ (globalThis).kibotoUser);
});

describe('Kiboto’s alerts', () => {
  it('say when each one tells, the first five, then all', async () => {
    await draw();
    expect($$('[data-nal-id]:not(.is-rest)')).toHaveLength(5);
    expect(text('[data-nal-id="cpu_temp"] .ncx-note')).toBe('Over 75 °C, critical from 85 °C · for 1 minute');
    expect(text('[data-nal-id="drive_temp"] .ncx-note')).toBe('Each drive has its own levels · At once');
    expect(text('[data-nal-id="backup_ok"]')).toContain('Each time News');
    $('[data-nal="all"]').click();
    expect($$('[data-nal-id]:not(.is-rest)')).toHaveLength(7);
    expect(inRow('memory', '.nal-tag')).toBeNull(); // off: no "Needs you" beside it
    expect(document.activeElement).toBe($('[data-nal="all"]'));
  });

  it('saves the levels as a pair, and says why it does not', async () => {
    await draw();
    inRow('cpu_temp', '[data-nal="edit"]').click();
    expect(text('#nal-edit-cpu_temp')).toContain('It told you 2 times in the last 24 hours. The fans');
    expect(inRow('cpu_temp', '[data-nal="kiboto"]')).toBeNull(); // they are Kiboto's own already
    type(inRow('cpu_temp', '[data-nal-level="warn"]'), '90');
    expect(api.put).not.toHaveBeenCalled();
    expect(text('#nal-edit-cpu_temp .nal-err')).toBe('The critical level must be at or over the first one.');
    page.alerts[0].levels = lv(90, 95, 1, true);
    type(inRow('cpu_temp', '[data-nal-level="crit"]'), '95');
    await settled();
    expect(api.put).toHaveBeenCalledWith(`${API}/cpu_temp`, { levels: { warn: 90, crit: 95, minutes: 1 } });
    expect(text('[data-nal-id="cpu_temp"] .ncx-note')).toBe('Over 90 °C, critical from 95 °C · for 1 minute');
    inRow('cpu_temp', '[data-nal="kiboto"]').click();
    await settled();
    expect(api.put).toHaveBeenLastCalledWith(`${API}/cpu_temp`, { kiboto: true });
  });

  it('refuses a drive’s critical level under its first one, with the drive’s name, and sends only what changed', async () => {
    await draw();
    inRow('drive_temp', '[data-nal="edit"]').click();
    const crit = $('[data-nal-level="crit"][data-nal-drive="S2"]');
    type(crit, '60');
    expect(text('#nal-edit-drive_temp .nal-err')).toBe('NVMe 1: The critical level must be at or over the first one.');
    type(crit, '80');
    await settled();
    expect(api.put).toHaveBeenCalledWith(`${API}/drive_temp`, { levels: {}, drives: { S2: { warn: 70, crit: 80 } } });
  });

  it('keeps what is typed in the next field when the answer to the last one comes', async () => {
    await draw();
    inRow('cpu_temp', '[data-nal="edit"]').click();
    let answer;
    api.put.mockImplementationOnce(() => new Promise((r) => (answer = r)));
    type(inRow('cpu_temp', '[data-nal-level="warn"]'), '70');
    await new Promise((r) => setTimeout(r, 0));
    const crit = inRow('cpu_temp', '[data-nal-level="crit"]');
    crit.focus();
    crit.value = '9';
    answer(structuredClone(page));
    await settled();
    expect(document.activeElement).toBe(inRow('cpu_temp', '[data-nal-level="crit"]'));
    expect(document.activeElement).not.toBe(crit);
    expect(/** @type {any} */ (document.activeElement).value).toBe('9');
  });

  it('says what is lost for a failed backup, which has no History only of its own', async () => {
    await draw();
    $('[data-nal="all"]').click();
    inRow('backup_failed', '[data-nal="edit"]').click();
    expect(text('#nal-edit-backup_failed')).toContain('nobody hears that your files are no longer backed up');
    expect(inRow('backup_failed', '[data-nal-where]')).toBeNull();
    expect(inRow('backup_failed', '[data-nal="send"]').getAttribute('aria-checked')).toBe('true');
    inRow('backup_failed', '[data-nal="on"]').click();
    await settled();
    expect(api.put).toHaveBeenCalledWith(`${API}/backup_failed`, { on: false });
  });

  it('shows the server’s reason under the alert it is about', async () => {
    api.put.mockRejectedValueOnce(new Error('Give fan a level'));
    await draw();
    inRow('app_trouble', '[data-nal="on"]').click();
    await settled();
    expect(text('#nal-edit-app_trouble .nal-err')).toBe('Give fan a level');
    expect(inRow('app_trouble', '[data-nal="on"]').getAttribute('aria-checked')).toBe('true');
  });

  it('does not say always about one whose push was switched off, and offers it again', async () => {
    page.always[3].send = false;
    await draw();
    const [always, quiet] = $$('.nal-always-l');
    expect(always.textContent).not.toContain('The power goes out');
    expect(quiet.textContent).toContain('The power goes out');
    expect(text('.nal-warn')).toBe('Only in Needs you');
    $('[data-nal-again="power_cut"]').click();
    await settled();
    expect(api.put).toHaveBeenCalledWith(`${API}/power_cut`, { send: true });
  });

  it('shows one number for one day: a second one only when it differs', async () => {
    page.alerts[0].levels = lv(75, 85, 10, true);
    would = 2;
    await draw();
    inRow('cpu_temp', '[data-nal="edit"]').click();
    await settled();
    expect(text('#nal-edit-cpu_temp [data-nal-would]')).toBe('');
    would = 5;
    await draw();
    inRow('cpu_temp', '[data-nal="edit"]').click();
    await settled();
    expect(text('#nal-edit-cpu_temp [data-nal-would]')).toBe(
      'With these levels it would have been 5 times, by the readings kept every 5 minutes.'
    );
  });
});

describe('what the look review found', () => {
  it('a reading without a level opens for one when it is switched on, and is on once it has it', async () => {
    page.alerts.push(row('fan_slow', { on: false, reading: 'fan', levels: lv(null, null, 5) }));
    await draw();
    inRow('fan_slow', '[data-nal="on"]').click();
    await settled();
    expect(api.put).not.toHaveBeenCalled(); // the server's refusal was in English, whatever the language
    expect(text('#nal-edit-fan_slow .nal-err')).toBe('Give at least one level.');
    expect(document.activeElement).toBe(inRow('fan_slow', '[data-nal-level="warn"]'));
    type(inRow('fan_slow', '[data-nal-level="warn"]'), '400');
    await settled();
    expect(api.put).toHaveBeenCalledWith(`${API}/fan_slow`, {
      levels: { minutes: 5, warn: 400, crit: null },
      on: true,
    });
    // closed without a level: one that is given another day turns nothing on
    inRow('fan_slow', '[data-nal="on"]').click();
    inRow('fan_slow', '[data-nal="edit"]').click();
    inRow('fan_slow', '[data-nal="edit"]').click();
    type(inRow('fan_slow', '[data-nal-level="warn"]'), '500');
    await settled();
    expect(api.put.mock.calls.at(-1)[1]).not.toHaveProperty('on');
  });

  it('switched off, a failed backup opens and says what nobody hears, and keeps its tag', async () => {
    await draw();
    api.put.mockImplementationOnce(async () => {
      page.alerts.find((a) => a.id === 'backup_failed').on = false;
      return structuredClone(page);
    });
    inRow('backup_failed', '[data-nal="on"]').click();
    await settled();
    expect(text('#nal-edit-backup_failed')).toContain('While this is off, nobody hears that your files are no longer');
    expect(inRow('backup_failed', '.nal-tag').textContent).toBe('History only');
    expect(document.activeElement).toBe(inRow('backup_failed', '[data-nal="on"]'));
    expect(text('[aria-labelledby="nal-h"] .ncx-note')).toContain('stay in History even when they are off');
    // an alert that is told again needs no words about it
    inRow('app_trouble', '[data-nal="on"]').click();
    await settled();
    expect($('#nal-edit-app_trouble')).toBeNull();
  });

  it('an alert that is off greys out what it would do', async () => {
    page.alerts[3].on = false;
    await draw();
    inRow('app_trouble', '[data-nal="edit"]').click();
    expect($$('#nal-edit-app_trouble :is([data-nal-where], [data-nal="send"])').map((b) => b.disabled)).toEqual([true, true, true]); // prettier-ignore
  });

  it('says who is told while e-mail and the services are off, with the way to Household', async () => {
    page.sending = { services: true, phones: false, people: false };
    await draw();
    expect($('.nal-sending')).toBeNull();
    page.sending = { services: false, phones: true, people: false };
    await draw();
    expect(text('.nal-sending')).toBe(
      'Only phones with Kiboto are told: e-mail and other services are off. Open Household'
    );
    page.sending.phones = false;
    await draw();
    expect(text('.nal-sending')).toContain(
      'Nobody is told when something breaks, not even about a failing drive. Alerts are only in Needs you and History.'
    );
  });

  it('promises nothing while nobody is told: five that always tell are then five nobody hears of', async () => {
    page.always[3].send = false;
    for (const told of [undefined, { services: true }, { phones: true }, { people: true }]) {
      page.sending = told && { services: false, phones: false, people: false, ...told };
      await draw();
      expect(text('.nal-always')).toContain('These always tell you');
      expect($('.nal-sending.is-nobody')).toBeNull();
    }
    page.sending = { services: false, phones: false, people: false };
    for (const w of page.always) w.reaches = false;
    await draw();
    expect(text('.nal-always .ncs-h')).toBe('Nobody hears of these now either');
    expect($('.nal-always').textContent).not.toMatch(/always|Send it to/);
    expect($$('.nal-always-l li')).toHaveLength(5);
    expect($$('.nal-sending.is-nobody [data-ncs-house], .nal-always [data-ncs-house]')).toHaveLength(2);
  });

  it('says for each of the five whether it gets to somebody', async () => {
    page.sending = { services: false, phones: false, people: true };
    page.always.forEach((w) => (w.reaches = ['signin', 'power_cut'].includes(w.id)));
    page.always[3].send = false; // the power cut
    await draw();
    expect($$('.nal-always .ncs-h').map((h) => h.textContent)).toEqual([
      'These always tell you',
      'Nobody hears of these now',
      'Only in Needs you',
    ]);
    expect($$('.nal-always-l').map((l) => l.querySelectorAll('li').length)).toEqual([1, 3, 1]);
    expect(text('.nal-always-l.is-unheard')).toContain('A drive is failing');
    expect($$('[data-nal-again]').map((b) => b.dataset.nalAgain)).toEqual(['power_cut']);
  });

  it('counts in words that fit: not once, written, and no waiting', async () => {
    await draw();
    would = 0;
    $('[data-nal="own-edit"]').click();
    await settled();
    expect(text('[data-nal-would]')).toMatch(/^It would not have told you once in the last 7 days/);
    would = 14;
    $('.nal-dlg [data-nal-where="history"]').click();
    await settled();
    expect(text('[data-nal-would]')).toMatch(/^It would have been written 14 times in the last 7 days/);
    type($('[data-nal-o="reading"]'), 'pool_full');
    expect($('[data-nal-o="minutes"] option').textContent).toBe('No waiting');
    expect(text('.nal-f:has([data-nal-o="target"])')).toContain('Which pool');
    expect($('[data-nal-o="target"] option').textContent).toBe('Any pool');
  });

  it('keeps the place of the keyboard after deleting and after sending one again', async () => {
    page.always[3].send = false;
    await draw();
    const again = $('[data-nal-again="power_cut"]');
    expect(again.getAttribute('aria-label')).toBe('Send it to phones and by e-mail: The power goes out');
    again.focus();
    page.always[3].send = true;
    again.click();
    await settled();
    expect(document.activeElement).toBe($('#nal-h'));
    $('[data-nal="own-edit"]').click();
    $('[data-nal="delete"]').click();
    expect(text('.nal-dlg [role="status"]')).toBe('Delete it for good');
    page.own = [];
    $('[data-nal="delete"]').click();
    await settled();
    expect(document.activeElement).toBe($('[data-nal="new"]'));
  });
});

describe('My own alerts', () => {
  it('keeps a name as text', async () => {
    page.own = [{ ...OWN, name: '<img src=x onerror=alert(1)>' }];
    await draw();
    expect($('[data-nal-own] img')).toBeNull();
    $('[data-nal="own-edit"]').click();
    expect($('.nal-dlg img')).toBeNull();
    expect($('[data-nal-o="name"]').value).toBe('<img src=x onerror=alert(1)>');
  });

  it('is made from a reading, with a sentence that says what will happen', async () => {
    await draw();
    $('[data-nal="new"]').click();
    expect(text('[data-nal-say]')).toBe(
      'Processor temperature over 85 °C for 1 minute. The administrators see it in Needs you and get a push. It says so once more when it is back to normal.'
    );
    expect(api.post).not.toHaveBeenCalled(); // a minute is shorter than the stored readings are apart: no number
    would = 3;
    type($('[data-nal-o="reading"]'), 'memory');
    expect($('[data-nal-o="name"]').value).toBe('Memory is nearly full');
    type($('[data-nal-o="level"]'), '95');
    await settled();
    expect(text('[data-nal-would]')).toContain('It would have told you 3 times in the last 7 days');
    $('.nal-dlg [data-nal-where="history"]').click();
    expect($('.nal-dlg [data-nal="push"]')).toBeNull();
    expect(text('[data-nal-say]')).toContain('It is only written in History. Nobody gets a push or an e-mail.');
    type($('[data-nal-o="name"]'), 'Full');
    $('.nal-form').dispatchEvent(new Event('submit', { cancelable: true, bubbles: true }));
    await settled();
    expect(api.post).toHaveBeenLastCalledWith(`${API}/own`, {
      reading: 'memory', target: '', target_name: '', below: false, level: 95, minutes: 10, where: 'history',
      push: true, email: false, name: 'Full',
    }); // prettier-ignore
    expect($('.nal-dlg')).toBeNull();
  });

  it('refuses a level out of range and an empty name', async () => {
    await draw();
    $('[data-nal="own-edit"]').click();
    const submit = () => $('.nal-form').dispatchEvent(new Event('submit', { cancelable: true, bubbles: true }));
    type($('[data-nal-o="level"]'), '190');
    expect(text('.nal-dlg .nal-err')).toBe('A level must be from 1 to 100 %.');
    expect($('.nal-box').hidden).toBe(true);
    submit();
    type($('[data-nal-o="level"]'), '80');
    type($('[data-nal-o="name"]'), '  ');
    submit();
    expect(text('.nal-dlg .nal-err')).toBe('Give the alert a name.');
    expect(api.put).not.toHaveBeenCalled();
  });

  it('is deleted with a second press', async () => {
    await draw();
    $('[data-nal="own-edit"]').click();
    $('[data-nal="delete"]').click();
    expect(api.delete).not.toHaveBeenCalled();
    expect(text('[data-nal="delete"]')).toBe('Delete it for good');
    $('[data-nal="delete"]').click();
    await settled();
    expect(api.delete).toHaveBeenCalledWith(`${API}/own/ab12`);
  });

  it('there are no more than the server keeps', async () => {
    page.own = Array.from({ length: 20 }, (_, i) => ({ ...OWN, id: `x${i}` }));
    await draw();
    expect($('[data-nal="new"]').disabled).toBe(true);
    expect(text('[aria-labelledby="nal-own-h"] .ncx-note')).toBe('There can be 20 at most.');
  });
});

describe('the window', () => {
  const as = (scopes, role_id = 'superadmin') => {
    /** @type {any} */ (globalThis).kibotoUser = { username: 'u', role_id, scopes, preferences: {} };
    document.body.innerHTML = '';
  };

  it('has Alerts between For me and Household for administrators, with what they silenced', async () => {
    as(['*']);
    const win = await settings.openNotifSettings('silenced');
    expect($$('[data-ncs-view]').map((b) => b.dataset.ncsView)).toEqual(['me', 'alerts', 'house']);
    expect(win.dataset.view).toBe('alerts');
    expect($$('.ncs-silenced')).toHaveLength(1);
    expect($('#ncs-alerts .ncs-silenced')).not.toBeNull();
    await settings.showView(win, 'me');
    expect($('#ncs-me .ncs-silenced')).toBeNull();
  });

  it('has only For me for everybody else, who find what they silenced there', async () => {
    as(['system:view'], 'family');
    const win = await settings.openNotifSettings('alerts');
    expect(win.dataset.view).toBe('me');
    expect($('.ncs-tabs').hidden).toBe(true);
    expect($('#ncs-me .ncs-silenced')).not.toBeNull();
    expect(api.get).not.toHaveBeenCalledWith(API);
  });

  it('finds an alert by its words', async () => {
    as(['*']);
    const win = await settings.openNotifSettings('alerts');
    settings.findSetting(win, 'fan stops');
    const left = $$('[data-nal-id]').filter((r) => !r.classList.contains('ncs-miss'));
    expect(left.map((r) => r.dataset.nalId)).toEqual(['fan_stop']);
    // those behind "Show all" too: only the rows of the first five were there to be searched
    settings.findSetting(win, 'memory is nearly');
    expect(win.hasAttribute('data-finding')).toBe(true);
    expect($$('[data-nal-id]:not(.ncs-miss)').map((r) => r.dataset.nalId)).toEqual(['memory']);
    const css = readFileSync('frontend/src/styles/notif-alerts-lazy.css', 'utf8');
    expect(css).toContain('.ncs:not([data-finding]) .nal-item.is-rest');
    settings.findSetting(win, '');
    expect(win.hasAttribute('data-finding')).toBe(false);
  });

  it('Settings’ own search finds an alert by its name', async () => {
    const { appSetEntries } = await import('../components/settings-search/app-settings-list.js');
    const entry = appSetEntries(true).find((e) => e.key === 'nalt.kiboto');
    expect(entry.keys).toEqual(expect.arrayContaining(['A backup failed', 'Memory is nearly full', 'silence']));
  });
});

describe('Send alerts', () => {
  const load = () => import('../components/management/notifications.js');

  it('says who is told: phones only where one is signed up', async () => {
    const { alertSentence } = await load();
    const told = (phones, people = false) => ({ services: false, phones, people });
    expect(alertSentence({ enabled: false, told: told(true) })[0]).toBe(
      'Only phones with Kiboto are told: e-mail and other services are off.'
    );
    expect(alertSentence({ enabled: false, told: told(true, true) })[0]).toContain(
      'phones with Kiboto and people with an address of their own'
    );
    expect(alertSentence({ enabled: false, told: told(false) })[0]).toBe(
      'Nobody is told when something breaks, not even about a failing drive. Alerts are only in Needs you and History.'
    );
    expect(alertSentence({ enabled: true, told: told(true) })).toEqual(['Alerts go to phones with Kiboto.', false]);
    expect(alertSentence({ enabled: true, told: told(false) })[0]).toContain('yet: choose where');
  });

  it('says by hand only when the switch itself was used, and what that does before', async () => {
    const mod = await load();
    document.body.innerHTML =
      '<input type="checkbox" id="notif-master-enabled"><p id="notif-master-off-note" hidden></p><select id="notif-digest-mode"><option value="off"></option></select>';
    api.get.mockResolvedValueOnce({ enabled: true, told: { services: true, phones: true, people: false } });
    await mod.fetchAndRenderNotificationConfig();
    expect($('#notif-master-off-note').hidden).toBe(false);
    api.post.mockResolvedValue({ config: { enabled: false } });
    vi.useFakeTimers();
    try {
      $('#notif-digest-mode').dispatchEvent(new Event('change'));
      await vi.advanceTimersByTimeAsync(600);
      expect(api.post.mock.calls.at(-1)[1]).not.toHaveProperty('switched_by_hand');
      $('#notif-master-enabled').checked = false;
      $('#notif-master-enabled').dispatchEvent(new Event('change'));
      await vi.advanceTimersByTimeAsync(600);
      expect(api.post.mock.calls.at(-1)[1]).toMatchObject({ enabled: false, switched_by_hand: true });
      $('#notif-digest-mode').dispatchEvent(new Event('change'));
      await vi.advanceTimersByTimeAsync(600);
      expect(api.post.mock.calls.at(-1)[1]).not.toHaveProperty('switched_by_hand');
    } finally {
      vi.useRealTimers();
      api.post.mockImplementation(async (path) =>
        path.endsWith('/would-tell') ? { times: would } : structuredClone(page)
      );
    }
    expect($('#notif-master-off-note').hidden).toBe(true);
  });
});

it('the household’s settings do not send the switches back, which may be older than what Alerts holds', async () => {
  const mod = await import('../components/management/notifications.js');
  document.body.innerHTML = '<input type="checkbox" id="notif-master-enabled" checked>';
  api.post.mockResolvedValueOnce({ config: {} });
  await mod.saveNotificationsConfig({
    base: { enabled: true, notify_on_ups: false, notify_on_temp: true, language: 'en' },
  });
  const sent = /** @type {any[]} */ (api.post.mock.calls.at(-1));
  expect(sent[0]).toBe('/api/notifications/config');
  expect(Object.keys(sent[1]).filter((k) => k.startsWith('notify_on_'))).toEqual([]);
  const markup = readFileSync('frontend/src/windows/management-window.html', 'utf8');
  expect(markup).not.toContain('notif-toggle-');
  expect(markup).toContain('id="notif-open-alerts"');
  // Canvas .sth-switch role="switch" renders its own styled track directly
  expect(markup).toMatch(/class="sth-switch[^"]*"[^>]*role="switch"[^>]*id="notif-master-enabled"/);
});
