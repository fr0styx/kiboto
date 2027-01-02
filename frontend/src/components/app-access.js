/**
 * Who can reach an app (per-app access): home only, your private network (Tailscale or NetBird),
 * or a public link with Kiboto's sign-in in front (off until chosen). Opened from an app's menu
 * through window.openAppAccess(name); app-access-loader.js defines that global before this module
 * loads, and this module replaces it with the real function. The server decides what is possible
 * (GET/PUT /api/docker/apps/{name}/access); this dialog only words it.
 *
 * With a server that has per-person apps (ADR 0010; its answer carries look_after), the dialog
 * also sets who can open the app (they see it in their own Apps), who can look after it, and
 * "Only through Kiboto's sign-in" (off until turned on, with its warning about app clients).
 * Under it, for administrators, "Tell {app} who signed in" (header sign-in, sso-7) comes from
 * app-access-headers.js, with its own words.
 */
import '../styles/app-access-lazy.css';
import { api } from '../api.js';
import { html } from '../html.js';
import { loadTexts, t } from '../i18n.js';
import { escapeHtml, copyText } from '../utils.js';
import { showToast } from '../toast.js';
import { serverSaid } from '../server-text.js';
import { choicesOf, teamOf, whoFieldHtml, whoLine, whoOf, wireWho } from './app-access-who.js';
import { sheetHeadHtml, wireSheetX } from './sheet-head.js';
import { addressError, addressHtml, addressUrl, mayName, readAddress } from './app-address.js';

await loadTexts('appacc');

export const MODES = ['home', 'private', 'public'];

