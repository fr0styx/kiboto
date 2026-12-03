/**
 * Who can reach an app (per-app access): home only, your private network (Tailscale or NetBird),
 * or a public link with Kiboto's sign-in in front (off until chosen). Opened from an app's menu
 * through window.openAppAccess(name); app-access-loader.js defines that global before this module
 * loads, and this module replaces it with the real function. The server decides what is possible
 * (GET/PUT /api/docker/apps/{name}/access); this dialog only words it.
 */
import '../styles/app-access-lazy.css';
import { api } from '../api.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { escapeHtml, copyText } from '../utils.js';
import { showToast } from '../toast.js';
import { serverSaid } from '../server-text.js';

export const MODES = ['home', 'private', 'public'];

/** The three choices in plain words: [label, one line]. */
export function modeText(mode) {
  return {
    home: [t('appaccess.home', 'Home only'), t('appaccess.home_d', 'Only devices on your home network can open it.')],
    private: [
      t('appaccess.private', 'Your private network'),
      t('appaccess.private_d', 'Also your own devices in Tailscale or NetBird, from anywhere.'),
    ],
    public: [
      t('appaccess.public', 'Public link'),
      t(
        'appaccess.public_d',
        'Anyone with the link sees a Kiboto sign-in first. Only the people you allow get past it.'
      ),
    ],
  }[mode];
}

/** Why a choice can't be made now, from the server's code. */
export function whyText(code, params = {}) {
  const texts = {
    no_private_network: t(
      'appaccess.why.no_private_network',
      'Connect Tailscale or NetBird under Away from home first.'
    ),
    kiboto_itself: t('appaccess.why.kiboto_itself', "Kiboto's own parts never go on the internet."),
    no_web_page: t('appaccess.why.no_web_page', 'This app has no web page Kiboto can put a sign-in in front of.'),
    no_tailscale: t('appaccess.why.no_tailscale', 'Connect Tailscale under Away from home first.'),
    headscale: t('appaccess.why.headscale', "Public links need Tailscale's own servers; Headscale has no Funnel."),
    funnel_not_ready: t(
      'appaccess.why.funnel_not_ready',
      "Your tailnet's owner has two steps to do first: HTTPS certificates and Funnel for this NAS."
    ),
    not_host_network: t(
      'appaccess.why.not_host_network',
      "Kiboto must run on the host's network to stand in front of an app."
    ),
    no_free_port: t(
      'appaccess.why.no_free_port',
      'Both public ports are in use. Take another app off the internet first.'
    ),
    not_running: t('appaccess.why.not_running', 'Start the app first.'),
    not_http: t('appaccess.why.not_http', 'Port {port} does not answer like a web page.', { port: params.port ?? '' }),
  };
  return texts[code] || '';
}

/** A warning about how things are now, from the server's code. */
export function problemText(p) {
  const texts = {
    home_not_enforced: t(
      'appaccess.problem.home_not_enforced',
      "Devices in your private network can still reach it at its home address while Kiboto's firewall is off."
    ),
    no_private_network: t(
      'appaccess.problem.no_private_network',
      'No private network is connected, so only devices at home reach it for now.'
    ),
    apps_open_outside: t(
      'appaccess.problem.apps_open_outside',
      'The firewall lets every app in from outside (Apps is ticked there), so this app is reachable from outside too.'
    ),
    public_without_sign_in: t(
      'appaccess.problem.public_without_sign_in',
      "It is on the internet without Kiboto's sign-in. Saving any choice here takes that address away."
    ),
    not_running: t('appaccess.problem.not_running', 'The app is not running. Its link shows that after the sign-in.'),
    approve: t('appaccess.problem.approve', "Tailscale asks your tailnet's owner to allow Funnel."),
    gate_down: t(
      'appaccess.problem.gate_down',
      "Kiboto's sign-in for this app is not running, so the link doesn't open."
    ),
    funnel_off: t('appaccess.problem.funnel_off', 'Tailscale does not publish the link right now.'),
  };
  return texts[p?.code] || String(p?.detail || '');
}

