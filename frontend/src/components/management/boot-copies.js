/**
 * System › Start from before an update: the copies of the system kept before updates (boot
 * environments), on the page itself (they were a dialog behind the page's only button).
 * Backed by GET /api/system/machine/boot-environments; loaded when the page opens.
 */
import { api } from '../../api.js';
import { postWithOwnPassword } from '../admin-password.js';
import { formatDateTime } from '../../format.js';
import { html } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { serverSaid } from '../../server-text.js';
import { showConfirmToast, showToast } from '../../toast.js';
import { stateBlock } from '../state-block.js';

await loadTexts('bootenv');

/**
 * What "Make permanent" puts back and keeps (OSIMAGE-2), from the server's look at the copy: the
 * accounts made, deleted or changed since, the passwords and keys kept from today.
 * @param {any} seen what /promote-preview said, or null when it could not say
 */
export function promoteConfirmHtml(seen) {
  const said = t(
    'hbe.promote_confirm',
    "At the next start this copy becomes the main system. Debian's packages, Kiboto, its settings, the accounts and what each may open go back to how they were then. Kept from today: passwords changed since and keys added since; everyone signs in again. Apps keep their current data. The current system is kept as a copy until you delete it. Kiboto does not restart the machine; restart it when you are ready."
  );
  const acc = seen?.accounts;
  const rows = [];
  const row = (names, key, english) => {
    if (names?.length) rows.push(html`<li>${t(key, english, { names: names.join(', ') })}</li>`);
  };
  if (acc) {
    row(acc.added, 'hbe.back_added', 'Accounts made since, gone after the restart: {names}');
    row(acc.removed, 'hbe.back_removed', 'Accounts deleted since, back after the restart: {names}');
    // one name, once: deleted and made again since, so the copy's own account of that name comes back
    row(
      acc.remade,
      'hbe.back_remade',
      'Accounts deleted and made again since: after the restart each is the account this copy had: {names}'
    );
    row(acc.role, 'hbe.back_role', 'Accounts whose role or access goes back: {names}');
    row(acc.password, 'hbe.back_sign_in', "Accounts that keep today's password: {names}");
    if (!rows.length) rows.push(html`<li>${t('hbe.back_same', 'No account changed since this copy was made.')}</li>`);
  } else {
    rows.push(html`<li>${t('hbe.back_unknown', "Kiboto could not compare this copy's accounts with today's.")}</li>`);
  }
  if (seen?.keys?.length)
    rows.push(html`<li>${t('hbe.back_keys', 'Keys added since that are kept: {n}', { n: seen.keys.length })}</li>`);
  const { move, stay } = folderLines(seen?.folders);
  if (move)
    rows.push(
      html`<li>${t('hbe.folders_move', 'Private folders that move into it at the restart: {names}', { names: move })}</li>`
    );
  if (stay)
    rows.push(
      html`<li>${t('hbe.folders_stay', 'Private folders that stay where they are: {names}', { names: stay })}</li>`
    );
  return String(html`<p>${said}</p><ul>${rows}</ul>`);
}

/**
 * Make permanent's folders for the confirmation, each person once with where their folder is: the
 * current system's or this copy's that moves in (saying when this copy's older one stays in it),
 * then those that stay, in the current system (kept as a copy afterwards) or in this copy.
 * @param {any} folders the preview's {move, stay}, each item {path, person, from, why}
 */
