// Kib on the desktop: its face floats in a corner and opens Kib's own window.
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';
import { initKibBuddy, openKib } from '../components/kib-buddy.js';

// the face is in index.html, so it is there in the first frame (instant refresh)
const FACE = fs
  .readFileSync(path.resolve(__dirname, '../../index.html'), 'utf8')
  .match(/<button type="button" id="kib-buddy"[\s\S]*?<\/button>/)[0];

describe('Kib on the desktop', () => {
  beforeEach(() => document.body.insertAdjacentHTML('beforeend', FACE));
  afterEach(() => {
    document.body.innerHTML = '';
    delete (/** @type {any} */ (window).openKibWindow);
  });

  it('puts the face there once, named for screen readers', () => {
    const btn = initKibBuddy();
    expect(btn.id).toBe('kib-buddy');
    expect(btn.getAttribute('aria-label')).toBe('Ask Kib');
    expect(btn.querySelector('.kib-buddy-label').textContent).toBe('Ask Kib');
    expect(btn.querySelectorAll('.kib-buddy-eye')).toHaveLength(2);
    expect(initKibBuddy()).toBe(btn);
    expect(document.querySelectorAll('#kib-buddy')).toHaveLength(1);
  });

  it("opens Kib's own window on its chat, not Settings, and hops", () => {
    const open = vi.fn();
    /** @type {any} */ (window).openKibWindow = open;
    const btn = initKibBuddy();
    btn.click();
    expect(open).toHaveBeenCalledWith('mgmt-pane-ai-chat');
    expect(btn.classList.contains('is-tapped')).toBe(true);
    const end = new Event('animationend');
    Object.defineProperty(end, 'animationName', { value: 'kib-buddy-tap' });
    btn.dispatchEvent(end);
    expect(btn.classList.contains('is-tapped')).toBe(false);
    const other = new Event('animationend');
    Object.defineProperty(other, 'animationName', { value: 'kib-buddy-bob' });
    btn.classList.add('is-tapped');
    btn.dispatchEvent(other);
    expect(btn.classList.contains('is-tapped')).toBe(true);
  });

  it('is the whole mark: case, screen, eyes and the amber light', () => {
    const btn = initKibBuddy();
    for (const part of [
      '.kib-buddy-case',
      '.kib-buddy-screen',
      '.kib-buddy-light',
      '.kib-buddy-shadow',
      '.kib-buddy-body',
    ]) {
      expect(btn.querySelector(part)).not.toBeNull();
    }
  });

  it('is wired only where the page has it', () => {
    document.body.innerHTML = '';
    expect(initKibBuddy()).toBeNull();
  });

  it('keeps the way the last visit left it until the account is read, then says how it is', async () => {
    const { KibotoEventBus } = await import('../event-bus.js');
    const said = vi.fn();
    KibotoEventBus.on('boot:shown', said);
    const btn = initKibBuddy();
    btn.hidden = true; // the head script's hint
    KibotoEventBus.emit('session:user', null);
    expect(btn.hidden).toBe(true);
    expect(said).not.toHaveBeenCalled();
    KibotoEventBus.emit('session:user', { preferences: {} });
    expect(btn.hidden).toBe(false);
    expect(said.mock.lastCall[0]).toEqual({ name: 'nokib', shown: false });
    KibotoEventBus.off?.('boot:shown', said);
  });

  it('does nothing before Kib can be opened', () => {
    expect(() => openKib(/** @type {any} */ ({}))).not.toThrow();
  });
});
