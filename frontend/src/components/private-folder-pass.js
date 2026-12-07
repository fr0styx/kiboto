/**
 * Another person's private folder (FM-25a): an administrator opens it with their own password. It
 * stays open for that person's folder in this browser session for a while (the server says how
 * long), and every opening is recorded. api.js asks here when the server answers
 * 403 "private_folder_password", then sends the request once more.
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { showToast, showPromptToast } from '../toast.js';

/** The question, in the reader's language. */
export function privateFolderWords(info) {
  const owner = String(info?.owner || '');
  const minutes = Number(info?.minutes) || 15;
  return {
    title: t('pfp.title', "{owner}'s private folder", { owner }),
    msg: t(
      'pfp.msg',
      "This is {owner}'s private folder. Enter your own password to open it. It stays open for you for {minutes} minutes in this browser, and the opening is recorded.",
      { owner, minutes }
    ),
  };
}

/** Sends the password; true when the folder is open now (a refusal is shown). */
export async function sendPrivateFolderPass(path, password) {
  if (!password) return false;
  try {
    await api.post('/api/auth/private-folder-pass', { path, current_password: password });
    return true;
  } catch (err) {
    showToast(/** @type {Error} */ (err)?.message || t('pfp.failed', "The folder wasn't opened."), 'error');
    return false;
  }
}

/** Asks for the administrator's own password; resolves true when the folder is open. */
export function askPrivateFolderPass(info) {
  const { title, msg } = privateFolderWords(info);
  return new Promise((resolve) => {
    showPromptToast(
      title,
      msg,
      '',
      async (password) => resolve(await sendPrivateFolderPass(String(info?.path || ''), password)),
      () => resolve(false),
      {
        inputType: 'password',
        allowHtml: false,
        okText: t('pfp.open', 'Open'),
        cancelText: t('common.cancel', 'Cancel'),
      }
    );
  });
}
