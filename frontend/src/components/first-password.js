// What comes right after signing in (SET-19): the owner's setup wizard only for someone who can
// configure the NAS while the built-in account has its default password; the own-password dialog
// for a person asked to choose their own; else two-step setup when it is required. A kid signing in
// while the owner still had the default password got the owner's setup wizard.
import { ensureManagementDom } from '../management-dom.js';
import { t, textsComplete } from '../i18n.js';

/** 'wizard' | 'own_password' | 'mfa' | null, from the sign-in answer. */
export function signInStep(data) {
  if (data?.is_default_password && canConfigure(data)) return 'wizard';
  if (data?.choose_own_password) return 'own_password';
  if (data?.mfa_setup_required) return 'mfa';
  return null;
}

/** The own-password dialog, with a word on why it opened. */
export async function chooseOwnPassword(user) {
  if (!user?.id) return false;
  await textsComplete(); // the dialog is drawn once, in the whole language (OS10-UI-9)
  await ensureManagementDom();
  const users = await import('./users.js');
  users.showResetPasswordModal(user.id, user.username);
  const { showToast } = await import('../toast.js');
  showToast(t('auth.choose_own_pw', 'Choose your own password to go on.'), 'info');
  return true;
}

/**
 * A page load on a kept session while the person still has to choose their own password: every
 * call but that one is refused until then, so the dialog opens again (it opened only at sign-in).
 * @param {any} me what /api/auth/me said
 */
export function ownPasswordOnKeptSession(me) {
  if (!me?.choose_own_password || me.session_locked) return false;
  if (me.is_default_password && canConfigure({ user: me })) return false; // the setup wizard comes first
  chooseOwnPassword(me);
  return true;
}

/** Runs the step after signing in; wizard and mfa are the callers' own dialogs. */
export function afterSignIn(data, { wizard, mfa }) {
  helperNote(data?.user);
  const step = signInStep(data);
  if (step === 'wizard') wizard();
  else if (step === 'own_password') chooseOwnPassword(data.user);
  else if (step === 'mfa') mfa(data);
  else if (canConfigure(data)) askWhichNetworkIsHome();
  return step;
}

/** A helper (mkt-g) sees until when their sign-in works: a note of its own, loaded only for them. */
export function helperNote(me) {
  if (me?.role_id === 'helper') import('./helper-note.js').then((m) => m.showHelperNote()).catch(() => null);
}

const ASKED = 'kiboto_home_asked';
// a locked session, or a step after signing in that opens itself: the wizard, an own password, two-step setup
const DUE_FIRST = ['session_locked', 'is_default_password', 'must_change_password', 'mfa_setup_required']; // gitleaks:allow (field names, not a secret)

/**
 * A public network seen at the first start: which network is home (OSIMAGE-9); nothing loads
 * otherwise. The one way it is asked, at sign-in, on a kept session and at the end of setup, so
 * each marks this tab as asked: "Ask me later" and a reload does not ask again.
 */
export function askWhichNetworkIsHome(store = sessionStorage) {
  try {
    store.setItem(ASKED, '1'); // a reload of this tab does not ask again
  } catch {
    /* storage blocked */
  }
  return import('./home-network.js').then((m) => m.askHomeNetworkAtSignIn()).catch(() => null);
}

/**
 * An administrator back on a kept session (a page load, no password typed): the same question, so a
 * public-address network is not left blocked until the next sign-in, days later (OS10-OS-3). Not
 * while a step after signing in is due (it opens itself), and once per tab: "Ask me later" holds
 * until the tab is closed.
 * @param {any} me what /api/auth/me said
 */
export function askHomeOnKeptSession(me, store = sessionStorage) {
  if (!me || DUE_FIRST.some((step) => me[step])) return null;
  if (!canConfigure({ user: me })) return null;
  try {
    if (store.getItem(ASKED) === '1') return null;
  } catch {
    /* storage blocked: asked on each load, as at sign-in */
  }
  return askWhichNetworkIsHome(store);
}

function canConfigure(data) {
  const scopes = data?.user?.scopes || [];
  return scopes.includes('*') || scopes.includes('system:config');
}
