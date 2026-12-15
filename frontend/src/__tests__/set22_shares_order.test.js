import { describe, it, expect } from 'vitest';
import markup from '../windows/management-window.html?raw';

describe('Shared folders: the name, the folders first, the rest folded (SET-22, Shares 5)', () => {
  it('is called Shared folders; the folders first, the ways to connect a page of their own', () => {
    const doc = new DOMParser().parseFromString(markup, 'text/html');
    const pane = /** @type {HTMLElement} */ (doc.getElementById('mgmt-pane-storage-shares'));
    expect(pane.querySelector('[data-i18n="shares.page_title"]')?.textContent).toBe('Shared folders');
    expect(doc.getElementById('btn-refresh-shares')).toBeNull();
    // "Other ways to connect" is a page of its own now, Ways to connect, no longer folded (setcv-f)
    expect(pane.querySelector('details#shares-advanced')).toBeNull();
    const connect = /** @type {HTMLElement} */ (pane.querySelector('.set-part#shr-connect'));
    expect(connect.querySelector('#proto-pill-smb')).not.toBeNull();
    expect(connect.querySelector('#shares-sftp-mount')).not.toBeNull();
    expect(connect.querySelector('#iscsi-card')).not.toBeNull();
    const parts = [...pane.querySelectorAll(':scope > .set-part')].map((e) => e.id);
    expect(parts).toEqual(['shr-folders', 'shr-connect', 'shr-mac', 'shr-enc', 'shr-links']);
    expect(pane.querySelector('#shr-folders #mgmt-storage-shares-mount')).not.toBeNull();
  });
});
