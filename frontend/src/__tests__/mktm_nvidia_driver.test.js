// Settings › Hardware & power › Graphics (mkt-m): NVIDIA's own driver, off by default; the switch asks
// first, then the server installs it through the host door; the commands by hand and the docs stay.
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

let state;
let putFails = null;
const asked = [];
const sent = [];
const questions = [];
vi.mock('../api.js', () => ({
  api: {
    get: async (url) => {
      asked.push(url);
      if (state instanceof Error) throw state;
      return state;
    },
    put: async (url, body) => {
      sent.push([url, body]);
      if (putFails) throw putFails;
      state = { ...state, busy: true, can_switch: false };
      return state;
    },
  },
}));
vi.mock('../toast.js', () => ({
  showConfirmToast: (title, msg, ok) => {
    questions.push([title, msg]);
    return ok();
  },
}));

const { renderGraphics, driverStatus, driverLabel, secureBootNote } =
  await import('../components/management/nvidia-driver.js');

const CARD = { slot: '0000:01:00.0', pci_id: '10de:2504', driver: 'nouveau' };
const OS = {
  managed: true,
  cards: [CARD],
  docs: 'https://github.com/fr0styx/kiboto/blob/main/docs/HARDWARE.md#nvidia-graphics-cards',
  installed: false,
  in_use: false,
  restart: false,
  secure_boot: 'off',
  can_switch: true,
  commands: ["printf 'Types: deb' | sudo tee /x", 'sudo apt-get update', 'sudo apt-get install -y nvidia-driver'],
};

let mount;
beforeEach(() => {
  document.body.innerHTML = '<div id="hw-gpu-mount"></div>';
  mount = document.getElementById('hw-gpu-mount');
  asked.length = 0;
  sent.length = 0;
  questions.length = 0;
  putFails = null;
});

