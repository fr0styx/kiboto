/** Built-in HTTPS: what the certificate covers, the redirect switch, and trusting this NAS on devices. */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { api } from '../api.js';
import { renderTlsCard, tlsStatus } from '../components/tls-card.js';

const flush = () => new Promise((r) => setTimeout(r, 10));
const BUILTIN = {
  enabled: true,
  ready: true,
  serving: true,
  redirect: true,
  port: 8082,
  names: ['kiboto.local', 'localhost', '192.168.1.20'],
  valid_until: 1830000000,
  ca_name: 'Kiboto nas local CA',
  ca_fingerprint: 'AB:CD',
};

describe('built-in HTTPS card', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  it('says off, starting or on with the .local name and port', () => {
    expect(tlsStatus(null)).toContain('Off');
    expect(tlsStatus({ ...BUILTIN, serving: false })).toContain('Starting');
    expect(tlsStatus(BUILTIN)).toContain('https://kiboto.local:8082');
  });

  it('shows the names, the fingerprint and the steps, and switches the redirect', async () => {
    document.body.innerHTML = '<div id="tls-card" hidden></div>';
    vi.spyOn(api, 'get').mockResolvedValue({ builtin: BUILTIN });
    const put = vi.spyOn(api, 'put').mockResolvedValue({});
    await renderTlsCard();
    const card = document.getElementById('tls-card');
    expect(card.hidden).toBe(false);
    expect(card.querySelector('#tls-names').textContent).toContain('192.168.1.20');
    expect(card.querySelector('#tls-fingerprint').textContent).toContain('AB:CD');
    expect(card.querySelectorAll('#tls-steps li').length).toBe(6);
    card.querySelector('#tls-redirect').click();
    await flush();
    expect(put).toHaveBeenCalledWith('/api/network/https/builtin', { redirect: false });
  });

  it('downloads the authority as .crt and as .cer for Windows', async () => {
    document.body.innerHTML = '<div id="tls-card" hidden></div>';
    vi.spyOn(api, 'get').mockResolvedValue({ builtin: BUILTIN });
    const dl = vi.spyOn(api, 'downloadBlob').mockResolvedValue('x');
    await renderTlsCard();
    document.getElementById('tls-ca-pem').click();
    document.getElementById('tls-ca-der').click();
    expect(dl).toHaveBeenCalledWith('/api/network/https/ca?format=pem', 'kiboto-local-ca.crt');
    expect(dl).toHaveBeenCalledWith('/api/network/https/ca?format=der', 'kiboto-local-ca.cer');
  });

  it('offers no switch or download while built-in HTTPS is off', async () => {
    document.body.innerHTML = '<div id="tls-card" hidden></div>';
    vi.spyOn(api, 'get').mockResolvedValue({ builtin: { enabled: false } });
    await renderTlsCard();
    expect(document.getElementById('tls-redirect')).toBeNull();
    expect(document.getElementById('tls-ca-pem')).toBeNull();
  });

  it('hides itself when the status cannot be read', async () => {
    document.body.innerHTML = '<div id="tls-card"></div>';
    vi.spyOn(api, 'get').mockRejectedValue(new Error('x'));
    await renderTlsCard();
    expect(document.getElementById('tls-card').hidden).toBe(true);
  });
});
