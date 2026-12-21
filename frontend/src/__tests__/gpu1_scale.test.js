// gpu-1: Video settings' "Scale on the graphics chip" (videos-gpu.js): off by default, usable only
// while "Use the graphics chip" is on, a test before it turns on, and a line that says what resizing
// does or why it stays on the processor.
import { describe, it, expect, vi, afterEach } from 'vitest';
import { bindGpu, gpuHtml, scaleBlocked, scaleLine } from '../components/videos/videos-gpu.js';

const CHIP = { present: true, drivers: ['iHD'] };
const state = (over = {}) => ({
  on: false,
  decode: false,
  encode: false,
  scale: false,
  scale10: false,
  reason: '',
  detail: '',
  scale_reason: '',
  scale_detail: '',
  scale_offered: true, // these tests are about the switch as it works when offered
  tested_at: null,
  testing: false,
  chip: CHIP,
  forced_off: false,
  ...over,
});
const ON = { on: true, decode: true, encode: true };

afterEach(() => {
  document.body.innerHTML = '';
});

const box = () => /** @type {HTMLInputElement} */ (document.querySelector('[data-vgpu-scale]'));
const said = () => document.querySelector('[data-vgpu-scale-said]')?.textContent;

describe('Scale on the graphics chip', () => {
  it('says what resizing does, or why it stays on the processor', () => {
    expect(scaleLine(null)).toBe('');
    expect(scaleLine(state())).toBe('Off. Films made smaller are resized on the processor.');
    expect(scaleLine(state({ ...ON, scale: true, scale10: true }))).toBe(
      'On: films made smaller are resized on the graphics chip.'
    );
    expect(scaleLine(state({ ...ON, scale: true }))).toBe(
      'On: films made smaller are resized on the graphics chip; 10-bit films on the processor.'
    );
    expect(scaleLine(state({ ...ON, scale_reason: 'failed', scale_detail: 'resizing: no filter scale_vaapi' }))).toBe(
      'The test clip did not pass resizing, so films are resized on the processor. resizing: no filter scale_vaapi'
    );
    expect(scaleLine(state({ ...ON, scale_reason: 'stopped', scale_detail: 'device lost' }))).toBe(
      'Resizing turned off after an error. device lost'
    );
  });

  it('is off by default and usable only while the chip is on, saying why not', () => {
    document.body.innerHTML = String(gpuHtml(state()));
    expect(box().checked).toBe(false);
    expect(box().disabled).toBe(true);
    expect(box().closest('label')?.getAttribute('title')).toBe('Turn on Use the graphics chip first.');
    document.body.innerHTML = String(gpuHtml(state(ON)));
    expect(box().disabled).toBe(false);
    expect(box().checked).toBe(false);
    document.body.innerHTML = String(gpuHtml(state({ ...ON, scale: true })));
    expect(box().checked).toBe(true);
    for (const g of [
      state({ chip: { present: false, drivers: [] } }),
      state({ ...ON, forced_off: true }),
      state({ ...ON, testing: true }),
    ]) {
      document.body.innerHTML = String(gpuHtml(g));
      expect(box().disabled).toBe(true);
      expect(box().closest('label')?.getAttribute('title')).toBe(scaleBlocked(g));
      expect(scaleBlocked(g)).not.toBe('');
    }
    expect(scaleBlocked(null)).toBe('No graphics chip is passed to Kiboto.');
    expect(scaleBlocked(state(ON))).toBe('');
  });

  function mount(g, put) {
    document.body.innerHTML = `<div data-vset-body="gpu">${gpuHtml(g)}</div>`;
    return bindGpu({ body: document.body, put });
  }
  const toggle = (on) => {
    const el = box();
    el.checked = on;
    el.dispatchEvent(new Event('change', { bubbles: true }));
    return el;
  };

  it('turning it on tests resizing first, then shows what passed; off goes off', async () => {
    let answer = (_v) => {};
    const put = vi.fn(() => new Promise((r) => (answer = r)));
    const bound = mount(state(ON), put);
    const el = toggle(true);
    expect(put).toHaveBeenCalledWith('/api/videos/gpu/scale', { on: true });
    expect(el.disabled).toBe(true);
    expect(said()).toBe('Testing resizing on the graphics chip…');
    answer(state({ ...ON, scale: true, scale10: true }));
    await vi.waitFor(() => expect(said()).toBe('On: films made smaller are resized on the graphics chip.'));
    expect(box().checked).toBe(true);
    expect(document.activeElement).toBe(box());
    put.mockImplementation(async () => state(ON));
    toggle(false);
    expect(put).toHaveBeenLastCalledWith('/api/videos/gpu/scale', { on: false });
    await vi.waitFor(() => expect(box().checked).toBe(false));
    bound.destroy();
  });

  it('a refused change puts the switch back and says why', async () => {
    const refused = vi.fn(async () => {
      throw new Error('Turn on the graphics chip first.');
    });
    const bound = mount(state(ON), refused);
    const el = toggle(true);
    await vi.waitFor(() => expect(said()).toBe('Could not change it: Turn on the graphics chip first.'));
    expect(el.checked).toBe(false);
    expect(el.disabled).toBe(false);
    bound.destroy();
  });
});

describe('while this version does not offer resizing on the graphics chip', () => {
  it('shows no Scale on the graphics chip switch', () => {
    document.body.innerHTML = String(gpuHtml(state({ ...ON, scale_offered: false })));
    expect(box()).toBeNull();
    expect(document.querySelector('[data-vgpu-on]')).not.toBeNull();
  });
});