describe('Graphics: NVIDIA driver switch', () => {
  it('is off by default; it shows the card, the commands by hand and the docs', async () => {
    state = OS;
    await renderGraphics();
    expect(asked).toEqual(['/api/system/machine/nvidia']);
    const btn = /** @type {HTMLButtonElement} */ (mount.querySelector('.nvd-toggle'));
    expect(btn.disabled).toBe(false);
    expect(btn.getAttribute('aria-pressed')).toBe('false');
    expect(mount.querySelector('#nvd-status')?.textContent).toContain('built-in open driver');
    expect(mount.querySelector('#nvd-status')?.textContent).not.toContain('nouveau');
    expect(mount.querySelector('.nvd-hand summary')?.textContent).toContain('by hand');
    expect(mount.querySelector('.nvd-cmds')?.textContent).toBe(OS.commands.join('\n'));
    expect(mount.querySelector('.nvd-cards')?.textContent).toContain('Debian open driver');
    expect(mount.querySelector('.nvd-cards')?.textContent).not.toContain('10de:2504');
    expect(mount.querySelector('.nvd-cards li')?.getAttribute('title')).toContain('10de:2504');
    const link = /** @type {HTMLAnchorElement} */ (mount.querySelector('.nvd-docs'));
    expect(link.href).toBe(OS.docs);
    expect(link.rel).toContain('noopener');
    expect(mount.textContent).toContain('Use the graphics chip');
  });

  it('turning it on asks first, then installs and says it is busy', async () => {
    vi.useFakeTimers();
    try {
      state = OS;
      await renderGraphics();
      /** @type {HTMLButtonElement} */ (mount.querySelector('.nvd-toggle')).click();
      await vi.waitFor(() => expect(mount.querySelector('#nvd-status')?.textContent).toContain('few minutes'));
      expect(questions[0][0]).toBe("Install NVIDIA's driver");
      expect(questions[0][1]).toContain('next restart');
      expect(sent).toEqual([['/api/system/machine/nvidia', { on: true }]]);
      expect(/** @type {HTMLButtonElement} */ (mount.querySelector('.nvd-toggle')).disabled).toBe(true);
      // the page follows the unit until it ends
      state = { ...OS, busy: false, installed: true, restart: true };
      await vi.advanceTimersByTimeAsync(15000);
      expect(mount.querySelector('#nvd-status')?.textContent).toContain('never restarts');
    } finally {
      vi.useRealTimers();
    }
  });

  it('a refused change shows what the server said; removing asks in its own words', async () => {
    state = OS;
    await renderGraphics();
    putFails = new Error('A Kiboto update is running.');
    /** @type {HTMLButtonElement} */ (mount.querySelector('.nvd-toggle')).click();
    await vi.waitFor(() => expect(mount.querySelector('.nvd-error')?.hasAttribute('hidden')).toBe(false));
    expect(mount.querySelector('.nvd-error')?.textContent).toBe('A Kiboto update is running.');
    putFails = null;
    state = { ...OS, installed: true, in_use: true, failed: 'E: broken' };
    await renderGraphics();
    expect(mount.querySelector('.nvd-err')?.textContent).toContain('E: broken');
    /** @type {HTMLButtonElement} */ (mount.querySelector('.nvd-toggle')).click();
    await vi.waitFor(() => expect(sent.at(-1)).toEqual(['/api/system/machine/nvidia', { on: false }]));
    expect(questions.at(-1)?.[0]).toBe("Remove NVIDIA's driver");
  });

  it('asks for a restart once installed, and shows no commands', async () => {
    state = { ...OS, installed: true, restart: true, secure_boot: 'on' };
    await renderGraphics();
    expect(mount.querySelector('.nvd-toggle')?.getAttribute('aria-pressed')).toBe('true');
    expect(mount.querySelector('#nvd-status')?.textContent).toContain('never restarts');
    expect(mount.querySelector('.nvd-cmds')).toBeNull();
    expect(mount.textContent).toContain("this machine's own key");
    expect(mount.textContent).not.toContain('ZFS');
    expect(mount.textContent).not.toContain('DKMS');
  });

  it('says what the status, driver label and Secure Boot lines mean', () => {
    expect(driverStatus({ in_use: true })).toContain("NVIDIA's own driver");
    expect(driverLabel('nvidia')).toBe('NVIDIA');
    expect(driverLabel('nouveau')).toBe('Debian open driver');
    expect(driverLabel('')).toBe('none');
    expect(secureBootNote('waiting')).toContain('enrolled');
    expect(secureBootNote('off')).toBe('');
  });

  it('on Kiboto Companion leaves drivers to the host; without a card says so', async () => {
    state = { managed: false, cards: [CARD], docs: OS.docs };
    await renderGraphics();
    expect(mount.textContent).toContain('the host system installs');
    expect(mount.querySelector('.nvd-toggle')).toBeNull();
    state = { ...OS, cards: [] };
    await renderGraphics();
    expect(mount.textContent).toContain('No NVIDIA card found');
  });

  it('a failed read says so; no mount does nothing', async () => {
    state = new Error('403');
    await renderGraphics();
    expect(mount.textContent).toContain('could not be read');
    expect(await renderGraphics(null)).toBeNull();
  });

  it('has its own page in Hardware & power, for administrators', () => {
    const html = readFileSync(resolve(__dirname, '../windows/management-window.html'), 'utf8');
    const doc = new DOMParser().parseFromString(html, 'text/html');
    const entry = /** @type {HTMLElement} */ (doc.querySelector('[data-settings-page="hardware/graphics"]'));
    expect(entry.dataset.mgmtPane).toBe('pw-p-gpu');
    expect(entry.hasAttribute('data-admin-only')).toBe(true);
    const sec = doc.getElementById('hwo-gpu');
    expect(sec?.closest('#mgmt-sec-ups')).not.toBeNull(); // a lazy section: the shell does not grow
    expect(entry.dataset.mgmtTarget).toBe('mgmt-sec-ups');
    expect(sec?.querySelector('#hw-gpu-mount')).not.toBeNull();
  });
});
