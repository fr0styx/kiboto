/**
 * New machine › Router and firewall (vmnet-2): OPNsense from the catalog, or pfSense from a disc the
 * person brings (Netgate's installer needs an account, so Kiboto downloads none). It gets two
 * networks: the home side (LAN) on a bridge, the internet side (WAN) on a bridge or on a network
 * card of its own (PCI passthrough), each with an optional VLAN number. It starts with the NAS before
 * every other machine (the server's router preset), and the page says plainly that the home's
 * internet goes down while the NAS restarts or is off.
 * Its words are a part of their own (locale-parts.mjs "vmrouter"): every router word is written out
 * here and it imports no VM module; the networks come in with their names (`label`).
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';

await loadTexts('vmrouter');

export const PFSENSE_PAGE = 'https://www.pfsense.org/download/';
const CARD = 'card:';

/** The router's name, as the new machine's choice and tile say it. */
export const routerName = () => t('vmrt.name', 'Router and firewall');

/** The choice card's line (create-choices.js). */
export const routerCardText = () =>
  t(
    'vmrt.card_d',
    'OPNsense, or pfSense from a disc you bring: two networks, and it starts before every other machine.'
  );

/** The picker's tile when the catalog has no OPNsense: pfSense from the person's own disc. */
export const routerTile = () => ({
  key: 'router:',
  choice: 'router',
  entry: null,
  name: routerName(),
  version: '',
  note: t('vmrt.note', 'pfSense from a disc you bring · two networks'),
  group: 'network',
});

/** The warning, said wherever the router is chosen. */
export const routerWarnHtml = () =>
  html`<p class="vmx-note is-warn" role="note">${t('vmrt.warn', 'When this Kiboto restarts or is off, your home’s internet goes down.')}</p>`;

/** What it is, for the about box when the catalog has no OPNsense. */
export const routerAbout = () =>
  t(
    'vmrt.about',
    'pfSense CE from a disc you download from Netgate (it asks for a free account). Kiboto gives it two networks and starts it before every other machine.'
  );

/** The review's step for it (plannedSteps). */
export const routerFirstStep = () =>
  t('vmrt.do_first', 'Put it first in the start order, so it starts before every other machine');

/** The review's rows: its LAN and its WAN. */
export const routerReviewRows = (nets, r, cards = []) => [
  [t('vmrt.r_lan', 'Home side (LAN)'), sideWords(nets, r.lan, r.lanVlan)],
  [t('vmrt.r_wan', 'Internet side (WAN)'), sideWords(nets, r.wan, r.wanVlan, cards)],
];

/** The catalog's OPNsense installer, or null (an older catalog has none). */
export const routerEntry = (catalog) =>
  (Array.isArray(catalog) ? catalog : []).find((e) => e && e.id === 'opnsense') || null;

/** The router's answers to start with: OPNsense when the catalog has it, LAN on the home bridge. */
export function routerDefaults(nets, catalog) {
  const bridges = (nets || []).filter((n) => n.id !== 'nat');
  const home = bridges.find((n) => n.kind === 'home') || bridges[0];
  const other = bridges.find((n) => n.id !== home?.id);
  return {
    system: routerEntry(catalog) ? 'opnsense' : 'pfsense',
    lan: home?.id || '',
    lanVlan: '',
    wan: other?.id || '',
    wanVlan: '',
  };
}

const vlanOf = (v) => {
  const raw = String(v ?? '').trim();
  return raw === '' ? null : Number(raw);
};

/** The new machine's adapters: LAN first (vtnet0, OPNsense's LAN), then WAN unless a card is the WAN. */
export function routerAdapters(r) {
  const lan = { bridge: r.lan, vlan: vlanOf(r.lanVlan), model: 'virtio' };
  if (String(r.wan).startsWith(CARD)) return [lan];
  return [lan, { bridge: r.wan, vlan: vlanOf(r.wanVlan), model: 'virtio' }];
}

/** The network card given to it as its WAN, as pci_passthrough, or []. */
export function routerCards(r) {
  return String(r.wan).startsWith(CARD) ? [{ slot: String(r.wan).slice(CARD.length) }] : [];
}

