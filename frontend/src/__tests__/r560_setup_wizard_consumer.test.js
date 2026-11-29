import fs from 'node:fs';
import { describe, it, expect } from 'vitest';
import { wireAlertPresets } from '../components/setup-wizard.js';

describe('Batch 2.2 (r560): consumer-focused Setup Wizard', () => {
  it('removes desktop min/max chrome and collapses hardware details on Step 1', () => {
    const html = fs.readFileSync('frontend/index.html', 'utf8');
    const start = html.indexOf('id="setup-wizard-modal"');
    const end = html.indexOf('id="drawer-overlay"', start);
    const modal = html.slice(start, end);
    expect(modal).not.toContain('id="setup-wizard-min"');
    expect(modal).not.toContain('id="setup-wizard-max"');
    expect(modal).toContain('id="setup-wizard-close"');
    expect(modal).toContain('<details data-setup-step="1" class="setup-hw-details">');
    expect(modal).toContain('id="setup-alert-presets"');
  });

  it('fills #setup-notif-url when a guided alert preset button is clicked', () => {
    document.body.innerHTML = `
      <div id="setup-alert-presets">
        <button type="button" data-alert-preset="ntfy://your-private-topic">ntfy push</button>
        <button type="button" data-alert-preset="mailto://user:app_password@gmail.com">Email</button>
      </div>
      <input id="setup-notif-url" type="text" value="">
    `;
    wireAlertPresets(document);
    /** @type {HTMLButtonElement} */ (document.querySelector('[data-alert-preset^="ntfy://"]')).click();
    expect(/** @type {HTMLInputElement} */ (document.getElementById('setup-notif-url')).value).toBe(
      'ntfy://your-private-topic'
    );
    /** @type {HTMLButtonElement} */ (document.querySelector('[data-alert-preset^="mailto://"]')).click();
    expect(/** @type {HTMLInputElement} */ (document.getElementById('setup-notif-url')).value).toBe(
      'mailto://user:app_password@gmail.com'
    );
  });
});
