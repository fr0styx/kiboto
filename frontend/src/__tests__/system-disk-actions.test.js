import { beforeEach, expect, it, vi } from 'vitest';
const api = { get: vi.fn(), post: vi.fn() };
vi.mock('../api.js', () => ({ api }));
const { mountDiskActions } = await import('../components/management/system-disk-actions.js');
const root = document.createElement('div');
beforeEach(() => {
  vi.resetAllMocks();
  document.body.replaceChildren(root);
  root.replaceChildren();
  const slot = document.createElement('div');
  root.append(slot);
  mountDiskActions(slot);
});
const click = async (name) => {
  const button = root.querySelector('[data-maintain="' + name + '"]');
  expect(button).toBeTruthy();
  button.click();
  await new Promise((resolve) => setTimeout(resolve, 0));
};
const healthy = { id: 'source', state: 'healthy', errors: 0, size: 12e9 };
const spare = { id: 'spare', model: '<em>disk</em>', why: '', size: 13e9, seen: 'reviewed' };
const one = { state: 'one', disks: [healthy], others: [spare], job: null };
const review = {
  phase: '',
  people: 2,
  machines: 1,
  apps: 1,
  light: 1,
  copies: 0,
  old_copies: 2,
  pools: ['photos'],
  mark: 'a'.repeat(128),
};
async function submit() {
  const form = root.querySelector('form');
  const field = form.querySelector('input[type=password]');
  field.value = 'test-only';
  form.requestSubmit();
  expect(api.post.mock.calls.some((c) => c[1].current_password)).toBe(false);
  form.querySelector('input[type=checkbox]').checked = true;
  form.requestSubmit();
  form.requestSubmit();
  expect(field.value).toBe('');
  await new Promise((resolve) => setTimeout(resolve, 0));
}
it('loads nothing until requested and escapes disk names', async () => {
  expect(api.get).not.toHaveBeenCalled();
  api.get.mockResolvedValue(one);
  await click('disks');
  expect(root.querySelector('em')).toBeNull();
  expect(root.textContent).toContain(spare.model);
  await click('add');
  await click('close');
  expect(api.post).not.toHaveBeenCalled();
});
it.each(['add', 'move', 'remove', 'stop'])(
  'only sends the reviewed %s once after password and consent',
  async (cmd) => {
    const inventory =
      cmd === 'remove'
        ? { ...one, state: 'two', disks: [{ ...healthy, id: 'spare' }, healthy] }
        : cmd === 'stop'
          ? { ...one, job: { kind: 'move', id: 'spare', step: 'first' } }
          : one;
    api.get.mockResolvedValue(inventory);
    api.post.mockResolvedValue({});
    await click('disks');
    await click(cmd);
    expect(root.textContent).toContain('spare');
    await submit();
    expect(api.post).toHaveBeenCalledTimes(1);
    expect(api.post).toHaveBeenCalledWith(
      '/api/system/disk/pair/' + cmd,
      { disk: 'spare', current_password: 'test-only', ...(['move', 'add'].includes(cmd) ? { seen: 'reviewed' } : {}) },
      { confirmed: true, timeout: 0 }
    );
  }
);
it.each([
  { ...one, waits: 'work' },
  { ...one, state: 'two', disks: [healthy, { ...healthy, id: 'other', state: 'unsure' }] },
  {
    ...one,
    others: [
      { ...spare, why: 'pool' },
      { ...spare, seen: '' },
    ],
  },
  { ...one, job: { kind: 'add', running: true } },
])('does not offer unsafe disk actions', async (data) => {
  api.get.mockResolvedValue(data);
  await click('disks');
  expect(root.querySelector('[data-maintain=add],[data-maintain=remove],[data-maintain=move]')).toBeNull();
});
it('size uses the dedicated read only route', async () => {
  api.get.mockResolvedValueOnce(one).mockResolvedValueOnce({ bytes: 6e9 });
  await click('disks');
  await click('measure');
  expect(root.textContent).toContain('6');
  expect(api.post).not.toHaveBeenCalled();
});
it('keeps all retained content and requires a fresh verified backup', async () => {
  api.get.mockResolvedValue(review);
  api.post.mockResolvedValueOnce({ copied: ['photos'], failed: [] }).mockResolvedValueOnce({ restarts: true });
  await click('review');
  expect(root.querySelector('form')).toBeNull();
  await click('copy');
  await submit();
  expect(api.post).toHaveBeenCalledTimes(2);
  expect(api.post).toHaveBeenLastCalledWith(
    '/api/system/reset',
    { current_password: 'test-only', copied: ['photos'], seen: review.mark, without_copy: false },
    { confirmed: true, timeout: 0 }
  );
});
it('does not reset when the settings copy fails', async () => {
  api.get.mockResolvedValue(review);
  api.post.mockResolvedValue({ copied: [], failed: ['photos'] });
  await click('review');
  await click('copy');
  expect(root.querySelector('form')).toBeNull();
  expect(root.querySelector('[role=alert]')).toBeTruthy();
});
it('offers cancellation while waiting for restart', async () => {
  api.get.mockResolvedValue({ ...review, phase: 'asked' });
  api.post.mockResolvedValue({});
  await click('review');
  await click('undo');
  expect(api.post).toHaveBeenCalledWith('/api/system/reset/cancel', {});
});

