import { describe, it, expect, beforeEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { showActionToast, showToast } from '../toast.js';

const SHEET = readFileSync(resolve(__dirname, '..', 'styles/18-toasts-dialogs.css'), 'utf8');

describe('Toast headings', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
  });

  it('calls an ordinary failure an error and announces it', () => {
    showToast('Could not rename the file.', 'error');
    const item = document.querySelector('.top-toast-item');
    expect(item).not.toBeNull();
    expect(item.textContent).toContain('Error');
    expect(item.textContent).not.toContain('Security alert');
    expect(item.getAttribute('role')).toBe('alert');
    expect(item.querySelector('.top-toast-close').getAttribute('aria-label')).toBe('Dismiss');
  });

  it('keeps security wording for security events', () => {
    showToast('Blocked a sign-in from a new address.', 'security');
    expect(document.querySelector('.top-toast-item').textContent).toContain('Security alert');
  });

  it('gives an error with a fix button (Make the folder) a red heading, not the brand colour', () => {
    document.head.innerHTML = `<style>${SHEET}</style>`;
    showActionToast('The folder is not there.', 'Make the folder', () => {}, 0, 'error');
    const item = document.querySelector('.top-toast-item');
    expect(item.classList.contains('is-error')).toBe(true);
    expect(item.getAttribute('role')).toBe('alert');
    const tag = item.querySelector('.tst-tag');
    expect(tag.textContent).toBe('Error');
    expect(getComputedStyle(tag).color).toBe('var(--kb-toast-err)');
    showActionToast('Moved to the Recycle Bin.', 'Undo', () => {}, 0);
    const info = document.querySelectorAll('.top-toast-item')[1];
    expect(info.classList.contains('is-error')).toBe(false);
    expect(getComputedStyle(info.querySelector('.tst-tag')).color).toBe('var(--kb-text-accent)');
    document.head.innerHTML = '';
  });

  it('on a phone, puts the fix button on its own row so the text keeps the width', () => {
    const phone = SHEET.slice(SHEET.indexOf('@media (max-width: 600px)'));
    expect(phone).toMatch(/\.top-toast-item \{ flex-wrap: wrap;/);
    expect(phone).toMatch(/\.tst-act \{ order: 3; flex: 1 1 100%;/);
  });
});
