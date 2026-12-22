/**
 * This NAS's own remote access server (Headscale, batch H2): its card on Away from home and its
 * setup window. The window walks through Name (Dynamic DNS), Start (its own certificate, then its
 * container), Router (forward TCP 443 and UDP 3478; what this NAS checks by itself; the phone
 * test) and This NAS (it joins the server's network: headscale-join.js, H3). Nothing reaches the
 * internet until the person allows the two ports in Kiboto's firewall and forwards them on the
 * router. The server step also shows its copy in the settings backup and the pinned update
 * (headscale-keep.js, H5). Once this NAS is on the server's network the card shows its names and
 * the home network and home internet switches for administrators (headscale-offer.js, H6).
 * Administrators who may change settings only. Its words are a part of their own (locale-parts.mjs
 * "hsetup").
 */
import { api } from '../api.js';
import { formatTime } from '../format.js';
import { html, raw } from '../html.js';
import { loadTexts, t } from '../i18n.js';
import { showToast } from '../toast.js';
import { bindJoin, joinHtml, joinStepName } from './headscale-join.js';
import { cardNote, keepHtml, runUpdate } from './headscale-keep.js';
import { drawOffer } from './headscale-offer.js';
import '../styles/headscale-lazy.css'; // the setup window, its phone sheet, and the rows on Away from home

await loadTexts('hsetup');

const DLG_ID = 'hs-setup-dialog';
const CARD_ID = 'hs-card';
const POLL_MS = 4000;
const CHECKS_TIMEOUT_MS = 60000; // the router read, the loopback and Tailscale's report take seconds
const STEPS = ['name', 'start', 'router', 'join'];
const TAG = { ok: 'ok', warn: 'warn', fail: 'crit', skip: 'plain' };

/** Whether this account may set the server up (the server's rule for system:config). */
export function mayChange(user = /** @type {any} */ (globalThis).kibotoUser) {
  const scopes = (user && user.scopes) || [];
  return !user || ['*', 'system:*', 'system:config'].some((s) => scopes.includes(s));
}

/** The phone test's address as a QR code (SVG drawn by the qrcode library from our own text). */
export async function qrSvg(text) {
  try {
    const { default: QRCode } = await import('qrcode');
    return raw(await QRCode.toString(text, { type: 'svg', margin: 1, width: 148 }));
  } catch {
    return '';
  }
}

/** The server's state in a few words. */
export function stateWords(s) {
  const words = {
    off: t('hsup.st_off', 'Off'),
    missing: t('hsup.st_missing', 'On, but its container is missing: start it again'),
    stopped: t('hsup.st_stopped', 'On, but stopped: start it again'),
    starting: t('hsup.st_starting', 'Starting…'),
    running: t('hsup.st_running', 'Running at {name}', { name: s?.hostname || '' }),
  };
  return words[s?.state] || words.off;
}

/** A verdict's label (never colour alone). */
export function verdictWords(v) {
  return (
    {
      ok: t('hsup.v_ok', 'Works'),
      warn: t('hsup.v_warn', 'Look at this'),
      fail: t('hsup.v_fail', 'Fix this'),
      skip: t('hsup.v_skip', 'Not checked'),
    }[v] || v
  );
}

