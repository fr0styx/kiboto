// The profile menu that opens from the top bar's user pill.
// Part of dock.js, split out by ARC-5; loaded on the first click (user-pill.js), not at start.

import { lockScreen, mayPower, openAccount, openPeople, openPower, signOut, switchPerson } from './account-actions.js';
import { html } from '../../html.js';
import { SUPPORTED_LANGUAGES, getLanguage, setLanguage, t } from '../../i18n.js';
import { openMobileSheet } from '../../mobile-sheet.js';
import { canOpen, currentUser } from '../../route-access.js';
import { formatRole } from '../role-names.js';
import { ROUTES } from '../../router.js';

function readLanguageOptions() {
  const topSel = /** @type {HTMLSelectElement | null} */ (document.getElementById('suite-lang-select'));
  if (topSel && topSel.options.length) {
    return [...topSel.options].map((o) => ({ value: o.value, label: (o.textContent || o.value).trim() }));
  }
  return SUPPORTED_LANGUAGES.map((l) => ({ value: l.code, label: l.name }));
}

function syncFlyoutQuickControls(flyout) {
  const quick = /** @type {HTMLElement | null} */ (flyout.querySelector('.ufl-phone-quick'));
  if (quick) quick.hidden = true;

  const sel = /** @type {HTMLSelectElement | null} */ (flyout.querySelector('#ufl-lang-select'));
  if (sel) {
    const topSel = /** @type {HTMLSelectElement | null} */ (document.getElementById('suite-lang-select'));
    const cur = (topSel && topSel.value) || getLanguage() || 'en';
    if (sel.value !== cur) sel.value = cur;
  }
  const themeLbl = flyout.querySelector('#ufl-theme-label');
  const themeBtn = flyout.querySelector('#btn-flyout-theme');
  const isLight = document.body.classList.contains('theme-light');
  if (themeLbl) {
    themeLbl.textContent = isLight ? t('look.mode_dark', 'Dark') : t('look.mode_light', 'Light');
  }
  if (themeBtn) {
    themeBtn.setAttribute('aria-pressed', String(isLight));
  }
  const hwBtn = /** @type {HTMLElement | null} */ (flyout.querySelector('#btn-flyout-hardware'));
  const desktopHw = document.getElementById('hw-drawer-btn');
  if (hwBtn) {
    hwBtn.hidden = !desktopHw || Boolean(desktopHw.hidden);
  }
}

function toggleLightDarkTheme() {
  const isLight = document.body.classList.contains('theme-light');
  import('../../look.js')
    .then(({ applyLook, loadLook, saveLookToAccount, storeLook }) => {
      const cur = loadLook();
      const next = { ...cur, mode: isLight ? 'dark' : 'light' };
      storeLook(next);
      applyLook(next, document);
      saveLookToAccount(next);
    })
    .catch(() => {});
}

