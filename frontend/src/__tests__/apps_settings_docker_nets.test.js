import { describe, it, expect } from 'vitest';
import { settingsHtml } from '../components/apps-settings.js';

describe('App Center Settings: the Docker networks group', () => {
  it('is real markup, not HTML printed as text', () => {
    const el = document.createElement('div');
    el.innerHTML = String(settingsHtml());
    expect(el.querySelector('details#apps-docker-nets')).not.toBeNull();
    expect(el.textContent).not.toContain('<details');
  });
});