/** The sentence for one check from GET /api/network/headscale/checks. */
export function checkWords(row, name = '') {
  const key = `${row.id}:${row.verdict}:${row.why || ''}`;
  const held = (row.held || []).map((h) => `${h.protocol.toUpperCase()} ${h.port} (${h.name || '?'})`).join(', ');
  const v6 = row.ipv6
    ? ' ' +
      t('hsup.c_ipv6', 'This NAS has its own IPv6 address ({ip}): phones with IPv6 can still reach it.', {
        ip: row.ipv6,
      })
    : '';
  const words = {
    'server:ok:': t('hsup.c_server_ok', 'The server answers on this NAS with a certificate phones trust.'),
    'server:fail:off': t('hsup.c_server_off', 'The server is not running. Start it in the step before.'),
    'server:fail:no_answer': t('hsup.c_server_none', 'The server does not answer on this NAS yet.'),
    'server:fail:status': t('hsup.c_server_status', 'Something answers on port 443, but not as the server does.'),
    'server:warn:staging': t('hsup.c_server_staging', 'The server has a test certificate: phones won’t trust it.'),
    'server:warn:untrusted': t(
      'hsup.c_server_untrusted',
      'Port 443 answers with a certificate phones won’t trust: another program may hold it.'
    ),
    'stun:ok:': t('hsup.c_stun_ok', 'The relay answers on UDP 3478.'),
    'stun:fail:no_answer': t('hsup.c_stun_none', 'The relay does not answer on UDP 3478.'),
    'firewall:ok:': t('hsup.c_fw_ok', 'Kiboto’s firewall lets the internet reach ports 443 and 3478.'),
    'firewall:ok:off': t('hsup.c_fw_off', 'Kiboto’s firewall is off, so it blocks nothing.'),
    'firewall:fail:not_allowed': t(
      'hsup.c_fw_closed',
      'Kiboto’s firewall doesn’t let the internet reach ports 443 and 3478 yet. Use “Allow from the internet”.'
    ),
    'firewall:skip:not_managed': t(
      'hsup.c_fw_other',
      'This NAS’s firewall isn’t Kiboto’s: allow TCP 443 and UDP 3478 there.'
    ),
    'ports:ok:': t('hsup.c_ports_ok', 'No other program holds port 443 or 3478.'),
    'ports:fail:held': t('hsup.c_ports_held', 'Another program holds {ports}. Free it, then check again.', {
      ports: held,
    }),
    'address:ok:': t('hsup.c_addr_ok', 'Your router has this home’s internet address ({ip}): forwarding can work.', {
      ip: row.public_ip,
    }),
    'address:warn:no_upnp': t(
      'hsup.c_addr_no_upnp',
      'Your router didn’t say its internet address (UPnP is off), so Kiboto can’t tell whether there is a second router.'
    ),
    'address:warn:no_wan': t('hsup.c_addr_no_wan', 'Your router ({router}) didn’t say its internet address.', {
      router: row.router || '?',
    }),
    'address:fail:cgnat': t(
      'hsup.c_addr_cgnat',
      'Your internet provider shares one internet address among many homes (CGNAT). Forwarding ports can’t work over IPv4.'
    ),
    'address:fail:double_nat': t(
      'hsup.c_addr_double',
      'Your router’s internet address ({wan}) isn’t this home’s ({ip}): there is a second router, or your provider shares the address. Forwarding on this router alone can’t work over IPv4.',
      { wan: row.wan_ip, ip: row.public_ip }
    ),
    'address:skip:unknown': t(
      'hsup.c_addr_unknown',
      'This home’s internet address isn’t known yet: Dynamic DNS hasn’t updated.'
    ),
    'netcheck:ok:': t('hsup.c_nc_ok', 'Tailscale’s network check: UDP gets out and direct connections can work.'),
    'netcheck:warn:no_udp': t(
      'hsup.c_nc_no_udp',
      'Tailscale’s network check: UDP doesn’t get out of this network, so more traffic goes through relays.'
    ),
    'netcheck:warn:hard_nat': t(
      'hsup.c_nc_hard',
      'Tailscale’s network check: your router is a “hard” NAT, so relays carry more of the traffic.'
    ),
    'netcheck:skip:no_tailscale': t('hsup.c_nc_skip', 'Tailscale’s network check: Tailscale isn’t on this NAS.'),
    'hairpin:ok:': t('hsup.c_loop_ok', 'This NAS reaches itself at the home’s internet address (NAT loopback works).'),
    'hairpin:warn:no_loopback': t(
      'hsup.c_loop_no',
      'This NAS can’t reach itself at the home’s internet address: either the router doesn’t forward port 443 yet, or it has no NAT loopback. Then phones at home need a local DNS entry for {name} that points at this NAS. The phone test tells which.',
      { name }
    ),
    'hairpin_stun:ok:': t('hsup.c_loop_stun_ok', 'The relay answers at the home’s internet address too.'),
    'hairpin_stun:warn:no_loopback': t(
      'hsup.c_loop_stun_no',
      'The relay doesn’t answer at the home’s internet address on UDP 3478.'
    ),
  };
  const said = words[key];
  if (said) return row.id === 'address' ? said + v6 : said;
  return t('hsup.c_skipped', 'Not checked this time.');
}