export function folderLines(folders) {
  const list = (x) => (Array.isArray(x) ? x : []);
  const who = (f) => f?.person || f?.path || '';
  const now = (f) => f?.from === '@rootfs';
  const moving = new Set(list(folders?.move).map(who).filter(Boolean));
  const stays = list(folders?.stay).filter(who);
  const move = list(folders?.move)
    .filter(who)
    .map((f) => {
      const name = who(f);
      if (!f?.from) return name; // an older root service says nothing of where it is
      if (!now(f)) return t('hbe.from_copy', '{name} (from this copy)', { name });
      if (stays.some((o) => who(o) === name && !now(o)))
        return t('hbe.from_current_older', '{name} (from the current system; the older one stays in this copy)', {
          name,
        });
      return t('hbe.from_current', '{name} (from the current system)', { name });
    });
  const stay = [];
  for (const name of new Set(stays.map(who))) {
    if (moving.has(name)) continue;
    const mine = stays.filter((f) => who(f) === name);
    const inNow = mine.some(now);
    const inCopy = mine.some((f) => f?.from && !now(f));
    if (!inNow && !inCopy) stay.push(name);
    else if (inNow && inCopy)
      stay.push(
        t('hbe.stay_both', '{name} (in the current system, kept as a copy, and an older one in this copy)', { name })
      );
    else if (inNow) stay.push(t('hbe.stay_current', '{name} (in the current system, kept as a copy)', { name }));
    else stay.push(t('hbe.stay_copy', '{name} (in this copy)', { name }));
  }
  return { move: move.join(', '), stay: stay.join(', ') };
}

/** The copy's private folders go back into the running system, asked first as Make permanent is:
 *  nothing is deleted, so the go-ahead is the usual one in the action's own words, never a delete's red. */
export function bringBack(name, show) {
  showConfirmToast(
    t('hbe.bring_title', 'Bring these private folders back?'),
    t(
      'hbe.bring_confirm',
      'The private folders this copy holds move into the running system, each into its empty place. Nothing is copied or deleted, and the system is not rolled back. A folder whose place has something in it stays in the copy.'
    ),
    async () => {
      try {
        // asked just now: the server's own confirmation (428) takes this as the go-ahead
        const res = await api.post('/api/system/machine/boot-environments/bring-back', { name }, { confirmed: true });
        show(res);
        const moved = folderNames(res?.moved);
        const stay = folderNames(res?.stay);
        if (moved) showToast(t('hbe.bring_done', 'Brought back: {names}', { names: moved }), 'success');
        if (stay) showToast(t('hbe.bring_stay', 'Still in the copy: {names}', { names: stay }), 'warning');
      } catch (err) {
        showToast(
          t('hbe.bring_failed', "Couldn't bring the folders back: {why}", {
            why: serverSaid(err?.body, err?.message || ''),
          }),
          'error'
        );
      }
    },
    undefined,
    { destructive: false, okText: t('hbe.bring_btn', 'Bring these private folders back'), icon: '📂' } // not the bin's icon
  );
}

/** Whose folders (a person's name, else the folder's path), for a line. */
export function folderNames(list) {
  return (Array.isArray(list) ? list : [])
    .map((f) => f?.person || f?.path || '')
    .filter(Boolean)
    .join(', ');
}

/** Asks first, saying what goes back; the server's look at the copy comes before the question. */
export async function confirmPromote(name, onConfirm) {
  let seen;
  try {
    seen = await api.get(`/api/system/machine/boot-environments/promote-preview?name=${encodeURIComponent(name)}`, {
      dedupe: false,
    });
  } catch {
    seen = null; // said in the question: the accounts could not be compared
  }
  // a confirmed change, not a loss: nothing is deleted (the current system is kept as a copy), so the
  // go-ahead is the usual one, never the red of a delete
  showConfirmToast(
    t('hbe.promote_confirm_title', 'Make this copy the main system?'),
    promoteConfirmHtml(seen),
    onConfirm,
    undefined,
    {
      allowHtml: true,
      destructive: false,
      okText: t('hbe.promote_btn', 'Make permanent'),
      icon: '📌', // the copy is kept as the main system: nothing is deleted, so not the bin's icon
    }
  );
}

/** When a copy was made; a copy whose mark has no date says so (it is listed first and never pruned). */
function when(seconds, fallback) {
  const n = Number(seconds) || 0;
  const unknown = fallback || t('hbe.when_unknown', 'date not known');
  return n ? formatDateTime(new Date(n * 1000), undefined, unknown) : unknown;
}

