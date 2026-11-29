import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
  },
}));

import { api } from '../api.js';
import { buildSocketStateRows, openNetSocketsDialog } from '../components/management/net-sockets-dialog.js';

afterEach(() => {
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('net-sockets-dialog', () => {
  it('builds ordered TCP socket state rows', () => {
    const rows = buildSocketStateRows({ established: 14, listen: 6 });
    expect(rows[0]).toEqual({ key: 'established', label: 'ESTABLISHED', count: 14 });
    expect(rows[1]).toEqual({ key: 'listen', label: 'LISTEN', count: 6 });
    expect(buildSocketStateRows(null)[0].count).toBe(0);
  });

  it('renders socket totals with and without hint, refreshes, and closes cleanly', async () => {
    api.get.mockResolvedValue({
      available: true,
      sockets_used: 320,
      tcp_total: 20,
      udp_total: 8,
      tcp_orphan: 0,
      states: { established: 12, listen: 5, time_wait: 3, close_wait: 0 },
      status: 'attention',
      hint: 'Elevated TIME_WAIT sockets.',
    });

    const dlg = await openNetSocketsDialog();
    expect(api.get).toHaveBeenCalledWith('/api/network/diagnostics/sockets');
    expect(dlg.textContent).toContain('ESTABLISHED');
    expect(dlg.textContent).toContain('Elevated TIME_WAIT sockets.');

    api.get.mockResolvedValue({
      available: true,
      sockets_used: 0,
      tcp_total: 0,
      udp_total: 0,
      states: {},
      hint: '',
    });
    dlg.querySelector('#nsock-refresh').click();
    await new Promise((r) => setTimeout(r, 0));
    expect(api.get).toHaveBeenCalledTimes(2);

    dlg.querySelector('[data-nsock-close]').click();
    expect(document.getElementById('net-sockets-dialog')).toBeNull();
  });

  it('handles showModal/close, backdrop click, cancel, unavailable /proc/net, and API errors', async () => {
    const origShow = HTMLDialogElement.prototype.showModal;
    const origClose = HTMLDialogElement.prototype.close;
    HTMLDialogElement.prototype.showModal = function () {
      this.setAttribute('open', '');
    };
    HTMLDialogElement.prototype.close = function () {
      this.removeAttribute('open');
    };
    try {
      api.get.mockResolvedValue({ available: false, sockets_used: 0, tcp_total: 0, udp_total: 0, states: {} });
      const dlgUnavail = await openNetSocketsDialog();
      expect(dlgUnavail.textContent).toContain('not available');
      dlgUnavail.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(document.getElementById('net-sockets-dialog')).toBeNull();

      api.get.mockRejectedValue('raw socket err');
      const dlgStr = await openNetSocketsDialog();
      expect(dlgStr.querySelector('#nsock-error').textContent).toContain('raw socket err');
      dlgStr.dispatchEvent(new Event('cancel', { cancelable: true }));
      expect(document.getElementById('net-sockets-dialog')).toBeNull();

      api.get.mockRejectedValue(new Error('Socket error'));
      const dlgErr = await openNetSocketsDialog();
      expect(dlgErr.querySelector('#nsock-error').textContent).toContain('Socket error');
    } finally {
      HTMLDialogElement.prototype.showModal = origShow;
      HTMLDialogElement.prototype.close = origClose;
    }
  });
});