function openPhoneUserSheet(anchorEl) {
  const desktopFlyout = document.getElementById('user-profile-flyout');
  if (desktopFlyout) desktopFlyout.style.display = 'none';

  const resetTrigger = () => {
    if (anchorEl) {
      anchorEl.setAttribute('aria-expanded', 'false');
      anchorEl.classList.remove('active');
    }
    const topbarPill = document.getElementById('topbar-user-pill');
    if (topbarPill) {
      topbarPill.setAttribute('aria-expanded', 'false');
      topbarPill.classList.remove('active');
    }
  };

  const sheetEl = document.getElementById('mobile-bottom-sheet');
  if (sheetEl && sheetEl.dataset.phoneUserSheet === '1' && sheetEl.style.display !== 'none') {
    const cancelBtn = /** @type {HTMLElement | null} */ (document.getElementById('sheet-cancel-btn'));
    cancelBtn?.click();
    resetTrigger();
    return;
  }

  const clearSheetState = () => {
    const el = document.getElementById('mobile-bottom-sheet');
    if (el) delete el.dataset.phoneUserSheet;
    resetTrigger();
  };

  const user = currentUser();
  const displayName =
    user?.display_name ||
    document.getElementById('topbar-user-display-name')?.textContent?.trim() ||
    user?.username ||
    t('dock.uf_admin', 'Administrator');
  const username = user?.username ? `@${user.username}` : '';
  const roleId = user?.role_id || user?.role || '';
  const roleLabel = roleId ? formatRole(roleId, user?.role_name) : '';
  const subtitle = [username, roleLabel].filter(Boolean).join(' · ');
  const isLight = document.body.classList.contains('theme-light');
  const desktopHw = document.getElementById('hw-drawer-btn');
  const showHardware = Boolean(desktopHw && !desktopHw.hidden);
  const langOptions = readLanguageOptions();
  const topSel = /** @type {HTMLSelectElement | null} */ (document.getElementById('suite-lang-select'));
  const currentLang = (topSel && topSel.value) || getLanguage() || 'en';
  const currentLangLabel = langOptions.find((o) => o.value === currentLang)?.label || currentLang;

  const run = (fn) => () => {
    clearSheetState();
    fn();
  };

  const openLanguageSheet = () => {
    clearSheetState();
    openMobileSheet({
      title: t('ui.select_display_language', 'Select Display Language'),
      items: langOptions.map((opt) => ({
        id: `lang-${opt.value}`,
        iconHref: '/zi-sprite.svg#zi-languages',
        label: opt.label,
        subtitle: opt.value === currentLang ? '✓' : '',
        onClick: () => {
          const sel = /** @type {HTMLSelectElement | null} */ (document.getElementById('suite-lang-select'));
          if (sel && sel.value !== opt.value) sel.value = opt.value;
          setLanguage(opt.value);
        },
      })),
    });
  };

  /** @type {Array<any>} */
  const items = [
    {
      id: 'account',
      iconHref: '/zi-sprite.svg#zi-user',
      label: t('account.title', 'My account'),
      i18nKey: 'account.title',
      onClick: run(openAccount),
    },
    {
      id: 'appearance',
      iconHref: isLight ? '/zi-sprite.svg#zi-moon' : '/zi-sprite.svg#zi-sun',
      label: t('mgmt.sidebar_appearance', 'Appearance'),
      i18nKey: 'mgmt.sidebar_appearance',
      subtitle: isLight ? t('look.mode_dark', 'Dark') : t('look.mode_light', 'Light'),
      onClick: run(toggleLightDarkTheme),
    },
    {
      id: 'language',
      iconHref: '/zi-sprite.svg#zi-languages',
      label: t('ui.select_display_language', 'Select Display Language'),
      i18nKey: 'ui.select_display_language',
      subtitle: currentLangLabel,
      onClick: openLanguageSheet,
    },
    {
      id: 'lock',
      iconHref: '/zi-sprite.svg#zi-lock',
      label: t('dock.uf_lock', 'Lock screen'),
      i18nKey: 'dock.uf_lock',
      onClick: run(lockScreen),
    },
  ];
  if (canOpen('users', user)) {
    items.push({
      id: 'users',
      iconHref: '/zi-sprite.svg#zi-users',
      label: t('dock.uf_people', 'People and permissions'),
      i18nKey: 'dock.uf_people',
      onClick: run(openPeople),
    });
  }
  if (showHardware) {
    items.push({
      id: 'hardware',
      iconHref: '#i-fan',
      label: t('hwd.open', 'Hardware'),
      i18nKey: 'hwd.open',
      onClick: run(() => {
        const hwBtn = document.getElementById('hw-drawer-btn');
        if (hwBtn && !hwBtn.hidden) hwBtn.click();
        else ROUTES.hardware?.();
      }),
    });
  }
  if (mayPower()) {
    items.push({
      id: 'power',
      iconHref: '#i-bolt',
      label: t('pws.title', 'Restart or shut down'),
      i18nKey: 'pws.title',
      onClick: run(openPower),
    });
  }
  items.push(
    {
      id: 'switch',
      iconHref: '/zi-sprite.svg#zi-refresh-cw',
      label: t('dock.uf_switch', 'Switch person'),
      i18nKey: 'dock.uf_switch',
      onClick: run(switchPerson),
    },
    {
      id: 'logout',
      iconHref: '/zi-sprite.svg#zi-door-open',
      label: t('mgmt.sec_logout', 'Sign out'),
      i18nKey: 'mgmt.sec_logout',
      destructive: true,
      onClick: run(signOut),
    }
  );

  if (anchorEl) {
    anchorEl.setAttribute('aria-expanded', 'true');
    anchorEl.classList.add('active');
  }
  openMobileSheet({
    title: displayName,
    subtitle,
    items,
    onCancel: clearSheetState,
    onReplace: clearSheetState,
  });
  const mounted = document.getElementById('mobile-bottom-sheet');
  if (mounted) mounted.dataset.phoneUserSheet = '1';
}