/** A filesystem by the name people know it by (U14): "btrfs" read as a typo, "zfs" as a code. */
export function fsName(fs) {
  const names = { btrfs: 'Btrfs', zfs: 'ZFS', xfs: 'XFS', ext4: 'ext4', ext3: 'ext3' };
  return names[String(fs).toLowerCase()] || String(fs);
}

function copyTitle(s) {
  if (s.kind === 'kiboto' && s.before) return t('hbe.copy_kiboto', 'Before Kiboto {version}', { version: s.before });
  if (s.kind === 'apt') return t('hbe.copy_apt', 'Before package updates');
  if (s.kind === 'rollback') return t('hbe.copy_rollback', 'Before a copy was made the main system');
  // its mark was empty or unreadable (a power cut while it was written): said so, never guessed
  if (s.kind === 'unknown') return t('hbe.copy_unknown', 'A copy of the system, of a kind not known');
  return t('hbe.copy_other', 'A copy of the system'); // its snapshot path says nothing to a person
}

/** What the system disk is, as badges. */
function diskBadges(env) {
  const fs = fsName(String(env.root_fs).toLowerCase());
  return html`<div class="kb-bundle-pills" id="hbe-disk">
    <span class="kb-bundle-pill">${t('hbe.root_fs', 'System disk: {fs}', { fs })}</span>
    ${env.mirrored ? html`<span class="kb-bundle-pill kb-bundle-pill--ok">${t('hbe.mirrored', 'Mirrored')}</span>` : ''}
    ${
      env.encrypted_root
        ? html`<span class="kb-bundle-pill kb-bundle-pill--ok">${t('hbe.encrypted', 'Encrypted system disk')}</span>`
        : ''
    }
  </div>`;
}

