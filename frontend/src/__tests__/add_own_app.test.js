// Apps decision 3 with 4b: "Add your own app" from a Compose file, through the safe apply; one
// sheet since appcv-e: Check shows what it will start, then "Add and start" creates it.
import { describe, it, expect, vi } from 'vitest';

const applied = [];
let result = true;
vi.mock('../components/stack-apply.js', () => ({
  applyStack: async (name, compose, env, opts) => {
    applied.push({ name, compose, env, create: opts.create, asked: opts.asked });
    return result;
  },
}));
const posted = [];
let preview = {
  steps: [{ service: 'web', action: 'new', image: 'nginx:1.27', ports: ['8090'], folders: ['/mnt/apps/web'] }],
  elevated: [],
};
vi.mock('../api.js', () => ({
  api: {
    post: async (url, body) => {
      posted.push({ url, body });
      return preview;
    },
  },
}));

const { checkedLines, nameProblem, openAddOwnApp } = await import('../components/add-own-app.js');
const flush = () => new Promise((r) => setTimeout(r, 0));

describe('add your own app', () => {
  it('checks the name', () => {
    expect(nameProblem('')).toBe('Give the app a name.');
    expect(nameProblem('My App')).toMatch(/^Use small letters/);
    expect(nameProblem('-x')).toMatch(/^Use small letters/);
    expect(nameProblem('my-app_2')).toBe('');
  });

  it('asks for a name and a file, checks it, then creates through the safe apply', async () => {
    const done = vi.fn();
    const dlg = openAddOwnApp({ done });
    const $ = (id) => /** @type {any} */ (dlg.querySelector(`#${id}`));
    const submit = () => $('own-app-form').dispatchEvent(new Event('submit', { cancelable: true }));
    submit();
    expect($('own-app-msg').textContent).toBe('Give the app a name.');
    $('own-app-name').value = 'web';
    submit();
    expect($('own-app-msg').textContent).toBe('Paste the Compose file.');
    $('own-app-compose').value = 'services:\n  web:\n    image: nginx:1.27\n';
    $('own-app-envtext').value = 'TZ=UTC';
    expect($('own-app-go').textContent).toBe('Check');
    submit(); // Check: the server reads it; nothing runs
    await flush();
    expect(posted.at(-1)).toEqual({
      url: '/api/docker/stacks/web/preview',
      body: { compose_yaml: 'services:\n  web:\n    image: nginx:1.27\n', env_content: 'TZ=UTC' },
    });
    expect(applied).toHaveLength(0);
    expect($('own-app-checked').hidden).toBe(false);
    expect($('own-app-will').textContent).toContain('Open ports: 8090');
    expect($('own-app-go').textContent).toBe('Add and start');
    // a change after the check asks for a new one
    $('own-app-envtext').value = 'TZ=Europe/Berlin';
    $('own-app-envtext').dispatchEvent(new Event('input'));
    expect($('own-app-checked').hidden).toBe(true);
    expect($('own-app-go').textContent).toBe('Check');
    submit();
    await flush();
    result = false;
    submit(); // Add and start
    await flush();
    expect(applied.at(-1)).toEqual({
      name: 'web',
      compose: 'services:\n  web:\n    image: nginx:1.27\n',
      env: 'TZ=Europe/Berlin',
      create: true,
      asked: true,
    });
    expect(document.getElementById('own-app-dialog')).not.toBeNull(); // kept open when not created
    result = true;
    submit();
    await flush();
    expect(document.getElementById('own-app-dialog')).toBeNull();
  });

  it('says what it will start, and access to the machine in red', () => {
    const quiet = checkedLines(preview);
    expect(quiet.host).toBe(false);
    expect(quiet.lines.map((l) => l.text)).toEqual([
      'Start parts: web',
      'Open ports: 8090',
      'Keep its data in /mnt/apps/web',
      'Ask for nothing on the machine itself',
    ]);
    const loud = checkedLines({
      steps: [{ service: 'x', action: 'new' }],
      elevated: [{ service: 'x', reasons: ['privileged'] }],
    });
    expect(loud.host).toBe(true);
    expect(loud.lines.at(-1)).toEqual({ text: 'x gets access to the host: privileged', crit: true });
  });

  it('a host-access file turns the button red; the X closes the sheet', async () => {
    preview = { steps: [{ service: 'x', action: 'new' }], elevated: [{ service: 'x', reasons: ['privileged'] }] };
    const dlg = openAddOwnApp();
    const $ = (id) => /** @type {any} */ (dlg.querySelector(`#${id}`));
    $('own-app-name').value = 'x';
    $('own-app-compose').value = 'services: {}';
    $('own-app-form').dispatchEvent(new Event('submit', { cancelable: true }));
    await flush();
    expect($('own-app-go').classList.contains('is-danger')).toBe(true);
    expect($('own-app-checked').classList.contains('is-host')).toBe(true);
    /** @type {HTMLElement} */ (dlg.querySelector('[data-sheet-x]')).click();
    expect(document.getElementById('own-app-dialog')).toBeNull();
  });

  it('the three ways in are tabs; the arrows move between them', () => {
    const dlg = openAddOwnApp();
    const way = (id) => /** @type {HTMLElement} */ (dlg.querySelector(`#oa-way-${id}`));
    const pane = (id) => /** @type {HTMLElement} */ (dlg.querySelector(`#oa-pane-${id}`));
    expect(pane('compose').hidden).toBe(false);
    way('link').click();
    expect(pane('link').hidden).toBe(false);
    expect(pane('compose').hidden).toBe(true);
    expect(/** @type {HTMLElement} */ (dlg.querySelector('#own-app-go')).hidden).toBe(true);
    way('link').dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
    expect(way('run').getAttribute('aria-selected')).toBe('true');
    expect(pane('run').hidden).toBe(false);
    dlg.remove();
  });

  it('cancel closes it, and opening again starts fresh', () => {
    const first = openAddOwnApp();
    const second = openAddOwnApp();
    expect(document.querySelectorAll('#own-app-dialog')).toHaveLength(1);
    expect(first.isConnected).toBe(false);
    /** @type {HTMLElement} */ (second.querySelector('#own-app-cancel')).click();
    expect(document.getElementById('own-app-dialog')).toBeNull();
  });
});

it('rejects a preview that completed after the user edited migration settings', async () => {
  const dlg = openAddOwnApp();
  const $ = (id) => dlg.querySelector('#' + id);
  $('own-app-name').value = 'migration';
  $('own-app-compose').value = 'services: {}';
  const submit = () => $('own-app-form').dispatchEvent(new Event('submit', { cancelable: true }));
  submit();
  $('own-app-envtext').value = 'TZ=UTC';
  $('own-app-envtext').dispatchEvent(new Event('input'));
  await vi.waitFor(() => expect($('own-app-go').disabled).toBe(false));
  expect($('own-app-checked').hidden).toBe(true);
  expect($('own-app-msg').textContent).toContain('Check again');
  submit();
  await vi.waitFor(() => expect($('own-app-checked').hidden).toBe(false));
  expect($('own-app-checked').textContent).toContain('does not copy data');
  expect(applied.some((a) => a.name === 'migration')).toBe(false);
});
