// The Apps rebuild (3 Dec), a pasted docker run in "Add your own app": names that do not fit, each
// warning in words, the server's own words when it refuses, and the dialog's convert button that
// fills the Compose file and the name. Fixtures follow POST /api/docker/convert/run.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api } from '../api.js';

vi.mock('../components/stack-apply.js', () => ({ applyStack: vi.fn(async () => true) }));

const { nameFromRun, runWarningText, convertRun, openAddOwnApp } = await import('../components/add-own-app.js');

const flush = () => new Promise((r) => setTimeout(r, 0));

beforeEach(() => {
  document.body.innerHTML = '';
});
afterEach(() => vi.restoreAllMocks());

describe('a name from the command', () => {
  it('is empty when nothing fits', () => {
    expect(nameFromRun()).toBe('');
    expect(nameFromRun('')).toBe('');
    expect(nameFromRun('docker run -d _hidden')).toBe(''); // a name starts with a letter or digit
    expect(nameFromRun('docker run -d registry.example.com/team/')).toBe('');
    expect(nameFromRun('docker run -d @sha256:abc')).toBe('');
    expect(nameFromRun('docker run -d ghcr.io/home/Assistant_Core:2024.1')).toBe('assistant_core');
    expect(nameFromRun('docker run --name="my.app" nginx')).toBe('my-app');
  });
});

describe('what the conversion says', () => {
  it('each warning in words, an unknown one as left out', () => {
    expect(runWarningText({ key: 'docker_socket', params: { option: '-v /var/run/docker.sock' } })).toBe(
      'It gets control of Docker (-v /var/run/docker.sock).'
    );
    expect(runWarningText({ key: 'host_network', params: { option: '--network host' } })).toBe(
      'It uses the machine’s own network (--network host).'
    );
    expect(runWarningText({ key: 'capabilities', params: { option: '--cap-add NET_ADMIN' } })).toBe(
      'It asks for extra powers (--cap-add NET_ADMIN).'
    );
    expect(runWarningText({ key: 'new', params: { option: '--gpus all' } })).toBe('--gpus all was left out.');
    expect(runWarningText(null)).toBe(' was left out.');
  });

  it('a clean conversion is done, a server sentence is kept, and a refusal says why', async () => {
    const post = vi.spyOn(api, 'post').mockResolvedValueOnce({ compose: 'services: {}\n' });
    const ok = await convertRun('  sudo docker container run --name web nginx  ');
    expect(post).toHaveBeenCalledWith('/api/docker/convert/run', {
      command: 'sudo docker container run --name web nginx',
    });
    expect(ok).toEqual({
      compose: 'services: {}\n',
      name: 'web',
      why: 'Done. Check the Compose file, then add the app.',
    });
    post.mockResolvedValueOnce({ compose: 'x', warnings: ['a sentence from an older server'] });
    expect((await convertRun('docker run nginx')).why).toBe(
      'Check these before adding it: a sentence from an older server'
    );
    post.mockResolvedValueOnce(null);
    expect(await convertRun('docker run nginx')).toEqual({
      compose: '',
      name: 'nginx',
      why: 'Done. Check the Compose file, then add the app.',
    });
    post.mockRejectedValueOnce(Object.assign(new Error('Bad request'), { body: { detail: 'unknown option --foo' } }));
    expect(await convertRun('docker run --foo nginx')).toEqual({ compose: '', name: '', why: 'Bad request' });
    post.mockRejectedValueOnce('offline');
    expect((await convertRun('docker run nginx')).why).toBe('offline');
    expect((await convertRun()).why).toBe('Paste a command that starts with "docker run".');
  });
});

describe('the convert button in the dialog', () => {
  it('fills the Compose file and the name, and keeps a name already typed', async () => {
    const post = vi.spyOn(api, 'post').mockResolvedValue({ compose: 'services:\n  web:\n    image: nginx\n' });
    const dlg = openAddOwnApp();
    const $ = (id) => /** @type {any} */ (dlg.querySelector(`#${id}`));
    expect(document.activeElement).toBe($('own-app-name'));
    $('own-app-run').value = 'docker run -d --name web -p 8088:80 nginx:1.27';
    $('own-app-convert').click();
    expect($('own-app-convert').disabled).toBe(true);
    expect($('own-app-msg').textContent).toBe('Turning the command into a Compose file…');
    await flush();
    expect($('own-app-convert').disabled).toBe(false);
    expect($('own-app-compose').value).toBe('services:\n  web:\n    image: nginx\n');
    expect($('own-app-name').value).toBe('web');
    expect($('own-app-msg').textContent).toBe('Done. Check the Compose file, then add the app.');
    expect(document.activeElement).toBe($('own-app-compose'));
    $('own-app-name').value = 'my-site';
    $('own-app-run').value = 'docker run --name other nginx';
    $('own-app-convert').click();
    await flush();
    expect($('own-app-name').value).toBe('my-site');
    expect(post).toHaveBeenCalledTimes(2);
  });

  it('a command that is not docker run, or a name that does not fit, leaves the fields alone', async () => {
    vi.spyOn(api, 'post').mockResolvedValue({ compose: 'services: {}\n' });
    const dlg = openAddOwnApp();
    const $ = (id) => /** @type {any} */ (dlg.querySelector(`#${id}`));
    $('own-app-run').value = 'podman run nginx';
    $('own-app-convert').click();
    await flush();
    expect($('own-app-msg').textContent).toBe('Paste a command that starts with "docker run".');
    expect($('own-app-compose').value).toBe('');
    $('own-app-run').value = 'docker run -d -p 1:1 _hidden';
    $('own-app-convert').click();
    await flush();
    expect($('own-app-compose').value).toBe('services: {}\n');
    expect($('own-app-name').value).toBe('');
  });

  it('opens as a modal where the browser has one, and Escape removes it', () => {
    HTMLDialogElement.prototype.showModal = function showModal() {
      this.setAttribute('open', '');
    };
    HTMLDialogElement.prototype.close = function close() {
      this.removeAttribute('open');
    };
    try {
      const dlg = openAddOwnApp();
      expect(dlg.hasAttribute('open')).toBe(true);
      dlg.dispatchEvent(new Event('close'));
      expect(document.getElementById('own-app-dialog')).toBeNull();
      const again = openAddOwnApp();
      /** @type {HTMLElement} */ (again.querySelector('#own-app-cancel')).click();
      expect(again.hasAttribute('open')).toBe(false);
      expect(again.isConnected).toBe(false);
    } finally {
      delete HTMLDialogElement.prototype.showModal;
      delete HTMLDialogElement.prototype.close;
    }
  });
});
