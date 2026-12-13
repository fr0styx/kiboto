/**
 * An app's page in App Center (appui-a): big logo, name, one line about it and one main button;
 * what the app can reach on this machine in plain sentences, read from the catalog entry (its
 * folders, devices, network and the powers the server lists in `trust`); where it comes from; the
 * version; and the Docker details folded under "For experts". Ordinary media folders are said to be
 * normal: they are what a media app is for.
 */
import { html } from '../html.js';
import { t } from '../i18n.js';
import { appLogoHtml, cardActionHtml, categoryLabel, categoryOf, isChecked } from './catalog-view.js';
import { asksHtml } from './apps-requests.js';

/** @typedef {{ text: string, tone: 'ok' | 'note' | 'care' }} ReachLine */

/** [host side, container side] of each folder an entry (or one of its parts) asks for. */
export function foldersOf(entry) {
  const vols = entry && entry.volumes;
  const out = [];
  if (vols && typeof vols === 'object' && !Array.isArray(vols)) {
    for (const [host, inside] of Object.entries(vols)) out.push([String(host), String(inside)]);
  } else if (Array.isArray(vols)) {
    for (const v of vols) {
      if (typeof v === 'string') {
        const [host, inside = host] = v.split(':');
        out.push([host, inside]);
      } else if (v && typeof v === 'object') {
        out.push([String(v.bind || v.source || ''), String(v.container || v.target || '')]);
      }
    }
  }
  for (const svc of Object.values((entry && entry.stack_services) || {}))
    if (svc && typeof svc === 'object') out.push(...foldersOf({ volumes: svc.volumes }));
  return out;
}

/** The host side of every device an entry (or one of its parts) asks for. */
export function devicesOf(entry) {
  const list = [...((entry && entry.devices) || [])];
  for (const svc of Object.values((entry && entry.stack_services) || {}))
    if (svc && typeof svc === 'object') list.push(...(svc.devices || []));
  return list.map((d) => String(typeof d === 'string' ? d : d?.path || d?.host || '').split(':')[0]).filter(Boolean);
}

/** One device in words. */
function deviceText(path) {
  if (path.startsWith('/dev/dri')) return t('aps.r_gpu', 'Uses the graphics chip to play or convert videos faster.');
  if (/^\/dev\/(ttyUSB|ttyACM|serial)/.test(path))
    return t('aps.r_serial', 'Uses a USB stick plugged into this machine, such as a Zigbee or Z-Wave radio.');
  if (path.startsWith('/dev/bus/usb')) return t('aps.r_usb', 'Uses USB devices plugged into this machine.');
  if (path === '/dev/net/tun') return t('aps.r_tun', 'Makes its own network tunnel, as a VPN does.');
  return t('aps.r_device', 'Uses a device of this machine ({path}).', { path });
}

const PRIVILEGE_LINES = {
  docker_socket: ['aps.r_docker', 'Can control every app on this machine: it gets the Docker socket.'],
  privileged: ['aps.r_privileged', 'Has full control of this machine.'],
  net_admin: ['aps.r_net_admin', "Can change this machine's network settings."],
};

/**
 * What the app can reach, as sentences: its folders, devices, network, the internet and the powers
 * over the machine the server lists; and, when it asks for none of those, that it sees nothing else.
 * @returns {ReachLine[]}
 */