it('shows a destination label, warns for an occupied drive', async () => {
  api.get.mockResolvedValue({ ...one, others: [{ ...spare, on_it: { what: 'files', names: ['Photos'] } }] });
  await click('disks');
  await click('move');
  expect(root.textContent).toContain('Photos');
  expect(root.textContent).toContain('may contain files');
  expect(root.textContent).toContain('and restart');
});
it('requires all listed backup pools to succeed', async () => {
  api.get.mockResolvedValue({ ...review, pools: ['photos', 'home'] });
  api.post.mockResolvedValue({ copied: ['photos'], failed: [] });
  await click('review');
  await click('copy');
  expect(root.querySelector('form')).toBeNull();
});
it('does not reuse an authorization after a refusal', async () => {
  api.get.mockResolvedValue(one);
  api.post.mockRejectedValue(new Error('changed'));
  await click('disks');
  await click('add');
  await submit();
  expect(root.querySelector('[role=alert]')).toBeTruthy();
  expect(root.querySelector('form')).toBeNull();
});
it('hides destructive controls on a standby machine or while another reset is running', async () => {
  api.get.mockResolvedValueOnce({ ...review, stands_in: true }).mockResolvedValueOnce({ ...review, phase: 'moving' });
  await click('review');
  expect(root.querySelector('[data-maintain=copy]')).toBeNull();
  await click('close');
  await click('review');
  expect(root.querySelector('form')).toBeNull();
});

it('refreshes active progress without leaving a focused heading stuck', async () => {
  vi.useFakeTimers();
  const host = root.firstElementChild;
  const rect = vi.spyOn(host, 'getClientRects').mockReturnValue([{ width: 300 }]);
  try {
    api.get
      .mockResolvedValueOnce({ ...one, job: { kind: 'move', step: 'check', id: 'spare' } })
      .mockResolvedValueOnce(one);
    host.querySelector('[data-maintain=disks]').click();
    await vi.advanceTimersByTimeAsync(5);
    expect(host.querySelector('h3')).toBe(document.activeElement);
    await vi.advanceTimersByTimeAsync(5010);
    expect(api.get).toHaveBeenCalledTimes(2);
    expect(host.querySelector('[data-maintain=stop]')).toBeNull();
  } finally {
    rect.mockRestore();
    vi.useRealTimers();
  }
});