/** The list: whether this start is from a copy, and the copies kept. */
export function renderBootEnvironmentsBox(env) {
  if (!env || typeof env !== 'object' || !env.root_fs) return '';
  const raw = String(env.root_fs).toLowerCase();
  const fs = fsName(raw);
  const from = env.started_from
    ? html`<p class="hbe-notice" role="status" id="hbe-started-from">
        ${t('hbe.started_from', 'This start is from the copy made {when}. Restart to return to the current system.', {
          when: when(env.started_from.made_at, env.started_from.name),
        })}
      </p>`
    : '';
  let note = '';
  if (env.supports_boot_envs && raw === 'zfs') {
    note = html`<p class="cpool-xs-bold-muted">
      ${t('hbe.no_menu_zfs', 'ZFS system disk: the copies are kept as snapshots; the boot menu does not list them.')}
    </p>`;
  } else if (env.supports_boot_envs && env.menu_entries === false) {
    note = html`<p class="cpool-xs-bold-muted">
      ${t(
        'hbe.no_menu_boot',
        'This install uses a separate boot area (typical for an encrypted system disk), so the boot menu cannot switch copies automatically.'
      )}
    </p>`;
  }
  const snaps = Array.isArray(env.snapshots) ? env.snapshots : [];
  let list;
  if (!env.supports_boot_envs) {
    list = html`<p class="cpool-xs-bold-muted">
      ${t(
        'hbe.snaps_unsupported',
        'This system disk is {fs}, which keeps no such copies. Machines newly installed from Kiboto’s current install image have a btrfs system disk that does.',
        { fs }
      )}
    </p>`;
  } else if (!snaps.length) {
    list = html`<p class="cpool-xs-bold-muted">
      ${t('hbe.snaps_none', 'No copy yet: the first is kept before the next update.')}
    </p>`;
  } else {
    // "Start from this copy once" (A4) and permanent rollback promote: only where the boot menu lists the copies
    // made permanent from the current system only: the copy swaps itself in at the next start
    const canChoose = raw === 'btrfs' && env.menu_entries !== false && !env.started_from;
    const pending = env.promote_pending || '';
    const canPromote = canChoose && !env.start_once && !pending;
    list = snaps.map((s, i) => {
      const chosen = env.start_once && env.start_once === s.name;
      const promoting = pending && pending === s.name;
      const buttons = [];
      let refusal = null; // why Delete is refused, as text under the buttons: a tooltip never shows on touch
      if (chosen || promoting) {
        buttons.push(
          html`<button type="button" class="btn-pill-toggle is-small" data-hbe-cancel-once>
            ${t('hbe.once_cancel', 'Cancel')}
          </button>`
        );
      } else if (canChoose && !env.start_once && !pending) {
        buttons.push(
          html`<button type="button" class="btn-pill-toggle is-small" data-hbe-once="${s.name}">
            ${t('hbe.once_start', 'Start from this copy once')}
          </button>`
        );
      }
      if (canPromote) {
        buttons.push(
          html`<button type="button" class="btn-pill-toggle is-small" data-hbe-promote="${s.name}">
            ${t('hbe.promote_btn', 'Make permanent')}
          </button>`
        );
      }
      // private folders a copy still holds (a system that was main before "Make permanent") come back
      // into the running system without rolling it back
      if (raw === 'btrfs' && !env.started_from && (s.holds || []).some((h) => h.back)) {
        buttons.push(
          html`<button type="button" class="btn-pill-toggle is-small" data-hbe-bring="${s.name}">
            ${t('hbe.bring_btn', 'Bring these private folders back')}
          </button>`
        );
      }
      // a full system disk frees what a copy holds on to only when the copy goes (the low-space alert says so)
      // a copy that holds private folders is refused (409): said here first, with the bring-back above
      if (raw === 'btrfs' && !env.started_from && !pending && !chosen) {
        const held = (s.holds || []).length > 0;
        let why = '';
        if (held && (s.holds || []).some((h) => h.back))
          why = t('hbe.delete_held', 'Bring its private folders back first: a copy that holds them is not deleted.');
        else if (held)
          why = t(
            'hbe.delete_held_stuck',
            'This copy holds private folders that cannot come back while their places in the running system have something in them, so it is not deleted.'
          );
        const whyId = `hbe-del-why-${i}`;
        if (why) refusal = html`<p class="cpool-xs-bold-muted" id="${whyId}" data-hbe-delete-why>${why}</p>`;
        buttons.push(
          html`<button
            type="button"
            class="btn-pill-toggle is-small is-danger"
            data-hbe-delete="${s.name}"
            title="${why}"
            ${why ? html`aria-describedby="${whyId}"` : ''}
            ${held ? 'disabled' : ''}
          >
            ${t('hbe.delete_btn', 'Delete')}
          </button>`
        );
      }
      return html`<li class="hbe-copy">
        <p class="hbe-copy-name">
          <strong>${copyTitle(s)}</strong><span class="sth-muted">${when(s.made_at, s.created)}</span>
        </p>
        ${
          s.nested?.length
            ? html`<p class="cpool-xs-bold-muted" data-hbe-nested>
                ${t('hbe.nested_note', 'Private folders are not part of this copy: they stay with the main system.')}
              </p>`
            : null
        }
        ${
          s.holds?.length
            ? html`<p class="hbe-notice" role="status" data-hbe-holds>
                ${
                  s.holds.some((h) => h.back)
                    ? t(
                        'hbe.holds_note',
                        'This copy still holds the private folders of {names}. Bring them back before deleting the copy.',
                        { names: folderNames(s.holds) }
                      )
                    : t(
                        'hbe.holds_kept',
                        'This copy still holds the private folders of {names}. The running system has something in their places, so they stay in the copy.',
                        { names: folderNames(s.holds) }
                      )
                }
              </p>`
            : null
        }
        ${chosen ? html`<p class="hbe-once-chosen">${t('hbe.once_chosen', 'Chosen for the next start')}</p>` : null}
        ${
          promoting
            ? html`<p class="hbe-once-chosen">${t('hbe.promote_chosen', 'Becomes the main system at the next start')}</p>`
            : null
        }
        ${buttons.length ? html`<div class="kb-bundle-pills">${buttons}</div>` : null} ${refusal}
      </li>`;
    });
    list = html`<ul class="sth-box sth-pools">${list}</ul>`; // one card, a line between two copies
  }
  const once = snaps.find((s) => env.start_once && s.name === env.start_once);
  const onceNote = once
    ? html`<p class="hbe-notice" role="status" id="hbe-once-note">
        ${t(
          'hbe.once_note',
          'The next start runs the copy made {when}; the start after it, the current system again. Kiboto does not restart the machine: restart it when you are ready.',
          { when: when(once.made_at, once.created) }
        )}
      </p>`
    : '';
  const promoted = snaps.find((s) => env.promote_pending && s.name === env.promote_pending);
  const promoteNote = promoted
    ? html`<p class="hbe-notice" role="status" id="hbe-promote-note">
        ${t(
          'hbe.promote_note',
          'At the next start, the copy made {when} becomes the main system, and the current system is kept as a copy to start from. Kiboto does not restart the machine: restart it when you are ready.',
          { when: when(promoted.made_at, promoted.created) }
        )}
      </p>`
    : '';
  // with no copies to explain there is no card beside the list: the disk is named here
  return html`${env.supports_boot_envs ? '' : diskBadges(env)}${from}${onceNote}${promoteNote}${note}${list}`;
}

