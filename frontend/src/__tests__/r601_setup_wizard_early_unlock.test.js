import { beforeEach, describe, expect, it, vi } from 'vitest';

const apiGet = vi.fn();
const apiPost = vi.fn();
const setToken = vi.fn();
const showToast = vi.fn();
const stateObj = {
  stats: { security: { is_default_password: true } },
  latestStats: { security: { is_default_password: true } },
};

vi.mock('../api.js', () => ({
  api: { get: apiGet, post: apiPost, put: vi.fn().mockResolvedValue({}) },
  auth: { setToken },
}));
vi.mock('../state.js', () => ({ state: stateObj }));
vi.mock('../toast.js', () => ({ showToast }));
vi.mock('../components/dock.js', () => ({ bringToFront: vi.fn() }));
vi.mock('../management-dom.js', () => ({ onManagementDom: vi.fn() }));
vi.mock('../components/share-access.js', () => ({ grantShares: vi.fn() }));
vi.mock('../components/restore-box.js', () => ({ openRestoreBox: vi.fn() }));
vi.mock('../components/pool-copy-card.js', () => ({ lookWhenShown: vi.fn() }));

function buildDom() {
  document.body.innerHTML = `
    <div id="setup-wizard-modal" class="open">
      <div class="smart-modal-body">
        <div data-setup-step="1">
          <input id="setup-server-name" value="HomeNAS" />
          <button id="setup-restore-box">Restore</button>
          <button id="setup-restore-drives" hidden>Drives</button>
        </div>
        <div data-setup-step="2">
          <div id="setup-restore-note" hidden></div>
          <input id="setup-current-pwd" value="initial-pass" />
          <input id="setup-new-pwd" value="StrongPass123!" />
          <input id="setup-confirm-pwd" value="StrongPass123!" />
        </div>
        <div data-setup-step="3"><div id="setup-storage-info"></div></div>
        <div data-setup-step="4"><div id="setup-share-host"></div><div id="setup-share-form"></div></div>
        <div data-setup-step="5"></div>
        <div data-setup-step="6"><select id="setup-timezone"></select><input id="setup-notif-url" value="" /></div>
        <div id="setup-wizard-err" style="display:none"></div>
        <div class="swz-row-box">
          <button id="setup-wizard-skip">Skip</button>
          <button id="setup-wizard-submit">Complete setup & save</button>
        </div>
      </div>
    </div>
  `;
}

describe('Batch 1.1 Setup Wizard Step 2 unlock & restore shortcut', () => {
  beforeEach(() => {
    vi.resetModules();
    vi.clearAllMocks();
    localStorage.clear();
    stateObj.stats.security.is_default_password = true;
    stateObj.latestStats.security.is_default_password = true;
    apiGet.mockImplementation(async (url) => {
      if (url === '/api/auth/me') return { id: 'u1', username: 'admin', role: 'superadmin' };
      if (url === '/api/system/machine') return { managed: true };
      if (url === '/api/storage/platform') return { platform: 'kiboto', capabilities: { is_observer_mode: false } };
      if (url === '/api/storage/pools') return { pools: [], system_disk_kept_free: true };
      return {};
    });
    apiPost.mockImplementation(async (url) => {
      if (url === '/api/auth/login') return { token: 'new-tok' };
      return { ok: true };
    });
    buildDom();
  });

  it('commits password on Step 2 Next during first run so Step 3 storage loads unlocked', async () => {
    const mod = await import('../components/setup-wizard.js');
    mod.initSetupWizard();
    const nextBtn = document.getElementById('setup-wizard-next');
    nextBtn.click(); // Step 1 -> Step 2
    nextBtn.click(); // Step 2 -> commits password -> Step 3
    await vi.waitFor(() => {
      expect(apiPost).toHaveBeenCalledWith('/api/security', {
        current_password: 'initial-pass',
        new_password: 'StrongPass123!',
      });
    });
    expect(setToken).toHaveBeenCalledWith('new-tok', expect.anything());
    expect(stateObj.latestStats.security.is_default_password).toBe(false);
    expect(apiGet).toHaveBeenCalledWith('/api/storage/platform');
  });

  it('locks the saved password, so going Back cannot change it without saving', async () => {
    const mod = await import('../components/setup-wizard.js');
    mod.initSetupWizard();
    const nextBtn = document.getElementById('setup-wizard-next');
    nextBtn.click();
    nextBtn.click();
    await vi.waitFor(() => expect(setToken).toHaveBeenCalledWith('new-tok', expect.anything()));
    for (const id of ['setup-current-pwd', 'setup-new-pwd', 'setup-confirm-pwd'])
      expect(/** @type {HTMLInputElement} */ (document.getElementById(id)).readOnly).toBe(true);
  });

  it('says so and stays on the password step when signing in with the new password fails', async () => {
    apiPost.mockImplementation(async (url) => {
      if (url === '/api/auth/login') throw new Error('nope');
      return { ok: true };
    });
    const mod = await import('../components/setup-wizard.js');
    mod.initSetupWizard();
    const nextBtn = document.getElementById('setup-wizard-next');
    nextBtn.click();
    nextBtn.click();
    const err = document.getElementById('setup-wizard-err');
    await vi.waitFor(() => expect(err.textContent).toContain('new password is saved'));
    expect(apiGet).not.toHaveBeenCalledWith('/api/storage/platform');
    expect(showToast).not.toHaveBeenCalledWith(expect.stringContaining('now active'), 'success');
  });

  it('shortcut from Restore button saves password on Step 2 and opens restore without Steps 3-6', async () => {
    const mod = await import('../components/setup-wizard.js');
    mod.initSetupWizard();
    document.getElementById('setup-restore-box').click();
    const nextBtn = document.getElementById('setup-wizard-next');
    expect(nextBtn.textContent).toContain('restore');
    nextBtn.click();
    await vi.waitFor(() => {
      expect(document.getElementById('setup-wizard-modal').classList.contains('open')).toBe(false);
    });
    expect(apiPost).toHaveBeenCalledWith('/api/security', {
      current_password: 'initial-pass',
      new_password: 'StrongPass123!',
    });
  });
});