/** What is wrong with the answers, in words, or "". */
export function routerProblem(r, isoPath = '') {
  if (r.system === 'pfsense' && !isoPath)
    return t('vmrt.need_pf', 'Download the pfSense installer and choose it here.');
  if (!r.lan || r.lan === 'nat')
    return t('vmrt.need_lan', 'Choose your home network for the LAN side: a network bridge.');
  if (!r.wan || r.wan === 'nat') return t('vmrt.need_wan', 'Choose the network to your modem for the WAN side.');
  for (const v of [r.lanVlan, r.wanVlan]) {
    const n = vlanOf(v);
    if (n !== null && !(Number.isInteger(n) && n >= 1 && n <= 4094))
      return t('vmrt.bad_vlan', 'A VLAN number is between 1 and 4094.');
  }
  if (r.wan === r.lan && (vlanOf(r.wanVlan) ?? 0) === (vlanOf(r.lanVlan) ?? 0))
    return t(
      'vmrt.same',
      'WAN and LAN need different networks: choose another bridge, or give one side a VLAN number.'
    );
  return '';
}

/** The network cards that can be given to a machine (the PCI page's usable network devices). */
export async function loadNetCards() {
  const page = await api.get('/api/vms/devices/pci').catch(() => null);
  const out = [];
  for (const g of page?.groups || [])
    for (const d of g.devices || [])
      if (d.kind === 'network' && !d.why && !d.used_by)
        out.push({ slot: d.slot, name: [d.vendor, d.name].filter(Boolean).join(' ') || d.slot });
  return out;
}

function netOptions(nets, selected, cards = []) {
  const bridges = (nets || []).filter((n) => n.id !== 'nat');
  return html`<option value="" ${selected ? '' : 'selected'}>${t('vmrt.choose', 'Choose…')}</option>
    ${bridges.map((n) => html`<option value="${n.id}" ${n.id === selected ? 'selected' : ''}>${n.label || n.id}</option>`)}
    ${cards.map(
      (c) =>
        html`<option value="${CARD}${c.slot}" ${`${CARD}${c.slot}` === selected ? 'selected' : ''}>${t('vmrt.wan_card', 'A network card of its own: {name}', { name: c.name })}</option>`
    )}`;
}

function vlanInput(id, value) {
  return html`<label class="vmnic-field" for="${id}"><span>${t('vmrt.vlan', 'VLAN number (optional)')}</span>
    <input id="${id}" class="vmx-input is-num" type="number" min="1" max="4094" inputmode="numeric" value="${value ?? ''}" /></label>`;
}

/**
 * The router's details step.
 * @param {any} s the wizard's state
 * @param {any[]} nets the networks (networkChoices)
 * @param {(isos: any[], selected: string, none: string) => any} isoOptions the wizard's disc options
 */
