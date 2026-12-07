/** OS10-APPSVM-12: an app's "Web UI" link is only ever an http or https address. */
import { describe, it, expect } from 'vitest';
import { webUrlOf } from '../components/stack-modal.js';

describe('stack inspector web page link', () => {
  it('fills in this machine and keeps only web addresses', () => {
    const host = window.location.hostname;
    expect(webUrlOf({ webui_url: 'http://[HOST]:8096/' })).toBe(`http://${host}:8096/`);
    expect(webUrlOf({ webui_url: 'HTTPS://[HOST]/web' })).toBe(`HTTPS://${host}/web`);
    expect(webUrlOf({ webui_url: 'javascript:alert(1)' })).toBe('');
    expect(webUrlOf({ webui_url: 'ftp://[HOST]/' })).toBe('');
    expect(webUrlOf({})).toBe('');
    expect(webUrlOf(null)).toBe('');
  });
});
