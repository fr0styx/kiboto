import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';

const apiMock = {
  get: vi.fn(),
  post: vi.fn(),
  request: vi.fn(),
};
const showToast = vi.fn();

vi.mock('../api.js', () => ({ api: apiMock }));
vi.mock('../toast.js', () => ({ showToast }));

describe('Batch 4 (r604): AI pack multi-vendor UI, NDJSON streaming, and warming auto-poll', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    apiMock.get.mockReset();
    apiMock.post.mockReset();
    apiMock.request.mockReset();
    showToast.mockClear();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('shows accurate NVIDIA/AMD/Intel GPU vendor labels and Size preset label', async () => {
    const { packHtml } = await import('../components/ai-pack-settings.js');
    const nvHtml = packHtml({
      installed: false,
      state: 'idle',
      box: { ram_gb: 32, gpu: true, gpu_vendor: 'nvidia', npu: false },
      recommendation: { preset: 'large', why: '32 GB RAM' },
    });
    expect(nvHtml).toContain('NVIDIA GPU');
    expect(nvHtml).toContain('Size');

    const amdHtml = packHtml({
      installed: false,
      state: 'idle',
      box: { ram_gb: 16, gpu: true, gpu_vendor: 'amd', npu: true },
      recommendation: { preset: 'standard', why: '16 GB RAM' },
    });
    expect(amdHtml).toContain('AMD GPU');
    expect(amdHtml).toContain('NPU');

    const cpuHtml = packHtml({
      installed: false,
      state: 'idle',
      box: { ram_gb: 8, gpu: false, npu: false },
      recommendation: { preset: 'small', why: '8 GB RAM' },
    });
    expect(cpuHtml).toContain('CPU');
  });

  it('streams NDJSON incrementally via body.getReader(), handles trailing buffer, and falls back to string', async () => {
    const { readInstall } = await import('../components/ai-pack-settings.js');
    const encoder = new TextEncoder();
    const chunks = [
      encoder.encode('\nnot-json\n{"step":"pull","percent":10,"message":"Downloading..."}\n'),
      encoder.encode('{"step":"done","percent":100,"message":"Ready."}'),
    ];
    let i = 0;
    const fakeRes = {
      body: {
        getReader: () => ({
          read: async () =>
            i < chunks.length ? { value: chunks[i++], done: false } : { value: undefined, done: true },
        }),
      },
    };
    const seen = [];
    const last = await readInstall(fakeRes, (ev) => seen.push(ev.message));
    expect(seen).toEqual(['Downloading...', 'Ready.']);
    expect(last.step).toBe('done');

    // Fallback string path
    const fallbackEvents = [];
    const last2 = await readInstall('{"step":"ok","message":"Fallback"}\n', (ev) => fallbackEvents.push(ev.message));
    expect(fallbackEvents).toEqual(['Fallback']);
    expect(last2.step).toBe('ok');
  });

  it('auto-polls /api/ai/pack every 4s while warming and streams install progress on form submit', async () => {
    vi.useFakeTimers();
    const { renderAiPack } = await import('../components/ai-pack-settings.js');
    const section = document.createElement('section');
    const mount = document.createElement('div');
    section.append(mount);
    document.body.append(section);

    apiMock.get
      .mockResolvedValueOnce({
        state: 'warming',
        box: { ram_gb: 32, gpu: true, gpu_vendor: 'nvidia' },
        recommendation: { preset: 'standard', why: '32 GB' },
      })
      .mockResolvedValueOnce({
        state: 'ready',
        in_use: false,
        box: { ram_gb: 32, gpu: true, gpu_vendor: 'nvidia' },
        recommendation: { preset: 'standard', why: '32 GB' },
      });

    await renderAiPack(mount, true);
    expect(apiMock.get).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(4100);
    expect(apiMock.get).toHaveBeenCalledTimes(2);

    // Submit install form and verify incremental progress text update
    const encoder = new TextEncoder();
    let idx = 0;
    const chunks = [encoder.encode('{"step":"done","message":"Installed!"}\n')];
    apiMock.request.mockResolvedValueOnce({
      ok: true,
      body: {
        getReader: () => ({
          read: async () =>
            idx < chunks.length ? { value: chunks[idx++], done: false } : { value: undefined, done: true },
        }),
      },
    });
    apiMock.get.mockResolvedValueOnce({
      state: 'ready',
      in_use: true,
      box: { ram_gb: 32, gpu: true, gpu_vendor: 'nvidia' },
      recommendation: { preset: 'standard', why: '32 GB' },
    });

    const form = mount.querySelector('[data-ai-pack-install]');
    form.dispatchEvent(new Event('submit', { cancelable: true, bubbles: true }));
    await vi.runAllTimersAsync();
    expect(showToast).toHaveBeenCalledWith('Installed!', 'success');
  });
});
