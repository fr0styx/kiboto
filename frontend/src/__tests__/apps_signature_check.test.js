// P2-4: a real signature check behind the "Signed image" badge. The install dialog offers "Check the
// signature" for a maker the catalog names; the answer (verified for that digest, not signed, does
// not match, could not be reached, can't check here) is said as found and kept on the catalog entry.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api } from '../api.js';
import {
  rememberCatalog,
  trustPanelHtml,
  signatureText,
  checkSignature,
  fillInstallExtras,
} from '../components/catalog-trust.js';
import { isChecked } from '../components/catalog-view.js';
import { signatureFact } from '../components/apps-page.js';

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
  showDangerConfirm: vi.fn(),
}));

const DIGEST = `sha256:${'ab'.repeat(32)}`;
const app = (trust = {}) => ({
  id: 'homeassistant',
  name: 'Home Assistant',
  trust: { source: 'curated', signed: null, signature: null, signer: true, catalog_version: 'stable', ...trust },
});
// what the app's page says of its checks (appui-a: the cards carry no trust labels any more)
const badges = (a) => [isChecked(a) ? 'Checked by Kiboto' : 'Not checked', signatureFact(a)].filter(Boolean);

beforeEach(() => {
  vi.clearAllMocks();
  document.body.innerHTML = '';
});
afterEach(() => vi.restoreAllMocks());

describe('the answer in words', () => {
  it('each state, the digest when verified, nothing for no signer', () => {
    expect(signatureText({ state: 'verified', digest: DIGEST })).toBe(
      'Signed by its maker: the signature of this exact image (abababababab) checks out.'
    );
    expect(signatureText({ state: 'not_signed' })).toBe(
      'No signature was found for this image, so where it comes from cannot be checked.'
    );
    expect(signatureText({ state: 'mismatch' })).toContain('The signature does not match');
    expect(signatureText({ state: 'unreachable' })).toBe(
      'The signature could not be checked: the registry could not be reached.'
    );
    expect(signatureText({ state: 'unavailable' })).toBe('Kiboto can’t check signatures on this system.');
    expect(signatureText({ state: 'no_signer' })).toBe('');
    expect(signatureText(null)).toBe('');
  });

  it('the app page says signed only after a check passed; a mismatch is said', () => {
    expect(badges(app())).toEqual(['Checked by Kiboto']);
    expect(badges(app({ signed: true, signature: 'verified' }))).toEqual(['Checked by Kiboto', 'Signed image']);
    expect(badges(app({ signed: false, signature: 'mismatch' }))).toEqual([
      'Checked by Kiboto',
      'Signature does not match',
    ]);
    expect(badges(app({ signed: false, signature: 'not_signed' }))).toEqual(['Checked by Kiboto']);
  });

  it('the install dialog offers the check for a named signer, and says a kept answer', () => {
    const div = document.createElement('div');
    div.innerHTML = trustPanelHtml(app());
    expect(div.querySelector('.adm-sig-text')?.textContent).toBe(
      'Its maker signs its images; this one is not checked yet.'
    );
    expect(div.querySelector('.adm-sig-check')?.textContent).toBe('Check the signature');
    div.innerHTML = trustPanelHtml(app({ signed: false, signature: 'not_signed' }));
    expect(div.querySelector('.adm-sig')?.getAttribute('data-sig-state')).toBe('not_signed');
    expect(div.textContent).not.toContain('The image is not signed'); // said once, by the check's line
    div.innerHTML = trustPanelHtml(app({ signer: false }));
    expect(div.querySelector('.adm-sig')).toBeNull();
  });
});

