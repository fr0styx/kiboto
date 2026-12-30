// Deleting a person asks first what happens to their files (Users decision 7 b, SET-19): keep them
// in a renamed folder, give them to someone, or delete them. Then the usual confirmation, with the
// name typed; deleting the files makes the server ask the sharper question. The question also says
// how many share links go with the account (the server deletes them).
import { api } from '../../api.js';
import { t } from '../../i18n.js';
import { html } from '../../html.js';
import { showConfirmToast } from '../../toast.js';
import { createCanvasDialog } from '../kb-dialog.js';

/** The query for the choice: {files: 'keep' | 'give' | 'delete', to?: username}. */
export function deleteQuery(choice) {
  if (choice.files === 'give') return `?files=give&give_to=${encodeURIComponent(choice.to || '')}`;
  return `?files=${choice.files === 'delete' ? 'delete' : 'keep'}`;
}

/** The question the last confirmation asks for this choice; `links`: how many share links go with them. */
export function deleteQuestion(choice, username, links = 0) {
  const more = links > 0 ? ` ${linksText(links)}` : '';
  if (choice.files === 'delete')
    return (
      t('users.del_q_delete', "Delete @{username} and all their files? This can't be undone.", { username }) + more
    );
  if (choice.files === 'give')
    return (
      t('users.del_q_give', 'Delete @{username}? Their files go to {to}, in a folder named "From {username}".', {
        username,
        to: choice.to,
      }) + more
    );
  return (
    t(
      'users.del_q_keep',
      'Delete @{username}? Their files are kept in a folder renamed for them, so the name can be used again.',
      { username }
    ) + more
  );
}

/** "Their N share links are deleted with the account." */
export function linksText(count) {
  return t(
    'users.del_links',
    '{count, plural, one {Their # share link is deleted with the account.} other {Their # share links are deleted with the account.}}',
    { count }
  );
}

/** How many share links the person made (the server deletes them with the account); 0 when unknown. */
export async function shareLinksOf(username) {
  try {
    const list = await api.get('/api/share-links');
    return (Array.isArray(list) ? list : []).filter((l) => l && l.created_by === username).length;
  } catch {
    return 0; // the question is still asked, without the count
  }
}

/** One sentence on what happened to the files, from the server's answer. */
export function filesDoneText(done) {
  if (!done || done.files === 'none') return '';
  if (done.files === 'given') return t('users.del_done_given', 'Their files are with {to} now.', { to: done.to });
  if (done.files === 'deleted') return t('users.del_done_deleted', 'Their files were deleted.');
  if (done.files === 'error')
    return t('users.del_done_error', 'Their files could not be handled: {error}', { error: done.error || '' });
  if (done.files === 'set_aside')
    return t(
      'users.del_done_aside',
      'Their folder was still in use, so it was set aside as {folder}. Nobody else can open it; delete it once it is free.',
      {
        folder: String(done.where || '')
          .split('/')
          .pop(),
      }
    );
  return t('users.del_done_kept', 'Their files are in {folder}.', {
    folder: String(done.where || '')
      .split('/')
      .pop(),
  });
}

/** A warning when part of the person is still there (the server lists it: their machine account,
 * chats or search entries it could not erase); '' when everything went. */
export function unfinishedText(left) {
  if (!Array.isArray(left) || !left.length) return '';
  return t('users.del_unfinished', 'Some of their data could not be removed yet. The security log lists what.');
}

/** The choices, as sheet items: keep, give to each other person, delete. */
export function deleteChoices(username, others, onPick) {
  return [
    { icon: '#i-storage', label: t('users.del_keep', 'Keep their files'), onClick: () => onPick({ files: 'keep' }) },
    ...others.map((name) => ({
      icon: '#i-users',
      label: t('users.del_give', 'Give their files to {name}', { name }),
      onClick: () => onPick({ files: 'give', to: name }),
    })),
    {
      icon: '#i-trash',
      label: t('users.del_delete', 'Delete their files too'),
      destructive: true,
      onClick: () => onPick({ files: 'delete' }),
    },
  ];
}

/** Asks, then calls run(choice) once the deletion is confirmed. */
export async function askDeletePerson(user, run) {
  let others;
  try {
    const list = await api.get('/api/users');
    others = (list?.users || list || []).map((u) => u.username).filter((n) => n && n !== user.username);
  } catch {
    others = []; // keep and delete still work
  }
  const links = await shareLinksOf(user.username);
  const confirm = (choice) =>
    showConfirmToast(
      t('users.delete_title', 'Delete this person?'),
      deleteQuestion(choice, user.username, links),
      () => run(choice),
      null,
      {
        okText: t('users.delete_user', 'Delete user'),
        destructive: true,
        typeToConfirm: user.username,
      }
    );
  const items = deleteChoices(user.username, others, confirm);
  const bodyHtml = html`<div class="dp-choice-list">
    ${items.map(
      (item, idx) => html`<button
        type="button"
        class="btn-pill-toggle dp-choice-btn${item.destructive ? ' is-danger' : ''}"
        data-dp-choice="${idx}"
      >
        <svg class="ic ic-14" aria-hidden="true"><use href="${item.icon}" /></svg>
        <span>${item.label}</span>
      </button>`
    )}
  </div>`;
  const footerHtml = html`<button type="button" class="btn-pill-toggle" data-dialog-close>
    ${t('common.cancel', 'Cancel')}
  </button>`;
  const { dialog, close } = createCanvasDialog({
    id: 'modal-delete-person',
    size: 'sm',
    icon: '#i-trash',
    title: t('users.del_title', 'What happens to the files of {name}?', { name: user.username }),
    subtitle: t('users.del_sub', 'Their account is deleted and they are signed out everywhere.'),
    bodyHtml,
    footerHtml,
  });
  dialog.addEventListener('click', (e) => {
    const btn = e.target instanceof Element ? e.target.closest('[data-dp-choice]') : null;
    if (!btn) return;
    const idx = Number(btn.getAttribute('data-dp-choice'));
    const chosen = items[idx];
    if (!chosen) return;
    close('choice');
    chosen.onClick();
  });
}