/** The address with this page's host in place of [HOST] (the home address). */
export function shownUrl(url, host = typeof window !== 'undefined' ? window.location.hostname : '') {
  const h = host.includes(':') && !host.startsWith('[') ? `[${host}]` : host;
  return String(url || '').replace('[HOST]', h);
}

const link = (href, text) =>
  href && /^https:\/\//i.test(href)
    ? ` <a href="${escapeHtml(href)}" target="_blank" rel="noopener noreferrer">${escapeHtml(text)}</a>`
    : '';

function choiceHtml(mode, view, picked) {
  const [label, line] = modeText(mode);
  const choice = view.choices?.[mode] || { ok: mode === 'home' };
  const usable = choice.ok || view.mode === mode;
  const why = usable ? '' : whyText(choice.why, choice);
  const steps =
    !usable && choice.why === 'funnel_not_ready'
      ? link(choice.dns_url, t('appaccess.step_https', 'Turn on HTTPS certificates')) +
        link(choice.approve_url, t('appaccess.step_funnel', 'Allow Funnel for this NAS'))
      : '';
  return `<label class="aa-choice${usable ? '' : ' is-off'}"><input type="radio" name="aa-mode" value="${mode}"${
    picked === mode ? ' checked' : ''
  }${usable ? '' : ' disabled'}><span class="aa-choice-name">${escapeHtml(label)}</span><span class="aa-choice-line">${escapeHtml(
    line
  )}${why ? `<br><span class="aa-why">${escapeHtml(why)}</span>${steps}` : ''}</span></label>`;
}

function whoHtml(view, picked) {
  const who = view.who || 'admins';
  const opt = (value, text) =>
    `<label class="aa-who-opt"><input type="radio" name="aa-who" value="${value}"${who === value ? ' checked' : ''}> ${escapeHtml(text)}</label>`;
  return `<fieldset class="aa-who"${picked === 'public' ? '' : ' hidden'}><legend>${escapeHtml(
    t('appaccess.who', 'Who can open it after signing in')
  )}</legend>${opt('admins', t('appaccess.who_admins', 'Only administrators'))}${opt(
    'everyone',
    t('appaccess.who_everyone', 'Everyone with a Kiboto account')
  )}</fieldset>`;
}

function urlHtml(view) {
  const url = shownUrl(view.url);
  if (!url) return '';
  const label = {
    home: t('appaccess.url_home', 'Address at home'),
    private: t('appaccess.url_private', 'Address in your private network'),
    public: t('appaccess.url_public', 'Public link'),
  }[view.mode];
  const who =
    view.mode === 'public'
      ? `<p class="aa-help">${escapeHtml(
          view.who === 'everyone'
            ? t('appaccess.who_line_everyone', 'Who can open it: everyone with a Kiboto account, after signing in.')
            : t('appaccess.who_line_admins', 'Who can open it: administrators, after signing in.')
        )}</p>`
      : '';
  return `<div class="aa-url"><span class="aa-url-label">${escapeHtml(label)}</span><div class="aa-url-row"><input id="aa-url" readonly value="${escapeHtml(
    url
  )}" aria-label="${escapeHtml(label)}"><button type="button" class="btn-pill-toggle" id="aa-copy">${escapeHtml(
    t('appaccess.copy', 'Copy')
  )}</button></div>${who}</div>`;
}

function problemsHtml(view) {
  const list = (view.problems || []).map((p) => {
    const extra = p.code === 'approve' ? link(p.url, t('appaccess.approve', 'Open Tailscale to allow it')) : '';
    return `<li>${escapeHtml(problemText(p))}${extra}</li>`;
  });
  return list.length ? `<ul class="aa-problems" role="list">${list.join('')}</ul>` : '';
}