/** The checks' overall word. */
export function overallWords(verdict) {
  return (
    {
      ready: t('hsup.o_ready', 'Ready for the phone test.'),
      fix: t('hsup.o_fix', 'Fix what is marked, then check again.'),
      cgnat: t(
        'hsup.o_cgnat',
        'Forwarding ports can’t work on this internet connection over IPv4. Ask your provider for a public IPv4 address, or use IPv6.'
      ),
    }[verdict] || ''
  );
}

/** The phone test's result in words. */
export function phoneWords(result) {
  if (!result) return t('hsup.p_none', 'No phone test yet.');
  const when = formatTime(new Date(result.at * 1000));
  if (result.https && result.stun)
    return t('hsup.p_both', 'Phone test at {time}: the server and the relay answered over mobile data.', {
      time: when,
    });
  if (result.https)
    return t(
      'hsup.p_https',
      'Phone test at {time}: the server answered, the relay didn’t (forward UDP 3478 too; without it phones still connect, more slowly).',
      { time: when }
    );
  return t(
    'hsup.p_none_ok',
    'Phone test at {time}: the server didn’t answer over mobile data. Check the forwarding of TCP 443.',
    {
      time: when,
    }
  );
}

/** The phone test's colour (lookfix-8, the AwayOwnServerRouter board): both answered, the relay didn't, or nothing. */
export function phoneTone(result) {
  if (!result) return 'plain';
  if (result.https && result.stun) return 'ok';
  return result.https ? 'warn' : 'crit';
}

/** The phone test's line: a mark before what is not right, so it never rests on colour alone. */
export function phoneLine(result) {
  const tone = phoneTone(result);
  return html`${tone === 'warn' || tone === 'crit' ? html`<span aria-hidden="true">⚠</span> ` : ''}${phoneWords(result)}`;
}

/** The page the phone opens: this address, so the phone must be at home. */
export function phoneUrl(loc = window.location) {
  return `${loc.origin}/port-test/`;
}

function stepNav(step) {
  const names = [
    t('hsup.s_name', 'Your address'),
    t('hsup.s_start', 'The server'),
    t('hsup.s_router', 'Your router'),
    joinStepName(),
  ];
  return html`<ol class="kb-zvpn-steps" aria-label="${t('hsup.steps', 'Steps')}" data-i18n-aria-label="hsup.steps">
    ${names.map((n, i) => html`<li aria-current="${i === step ? 'step' : 'false'}">${i === step ? html`<strong>${n}</strong>` : n}</li>`)}
  </ol>`;
}

export function nameStep(ddns) {
  const name = ddns && ddns.token_set ? ddns.hostname : '';
  if (!name)
    return html`<p class="dr-intro">
      ${t(
        'hsup.name_missing',
        'Set up Dynamic DNS first (DuckDNS or Cloudflare), on this page under Dynamic DNS. Phones reach the server at that name, on port 443.'
      )}
    </p>`;
  return html`<p class="dr-intro">
    ${t('hsup.name_ok', 'Phones will reach the server at https://{name}, on port 443.', { name })}
  </p>`;
}

