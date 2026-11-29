/**
 * Active SMB sessions & open files monitor dialog with verified per-session disconnect.
 * Loaded on demand from the Shared Folders header on managed hosts.
 */
import { api } from '../api.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { showToast } from '../toast.js';

const POLL_MS = 10000;

/** Formats protocol + encryption/signing status for an SMB session. */
export function sessionSecurityLabel(session) {
  if (!session) return '';
  const proto = session.protocol || 'SMB';
  if (session.encrypted) {
    return session.encryption_cipher
      ? t('smbs.sec_enc_cipher', '{proto} · Encrypted ({cipher})', { proto, cipher: session.encryption_cipher })
      : t('smbs.sec_enc', '{proto} · Encrypted', { proto });
  }
  if (session.signed) {
    return t('smbs.sec_signed', '{proto} · Signed', { proto });
  }
  return t('smbs.sec_plain', '{proto} · Unencrypted', { proto });
}

function showDialog(dlg) {
  document.body.appendChild(dlg);
  if (typeof dlg.showModal === 'function') dlg.showModal();
  else dlg.setAttribute('open', '');
}

/**
 * Opens the Active SMB Sessions & Open Files dialog.
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openSmbSessionsDialog() {
  document.getElementById('smb-sessions-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'smb-sessions-dialog';
  dlg.className = 'drive-guide';
  dlg.setAttribute('aria-labelledby', 'smbs-title');

  /** @type {ReturnType<typeof setInterval> | null} */
  let timer = null;

  const close = () => {
    if (timer) {
      clearInterval(timer);
      timer = null;
    }
    if (typeof dlg.close === 'function' && dlg.open) dlg.close();
    dlg.remove();
  };

  const load = async () => {
    try {
      draw(await api.get('/api/samba/sessions'));
    } catch (e) {
      draw(null, e instanceof Error ? e.message : String(e));
    }
  };

  const draw = (data, error = '') => {
    const editable = Boolean(data?.editable);
    const sessions = Array.isArray(data?.sessions) ? data.sessions : [];

    const rowsHtml =
      data && !data.supported
        ? html`<p class="dr-intro">
            ${t('smbs.unsupported', 'Active SMB session inspection is only available when Kiboto manages Samba directly.')}
          </p>`
        : sessions.length
          ? sessions.map((s) => {
              const user = s.username || t('smbs.guest', 'Guest');
              const ip = s.client_ip || t('smbs.unknown_ip', 'Unknown client');
              const sharesText = s.shares?.length ? s.shares.join(', ') : t('smbs.no_shares', 'No mounted shares');
              const filesText = s.open_files?.length
                ? t('smbs.open_files_list', 'Open files ({count}): {list}', {
                    count: s.open_files.length,
                    list: s.open_files.slice(0, 5).join(', '),
                  })
                : t('smbs.no_open_files', 'No open files');
              return html`<div class="cpool-box">
                <p>
                  <strong>${user}</strong> (${ip})
                  ${
                    editable && s.pid > 0
                      ? html` <button
                          type="button"
                          class="btn-pill-toggle is-small is-danger"
                          data-smbs-kick="${String(s.pid)}"
                          data-smbs-user="${user}"
                        >
                          ${t('smbs.disconnect', 'Disconnect')}
                        </button>`
                      : ''
                  }
                </p>
                <p class="cpool-xs-bold-muted">${sessionSecurityLabel(s)}</p>
                <p class="cpool-xs-bold-muted">
                  ${t('smbs.shares_line', 'Shares: {shares}', { shares: sharesText })}
                </p>
                <p class="cpool-xs-bold-muted">${filesText}</p>
              </div>`;
            })
          : html`<p class="dr-intro">${t('smbs.empty', 'No clients are currently connected over SMB.')}</p>`;

    const summaryHtml =
      data && data.supported
        ? html`<div class="cpool-box">
            <p>
              <strong>${t('smbs.summary_label', 'Live status:')}</strong>
              ${t(
                'smbs.summary_values',
                '{sessions, plural, one {# active session} other {# active sessions}} · {files, plural, one {# open file} other {# open files}}',
                {
                  sessions: data.session_count || 0,
                  files: data.open_file_count || 0,
                }
              )}
            </p>
          </div>`
        : '';

    dlg.innerHTML = html`<h2 id="smbs-title" class="drive-guide-title">
        ${t('smbs.title', 'Active SMB sessions')}
      </h2>
      <p class="dr-intro">
        ${t('smbs.intro', 'See who is connected to your shared folders, check SMB encryption, and disconnect stuck clients.')}
      </p>
      ${summaryHtml}
      ${rowsHtml}
      <p class="fw-error" id="smbs-error" role="alert" ${error ? '' : 'hidden'}>${error}</p>
      <div class="drive-guide-actions">
        <button type="button" class="btn-pill-toggle is-small" id="smbs-refresh">
          ${t('smbs.refresh', 'Refresh')}
        </button>
        <button type="button" class="btn-pill-toggle is-primary" data-smbs-close>
          ${t('dg.close', 'Close')}
        </button>
      </div>`;

    dlg.querySelector('[data-smbs-close]')?.addEventListener('click', close);
    dlg.querySelector('#smbs-refresh')?.addEventListener('click', () => load());

    dlg.querySelectorAll('[data-smbs-kick]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const el = /** @type {HTMLButtonElement} */ (btn);
        const pid = Number(el.dataset.smbsKick || '0');
        const user = el.dataset.smbsUser || '';
        const errEl = /** @type {HTMLElement | null} */ (dlg.querySelector('#smbs-error'));
        if (!pid) return;
        if (errEl) errEl.hidden = true;
        el.disabled = true;
        try {
          const updated = await api.post(`/api/samba/sessions/${pid}/disconnect`, {});
          showToast(t('smbs.kicked_toast', 'Disconnected SMB session for “{user}”.', { user }), 'info');
          draw(updated);
        } catch (err) {
          if (errEl) {
            errEl.textContent = err instanceof Error ? err.message : String(err);
            errEl.hidden = false;
          }
          el.disabled = false;
        }
      });
    });
  };

  dlg.addEventListener('cancel', (e) => {
    e.preventDefault();
    close();
  });

  showDialog(dlg);
  await load();
  timer = setInterval(() => {
    if (document.body.contains(dlg)) load();
    else close();
  }, POLL_MS);
  return dlg;
}
