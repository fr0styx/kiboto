import { describe, it, expect, vi, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { showBottomSheet } from '../toast.js';
import { TILES } from '../components/phone-shell.js';
import { reportOffline, reportOnline, isOffline } from '../connection.js';
import { wireAlertPresets } from '../components/setup-wizard.js';

describe('Batch 3C (r603): consumer UX/UI and a11y polish', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    reportOnline();
    document.body.innerHTML = '';
  });

  it('extracts bundles-lazy.css, fixes .kb-skeleton tokens, restores user-select and resizable kib-window', () => {
    const bundlesCss = readFileSync(resolve(__dirname, '../styles/bundles-lazy.css'), 'utf8');
    const mgmtCss = readFileSync(resolve(__dirname, '../styles/management-lazy.css'), 'utf8');
    const a11yCss = readFileSync(resolve(__dirname, '../styles/03-performance-a11y.css'), 'utf8');
    const glassCss = readFileSync(resolve(__dirname, '../styles/35-glass-context-menu.css'), 'utf8');
    const tokensCss = readFileSync(resolve(__dirname, '../styles/00-tokens.css'), 'utf8');
    const kibCss = readFileSync(resolve(__dirname, '../styles/kib-window.css'), 'utf8');
    const indexHtml = readFileSync(resolve(__dirname, '../../index.html'), 'utf8');

    expect(bundlesCss).toContain('.kb-bundle-card');
    expect(bundlesCss).toContain('.kb-zvpn-head');
    expect(mgmtCss).not.toContain('.kb-bundle-card');
    expect(a11yCss).toContain('var(--kb-glaze-5)');
    expect(a11yCss).toContain('var(--kb-glaze-12)');
    expect(a11yCss).not.toContain('var(--surface-soft)');
    expect(glassCss).toContain('.os-window.active-window');
    expect(glassCss).toContain('.os-window:not(.active-window)');
    expect(tokensCss).toContain('user-select: text;');
    expect(kibCss).toContain('resize: both;');
    expect(kibCss).toContain('var(--dock-height, 72px)');
    expect(indexHtml).toContain('id="suite-brand-badge" data-i18n="nav.badge" hidden');
  });

  it('showBottomSheet sets role=dialog, aria-modal=true, and aria-labelledby', () => {
    showBottomSheet({
      title: 'Quick actions',
      items: [{ label: 'Inspect', onClick: vi.fn() }],
    });
    const sheet = document.getElementById('mobile-bottom-sheet');
    expect(sheet).not.toBeNull();
    expect(sheet.getAttribute('role')).toBe('dialog');
    expect(sheet.getAttribute('aria-modal')).toBe('true');
    expect(sheet.getAttribute('aria-labelledby')).toBe('mobile-sheet-title');
    expect(document.getElementById('mobile-sheet-title')?.textContent).toBe('Quick actions');
  });

  it('distinguishes Ask Kib and Kib Settings tiles on phone launcher', () => {
    const tiles = TILES();
    const ask = tiles.find(([r]) => r === 'ask');
    const ai = tiles.find(([r]) => r === 'ai');
    expect(ask).toBeTruthy();
    expect(ai).toBeTruthy();
    expect(ai[1]).not.toBe(ask[1]);
    expect(ai[2]).not.toBe(ask[2]);
  });

  it('reportOffline renders a Retry now button that probes /api/health and reports online', async () => {
    const fetchSpy = vi.spyOn(window, 'fetch').mockResolvedValue(/** @type {any} */ ({ status: 200 }));
    reportOffline();
    expect(isOffline()).toBe(true);
    const btn = /** @type {HTMLButtonElement | null} */ (document.querySelector('.kb-offline-retry'));
    expect(btn).not.toBeNull();
    btn.click();
    await vi.waitFor(() => expect(isOffline()).toBe(false));
    expect(fetchSpy).toHaveBeenCalledWith('/api/health', { cache: 'no-store' });
  });

  it('wireAlertPresets renders structured fields for Email/ntfy/Telegram/Discord and builds Apprise URI', () => {
    document.body.innerHTML = `
      <div id="setup-alert-presets">
        <button type="button" data-alert-preset="ntfy://your-private-topic">ntfy</button>
        <button type="button" data-alert-preset="discord://webhook_id/token">Discord</button>
        <button type="button" data-alert-preset="mailto://user:app_password@gmail.com">Email</button>
        <button type="button" data-alert-preset="tgram://bot_token/chat_id">Telegram</button>
        <button type="button" data-alert-preset="json://example.com/webhook">Webhook</button>
      </div>
      <div id="setup-alert-structured" hidden></div>
      <input id="setup-notif-url" type="text" />
    `;
    wireAlertPresets(document);
    const input = /** @type {HTMLInputElement} */ (document.getElementById('setup-notif-url'));
    const structured = document.getElementById('setup-alert-structured');

    // ntfy structured field
    /** @type {HTMLElement} */ (document.querySelector('[data-alert-preset^="ntfy"]')).click();
    expect(structured.hidden).toBe(false);
    const topicInp = /** @type {HTMLInputElement} */ (structured.querySelector('[data-alert-field="topic"]'));
    topicInp.value = 'family-alerts';
    topicInp.dispatchEvent(new Event('input'));
    expect(input.value).toBe('ntfy://family-alerts');

    // Discord URL conversion
    /** @type {HTMLElement} */ (document.querySelector('[data-alert-preset^="discord"]')).click();
    const hookInp = /** @type {HTMLInputElement} */ (structured.querySelector('[data-alert-field="hook"]'));
    hookInp.value = 'https://discord.com/api/webhooks/12345/secretTok';
    hookInp.dispatchEvent(new Event('input'));
    expect(input.value).toBe('discord://12345/secretTok');

    // Webhook falls back to hiding structured box
    /** @type {HTMLElement} */ (document.querySelector('[data-alert-preset^="json"]')).click();
    expect(structured.hidden).toBe(true);
    expect(input.value).toBe('json://example.com/webhook');
  });
});