export function reachLines(app) {
  /** @type {ReachLine[]} */
  const lines = [];
  const privs = new Set(((app && app.trust && app.trust.privileges) || []).map((p) => p && p.key));
  const shared = (app && app.share_folders) || {};
  const folders = foldersOf(app).filter(([host]) => host && !host.includes('docker.sock'));
  const outside = folders.filter(([host]) => host.startsWith('/'));
  const media = app && app.media_library;
  for (const [vol, label] of Object.entries(shared)) {
    const inside = folders.find(([host]) => host === vol)?.[1];
    lines.push({
      tone: 'note',
      text:
        media && inside === media
          ? t(
              'aps.r_media',
              'Reads the shared folder you choose for its {label} when you install it, and can’t change what is in it. That is normal for a media app.',
              { label }
            )
          : t(
              'aps.r_share',
              'Can keep its {label} in a shared folder you choose when you install it. That is normal for this kind of app.',
              { label }
            ),
    });
  }
  if (folders.some(([host]) => !host.startsWith('/') && !(host in shared)))
    lines.push({ tone: 'note', text: t('aps.r_own', 'Keeps its settings and data in a folder of its own.') });
  for (const [host] of outside)
    lines.push({ tone: 'care', text: t('aps.r_path', 'Reads and writes {path} on this machine.', { path: host }) });
  if (privs.has('host_paths') && !outside.length)
    lines.push({ tone: 'care', text: t('aps.r_paths', 'Reads or writes folders of this machine outside its own.') });
  for (const path of new Set(devicesOf(app))) lines.push({ tone: 'note', text: deviceText(path) });
  if (app && (app.host_network || privs.has('host_network')))
    lines.push({
      tone: 'care',
      text: t('aps.r_host_net', "Uses this machine's network directly, so TVs and other devices at home can find it."),
    });
  else if (app && app.no_port)
    lines.push({
      tone: 'note',
      text: t('aps.r_no_port', 'Has no web page and opens no port: it connects out by itself.'),
    });
  else if (app && app.default_port)
    lines.push({
      tone: 'note',
      text: t('aps.r_port', 'Opens on port {port} on your home network.', { port: String(app.default_port) }),
    });
  lines.push({ tone: 'note', text: t('aps.r_internet', 'Can reach the internet, as every app can.') });
  for (const [key, [k, english]] of Object.entries(PRIVILEGE_LINES))
    if (privs.has(key)) lines.push({ tone: 'care', text: t(k, english) });
  if (!outside.length && !privs.has('docker_socket') && !privs.has('privileged') && !privs.has('host_paths'))
    lines.push({
      tone: 'ok',
      text: t('aps.r_nothing_else', 'Can’t see your other folders, other apps or Kiboto itself.'),
    });
  return lines;
}

/** The version the catalog installs, in words ("10.11.2"; "the newest" for a moving tag). */
export function versionOf(app) {
  const tag = String((app && app.trust && app.trust.catalog_version) || '').split('@')[0];
  return !tag || tag === 'latest' ? t('aps.version_newest', 'The newest') : tag;
}

/** Where the app's image is published, as a link a person can follow ({url, label}), or null. */
export function imagePage(image) {
  const ref = String(image || '')
    .replace(/@sha256:[a-f0-9]+$/, '')
    .replace(/:[^/:]+$/, '');
  const parts = ref.split('/');
  if (!ref) return null;
  if (parts[0] === 'ghcr.io' && parts.length >= 3)
    return { url: `https://github.com/${parts[1]}/${parts[2]}`, label: t('aps.link_source', 'Source code') };
  if (parts[0] === 'lscr.io' && parts[1] === 'linuxserver' && parts[2])
    return { url: `https://docs.linuxserver.io/images/docker-${parts[2]}`, label: t('aps.link_guide', 'Image guide') };
  if (parts[0] === 'quay.io' && parts.length >= 3)
    return { url: `https://quay.io/repository/${parts.slice(1).join('/')}`, label: t('aps.link_image', 'Image page') };
  const hub = parts[0] === 'docker.io' ? parts.slice(1) : /[.:]/.test(parts[0]) ? null : parts;
  if (!hub) return null;
  const path = hub[0] === 'library' ? hub.slice(1) : hub;
  return {
    url: path.length > 1 ? `https://hub.docker.com/r/${path.join('/')}` : `https://hub.docker.com/_/${path[0]}`,
    label: t('aps.link_image', 'Image page'),
  };
}