describe('the install dialog names the image a kept answer was for', () => {
  it('a verified answer kept by the server shows its digest, never empty brackets', () => {
    const div = document.createElement('div');
    div.innerHTML = trustPanelHtml(app({ signed: true, signature: 'verified', signature_digest: DIGEST }));
    expect(div.querySelector('.adm-sig-text')?.textContent).toBe(
      'Signed by its maker: the signature of this exact image (abababababab) checks out.'
    );
    div.innerHTML = trustPanelHtml(app({ signed: true, signature: 'verified' })); // an older server
    const text = div.querySelector('.adm-sig-text')?.textContent || '';
    expect(text).toBe('Signed by its maker: the signature of this exact image checks out.');
    expect(text).not.toContain('()');
    expect(signatureText({ state: 'verified', digest: '' })).not.toContain('()');
  });

  it('a check run in the dialog keeps the digest for the next time it opens', async () => {
    const entry = app();
    const box = document.createElement('div');
    box.innerHTML = trustPanelHtml(entry);
    vi.spyOn(api, 'post').mockResolvedValue({ state: 'verified', signed: true, digest: DIGEST });
    await checkSignature(box, entry);
    expect(entry.trust.signature_digest).toBe(DIGEST);
    box.innerHTML = trustPanelHtml(entry);
    expect(box.querySelector('.adm-sig-text')?.textContent).toContain('(abababababab)');
  });
});

describe('a signature that could not be read', () => {
  it('is said as "could not be checked", not red, and not kept on the entry', async () => {
    expect(signatureText({ state: 'unreadable', digest: DIGEST })).toBe(
      'The signature could not be checked: a part of it could not be read. That does not mean it is wrong.'
    );
    const entry = app();
    const box = document.createElement('div');
    box.innerHTML = trustPanelHtml(entry);
    vi.spyOn(api, 'post').mockResolvedValue({ state: 'unreadable', signed: null, digest: DIGEST });
    const res = await checkSignature(box, entry);
    expect(res?.state).toBe('unreadable');
    expect(box.querySelector('.adm-sig')?.getAttribute('data-sig-state')).toBe('unreadable');
    expect(box.querySelector('.adm-sig-text')?.textContent).toContain('could not be read');
    expect(entry.trust.signature).toBeNull();
    expect(badges(entry)).toEqual(['Checked by Kiboto']);
  });
});

describe('checking', () => {
  it('runs only when asked, says the answer and keeps it on the catalog entry', async () => {
    const entry = app();
    rememberCatalog([entry]);
    document.body.innerHTML = '<div id="adm-trust"></div>';
    const post = vi.spyOn(api, 'post').mockImplementation(async (url) => {
      if (String(url).endsWith('/signature')) return { state: 'verified', signed: true, digest: DIGEST };
      throw new Error('no precheck here');
    });
    vi.spyOn(api, 'get').mockResolvedValue([]);
    await fillInstallExtras('homeassistant');
    expect(post).not.toHaveBeenCalledWith('/api/docker/catalog/homeassistant/signature');
    const box = /** @type {HTMLElement} */ (document.getElementById('adm-trust'));
    /** @type {HTMLElement} */ (box.querySelector('.adm-sig-check')).click();
    await vi.waitFor(() => expect(box.querySelector('.adm-sig')?.getAttribute('data-sig-state')).toBe('verified'));
    expect(post).toHaveBeenCalledWith('/api/docker/catalog/homeassistant/signature');
    expect(box.querySelector('.adm-sig-text')?.textContent).toContain('abababababab');
    expect(entry.trust.signed).toBe(true);
    expect(badges(entry)).toContain('Signed image');
  });

  it('a failed request is "could not be reached" and keeps nothing', async () => {
    const entry = app();
    const box = document.createElement('div');
    box.innerHTML = trustPanelHtml(entry);
    vi.spyOn(api, 'post').mockRejectedValue(new Error('offline'));
    const res = await checkSignature(box, entry);
    expect(res?.state).toBe('unreachable');
    expect(box.querySelector('.adm-sig-text')?.textContent).toBe(
      'The signature could not be checked: the registry could not be reached.'
    );
    expect(entry.trust.signed).toBeNull();
    expect(/** @type {HTMLButtonElement} */ (box.querySelector('.adm-sig-check')).disabled).toBe(false);
    expect(await checkSignature(document.createElement('div'), entry)).toBeNull();
  });
});