export function startStep(s) {
  const running = s.state === 'running' || s.state === 'starting';
  const cert = s.cert || {};
  return html`<p class="dr-intro">
      ${t(
        'hsup.start_intro',
        'Kiboto gets a certificate for the name from Let’s Encrypt (no port has to be open for it), then starts the server in a container of its own. Nothing is opened to the internet yet.'
      )}
    </p>
    <p class="drive-guide-who"><span class="kb-tag kb-tag--${running ? 'ok' : 'plain'}">${stateWords(s)}</span></p>
    ${cert.days_left ? html`<p class="drive-guide-who">${t('hsup.cert_days', 'Days left on the certificate: {days}', { days: cert.days_left })}</p>` : ''}
    ${s.last_error ? html`<p class="fw-error" role="alert">${s.last_error}</p>` : ''}
    ${keepHtml(s)}
    ${
      running
        ? html`<div class="kb-row remote-actions">
          <button type="button" class="btn-pill-toggle is-small" data-hs="off">${t('hsup.turn_off', 'Turn off')}</button>
        </div>`
        : html`<label class="cv-row-xs-strong"
            ><input type="checkbox" data-hs-terms />
            ${t('hsup.terms', 'I accept Let’s Encrypt’s Subscriber Agreement')}
            (<a href="https://letsencrypt.org/repository/" target="_blank" rel="noopener noreferrer">letsencrypt.org</a>)</label
          >
          <div class="kb-row remote-actions">
            <button type="button" class="btn-pill-toggle is-small is-primary" data-hs="on" disabled title="${t('hsup.terms_first', 'Accept the agreement first')}">
              ${t('hsup.turn_on', 'Start the server')}
            </button>
          </div>`
    }`;
}

function checksHtml(checks) {
  if (!checks) return '';
  const name = checks.hostname || '';
  return html`<ul class="hs-checks" data-hs-checks>
      ${checks.rows.map(
        (r) => html`<li data-hs-check="${r.id}">
          <span class="kb-tag kb-tag--${TAG[r.verdict] || 'plain'}">${verdictWords(r.verdict)}</span>
          <span>${checkWords(r, name)}</span>
        </li>`
      )}
    </ul>
    <p class="hs-overall">${overallWords(checks.verdict)}</p>`;
}

export function routerStep(s, checks, phone, qr = '') {
  const ips = (checks?.lan_ips || []).join(', ') || t('hsup.this_nas', 'this NAS');
  const router = (checks?.rows || []).find((r) => r.id === 'address')?.router;
  return html`<p class="dr-intro">
      ${t('hsup.forward', 'On your router, forward TCP 443 and UDP 3478 to {ip}.', { ip: ips })}
      ${router ? t('hsup.router_is', 'Your router says it is a {router}.', { router }) : ''}
      ${t('hsup.forward_v6', 'If your router also has an IPv6 firewall, allow the same two ports to this NAS.')}
    </p>
    <div class="kb-row remote-actions">
      <button type="button" class="btn-pill-toggle is-small" data-hs="outside" aria-pressed="${s.outside ? 'true' : 'false'}">
        ${s.outside ? t('hsup.outside_stop', 'Stop allowing from the internet') : t('hsup.outside_allow', 'Allow from the internet')}
      </button>
      <button type="button" class="btn-pill-toggle is-small" data-hs="check">${t('hsup.check', 'Check')}</button>
    </div>
    <div class="hs-results" data-hs-results aria-live="polite">${checksHtml(checks)}</div>
    <section class="hs-phone" aria-labelledby="hs-phone-h">
      <h3 class="kb-title" id="hs-phone-h">${t('hsup.phone_title', 'Test from your phone')}</h3>
      <div class="hs-phone-cols">
        <div class="hs-phone-text">
          <ol class="kb-zvpn-steps">
            <li>${t('hsup.phone_1', 'At home on Wi-Fi, scan this code with your phone and sign in if asked.')}</li>
            <li>${t('hsup.phone_2', 'Turn Wi-Fi off on the phone, then tap Run the test.')}</li>
            <li>${t('hsup.phone_3', 'Turn Wi-Fi back on: the result appears here.')}</li>
          </ol>
          <p class="hs-phone-line" data-hs-phone data-tone="${phoneTone(phone?.result)}" aria-live="polite">${phoneLine(phone?.result)}</p>
        </div>
        <div class="remote-qr hs-qr" role="img" aria-label="${t('hsup.phone_qr', 'Code for the phone test')}" data-i18n-aria-label="hsup.phone_qr">${qr}</div>
      </div>
    </section>`;
}