/** The links of "Where it comes from": the image's page and the catalog's own source link. */
function linksOf(app) {
  const links = [];
  const page = imagePage(app && app.image);
  if (page) links.push(page);
  if (/^https:\/\//i.test((app && app.repository) || ''))
    links.push({ url: app.repository, label: t('aps.link_template', 'Its template') });
  return links;
}

/** The Docker details: image, ports, folders, devices and the parts of a stack. */
function expertsHtml(app) {
  const ports = [app.default_port ? String(app.default_port) : '', ...(app.ports || []).map(String)].filter(Boolean);
  const parts = Object.keys(app.stack_services || {});
  const rows = [
    [t('aps.x_image', 'Image'), app.image],
    [t('aps.x_ports', 'Network ports'), ports.join(', ')],
    [
      t('aps.x_folders', 'Folders'),
      foldersOf(app)
        .map(([host, inside]) => `${host} → ${inside}`)
        .join('\n'),
    ],
    [t('aps.x_devices', 'Devices'), devicesOf(app).join(', ')],
    [t('aps.x_parts', 'Parts'), parts.join(', ')],
  ].filter(([, v]) => v);
  return html`<details class="aps-experts">
    <summary>${t('aps.experts', 'For experts')}<span class="aps-experts-hint">${t('aps.experts_hint', 'image, ports and folders')}</span></summary>
    <dl class="aps-facts">${rows.map(([k, v]) => html`<dt>${k}</dt><dd><code>${v}</code></dd>`)}</dl>
  </details>`;
}

/** What a signature check of the exact image found, when it found something worth saying (P2-4):
 *  signed by its maker, or a signature that does not match; '' before a check or without one. */
export function signatureFact(app) {
  const trust = (app && app.trust) || {};
  if (trust.signed === true) return t('apv.trust_signed', 'Signed image');
  if (trust.signature === 'mismatch') return t('apv.sig_mismatch_badge', 'Signature does not match');
  return '';
}

/** What an app's page says under its name: the category and whether Kiboto checked it. */
function metaText(app) {
  const checked = isChecked(app);
  const source =
    checked === true
      ? t('aps.checked', 'Checked by Kiboto')
      : checked === false
        ? t('aps.not_checked_long', 'Not checked: made by other people')
        : '';
  return [categoryLabel(categoryOf(app)), source].filter(Boolean).join(' · ');
}

/**
 * The page of one app.
 * @param {any} app the catalog entry
 * @param {{ action?: string, openUrl?: string, pct?: number, canManage?: boolean, installed?: boolean, backLabel?: string, asks?: Array<any> }} state
 */
export function appPageHtml(app, state = {}) {
  const parts = Object.keys(app.stack_services || {});
  const removable = state.canManage && (app.source_id === 'sideload' || app.source_id === 'community');
  const links = linksOf(app);
  return html`<div class="aps-page" data-app-id="${app.id}">
    <button type="button" class="aps-back"><span aria-hidden="true">‹</span> ${state.backLabel || t('aps.back', 'Back')}</button>
    <header class="aps-hero">
      <span class="aps-hero-logo aps-tile" data-cat="${categoryOf(app)}" aria-hidden="true">${appLogoHtml(app)}</span>
      <div class="aps-hero-text">
        <h2 class="aps-hero-name" id="aps-page-title" tabindex="-1">${app.name || app.id}</h2>
        <p class="aps-hero-meta">${metaText(app)}</p>
      </div>
      <div class="aps-hero-act">
        ${cardActionHtml(app, /** @type {any} */ (state))}
        ${
          state.canManage && state.installed
            ? html`<button type="button" class="aps-link-btn aps-again btn-deploy-app" data-appid="${app.id}">${t('aps.install_again', 'Install another copy')}</button>`
            : ''
        }
      </div>
    </header>
    ${
      state.canManage
        ? ''
        : html`<p class="aps-note">${t('aps.ask_admin', 'Only an administrator or an app manager can install apps.')}</p>`
    }
    ${state.canManage && state.asks?.length ? html`<div class="aps-asks">${asksHtml(state.asks)}</div>` : ''}
    <div class="aps-page-cols">
      <section class="aps-sec" aria-labelledby="aps-about-h">
        <h3 id="aps-about-h">${t('aps.about', 'About')}</h3>
        <p class="aps-about">${app.description || ''}</p>
        ${
          parts.length
            ? html`<p class="aps-about">${t('aps.parts', 'It installs these parts, which work together: {parts}.', { parts: parts.join(', ') })}</p>`
            : ''
        }
      </section>
      <section class="aps-sec" aria-labelledby="aps-reach-h">
        <h3 id="aps-reach-h">${t('aps.reach', 'What it can reach')}</h3>
        <ul class="aps-reach">${reachLines(app).map((l) => html`<li class="aps-reach-line" data-tone="${l.tone}">${l.text}</li>`)}</ul>
      </section>
      <section class="aps-sec" aria-labelledby="aps-from-h">
        <h3 id="aps-from-h">${t('aps.from', 'Where it comes from')}</h3>
        <dl class="aps-facts">
          <dt>${t('aps.version', 'Catalog version')}</dt><dd>${versionOf(app)}</dd>
          ${signatureFact(app) ? html`<dt>${t('aps.signature', 'Signature')}</dt><dd class="aps-sig" data-sig-state="${app.trust.signature || (app.trust.signed ? 'verified' : '')}">${signatureFact(app)}</dd>` : ''}
          <dt>${t('aps.source', 'Catalog')}</dt><dd>${app.source_name && app.source_name !== 'Built-in' ? app.source_name : t('aps.source_kiboto', 'Kiboto’s own')}</dd>
        </dl>
        ${links.length ? html`<ul class="aps-links">${links.map((l) => html`<li><a href="${l.url}" target="_blank" rel="noopener noreferrer">${l.label}</a></li>`)}</ul>` : ''}
        ${
          removable
            ? html`<button type="button" class="aps-link-btn catalog-remove-link" data-appid="${app.id}">${t('aps.remove', 'Take it out of the catalog')}</button>`
            : ''
        }
      </section>
    </div>
    ${expertsHtml(app)}
  </div>`;
}