/** What a copy brings back and what stays, and the way in when nothing starts: only where it is so. */
function sideHtml(env) {
  if (!env?.supports_boot_envs) return '';
  const listed = String(env.root_fs).toLowerCase() === 'btrfs' && env.menu_entries !== false;
  return html`<section class="sth-card">
      <h3 class="sth-card-title">${t('hbe.changes', 'What changes, what stays')}</h3>
      <p class="sth-muted">
        <strong class="hbe-stays">${t('hbe.stays_word', 'Stays:')}</strong>
        ${t('hbe.stays', 'the shared folders on your pools, and your apps with their current data.')}
      </p>
      <p class="sth-muted">
        <strong class="hbe-goes">${t('hbe.goes_word', 'Goes back:')}</strong>
        ${t('hbe.goes', 'the system, Kiboto and its settings, as they were when the copy was made.')}
      </p>
      <p class="sth-muted">
        ${t('hbe.kept', 'A copy is made before each Kiboto update and before Debian’s packages change; the newest {n} are kept.', { n: 5 })}
      </p>
      ${diskBadges(env)}
    </section>
    ${
      listed
        ? html`<section class="sth-card" id="hbe-nostart">
            <h3 class="sth-card-title">${t('hbe.nostart', 'It does not start at all?')}</h3>
            <p class="sth-muted">
              ${t(
                'hbe.nostart_how',
                'On the machine’s own screen, choose “Kiboto as it was before the last update” in the boot menu. Older copies are there under “More”. The next ordinary start is the current system again.'
              )}
            </p>
          </section>`
        : ''
    }`;
}

/**
 * Draws the page into its mount.
 * @param {HTMLElement | null} [mount]
 */
export async function renderBootCopies(mount = document.getElementById('machine-boot-mount')) {
  if (!mount) return null;
  // reads the copies again (a copy may have been made since, or the machine did not answer)
  const again = async () => {
    await renderBootCopies(mount);
    /** @type {HTMLElement | null} */ (mount.querySelector('#hbe-refresh, [data-try-again]'))?.focus();
  };
  const show = (env) => {
    const page = document.createElement('div');
    page.className = 'sth-grid hbe-page';
    page.innerHTML = String(
      html`<div class="sth-col" id="hbe-body">${renderBootEnvironmentsBox(env)}
          <button type="button" class="btn-pill-toggle is-small" id="hbe-refresh">${t('common.refresh', 'Refresh')}</button>
        </div>
        <div class="sth-col">${sideHtml(env)}</div>`
    );
    wire(page, show);
    page.querySelector('#hbe-refresh')?.addEventListener('click', (e) => {
      /** @type {HTMLButtonElement} */ (e.currentTarget).disabled = true;
      again();
    });
    mount.replaceChildren(page);
    mount.hidden = false;
  };
  try {
    show(await api.get('/api/system/machine/boot-environments'));
  } catch (err) {
    // what went wrong, in the reader's language when the server said how; never a bare code
    const why = serverSaid(err?.body, err instanceof Error ? err.message : String(err));
    const text = t('hbe.read_failed', "Couldn't read the copies: {why}", { why });
    mount.replaceChildren(stateBlock('failed', { text, retry: again }));
    mount.hidden = false;
  }
  return mount;
}

