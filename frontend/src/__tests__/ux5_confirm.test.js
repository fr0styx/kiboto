import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { showConfirmToast, confirmButtonFor } from '../toast.js';

const modal = () => document.getElementById('confirm-toast-modal');
const ok = () => document.getElementById('confirm-toast-ok');
const cancel = () => document.getElementById('confirm-toast-cancel');
const key = (k, opts = {}) => document.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true, ...opts }));

describe('confirm dialog (UX-5, UX-6)', () => {
  beforeEach(() => {
    document.body.innerHTML = '<button id="opener">Open</button>';
    vi.useFakeTimers();
  });
  afterEach(() => vi.useRealTimers());

  it('names the action on its button and is red only when destructive', () => {
    expect(confirmButtonFor('Delete user', '')).toEqual({ label: 'Delete user', destructive: true });
    expect(confirmButtonFor('Restart Samba', '')).toEqual({ label: 'Restart Samba', destructive: false });
    expect(confirmButtonFor('Confirm action', 'Delete snapshot x?')).toEqual({ label: 'Continue', destructive: true });
    expect(confirmButtonFor('Benutzer löschen', '')).toMatchObject({ destructive: true });
    expect(confirmButtonFor('Apply', '', { okText: 'Save', destructive: false })).toEqual({
      label: 'Save',
      destructive: false,
    });
  });

  it('takes focus, keeps Tab inside, and gives focus back', () => {
    const opener = document.getElementById('opener');
    opener.focus();
    showConfirmToast('Restart Samba', 'Clients reconnect.', vi.fn());
    vi.advanceTimersByTime(20);
    expect(document.activeElement).toBe(ok()); // not destructive: starts on the action
    key('Tab');
    expect(modal().contains(document.activeElement)).toBe(true);
    for (let i = 0; i < 5; i++) key('Tab', { shiftKey: i % 2 === 0 });
    expect(modal().contains(document.activeElement)).toBe(true);
    key('Escape');
    expect(document.activeElement).toBe(opener);
  });

  it('starts on Cancel for a destructive action', () => {
    showConfirmToast('Delete VM', 'Gone for good.', vi.fn());
    vi.advanceTimersByTime(20);
    expect(document.activeElement).toBe(cancel());
    expect(ok().style.background).toContain('kb-confirm-danger'); // red, at 4.5:1 with white (NUX-16)
  });

  it('can carry one tick, off, saying what ticking it means, and hands its state over', () => {
    const onConfirm = vi.fn();
    const tick = { label: 'Also delete their storage', note: (on) => (on ? '2 apps lose it.' : '') };
    showConfirmToast('Delete 2 containers', 'Remove a, b?', onConfirm, null, { tick, destructive: true });
    vi.advanceTimersByTime(20);
    const box = document.querySelector('#confirm-toast-tick input');
    const note = document.querySelector('#confirm-toast-tick .cfd-tick-note');
    expect(box.checked).toBe(false);
    expect(document.querySelector('#confirm-toast-tick label').textContent).toContain('Also delete their storage');
    expect(note.textContent).toBe('');
    box.checked = true;
    box.dispatchEvent(new Event('change'));
    expect(note.textContent).toBe('2 apps lose it.');
    ok().click();
    expect(onConfirm).toHaveBeenCalledWith({ ticked: true });
    // the next question has no tick unless it asks for one, and its answer carries none
    const plain = vi.fn();
    showConfirmToast('Delete VM', 'Gone for good.', plain);
    vi.advanceTimersByTime(20);
    expect(document.getElementById('confirm-toast-tick')).toBeNull();
    ok().click();
    expect(plain).toHaveBeenCalledWith(undefined);
  });

  it('asks to type the name before a big delete', () => {
    const onConfirm = vi.fn();
    showConfirmToast('Remove share', 'The share goes away.', onConfirm, null, {
      typeToConfirm: 'media',
      destructive: true,
    });
    vi.advanceTimersByTime(20);
    const input = document.getElementById('confirm-toast-type-input');
    expect(document.activeElement).toBe(input);
    expect(ok().disabled).toBe(true);
    ok().click();
    expect(onConfirm).not.toHaveBeenCalled();
    input.value = 'medi';
    input.dispatchEvent(new Event('input'));
    expect(ok().disabled).toBe(true);
    input.value = 'media';
    input.dispatchEvent(new Event('input'));
    expect(ok().disabled).toBe(false);
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it('drops the name field for the next, ordinary confirm', () => {
    showConfirmToast('Remove share', 'x', vi.fn(), null, { typeToConfirm: 'media' });
    key('Escape');
    showConfirmToast('Restart Samba', 'y', vi.fn());
    expect(document.getElementById('confirm-toast-type-input')).toBeNull();
    expect(ok().disabled).toBe(false);
  });
});