export function toggleUserProfileFlyout(anchorEl) {
  if (document.body.classList.contains('phone-shell')) {
    openPhoneUserSheet(anchorEl);
    return;
  }
  let flyout = document.getElementById('user-profile-flyout');
  if (!flyout) {
    flyout = document.createElement('div');
    flyout.id = 'user-profile-flyout';
    flyout.className = 'user-profile-flyout glassmorphic-panel';
    flyout.innerHTML = html`
      <div class="user-flyout-header ufl-head">
        <div id="user-flyout-avatar" class="ufl-avatar">A</div>
        <div class="ufl-text">
          <div id="user-flyout-name" class="ufl-name">${t('dock.uf_admin', 'Administrator')}</div>
          <div id="user-flyout-username" class="ufl-user">@admin</div>
          <span id="user-flyout-role" class="ufl-role">${t('role.superadmin', 'Administrator')}</span>
        </div>
      </div>
      <div class="user-flyout-actions ufl-actions">
        <div class="ufl-phone-quick" hidden>
          <div class="ufl-lang-row">
            <label class="ufl-lang-label" for="ufl-lang-select" data-i18n="ui.select_display_language">${t('ui.select_display_language', 'Select Display Language')}</label>
            <select id="ufl-lang-select" class="language-picker-select ufl-lang-select" aria-label="${t('ui.select_display_language', 'Select Display Language')}" data-i18n-aria-label="ui.select_display_language">
              <option value="en" lang="en" translate="no">English</option>
              <option value="de" lang="de" translate="no">Deutsch</option>
              <option value="zh" lang="zh">中文</option>
              <option value="fr" lang="fr" translate="no">Français</option>
              <option value="es" lang="es" translate="no">Español</option>
            </select>
          </div>
          <div class="ufl-quick-row">
            <button type="button" class="user-flyout-btn ufl-btn ufl-quick-btn" id="btn-flyout-theme" aria-pressed="false">
              <span class="ufl-ico" aria-hidden="true">◐</span>
              <span id="ufl-theme-label">${t('look.mode_light', 'Light')}</span>
            </button>
            <button type="button" class="user-flyout-btn ufl-btn ufl-quick-btn" id="btn-flyout-hardware" hidden>
              <span class="ufl-ico" aria-hidden="true">⚙</span>
              <span data-i18n="hwd.open">${t('hwd.open', 'Hardware')}</span>
            </button>
          </div>
          <div class="ufl-sep"></div>
        </div>
        <button type="button" class="user-flyout-btn ufl-btn" id="btn-flyout-lock">
          <span class="ufl-ico">🔒</span> <span data-i18n="dock.uf_lock">${t('dock.uf_lock', 'Lock screen')}</span>
          <span class="ufl-key">Cmd+L</span>
        </button>
        <button type="button" class="user-flyout-btn ufl-btn" id="btn-flyout-users">
          <span class="ufl-ico">👥</span> <span data-i18n="dock.uf_people">${t('dock.uf_people', 'People and permissions')}</span>
        </button>
        <button type="button" class="user-flyout-btn ufl-btn" id="btn-flyout-security">
          <span class="ufl-ico">🛡️</span> <span data-i18n="account.title">${t('account.title', 'My account')}</span>
        </button>
        <button type="button" class="user-flyout-btn ufl-btn" id="btn-flyout-power" hidden>
          <span class="ufl-ico">⏻</span> <span data-i18n="pws.title">${t('pws.title', 'Restart or shut down')}</span>
        </button>
        <div class="ufl-sep"></div>
        <button type="button" class="user-flyout-btn ufl-btn-soft" id="btn-flyout-switch">
          <span class="ufl-ico">🔄</span> <span data-i18n="dock.uf_switch">${t('dock.uf_switch', 'Switch person')}</span>
        </button>
        <button type="button" class="user-flyout-btn ufl-btn-crit" id="btn-flyout-logout">
          <span class="ufl-ico">🚪</span> <span data-i18n="mgmt.sec_logout">${t('mgmt.sec_logout', 'Sign out')}</span>
        </button>
      </div>
    `;
    document.body.appendChild(flyout);

    // Hover effect for buttons
    flyout.querySelectorAll('.user-flyout-btn').forEach((btn) => {
      btn.addEventListener('mouseenter', () => {
        btn.style.background = 'var(--kb-hover, var(--kb-glaze-8))';
      });
      btn.addEventListener('mouseleave', () => {
        btn.style.background = 'transparent';
      });
    });

    const resetFlyoutTrigger = () => {
      if (anchorEl) {
        anchorEl.setAttribute('aria-expanded', 'false');
        anchorEl.classList.remove('active');
      }
      const topbarPill = document.getElementById('topbar-user-pill');
      if (topbarPill) {
        topbarPill.setAttribute('aria-expanded', 'false');
        topbarPill.classList.remove('active');
      }
    };

    // Actions (account-actions.js: the same as the Start menu's footer)
    const act = (fn) => () => {
      flyout.style.display = 'none';
      resetFlyoutTrigger();
      fn();
    };

    const langSelect = /** @type {HTMLSelectElement | null} */ (flyout.querySelector('#ufl-lang-select'));
    langSelect?.addEventListener('change', (e) => {
      e.stopPropagation();
      const next = langSelect.value;
      const topSel = /** @type {HTMLSelectElement | null} */ (document.getElementById('suite-lang-select'));
      if (topSel && topSel.value !== next) topSel.value = next;
      setLanguage(next);
    });

    flyout.querySelector('#btn-flyout-theme')?.addEventListener(
      'click',
      act(() => {
        const isLight = document.body.classList.contains('theme-light');
        import('../../look.js')
          .then(({ applyLook, loadLook, saveLookToAccount, storeLook }) => {
            const cur = loadLook();
            const next = { ...cur, mode: isLight ? 'dark' : 'light' };
            storeLook(next);
            applyLook(next, document);
            saveLookToAccount(next);
          })
          .catch(() => {});
      })
    );

    flyout.querySelector('#btn-flyout-hardware')?.addEventListener(
      'click',
      act(() => {
        const hwBtn = document.getElementById('hw-drawer-btn');
        if (hwBtn && !hwBtn.hidden) hwBtn.click();
        else ROUTES.hardware?.();
      })
    );

    if (typeof window !== 'undefined') {
      window.addEventListener('kiboto:lang-changed', () => {
        const current = document.getElementById('user-profile-flyout');
        if (current) syncFlyoutQuickControls(current);
      });
    }

    document.getElementById('btn-flyout-lock')?.addEventListener('click', act(lockScreen));
    document.getElementById('btn-flyout-users')?.addEventListener('click', act(openPeople));
    document.getElementById('btn-flyout-security')?.addEventListener('click', act(openAccount));

    // Restart or shut down (SET-31, X5 d): for people who may switch the NAS; it opens Power there
    const powerBtn = /** @type {HTMLElement | null} */ (document.getElementById('btn-flyout-power'));
    if (powerBtn) {
      powerBtn.hidden = !mayPower();
      powerBtn.addEventListener('click', act(openPower));
    }

    document.getElementById('btn-flyout-switch')?.addEventListener('click', act(switchPerson));
    document.getElementById('btn-flyout-logout')?.addEventListener('click', act(signOut));

    // Click outside to close
    document.addEventListener('click', (evt) => {
      if (flyout.style.display !== 'none' && !flyout.contains(/** @type {Node} */ (evt.target))) {
        const topbarPill = document.getElementById('topbar-user-pill');
        if (
          (!anchorEl || !anchorEl.contains(/** @type {Node} */ (evt.target))) &&
          (!topbarPill || !topbarPill.contains(/** @type {Node} */ (evt.target)))
        ) {
          flyout.style.display = 'none';
          resetFlyoutTrigger();
        }
      }
    });

    document.addEventListener('keydown', (evt) => {
      if (evt.key === 'Escape' && flyout.style.display === 'block') {
        flyout.style.display = 'none';
        resetFlyoutTrigger();
      }
    });
  }

  // Toggle display
  if (flyout.style.display === 'block') {
    flyout.style.display = 'none';
    if (anchorEl) {
      anchorEl.setAttribute('aria-expanded', 'false');
      anchorEl.classList.remove('active');
    }
    const topbarPill = document.getElementById('topbar-user-pill');
    if (topbarPill) {
      topbarPill.setAttribute('aria-expanded', 'false');
      topbarPill.classList.remove('active');
    }
    return;
  }

  syncFlyoutQuickControls(flyout);

  // Refresh current user info
  import('../session.js').then((m) => m.updateUserInterfaceElements());

  const rect = anchorEl ? anchorEl.getBoundingClientRect() : { top: 0, bottom: 48, left: 16, width: 30 };
  const flyoutW = 250;
  const isTopBar = rect.top < (typeof window !== 'undefined' ? window.innerHeight / 2 : 400);

  flyout.style.removeProperty('animation');
  if (isTopBar) {
    const topPos = rect.bottom + 8;
    const leftPos = Math.max(
      12,
      Math.min((typeof window !== 'undefined' ? window.innerWidth : 1200) - flyoutW - 12, rect.left)
    );
    flyout.style.position = 'fixed';
    flyout.style.top = `${topPos}px`;
    flyout.style.bottom = 'auto';
    flyout.style.left = `${leftPos}px`;
    flyout.style.right = 'auto';
    flyout.classList.add('is-from-top');
    flyout.classList.remove('is-from-bottom');
  } else {
    const bottomPos = (typeof window !== 'undefined' ? window.innerHeight : 900) - rect.top + 12;
    const leftPos = Math.max(
      16,
      Math.min(
        (typeof window !== 'undefined' ? window.innerWidth : 1200) - flyoutW - 16,
        rect.left + rect.width / 2 - flyoutW / 2
      )
    );
    flyout.style.position = 'fixed';
    flyout.style.top = 'auto';
    flyout.style.bottom = `${bottomPos}px`;
    flyout.style.left = `${leftPos}px`;
    flyout.style.right = 'auto';
    flyout.classList.add('is-from-bottom');
    flyout.classList.remove('is-from-top');
  }

  flyout.style.width = `${flyoutW}px`;
  flyout.style.zIndex = '99999';
  flyout.style.display = 'block';

  if (anchorEl) {
    anchorEl.setAttribute('aria-expanded', 'true');
    anchorEl.classList.add('active');
  }
}
