import { describe, it, expect, vi, beforeEach } from 'vitest';

const get = vi.fn();
const post = vi.fn();
vi.mock('../api.js', () => ({ api: { get, post } }));
const showToast = vi.fn();
const showConfirmToast = vi.fn();
vi.mock('../toast.js', () => ({ showToast, showConfirmToast }));

const { renderMoveCard, leftWords, itemWords, hasRoom } = await import('../components/system-disk-move.js');
const data = {
  pools: [
    { name: 'tiny', free_bytes: 1 << 20 },
    { name: 'tank', free_bytes: 8 * 1024 ** 3 },
  ],
  left_on_system_disk: { vms: 2, apps: ['jellyfin'], bytes: 2048 },
};

describe('What stayed on the system disk (APPSVM-4)', () => {
  /** @type {HTMLElement} */
  let box;
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '<div id="pools"></div>';
    box = /** @type {HTMLElement} */ (document.getElementById('pools'));
  });

  it('names what stayed, and nothing when nothing did', () => {
    expect(leftWords(data.left_on_system_disk)).toBe('virtual machines: 2; apps: jellyfin');
    expect(renderMoveCard(box, { pools: [], left_on_system_disk: {} })).toBeNull();
    const card = renderMoveCard(box, data);
    expect(card?.textContent).toContain('virtual machines: 2');
    expect(box.querySelectorAll('#system-disk-move').length).toBe(1);
    renderMoveCard(box, data);
    expect(box.querySelectorAll('#system-disk-move').length).toBe(1); // drawn again, not twice
    expect(itemWords({ kind: 'isos' })).toBe('Installer images');
    expect(itemWords({ kind: 'app', name: 'x' })).toBe('App x');
  });

  it('offers only the pools with room for what would move', () => {
    const card = /** @type {HTMLElement} */ (renderMoveCard(box, data));
    const [tiny, tank] = /** @type {HTMLOptionElement[]} */ ([...card.querySelectorAll('option')]);
    expect(tiny.disabled).toBe(true);
    expect(tiny.textContent).toBe('tiny (not enough room)');
    expect(tank.disabled).toBe(false);
    expect(/** @type {HTMLSelectElement} */ (card.querySelector('select')).value).toBe('tank');
    expect(hasRoom({ free_bytes: 1024 ** 3 + 2048 }, { bytes: 2048 })).toBe(true);
    const none = /** @type {HTMLElement} */ (renderMoveCard(box, { ...data, pools: [data.pools[0]] }));
    expect(/** @type {HTMLButtonElement} */ (none.querySelector('button')).disabled).toBe(true);
  });

  it('moves nothing while a virtual machine runs', async () => {
    get.mockResolvedValueOnce({
      fits: true,
      needed_bytes: 1,
      free_bytes: 1 << 30,
      items: [{ kind: 'vms', name: 'vms', problem: 'Shut these machines down first: Den.', running: ['Den'] }],
    });
    const card = /** @type {HTMLElement} */ (renderMoveCard(box, data));
    card.querySelector('button')?.click();
    await vi.waitFor(() =>
      expect(showToast).toHaveBeenCalledWith(
        'Shut these virtual machines down first; nothing moves while one runs: Den.'
      )
    );
    expect(showConfirmToast).not.toHaveBeenCalled();
  });

  it('asks first, saying what moves and the room it needs, then starts the move', async () => {
    get.mockResolvedValue({
      fits: true,
      needed_bytes: 2048,
      free_bytes: 1 << 30,
      items: [
        { kind: 'vms', name: 'vms', problem: '', bytes: 2048 },
        { kind: 'app', name: 'immich', problem: 'It was made from a Compose file', bytes: 9 },
      ],
    });
    post.mockResolvedValue({ job_id: 'j1' });
    const card = /** @type {HTMLElement} */ (renderMoveCard(box, data));
    card.querySelector('button')?.click();
    await vi.waitFor(() => expect(showConfirmToast).toHaveBeenCalled());
    expect(get).toHaveBeenCalledWith('/api/storage/system-disk/move/tank');
    const [, msg, onYes] = showConfirmToast.mock.calls[0];
    expect(msg).toContain('Virtual machines (2 KB) move to tank: 2 KB needed');
    expect(msg).toContain('App immich: It was made from a Compose file');
    expect(post).not.toHaveBeenCalled(); // nothing moves before the yes
    await onYes();
    expect(post).toHaveBeenCalledWith('/api/storage/system-disk/move/tank', {}, { confirmed: true });
    expect(showToast).toHaveBeenCalledWith('The move has started. Follow it in Jobs.', 'success');
  });

  it('refuses when the pool lacks the room, and says why when the server refuses', async () => {
    get.mockResolvedValueOnce({ fits: false, needed_bytes: 4096, free_bytes: 1024, items: [] });
    const card = /** @type {HTMLElement} */ (renderMoveCard(box, data));
    card.querySelector('button')?.click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('The pool has 1 KB free; 4 KB is needed.'));
    expect(showConfirmToast).not.toHaveBeenCalled();
    get.mockRejectedValueOnce(new Error('A move is under way already.'));
    card.querySelector('button')?.click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('A move is under way already.'));
    get.mockResolvedValueOnce({
      fits: true,
      needed_bytes: 1,
      free_bytes: 1 << 30,
      items: [{ kind: 'isos', problem: '' }],
    });
    post.mockRejectedValueOnce(new Error('no'));
    card.querySelector('button')?.click();
    await vi.waitFor(() => expect(showConfirmToast).toHaveBeenCalled());
    await showConfirmToast.mock.calls[0][2]();
    expect(showToast).toHaveBeenLastCalledWith('no');
  });
});
