/**
 * The own remote access server's names and its two switches for administrators (Headscale, batch H6),
 * on its card in Away from home once this NAS is on the server's network: the names devices have
 * there (MagicDNS), the home network (administrators' devices reach the other things at home through
 * this NAS) and the home internet (they may send all their traffic through it). Both are off until an
 * administrator turns one on; adults, kids and guests never get either. Its words are a part of their
 * own (locale-parts.mjs "hsoffer"); it imports no module of the windows that use it.
 */
import { api } from '../api.js';
import { html } from '../html.js';
import { loadTexts, t } from '../i18n.js';

await loadTexts('hsoffer');

const TAG = { on: 'ok', waiting: 'warn', off: 'plain' };

/** A switch's state in a word or two (never colour alone). */
export function stateWords(state) {
  return (
    {
      on: t('hsof.st_on', 'On'),
      waiting: t('hsof.st_waiting', 'Waiting for this NAS and the server'),
      off: t('hsof.st_off', 'Off'),
    }[state] || t('hsof.st_off', 'Off')
  );
}

function namesHtml(st) {
  const names = [st.nas_name, ...(st.names || [])].filter(Boolean);
  if (!names.length) return '';
  return html`<div class="hso-text" data-hso-names>
    <span class="nsv-fs13-bold-strong">${t('hsof.names', 'Names on this network')}</span>
    <span class="nsv-xs-muted-2">${t('hsof.names_help', 'Devices on this network find each other by these names.')}</span>
    <ul class="hso-names">
      ${names.map((n) => html`<li><code>${n}</code></li>`)}
      ${st.more ? html`<li class="nsv-xs-muted">${t('hsof.more', 'More devices: {value}', { value: st.more })}</li>` : ''}
    </ul>
  </div>`;
}

function switchHtml(kind, on, state, title, help, extra, why) {
  const id = `hso-${kind}`;
  return html`<label class="hso-row" data-hso-row="${kind}"${why ? html` title="${why}"` : ''}>
    <span class="hso-text">
      <span class="nsv-fs13-bold-strong" id="${id}-t">${title}</span>
      <span class="nsv-xs-muted-2" id="${id}-d">${help}</span>
      <span class="hso-state"><span class="kb-tag kb-tag--${TAG[state] || 'plain'}">${stateWords(state)}</span>${extra}</span>
    </span>
    <input type="checkbox" role="switch" class="sth-switch" data-hso="${kind}" aria-labelledby="${id}-t" aria-describedby="${id}-d"${
      on ? html` checked` : ''
    }${why ? html` disabled title="${why}"` : ''} />
  </label>`;
}

/** The block under the server's state for GET /api/network/headscale/offer ('' until the NAS is on it). */
export function offerHtml(st) {
  if (!st || st.server !== 'running' || !st.joined) return '';
  const home = st.home || { state: 'off', routes: [] };
  const homeOn = home.state !== 'off';
  const nets = (homeOn ? home.routes : st.offered) || [];
  const noNet = !homeOn && !nets.length ? t('hsof.no_net', 'Kiboto found no home network on this NAS.') : '';
  const netsLine = nets.length
    ? html`<span class="nsv-xs-muted">${t('hsof.nets', 'Networks: {nets}', { nets: nets.join(', ') })}</span>`
    : '';
  const exitState = (st.exit_node || {}).state || 'off';
  return html`<div class="hso" data-hso-block>
    ${namesHtml(st)}
    ${switchHtml(
      'home',
      homeOn,
      home.state,
      t('hsof.home', 'Your home network, for administrators'),
      t(
        'hsof.home_help',
        'Away from home, administrators’ phones and laptops reach the other things at home through this NAS: the printer, the router’s page. Adults, kids and guests can’t.'
      ),
      netsLine,
      noNet
    )}
    ${switchHtml(
      'exit',
      exitState !== 'off',
      exitState,
      t('hsof.exit', 'Your home internet, for administrators'),
      t(
        'hsof.exit_help',
        'Administrators’ phones and laptops can send all their internet traffic through this NAS, for example on hotel Wi-Fi. Nobody else can.'
      ),
      '',
      ''
    )}
    <p class="fw-error" role="alert" data-hso-error hidden></p>
  </div>`;
}

/** The block's answer, or null when the server can't say (the card then shows no block). */
export async function loadOffer() {
  return api.get('/api/network/headscale/offer').catch(() => null);
}

/** One switch turned: the server's answer redraws the block; a refusal says why under it. */
export async function changeOffer(box, mount) {
  const kind = box.dataset.hso;
  const body = kind === 'home' ? { home_network: box.checked } : { exit_node: box.checked };
  box.disabled = true;
  try {
    const st = await api.post('/api/network/headscale/offer', body, { timeout: 60000 });
    mount.innerHTML = offerHtml(st);
    return st;
  } catch (err) {
    box.checked = !box.checked;
    box.disabled = false;
    const line = /** @type {HTMLElement | null} */ (mount.querySelector('[data-hso-error]'));
    if (line) {
      line.textContent = /** @type {Error} */ (err).message || String(err);
      line.hidden = false;
    }
    return null;
  }
}

/** Draws the block into the card's mount and wires its two switches once. */
export async function drawOffer(mount) {
  const st = await loadOffer();
  mount.innerHTML = offerHtml(st);
  if (!mount.dataset.hsoBound) {
    mount.dataset.hsoBound = '1';
    mount.addEventListener('change', (e) => {
      const box = e.target instanceof HTMLInputElement && e.target.matches('[data-hso]') ? e.target : null;
      if (box) changeOffer(box, mount);
    });
  }
  return st;
}