/** Opens the setup window. */
export async function openHeadscaleSetup() {
  document.getElementById(DLG_ID)?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = DLG_ID;
  dlg.className = 'drive-guide drive-guide--wide hs-dialog';
  dlg.setAttribute('aria-labelledby', 'hs-dlg-title');
  /** @type {{ step: number, server: any, ddns: any, checks: any, phone: any, qr: any, timer: any, join: any }} */
  const view = { step: 0, server: null, ddns: null, checks: null, phone: null, qr: '', timer: null, join: null };
  const close = () => {
    clearInterval(view.timer);
    try {
      dlg.close();
    } catch {
      /* already closed */
    }
    dlg.remove();
    loadOwnServerCard();
  };
  const ready = () =>
    view.step === 0
      ? Boolean(view.ddns?.token_set && view.ddns?.hostname)
      : view.step === 1
        ? ['running', 'starting'].includes(view.server?.state)
        : view.step === 2; // the phone test is worth doing, but joining doesn't need it (loopback)
  const draw = () => {
    const body =
      view.step === 0
        ? nameStep(view.ddns)
        : view.step === 1
          ? startStep(view.server || {})
          : view.step === 2
            ? routerStep(view.server || {}, view.checks, view.phone, view.qr)
            : joinHtml(view.join);
    dlg.innerHTML = html`<h2 id="hs-dlg-title" class="drive-guide-title">
        ${t('hsup.title', 'Your own remote access server')} <span class="kb-tag kb-tag--info">${t('hsup.beta', 'Beta')}</span>
      </h2>
      ${stepNav(view.step)}
      <div class="hs-body" data-hs-body>${body}</div>
      <div class="drive-guide-actions">
        ${view.step > 0 ? html`<button type="button" class="btn-pill-toggle" data-hs="back">${t('hsup.back', 'Back')}</button>` : ''}
        ${
          view.step < STEPS.length - 1
            ? html`<button type="button" class="btn-pill-toggle${ready() ? ' is-primary' : ''}" data-hs="next" ${ready() ? '' : 'disabled'} title="${ready() ? '' : t('hsup.next_why', 'Finish this step first')}">${t('hsup.next', 'Next')}</button>`
            : ''
        }
        <button type="button" class="btn-pill-toggle" data-hs="close">${t('hsup.close', 'Close')}</button>
      </div>`;
  };
  const refresh = async () => {
    [view.server, view.ddns] = await Promise.all([
      api.get('/api/network/headscale'),
      api.get('/api/network/ddns').catch(() => null),
    ]);
    if (view.step === 2) view.phone = await api.get('/api/network/headscale/port-test').catch(() => view.phone);
    if (view.step === 3) view.join = await api.get('/api/network/headscale/join').catch(() => view.join);
    draw();
  };
  const actions = {
    back: async () => {
      view.step = Math.max(0, view.step - 1);
      draw();
    },
    next: async () => {
      view.step = Math.min(STEPS.length - 1, view.step + 1);
      if (view.step === 2) {
        view.qr = await qrSvg(phoneUrl());
        view.timer = view.timer || setInterval(() => pollPhone(view, dlg), POLL_MS);
      }
      await refresh();
    },
    close: async () => close(),
    on: async () => {
      const { withElevationPassword } = await import('./elevation-password.js');
      // Kiboto OS: its container gets the host's network only with an admin's password
      view.server = await withElevationPassword((extra) =>
        api.post('/api/network/headscale/on', { accept_terms: true, ...extra })
      );
      draw();
    },
    off: async () => {
      view.server = await api.post('/api/network/headscale/off', {});
      draw();
    },
    update: async () => {
      try {
        view.server = await runUpdate();
      } finally {
        await refresh(); // a failed update went back: its line says why
      }
    },
    outside: async () => {
      const said = await api.post('/api/network/headscale/outside', { allow: !view.server?.outside });
      view.server = { ...view.server, outside: said.outside };
      draw();
    },
    check: async () => {
      const box = dlg.querySelector('[data-hs-results]');
      if (box) box.textContent = t('hsup.checking', 'Checking… (this takes a few seconds)');
      view.checks = await api.get('/api/network/headscale/checks', { timeout: CHECKS_TIMEOUT_MS });
      draw();
    },
  };
  dlg.addEventListener('change', (e) => {
    const box = /** @type {HTMLInputElement} */ (e.target);
    if (!box.matches?.('[data-hs-terms]')) return;
    const on = /** @type {HTMLButtonElement | null} */ (dlg.querySelector('[data-hs="on"]'));
    if (!on) return;
    on.disabled = !box.checked;
    on.title = box.checked ? '' : t('hsup.terms_first', 'Accept the agreement first');
  });
  dlg.addEventListener('click', async (e) => {
    const b = e.target instanceof Element ? e.target.closest('[data-hs]') : null;
    const run = b && actions[/** @type {HTMLElement} */ (b).dataset.hs || ''];
    if (!run || b.hasAttribute('disabled')) return;
    b.setAttribute('disabled', '');
    try {
      await run();
    } catch (err) {
      b.removeAttribute('disabled');
      if (/** @type {any} */ (err)?.error === 'cancelled') return;
      showToast(/** @type {Error} */ (err).message || String(err), 'error');
    }
  });
  bindJoin(dlg, async (st) => {
    view.join = st;
    draw();
  });
  dlg.addEventListener('close', () => clearInterval(view.timer));
  document.body.append(dlg);
  draw();
  if (typeof dlg.showModal === 'function') dlg.showModal();
  await refresh().catch((err) => showToast(err.message || String(err), 'error'));
  return dlg;
}

