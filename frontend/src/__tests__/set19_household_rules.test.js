import { describe, it, expect, vi, beforeEach } from 'vitest';

const get = vi.fn();
const put = vi.fn();
vi.mock('../api.js', () => ({ api: { get, put } }));

const hh = await import('../components/household-rules.js');
const ADULTS = hh.ADULT_ROLES;
const ACCESS = {
  roles: [
    { id: 'kid', on: false, search: true },
    { id: 'guest', on: false, search: false },
  ],
};

describe('Household rules (SET-19, setui-b)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '<section id="hh"><div id="mount"></div></section>';
  });

  it('reads the per-role list as off, adults or some', () => {
    expect(hh.twoStepMode([])).toBe('off');
    expect(hh.twoStepMode(undefined)).toBe('off');
    expect(hh.twoStepMode(ADULTS)).toBe('adults');
    expect(hh.twoStepMode([...ADULTS, 'kid'])).toBe('some');
    expect(hh.twoStepMode(['superadmin'])).toBe('some');
    expect(hh.adultsWithout({ without_two_step: { share_user: 2, kid: 3, superadmin: 1 } })).toBe(3);
    expect(hh.adultsWithout(null)).toBe(0);
  });

  it('says the two-step rule and where Kib’s switches are, each with a way there; nothing for who may see neither', async () => {
    get.mockImplementation((url) =>
      Promise.resolve(
        url.includes('mfa') ? { required_roles: ['superadmin'], without_two_step: { share_user: 1 } } : ACCESS
      )
    );
    const mount = /** @type {HTMLElement} */ (document.getElementById('mount'));
    await hh.renderHousehold(mount);
    // setui-b: each setting in one place; here only the state and a button to it
    expect(mount.querySelector('select, input')).toBeNull();
    expect(mount.querySelector('[data-hh-state]')?.textContent).toBe('On, for some roles');
    expect(mount.textContent).toContain('1 adult has not set it up yet.');
    expect(mount.textContent).toContain('set in Kib’s settings');
    get.mockRejectedValue(new Error('403'));
    await hh.renderHousehold(mount);
    expect(document.getElementById('hh')?.hidden).toBe(true);
    await hh.renderHousehold(null);
  });

  it('the buttons open Security’s sign-in rules and Kib’s settings', async () => {
    get.mockImplementation((url) =>
      Promise.resolve(url.includes('mfa') ? { required_roles: [], without_two_step: { share_user: 2 } } : ACCESS)
    );
    const mount = /** @type {HTMLElement} */ (document.getElementById('mount'));
    await hh.renderHousehold(mount);
    expect(mount.querySelector('[data-hh-state]')?.textContent).toBe('Off');
    expect(mount.textContent).not.toContain('have not set it up'); // only said while the rule is on
    const w = /** @type {any} */ (window);
    w.openManagementSection = vi.fn();
    w.openKibWindow = vi.fn();
    /** @type {HTMLElement} */ (mount.querySelector('[data-hh-open="security"]')).click();
    expect(w.openManagementSection).toHaveBeenCalledWith('settings/security/signin'); // the rule's one place (setcv-e)
    /** @type {HTMLElement} */ (mount.querySelector('[data-hh-open="kib"]')).click();
    expect(w.openKibWindow).toHaveBeenCalledWith('settings');
    expect(put).not.toHaveBeenCalled();
    delete w.openManagementSection;
    delete w.openKibWindow;
    expect(hh.openRulePlace('security')).toBe(false);
    expect(hh.openRulePlace('elsewhere')).toBe(false);
  });
});
