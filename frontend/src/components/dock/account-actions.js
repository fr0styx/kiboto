// What the person can do with their session, shared by the user menu (user-flyout.js) and the
// Start menu's footer, so the two cannot drift: lock, switch person, sign out, their account,
// People, and Restart or shut down for those with system:power. Loaded with either menu.

import { KibotoEventBus } from '../../event-bus.js';
import { currentUser, hasScope } from '../../route-access.js';

/** Opens a Settings page (loads Settings first when needed). */
export function openMgmtPane(pane, subtab = null) {
  if (typeof window.openManagementWindow === 'function') {
    window.openManagementWindow(pane, null, subtab);
  } else {
    import('../management.js')
      .then((m) => {
        if (typeof m.initManagement === 'function') m.initManagement();
        if (typeof window.openManagementWindow === 'function') {
          window.openManagementWindow(pane, null, subtab);
        } else {
          document.getElementById('management-desktop-icon')?.click();
        }
      })
      .catch(() => {
        document.getElementById('management-desktop-icon')?.click();
      });
  }
  KibotoEventBus.emit('window:open', { id: 'management', pane: pane, subtab: subtab });
}

export function lockScreen() {
  return import('../auth.js').then((m) => m.lockDesktop());
}

export function switchPerson() {
  return import('../auth.js').then((m) => m.switchUser());
}

export function signOut() {
  return import('../auth.js').then((m) => m.logout());
}

export function openAccount() {
  openMgmtPane('mgmt-pane-account');
}

export function openPeople() {
  openMgmtPane('mgmt-pane-users', 'users-pane-list');
}

/** Whether this person may restart or shut down the NAS (SET-31): the Power page's own rule. */
export function mayPower(user = currentUser()) {
  return hasScope(user?.scopes || [], 'system:power');
}

/** Restart or shut down: the Power page, which asks before it stops anything. */
export function openPower() {
  openMgmtPane('mgmt-sec-ups');
  setTimeout(() => document.getElementById('power-switch')?.scrollIntoView?.({ block: 'center' }), 900);
}