export function routerDetailsHtml(s, nets, isoOptions) {
  const r = s.router;
  const entry = routerEntry(s.data.catalog);
  const cards = s.data.netCards || [];
  const card = String(r.wan).startsWith(CARD);
  const isos = (s.data.isos || []).filter((i) => !/virtio/i.test(i.name));
  return html`${routerWarnHtml()}
    <fieldset class="vmx-choices"><legend>${t('vmrt.system', 'Which system')}</legend>
      <label class="vmx-radio"><input type="radio" name="vmrt-sys" value="opnsense" ${r.system === 'opnsense' ? 'checked' : ''} ${entry ? '' : 'disabled'} />
        <span>${t('vmrt.opn', 'OPNsense: Kiboto downloads and checks it')}${
          entry
            ? html`<small class="vmx-hint">${entry.downloaded ? t('vmrt.opn_have', '{name} is on this Kiboto already.', { name: entry.name }) : t('vmrt.opn_dl', '{name} is downloaded first ({size}).', { name: entry.name, size: entry.size_formatted || '' })}</small>`
            : html`<small class="vmx-hint">${t('vmrt.opn_missing', 'OPNsense is not in this Kiboto’s catalog yet. Update Kiboto, or choose pfSense.')}</small>`
        }</span></label>
      <label class="vmx-radio"><input type="radio" name="vmrt-sys" value="pfsense" ${r.system === 'pfsense' ? 'checked' : ''} />
        <span>${t('vmrt.pf', 'pfSense CE: you download it from Netgate (it asks for a free Netgate account)')}</span></label>
    </fieldset>
    ${
      r.system === 'pfsense'
        ? html`<ol class="vmx-guide">
        <li><span class="vmx-guide-text">${t('vmrt.pf_step', 'Download the pfSense CE installer (ISO) from Netgate’s page.')}</span>
          <a class="btn-pill-toggle is-small" href="${PFSENSE_PAGE}" target="_blank" rel="noopener noreferrer">${t('vmrt.pf_open', 'Open the pfSense download page')}</a></li>
        <li><span class="vmx-guide-text">${t('vmrt.pf_put', 'Put the file in this Kiboto’s installer folder, or upload it in Disc images. Kiboto finds it there by itself.')}</span>
          <button type="button" class="btn-pill-toggle is-small" data-wiz="rescan">${t('vmrt.look', 'Look again')}</button></li>
        <li><label class="vmx-label" for="vmx-wiz-iso">${t('vmrt.pf_pick', 'Choose the pfSense installer:')}</label>
          <select id="vmx-wiz-iso" class="tz-select vmx-select">${isoOptions(isos, s.isoPath, isos.length ? t('vmrt.choose', 'Choose…') : t('vmrt.none_yet', 'Not found yet'))}</select></li>
      </ol>`
        : ''
    }
    <div class="vmrt-side">
      <label class="vmx-label" for="vmrt-lan">${t('vmrt.lan', 'Home side (LAN): your home network')}</label>
      <select id="vmrt-lan" class="tz-select vmx-select">${netOptions(nets, r.lan)}</select>
      ${vlanInput('vmrt-lan-vlan', r.lanVlan)}
    </div>
    <div class="vmrt-side">
      <label class="vmx-label" for="vmrt-wan">${t('vmrt.wan', 'Internet side (WAN): the network to your modem')}</label>
      <select id="vmrt-wan" class="tz-select vmx-select">${netOptions(nets, r.wan, cards)}</select>
      ${card ? '' : vlanInput('vmrt-wan-vlan', r.wanVlan)}
    </div>
    <p class="vmx-hint">${
      card
        ? t(
            'vmrt.order_card',
            'In the router’s console, LAN is the first adapter (vtnet0) and WAN is the network card.'
          )
        : t('vmrt.order', 'In the router’s console, LAN is the first adapter (vtnet0) and WAN the second (vtnet1).')
    }</p>
    <p class="vmx-hint">${t('vmrt.first', 'It starts with this Kiboto, at once and before every other machine.')}</p>`;
}

/** Reads the router's answers back from the details step. */
export function readRouter(root, s) {
  const v = (sel) => /** @type {HTMLInputElement | null} */ (root.querySelector(sel))?.value ?? '';
  const sys = /** @type {HTMLInputElement | null} */ (root.querySelector('input[name="vmrt-sys"]:checked'));
  const r = s.router;
  r.system = sys?.value === 'opnsense' ? 'opnsense' : 'pfsense';
  r.lan = v('#vmrt-lan');
  r.wan = v('#vmrt-wan');
  r.lanVlan = v('#vmrt-lan-vlan');
  r.wanVlan = String(r.wan).startsWith(CARD) ? '' : v('#vmrt-wan-vlan');
  s.entry = r.system === 'opnsense' ? routerEntry(s.data.catalog) : null;
  s.isoPath = r.system === 'pfsense' ? v('#vmx-wiz-iso') : '';
}

/** The words for one side in the review: its network, VLAN or card. */
export function sideWords(nets, id, vlan, cards = []) {
  if (String(id).startsWith(CARD)) {
    const slot = String(id).slice(CARD.length);
    return t('vmrt.wan_card', 'A network card of its own: {name}', {
      name: cards.find((c) => c.slot === slot)?.name || slot,
    });
  }
  const net = (nets || []).find((n) => n.id === id);
  const words = net?.label || id;
  return vlanOf(vlan) ? `${words} · VLAN ${vlanOf(vlan)}` : words;
}