/** The three choices in plain words: [label, one line]. */
export function modeText(mode) {
  return {
    home: [t('appaccess.home', 'Home only'), t('appaccess.home_d', 'Devices on your home network')],
    private: [
      t('appaccess.private', 'Your private network'),
      t('appaccess.private_d', 'Your own devices in Tailscale or NetBird, from anywhere'),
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
      "Your tailnet's owner has two steps to do first: HTTPS certificates and Funnel for this Kiboto."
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
    no_firewall: t('appaccess.why.no_firewall', "This needs Kiboto's firewall turned on, under Security."),
    kiboto_closed: t('appaccess.why.kiboto_closed', "Kiboto's own parts are never closed off."),
  };
  return texts[code] || '';
}

/** A warning about how things are now, from the server's code. */
export function problemText(p) {
  const texts = {
    pocket_id_pending: `Pocket ID · ${t('appaccess.who_use', 'Who can open it')} — ${t(
      'jobsapp.w_retry',
      'The last try failed. Kiboto will try again shortly.'
    )}`,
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
    sign_in_only_not_enforced: t(
      'appaccess.problem.sign_in_only_not_enforced',
      "Kiboto's firewall is off, so the app's own address still lets everyone at home in."
    ),
    home_gate_down: t('appaccess.problem.home_gate_down', "Kiboto's sign-in at home is not running for this app."),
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
        link(choice.approve_url, t('appaccess.step_funnel', 'Allow Funnel for this Kiboto'))
      : '';
  // a choice that can't be made says why in place of its line (board AppsAddOwn)
  return `<label class="aa-choice${usable ? '' : ' is-off'}"><input type="radio" name="aa-mode" value="${mode}"${
    picked === mode ? ' checked' : ''
  }${usable ? '' : ' disabled'}><span class="aa-choice-name">${escapeHtml(label)}</span><span class="aa-choice-line">${
    why ? `${escapeHtml(why)}${steps}` : escapeHtml(line)
  }</span></label>`;
}

function urlHtml(view) {
  const url = shownUrl(view.url);
  if (!url) return '';
  const label = {
    home: t('appaccess.url_home', 'Address at home'),
    private: t('appaccess.url_private', 'Address in your private network'),
    public: t('appaccess.url_public', 'Public link'),
  }[view.mode];
  const who = view.mode === 'public' ? `<p class="aa-help">${escapeHtml(whoLine(whoOf(view)))}</p>` : '';
  return `<div class="aa-url"><div class="aa-url-row"><input id="aa-url" readonly value="${escapeHtml(
    url
  )}" aria-label="${escapeHtml(label)}"><button type="button" class="btn-pill-toggle" id="aa-copy">${escapeHtml(
    t('appaccess.copy', 'Copy')
  )}</button></div>${who}</div>`;
}

function problemsHtml(view) {
  // header sign-in's own warning stands under its switch (app-access-headers.js)
  const list = (view.problems || [])
    .filter((p) => p.code !== 'headers_not_enforced')
    .map((p) => {
      const extra = p.code === 'approve' ? link(p.url, t('appaccess.approve', 'Open Tailscale to allow it')) : '';
      return `<li>${escapeHtml(problemText(p))}${extra}</li>`;
    });
  return list.length ? `<ul class="aa-problems" role="list">${list.join('')}</ul>` : '';
}

/** Whether the server keeps who uses the app (ADR 0010): then the lists show for every reach. */
export const hasUse = (view) => Boolean(view && 'look_after' in view);

/** "Only through Kiboto's sign-in": the switch and what it costs; what it does is its title. */
export function signInOnlyHtml(view) {
  const choice = view.choices?.sign_in_only || { ok: false, why: '' };
  const usable = choice.ok || view.sign_in_only;
  const why = usable ? '' : whyText(choice.why);
  const name = t('appaccess.only', "Only through Kiboto's sign-in");
  return `<div class="aa-only"><label class="aa-only-row${usable ? '' : ' is-off'}" title="${escapeHtml(
    t(
      'appaccess.only_d',
      'Its address asks for a Kiboto account first, at home too, and its other ports close. Only the people who can open it get in.'
    )
  )}"><span class="aa-only-words"><span class="aa-choice-name">${escapeHtml(name)}</span><span class="aa-help">${escapeHtml(
    t('appaccess.only_warn', 'Safer. Its phone app can’t sign in this way.')
  )}</span></span><input type="checkbox" role="switch" class="aa-switch" id="aa-only"${view.sign_in_only ? ' checked' : ''}${
    usable ? '' : ' disabled'
  }></label>${why ? `<p class="aa-help"><span class="aa-why">${escapeHtml(why)}</span></p>` : ''}</div>`;
}

/** "Who can look after it": who does now and Change, which opens its list (board AppsAddOwn). */
export function teamRowHtml(view) {
  const team = teamOf(view);
  const label = (key) => choicesOf(view).find((c) => c.key === key)?.label || key.slice(2);
  const keys = [...team.people.map((id) => `p:${id}`), ...team.groups.map((g) => `g:${g}`)];
  const chips = keys.length ? keys.map(label) : [t('appaccess.who_admins', 'Only administrators')];
  return `<div class="aa-team-row"><span class="aa-only-words"><span class="aa-choice-name">${escapeHtml(
    t('appaccess.team', 'Who can look after it')
  )}</span><span class="aa-help">${escapeHtml(
    t('appaccess.team_d', 'Restart it, read its logs, update it')
  )}</span></span><span class="aa-team-now">${chips
    .map((c) => `<span class="aa-chip">${escapeHtml(c)}</span>`)
    .join('')}</span><button type="button" class="kb-sheet-link" data-aa-team-open>${escapeHtml(
    t('appgit.change', 'Change')
  )}</button></div>`;
}

/** The dialog's inside for a view from the server (and the app's own name, for administrators). */
export function bodyHtml(view, picked = view.mode, addr = null) {
  const use = hasUse(view);
  const head = sheetHeadHtml({
    icon: 'who',
    id: 'aa-title',
    title: t('appaccess.title_open', 'Who can open {app}', { app: view.name }),
    sub: t('appaccess.sub', 'And from where'),
  });
  // the board's order: who can open it, who can look after it, from where, the sign-in, the address
  return `${head}
    ${whoFieldHtml(view, use || picked === 'public', 'who', use)}
    ${use ? `${teamRowHtml(view)}${whoFieldHtml(view, false, 'team', true)}` : ''}
    <div class="aa-where" role="radiogroup" aria-labelledby="aa-where-h"><h3 class="aa-h" id="aa-where-h">${escapeHtml(
      t('appaccess.where', 'From where')
    )}</h3>${MODES.map((m) => choiceHtml(m, view, picked)).join('')}</div>
    ${use ? signInOnlyHtml(view) : ''}
    ${use && 'headers' in view ? '<div class="aa-hdr" hidden></div>' : ''}
    ${urlHtml(view)}
    ${problemsHtml(view)}
    ${addressHtml(addr)}
    <p class="aa-msg" id="aa-msg" role="status" aria-live="polite"></p>
    <div class="aa-actions kb-sheet-acts">
      <button type="button" class="btn-pill-toggle" id="aa-close">${escapeHtml(t('common.cancel', 'Cancel'))}</button>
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
  dlg.className = 'aa-dialog kb-sheet';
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
  wireSheetX(dlg, shut);
  if (typeof dlg.showModal === 'function') dlg.showModal();
  else dlg.setAttribute('open', '');

  /** @type {any} */
  let addr = null;
  const draw = (view) => {
    form.innerHTML = bodyHtml(view, view.mode, addr);
    const q = (sel) => /** @type {any} */ (form.querySelector(sel));
    q('#aa-close').addEventListener('click', shut);
    const readWho = wireWho(form, view);
    const readTeam = hasUse(view) ? wireWho(form, view, 'team') : null;
    /** @type {null | (() => boolean)} */
    let readHeaders = null;
    const hdrBox = q('.aa-hdr');
    if (hdrBox)
      import('./app-access-headers.js')
        .then((m) => {
          readHeaders = m.mountHeaders(hdrBox, view);
        })
        .catch(() => {});
    // the line about kids and guests matters only through a public link
    const outside = (mode) => form.querySelector('[data-aa-outside]')?.toggleAttribute('hidden', mode !== 'public');
    outside(view.mode);
    form.querySelectorAll('input[name="aa-mode"]').forEach((r) =>
      r.addEventListener('change', () => {
        const mode = /** @type {HTMLInputElement} */ (r).value;
        if (!hasUse(view)) q('.aa-who').hidden = mode !== 'public';
        outside(mode);
      })
    );
    q('[data-aa-team-open]')?.addEventListener('click', () => {
      q('.aa-team-row').hidden = true;
      q('.aa-who[data-aa-kind="team"]').hidden = false;
      q('.aa-who[data-aa-kind="team"] input:checked')?.focus();
    });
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
      /** @type {any} */
      const body = { mode, who: readWho() };
      if (readTeam) body.look_after = readTeam();
      if (hasUse(view)) body.sign_in_only = Boolean(q('#aa-only')?.checked);
      if (readHeaders) body.headers = body.sign_in_only && readHeaders();
      q('#aa-save').disabled = true;
      q('#aa-msg').textContent = t('appaccess.saving', 'Saving…');
      try {
        const saved = await api.put(accessUrl(view.name), body);
        const named = readAddress(form, addr);
        if (named) {
          try {
            addr = await api.put(addressUrl(view.name), named);
          } catch (err) {
            draw(saved);
            const e3 = /** @type {any} */ (err);
            q('#aa-msg').textContent =
              addressError(e3?.error) || serverSaid(e3?.body, e3 instanceof Error ? e3.message : String(e3));
            return;
          }
        }
        draw(saved);
        if (saved.pocket_id_pending) showToast(problemText({ code: 'pocket_id_pending' }), 'warn');
        else showToast(t('appaccess.saved', 'Saved'), 'success');
      } catch (err) {
        const e2 = /** @type {any} */ (err);
        q('#aa-save').disabled = false;
        q('#aa-msg').textContent =
          e2?.error === 'cancelled' ? '' : serverSaid(e2?.body, e2 instanceof Error ? e2.message : String(e2));
      }
    };
    q(hasUse(view) ? 'input[name="aa-who"]:checked' : `input[name="aa-mode"][value="${view.mode}"]`)?.focus();
    if (mayName()) {
      // Sign in with Kiboto (sso-3): its own section, with its own words, for administrators
      const box = document.createElement('div');
      box.className = 'aa-sso';
      box.hidden = true;
      q('#aa-msg').before(box);
      import('./sso-app-switch.js').then((m) => m.mountAppSwitch(box, view.name)).catch(() => {});
    }
  };

  try {
    const [view, named] = await Promise.all([
      api.get(accessUrl(appName)),
      mayName() ? api.get(addressUrl(appName)).catch(() => null) : null,
    ]);
    addr = named;
    draw(view);
  } catch (err) {
    const e2 = /** @type {any} */ (err);
    const why = serverSaid(e2?.body, e2 instanceof Error ? e2.message : String(e2));
    form.innerHTML = html`<p class="aa-msg" role="alert">${why}</p>
      <div class="aa-actions kb-sheet-acts">
        <button type="button" class="btn-pill-toggle" id="aa-close">${t('common.close', 'Close')}</button>
      </div>`;
    form.querySelector('#aa-close')?.addEventListener('click', shut);
  }
  return dlg;
}

if (typeof window !== 'undefined') {
  /** @type {any} */ (window).openAppAccess = openAppAccess;
}