/** The dialog's inside for a view from the server. */
export function bodyHtml(view, picked = view.mode) {
  return `<h2 id="aa-title" class="aa-title">${escapeHtml(t('appaccess.title', 'Who can reach {app}', { app: view.name }))}</h2>
    <div class="aa-choices" role="radiogroup" aria-labelledby="aa-title">${MODES.map((m) => choiceHtml(m, view, picked)).join('')}</div>
    ${whoHtml(view, picked)}
    ${urlHtml(view)}
    ${problemsHtml(view)}
    <p class="aa-msg" id="aa-msg" role="status" aria-live="polite"></p>
    <div class="aa-actions">
      <button type="button" class="btn-pill-toggle" id="aa-close">${escapeHtml(t('common.close', 'Close'))}</button>
      <button type="submit" class="btn-pill-toggle is-primary" id="aa-save">${escapeHtml(t('appaccess.save', 'Save'))}</button>
    </div>`;
}

const accessUrl = (name) => `/api/docker/apps/${encodeURIComponent(name)}/access`;

/**
 * Opens the dialog for one app (its container or stack name).
 * @param {string} appName
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openAppAccess(appName) {
  document.getElementById('app-access-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'app-access-dialog';
  dlg.className = 'aa-dialog';
  dlg.setAttribute('aria-labelledby', 'aa-title');
  dlg.innerHTML = html`<form method="dialog" class="aa-form">
    <p class="aa-help">${t('appaccess.loading', 'Reading…')}</p>
  </form>`;
  document.body.appendChild(dlg);
  const form = /** @type {HTMLFormElement} */ (dlg.querySelector('form'));
  const shut = () => {
    if (typeof dlg.close === 'function' && dlg.open) dlg.close();
    dlg.remove();
  };
  dlg.addEventListener('close', () => dlg.remove()); // Escape
  if (typeof dlg.showModal === 'function') dlg.showModal();
  else dlg.setAttribute('open', '');

  const draw = (view) => {
    form.innerHTML = bodyHtml(view);
    const q = (sel) => /** @type {any} */ (form.querySelector(sel));
    q('#aa-close').addEventListener('click', shut);
    form.querySelectorAll('input[name="aa-mode"]').forEach((r) =>
      r.addEventListener('change', () => {
        q('.aa-who').hidden = /** @type {HTMLInputElement} */ (r).value !== 'public';
      })
    );
    q('#aa-copy')?.addEventListener('click', async () => {
      try {
        await copyText(q('#aa-url').value);
        showToast(t('appaccess.copied', 'Copied'), 'success');
      } catch {
        q('#aa-msg').textContent = t('appaccess.copy_failed', 'Copying did not work. Select the address and copy it.');
      }
    });
    form.onsubmit = async (e) => {
      e.preventDefault();
      const mode = q('input[name="aa-mode"]:checked')?.value || view.mode;
      const who = q('input[name="aa-who"]:checked')?.value || view.who;
      q('#aa-save').disabled = true;
      q('#aa-msg').textContent = t('appaccess.saving', 'Saving…');
      try {
        draw(await api.put(accessUrl(view.name), { mode, who }));
        showToast(t('appaccess.saved', 'Saved'), 'success');
      } catch (err) {
        const e2 = /** @type {any} */ (err);
        q('#aa-save').disabled = false;
        q('#aa-msg').textContent =
          e2?.error === 'cancelled' ? '' : serverSaid(e2?.body, e2 instanceof Error ? e2.message : String(e2));
      }
    };
    q(`input[name="aa-mode"][value="${view.mode}"]`)?.focus();
  };

  try {
    draw(await api.get(accessUrl(appName)));
  } catch (err) {
    const e2 = /** @type {any} */ (err);
    const why = serverSaid(e2?.body, e2 instanceof Error ? e2.message : String(e2));
    form.innerHTML = html`<p class="aa-msg" role="alert">${why}</p>
      <div class="aa-actions">
        <button type="button" class="btn-pill-toggle" id="aa-close">${t('common.close', 'Close')}</button>
      </div>`;
    form.querySelector('#aa-close')?.addEventListener('click', shut);
  }
  return dlg;
}

if (typeof window !== 'undefined') {
  /** @type {any} */ (window).openAppAccess = openAppAccess;
}