it('protects old system copies and indistinguishable targets', async () => {
  api.get.mockResolvedValue({
    ...one,
    others: [
      spare,
      spare,
      { ...spare, id: 'old', kiboto: null },
      { ...spare, id: 'returned', on_it: { what: 'twin' } },
    ],
  });
  await click('disks');
  expect(root.querySelector('[data-maintain=add],[data-maintain=move]')).toBeNull();
});
it('explains the need to keep both drives connected during an unfinished mirror', async () => {
  api.get.mockResolvedValue({ ...one, job: { kind: 'add', both: true, failed: true } });
  await click('disks');
  expect(root.textContent).toContain('Keep both disks connected');
});
it('shows blocked reset items without treating labels as markup', async () => {
  api.get.mockResolvedValue({ ...review, left: ['<em>mounted</em>'] });
  await click('review');
  expect(root.textContent).toContain('<em>mounted</em>');
  expect(root.querySelector('em,[data-maintain=copy]')).toBeNull();
});
it.each([{ copied: ['photos', 'photos'], failed: [] }, { copied: ['photos'] }])(
  'refuses ambiguous verification results',
  async (result) => {
    api.get.mockResolvedValue(review);
    api.post.mockResolvedValue(result);
    await click('review');
    await click('copy');
    expect(root.querySelector('form')).toBeNull();
    expect(root.querySelector('[role=alert]')).toBeTruthy();
  }
);

it.each([{ moved: { unwell: true } }, { left: { id: 'old' } }, { away: spare.id, away_ran: true }])(
  'protects either disk after competing boots',
  async (detail) => {
    api.get.mockResolvedValue({ ...one, ...detail });
    await click('disks');
    expect(root.querySelector('[data-maintain=move],[data-maintain=add]')).toBeNull();
  }
);
it('explains why disk changes are blocked during a scheduled reset', async () => {
  api.get.mockResolvedValue({ ...one, waits: 'reset' });
  await click('disks');
  expect(root.textContent).toContain('next restart');
  expect(root.querySelector('[data-maintain=move],[data-maintain=add],[data-maintain=measure]')).toBeNull();
});
it('explains legacy boot and hides changes even if inventory still includes a spare', async () => {
  api.get.mockResolvedValue({ ...one, cannot: 'bios' });
  await click('disks');
  expect(root.textContent).toContain('UEFI');
  expect(root.querySelector('[data-maintain=move],[data-maintain=add]')).toBeNull();
});
it('keeps exclusions visible before and after verifying a settings backup', async () => {
  api.get.mockResolvedValue({
    ...review,
    left_out: ['papers', 'written', 'backgrounds', 'friends', 'logs', '<b>other</b>'],
  });
  api.post.mockResolvedValue({ copied: ['photos'], failed: [] });
  await click('review');
  for (const action of ['before', 'after']) {
    if (action === 'after') await click('copy');
    expect(root.textContent).toContain('The settings backup may leave out files in these groups');
    expect(root.textContent).toContain(
      'Scanned documents, App stacks and scripts, Wallpapers, Links to other Kiboto systems, Logs, <b>other</b>'
    );
    expect(root.querySelector('b')).toBeNull();
  }
});

it('shows the server refusal detail instead of masking it with the generic fallback', async () => {
  api.get.mockRejectedValue({ body: { detail: 'Wrong password.' } });
  await click('disks');
  expect(root.querySelector('[role=alert]')?.textContent).toBe('Wrong password.');
});

it('shows plain-English reasons for unavailable disks from disk.why', async () => {
  api.get.mockResolvedValue({
    ...one,
    others: [
      { id: 'd1', model: 'PoolDisk', why: 'pool', size: 2e12, seen: 's1' },
      { id: 'd2', model: 'Stick', why: 'usb', size: 64e9, seen: 's2' },
      { id: 'd3', model: 'Tiny', why: 'small', size: 8e9, seen: 's3' },
      { id: 'd4', model: 'Other', why: '', size: 64e9, seen: '' },
    ],
  });
  await click('disks');
  expect(root.textContent).toContain('Part of a storage pool');
  expect(root.textContent).toContain('USB or removable drive');
  expect(root.textContent).toContain('Too small');
  expect(root.textContent).toContain('Unavailable');
});

it('guides users without storage pools instead of trapping them on Reset settings', async () => {
  const openSection = vi.fn();
  window.openManagementSection = openSection;
  api.get.mockResolvedValue({ ...review, pools: [] });
  await click('review');
  expect(root.textContent).toContain('No storage pool is available yet');
  expect(root.querySelector('[data-maintain="copy"]')).toBeNull();
  await click('open-storage');
  expect(openSection).toHaveBeenCalledWith('settings/storage/storage');
  await click('open-backup');
  expect(openSection).toHaveBeenCalledWith('settings/backup/settings');
  delete window.openManagementSection;
});