/** One look for the phone test's result while the Router step is open. */
export async function pollPhone(view, dlg) {
  if (!dlg.isConnected || view.step !== 2) return;
  const phone = await api.get('/api/network/headscale/port-test').catch(() => null);
  if (!phone || JSON.stringify(phone.result) === JSON.stringify(view.phone?.result)) return;
  view.phone = phone;
  const line = /** @type {HTMLElement | null} */ (dlg.querySelector('[data-hs-phone]'));
  if (line) {
    line.dataset.tone = phoneTone(phone.result);
    line.innerHTML = String(phoneLine(phone.result));
  }
}

/** The card's line for the server's state. */
export function cardHtml(s) {
  const off = !s || s.state === 'off';
  return html`<div class="nsv-row-3">
      <div class="nsv-row-4">
        <span class="nsv-fs18" aria-hidden="true">📡</span>
        <div>
          <div class="nsv-fs13-bold-strong">
            ${t('hsup.title', 'Your own remote access server')}
            <span class="kb-tag kb-tag--info">${t('hsup.beta', 'Beta')}</span>
          </div>
          <div class="nsv-xs-muted" data-tone="${cardTone(s)}">
            ${
              off
                ? t(
                    'hsup.card_off',
                    'Off. Phones and laptops can sign in to this NAS’s own private network instead of Tailscale’s. It needs a Dynamic DNS name and two ports on your router.'
                  )
                : stateWords(s)
            }
          </div>
        </div>
      </div>
      <button type="button" class="btn-pill-toggle is-small" data-hs-open>
        ${off ? t('hsup.set_up', 'Set up…') : t('hsup.open', 'Open setup')}
      </button>
    </div>
    ${cardNote(s) ? html`<p class="nsv-xs-muted-2" data-hsk-card>${cardNote(s)}</p>` : ''}
    <div data-hso-mount></div>`;
}

/** The card's status dot (lookfix-8, the SettingsAway board). */
export function cardTone(s) {
  const state = s?.state || 'off';
  if (state === 'running') return 'on';
  return state === 'off' ? 'off' : 'warn';
}

/** The card in Away from home, for someone who may change settings. */
export async function loadOwnServerCard(doc = document) {
  const grid = doc.getElementById('away-cards-grid');
  if (!grid || !mayChange()) return null;
  let card = doc.getElementById(CARD_ID);
  if (!card) {
    card = doc.createElement('div');
    card.className = 'nsv-col-box';
    card.id = CARD_ID;
    card.addEventListener('click', (e) => {
      if (e.target instanceof Element && e.target.closest('[data-hs-open]')) openHeadscaleSetup();
    });
    grid.append(card);
  }
  const s = await api.get('/api/network/headscale').catch(() => null);
  card.innerHTML = cardHtml(s);
  const mount = /** @type {HTMLElement | null} */ (card.querySelector('[data-hso-mount]'));
  if (mount && s?.state === 'running') await drawOffer(mount); // names and the two switches (H6)
  return card;
}