/** The list's buttons; every answer brings the copies as they are now, drawn by `show`. */
function wire(page, show) {
  page.addEventListener('click', (e) => {
    const target = e.target instanceof Element ? e.target : null;
    const start = target?.closest('[data-hbe-once]');
    if (start) {
      const name = start.getAttribute('data-hbe-once') || '';
      // nothing is deleted or lost for good: the usual go-ahead in the button's own words, as Make permanent
      showConfirmToast(
        t('hbe.once_confirm_title', 'Start from this copy once?'),
        t(
          'hbe.once_confirm',
          "The next start runs the system as it was then: Debian's packages, Kiboto and its settings. Apps keep their current data. What you change while it runs is not kept when the current system starts again. Kiboto does not restart the machine; restart it when you are ready."
        ),
        async () => {
          try {
            // a copy older than the release floor asks for your password first (the root service checks it)
            const res = await postWithOwnPassword('/api/system/machine/boot-environments/start-once', { name });
            if (!res) return; // the password was not given: nothing chosen
            show(res);
            showToast(t('hbe.once_set', 'Chosen. Restart the machine when you are ready.'), 'success');
          } catch (err) {
            showToast(
              t('hbe.once_failed', "Couldn't choose it: {why}", { why: serverSaid(err?.body, err?.message || '') }),
              'error'
            );
          }
        },
        undefined,
        { destructive: false, okText: t('hbe.once_start', 'Start from this copy once'), icon: '🔄' }
      );
      return;
    }
    const promote = target?.closest('[data-hbe-promote]');
    if (promote) {
      const name = promote.getAttribute('data-hbe-promote') || '';
      confirmPromote(name, async () => {
        try {
          // asked just now: the server's own confirmation (428) takes this as the go-ahead
          const res = await postWithOwnPassword(
            '/api/system/machine/boot-environments/promote',
            { name },
            { confirmed: true }
          );
          if (!res) return;
          show(res);
          showToast(
            t('hbe.promote_done', 'Chosen. The copy becomes the main system when you restart the machine.'),
            'success'
          );
        } catch (err) {
          showToast(
            t('hbe.promote_failed', "Couldn't make this copy the main system: {why}", {
              why: serverSaid(err?.body, err?.message || ''),
            }),
            'error'
          );
        }
      });
      return;
    }
    const bring = target?.closest('[data-hbe-bring]');
    if (bring) {
      bringBack(bring.getAttribute('data-hbe-bring') || '', show);
      return;
    }
    const del = target?.closest('[data-hbe-delete]');
    if (del?.hasAttribute('disabled')) return; // it holds private folders: its title says why
    if (del) {
      // the server asks for the confirmation itself (428), in the person's language
      api
        .post('/api/system/machine/boot-environments/delete', { name: del.getAttribute('data-hbe-delete') || '' })
        .then((env) => {
          show(env);
          showToast(t('hbe.deleted', 'The copy was deleted.'), 'success');
        })
        .catch((err) => {
          if (err?.error === 'cancelled') return;
          showToast(
            t('hbe.delete_failed', "Couldn't delete the copy: {why}", {
              why: serverSaid(err?.body, err?.message || ''),
            }),
            'error'
          );
        });
      return;
    }
    if (target?.closest('[data-hbe-cancel-once]')) {
      api
        .delete('/api/system/machine/boot-environments/start-once')
        .then((env) => {
          show(env);
          showToast(t('hbe.once_cancelled', 'The next start is the current system.'), 'success');
        })
        .catch((err) =>
          showToast(
            t('hbe.once_failed', "Couldn't choose it: {why}", { why: serverSaid(err?.body, err?.message || '') }),
            'error'
          )
        );
    }
  });
}
