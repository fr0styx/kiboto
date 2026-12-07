// OS10-UI-9: the dialogs right after the first sign-in (setup wizard, own password, required two-step) draw their
// buttons once, so they wait for the whole language instead of drawing English around German text; the sign-in
// screen's toast, offline banner and install hint words are in each language's sign-in part.
import { describe, it, expect, vi, afterEach } from 'vitest';
import { collectSignInKeys } from '../../scripts/build-en-boot.mjs';

const initSetupWizard = vi.fn();
vi.mock('../components/setup-wizard.js', () => ({ initSetupWizard, openSetupWizard: vi.fn() }));
vi.mock('../management-dom.js', () => ({
  ensureManagementDom: vi.fn(() => Promise.resolve()),
  onManagementDom: vi.fn(),
  applyTranslations: vi.fn(),
}));
const showResetPasswordModal = vi.fn();
const start2FASetup = vi.fn();
vi.mock('../components/users.js', () => ({ showResetPasswordModal, start2FASetup }));

afterEach(() => localStorage.removeItem('kiboto_language'));

const tick = () => new Promise((r) => setTimeout(r, 0));

describe('first dialogs wait for the whole language', () => {
  it('wizard, own password and two-step setup open only once the rest of German is in', async () => {
    vi.resetModules(); // signed out: the setup file loaded the whole language as someone signed in
    const i18n = await import('../i18n.js');
    await i18n.setLanguage('de', { remember: false });
    expect(i18n.languagePartial('de')).toBe(true);

    const { loadSetupWizard } = await import('../components/setup-wizard-gate.js');
    const { chooseOwnPassword } = await import('../components/first-password.js');
    const { promptRequiredMfa } = await import('../components/session.js');
    const wizard = loadSetupWizard();
    const own = chooseOwnPassword({ id: 'u1', username: 'sam' });
    expect(promptRequiredMfa({ mfa_setup_required: true })).toBe(true);
    await tick();
    await tick();
    expect(initSetupWizard).not.toHaveBeenCalled();
    expect(showResetPasswordModal).not.toHaveBeenCalled();
    expect(start2FASetup).not.toHaveBeenCalled();

    await i18n.loadRestOfLanguage();
    await wizard;
    await own;
    expect(initSetupWizard).toHaveBeenCalledTimes(1);
    expect(showResetPasswordModal).toHaveBeenCalledWith('u1', 'sam');
    await vi.waitFor(() => expect(start2FASetup).toHaveBeenCalled());
  });

  it("the sign-in part holds the toast's, offline banner's and install hint's words", () => {
    const keys = collectSignInKeys(process.cwd());
    for (const k of ['toast.dismiss', 'net.offline_banner', 'pwa.share_login']) expect(keys).toContain(k);
  });
});
