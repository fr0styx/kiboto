/** The words of the 4 Dec decisions on the page: public app links and kids/guests, share links that go
 *  with a deleted account, alert kinds a role may route, and IPv6 held back while the firewall is off. */
import { describe, it, expect, vi, afterEach } from 'vitest';

const get = vi.fn();
vi.mock('../api.js', () => ({ api: { get, put: vi.fn(), post: vi.fn() } }));
const showBottomSheet = vi.fn();
const showConfirmToast = vi.fn();
vi.mock('../toast.js', () => ({ showBottomSheet, showConfirmToast, showToast: vi.fn() }));

const who = await import('../components/app-access-who.js');
const del = await import('../components/management/delete-person.js');
const alerts = await import('../components/my-alerts.js');
const ddns = await import('../components/ddns-card.js');

afterEach(() => {
  vi.clearAllMocks();
  document.body.innerHTML = '';
  delete (/** @type {any} */ (window).openManagementWindow);
});

describe('a public app link and kids and guests', () => {
  it('"everyone" says adults only through a public link, and the pick says by name', () => {
    document.body.innerHTML = String(who.whoFieldHtml({ who: { mode: 'some', people: [], groups: [] } }, true));
    const text = document.body.textContent;
    expect(text).toContain('Everyone with a Kiboto account (through a public link: adults only)');
    expect(document.querySelector('[data-aa-outside]').textContent).toContain(
      'kids and guests get in only when you pick them by name, not through a group'
    );
    expect(who.whoLine({ mode: 'everyone', people: [], groups: [] })).toBe(
      'Who can open it: everyone with a Kiboto account except kids and guests, after signing in.'
    );
  });

  it('who can look after it has no such line', () => {
    document.body.innerHTML = String(who.whoFieldHtml({ look_after: { people: [], groups: [] } }, true, 'team', true));
    expect(document.querySelector('[data-aa-outside]')).toBeNull();
  });
});

describe('deleting a person says how many share links go with them', () => {
  it('adds the count to each question, and nothing when there are none', () => {
    expect(del.deleteQuestion({ files: 'keep' }, 'lea', 1)).toContain(
      'Their 1 share link is deleted with the account.'
    );
    expect(del.deleteQuestion({ files: 'delete' }, 'lea', 3)).toContain(
      'Their 3 share links are deleted with the account.'
    );
    expect(del.deleteQuestion({ files: 'give', to: 'mum' }, 'lea', 2)).toMatch(/"From lea"\. Their 2 share links/);
    expect(del.deleteQuestion({ files: 'keep' }, 'lea')).not.toContain('share link');
  });

  it('counts the links the person made, and asks without a count when the list cannot be read', async () => {
    get.mockImplementation(async (url) =>
      url === '/api/share-links'
        ? [{ created_by: 'lea' }, { created_by: 'mum' }, { created_by: 'lea' }, null]
        : { users: [{ username: 'lea' }, { username: 'mum' }] }
    );
    expect(await del.shareLinksOf('lea')).toBe(2);
    await del.askDeletePerson({ id: 'u1', username: 'lea' }, vi.fn());
    showBottomSheet.mock.calls[0][0].items[0].onClick();
    expect(showConfirmToast.mock.calls[0][1]).toContain('Their 2 share links are deleted with the account.');

    get.mockRejectedValue(new Error('403'));
    expect(await del.shareLinksOf('lea')).toBe(0);
    get.mockResolvedValue({ not: 'a list' });
    expect(await del.shareLinksOf('lea')).toBe(0);
  });
});

describe('my alerts offer only the kinds the role may have', () => {
  it('a kid or guest sees why there are no kinds to tick', () => {
    document.body.innerHTML = alerts.myAlertsHtml(
      { ntfy_topic: 'kim', email: '', events: [], min_level: 'warning' },
      []
    );
    expect(document.querySelector('input[name=events]')).toBeNull();
    expect(document.querySelector('fieldset')).toBeNull();
    expect(document.querySelector('.my-alerts-note').textContent).toContain(
      'go to administrators and people who can see the system'
    );
    expect(document.querySelector('input[name=ntfy_topic]').value).toBe('kim'); // their own route stays
  });

  it('someone who sees the system ticks kinds as before', () => {
    document.body.innerHTML = alerts.myAlertsHtml({ events: ['camera'] }, ['camera', 'storage']);
    expect(document.querySelector('input[value=camera]').checked).toBe(true);
    expect(document.querySelector('.my-alerts-note')).toBeNull();
  });

  it('the saved kinds come from the boxes the page offered', async () => {
    const { api } = await import('../api.js');
    get.mockResolvedValue({ route: { ntfy_topic: 'kim', events: [] }, events: [] });
    document.body.innerHTML = '<div id="m"></div>';
    await alerts.renderMyAlerts(document.getElementById('m'));
    document.querySelector('[data-my-alerts]').dispatchEvent(new Event('submit', { cancelable: true }));
    await vi.waitFor(() => expect(api.put).toHaveBeenCalled());
    expect(vi.mocked(api.put).mock.calls[0][1].events).toEqual([]);
  });
});

describe('Dynamic DNS and IPv6 while the firewall is off', () => {
  it('says why IPv6 is not published and opens the firewall settings', async () => {
    const open = vi.fn();
    /** @type {any} */ (window).openManagementWindow = open;
    get.mockResolvedValue({ enabled: true, provider: 'duckdns', hostname: 'home.duckdns.org', ipv6_held: true });
    document.body.innerHTML = '<div id="ddns-card"></div>';
    await ddns.renderDdnsCard();
    const note = document.getElementById('ddns-ipv6');
    expect(note.textContent).toContain('IPv6 is not published');
    expect(note.textContent).toContain("Kiboto's firewall is off");
    document.getElementById('ddns-firewall').click();
    expect(open).toHaveBeenCalledWith('mgmt-sec-system-group', 'mgmt-pane-security');
  });

  it('says nothing when IPv6 is published or there is none', () => {
    expect(ddns.ipv6Html({ ipv6_held: false })).toBe('');
    expect(ddns.ipv6Html(null)).toBe('');
    delete (/** @type {any} */ (window).openManagementWindow);
    expect(() => ddns.openFirewall()).not.toThrow();
  });
});
