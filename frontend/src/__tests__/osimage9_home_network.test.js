/** OSIMAGE-9: which network is home: the question after an administrator signs in, and the warning
 *  on the Security page while a public network is home without the owner choosing it. */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { api, ApiError } from '../api.js';
import {
  askHomeNetworkAtSignIn,
  chosenNetworks,
  homeWarningHtml,
  openHomeNetworkDialog,
} from '../components/home-network.js';
import { renderFirewallCard } from '../components/firewall-card.js';

const ASK = { ask: true, seen: ['203.0.113.0/28'], public_home: [], chosen: false, home: [] };
const OLD = { ask: false, seen: [], public_home: ['203.0.113.0/28'], chosen: false, home: ['203.0.113.0/28'] };

if (typeof HTMLDialogElement !== 'undefined' && !HTMLDialogElement.prototype.showModal) {
  HTMLDialogElement.prototype.showModal = function showModal() {
    this.open = true;
  };
  HTMLDialogElement.prototype.close = function close() {
    this.open = false;
  };
}

const dialog = () => /** @type {HTMLDialogElement} */ (document.querySelector('.fw-home-dialog'));
const pick = (value) => {
  const r = /** @type {HTMLInputElement} */ (dialog().querySelector(`input[name="fwhome"][value="${value}"]`));
  r.checked = true;
};
const submit = () =>
  dialog()
    .querySelector('form')
    ?.dispatchEvent(new Event('submit', { cancelable: true }));

afterEach(() => {
  vi.restoreAllMocks();
  document.body.innerHTML = '';
});

describe('the warning (Security page)', () => {
  it('shows for a public network recorded before, or a question not answered; else nothing', () => {
    expect(String(homeWarningHtml(OLD))).toContain('203.0.113.0/28, a public network');
    expect(String(homeWarningHtml(ASK))).toContain('not been told which network is home');
    const opened = { ...ASK, chosen: true, let_in: ['203.0.113.0/28'] };
    expect(String(homeWarningHtml(opened))).toContain('Only this page is open from 203.0.113.0/28');
    expect(String(homeWarningHtml({ ask: false, public_home: [] }))).toBe('');
    expect(String(homeWarningHtml(undefined))).toBe('');
  });

  it('sits on the firewall card and opens the question', async () => {
    document.body.innerHTML = '<div id="firewall-card"></div>';
    vi.spyOn(api, 'get').mockResolvedValue({ enabled: true, possible: true, outside: {}, home_question: OLD });
    await renderFirewallCard();
    const btn = /** @type {HTMLButtonElement} */ (document.getElementById('fw-home-choose'));
    expect(document.getElementById('fw-home-warn')?.textContent).toContain('203.0.113.0/28');
    btn.click();
    await vi.waitFor(() => expect(dialog()).not.toBeNull());
    dialog().querySelector('#fwhome-later')?.dispatchEvent(new Event('click'));
    expect(dialog()).toBeNull();
  });
});

describe('the question', () => {
  it('reads the choice: the private networks, a network seen, or one typed', () => {
    document.body.innerHTML = `<form>
      <input type="radio" name="fwhome" value="" checked>
      <input type="radio" name="fwhome" value="203.0.113.0/28">
      <input type="radio" name="fwhome" value="other"><input id="fwhome-other-net" value="">
    </form>`;
    const form = /** @type {HTMLFormElement} */ (document.querySelector('form'));
    expect(chosenNetworks(form)).toEqual([]);
    /** @type {HTMLInputElement} */ (form.querySelector('[value="203.0.113.0/28"]')).checked = true;
    expect(chosenNetworks(form)).toEqual(['203.0.113.0/28']);
    /** @type {HTMLInputElement} */ (form.querySelector('[value="other"]')).checked = true;
    expect(chosenNetworks(form)).toBeNull();
    /** @type {HTMLInputElement} */ (form.querySelector('#fwhome-other-net')).value =
      ' 198.51.100.0/24, 100.71.4.0/24 ';
    expect(chosenNetworks(form)).toEqual(['198.51.100.0/24', '100.71.4.0/24']);
  });

  it('saves the answer, says a refusal in the dialog and asks for a typed network', async () => {
    const put = vi
      .spyOn(api, 'put')
      .mockRejectedValueOnce(
        new ApiError('Not a home network: 0.0.0.0/0.', {
          status: 400,
          body: { detail: 'Not a home network: 0.0.0.0/0.' },
        })
      )
      .mockResolvedValue({ ask: false, seen: [], public_home: [], chosen: true, home: ['203.0.113.0/28'] });
    const done = openHomeNetworkDialog(ASK);
    expect(dialog().textContent).toContain('This network: 203.0.113.0/28');
    pick('other');
    submit();
    expect(/** @type {HTMLElement} */ (dialog().querySelector('#fwhome-error')).hidden).toBe(false);
    expect(put).not.toHaveBeenCalled();
    /** @type {HTMLInputElement} */ (dialog().querySelector('#fwhome-other-net')).value = '0.0.0.0/0';
    submit();
    await vi.waitFor(() =>
      expect(dialog().querySelector('#fwhome-error')?.textContent).toContain('Not a home network')
    );
    pick('203.0.113.0/28');
    submit();
    expect(await done).toEqual({ ask: false, seen: [], public_home: [], chosen: true, home: ['203.0.113.0/28'] });
    expect(put).toHaveBeenLastCalledWith('/api/security/firewall/home', { networks: ['203.0.113.0/28'] });
    expect(dialog()).toBeNull();
  });

  it('after sign-in: asked only when the first start saw a public network', async () => {
    const get = vi.spyOn(api, 'get').mockResolvedValueOnce({ ...ASK, ask: false });
    expect(await askHomeNetworkAtSignIn()).toBeNull();
    get.mockRejectedValueOnce(new ApiError('Forbidden', { status: 403 }));
    expect(await askHomeNetworkAtSignIn()).toBeNull();
    get.mockResolvedValueOnce(ASK);
    const asked = askHomeNetworkAtSignIn();
    await vi.waitFor(() => expect(dialog()).not.toBeNull());
    dialog().dispatchEvent(new Event('cancel'));
    expect(await asked).toBeNull();
  });
});
