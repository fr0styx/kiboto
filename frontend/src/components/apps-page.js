/**
 * An app's page in App Center (appui-a; as its board since appcv-a): "‹ <place>", big logo, name,
 * one line about it and one main button with the version under it; a strip of facts (how safe, the
 * version, its web page, whether it works on this NAS and its graphics chip helps, the category); what the app can reach on this machine as a card of plain
 * sentences, read from the catalog entry (its folders, devices, network and the powers the server
 * lists in `trust`); what to know before installing (where its data goes, whether its port is free
 * here); its links; and the Docker details folded under "Technical details". Ordinary media folders
 * are said to be normal: they are what a media app is for. Every fact is the catalog's or this
 * machine's own; the catalog has no screenshots, sizes or release notes, so the page has none.
 */
import { html } from '../html.js';
import { t } from '../i18n.js';
import { appLogoHtml, cardActionHtml, categoryLabel, categoryOf, isChecked, isPick } from './catalog-view.js';
import { asksHtml } from './apps-requests.js';
import { iconSvg } from './apps-icons.js';

/** @typedef {{ text: string, tone: 'ok' | 'note' | 'care', icon?: string }} ReachLine */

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
      icon: 'folder',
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
    lines.push({
      tone: 'note',
      icon: 'folder',
      text: t('aps.r_own', 'Keeps its settings and data in a folder of its own.'),
    });
  for (const [host] of outside)
    lines.push({
      tone: 'care',
      icon: 'folder',
      text: t('aps.r_path', 'Reads and writes {path} on this machine.', { path: host }),
    });
  if (privs.has('host_paths') && !outside.length)
    lines.push({
      tone: 'care',
      icon: 'folder',
      text: t('aps.r_paths', 'Reads or writes folders of this machine outside its own.'),
    });
  for (const path of new Set(devicesOf(app))) lines.push({ tone: 'note', icon: 'chip', text: deviceText(path) });
  if (app && (app.host_network || privs.has('host_network')))
    lines.push({
      tone: 'care',
      icon: 'globe',
      text: t('aps.r_host_net', "Uses this machine's network directly, so TVs and other devices at home can find it."),
    });
  else if (app && app.no_port)
    lines.push({
      tone: 'note',
      icon: 'globe',
      text: t('aps.r_no_port', 'Has no web page and opens no port: it connects out by itself.'),
    });
  else if (app && app.default_port)
    lines.push({
      tone: 'note',
      icon: 'plug',
      text: t('aps.r_port', 'Opens on port {port} on your home network.', { port: String(app.default_port) }),
    });
  lines.push({ tone: 'note', icon: 'globe', text: t('aps.r_internet', 'Can reach the internet, as every app can.') });
  for (const [key, [k, english]] of Object.entries(PRIVILEGE_LINES))
    if (privs.has(key)) lines.push({ tone: 'care', icon: 'warn', text: t(k, english) });
  if (!outside.length && !privs.has('docker_socket') && !privs.has('privileged') && !privs.has('host_paths'))
    lines.push({
      tone: 'ok',
      icon: 'check',
      text: t('aps.r_nothing_else', 'Can’t see your other folders, other apps or Kiboto itself.'),
    });
  return lines;
}

/** The line under the main button: the version the catalog installs. */
export function versionLine(app) {
  const tag = String((app && app.trust && app.trust.catalog_version) || '').split('@')[0];
  return !tag || tag === 'latest'
    ? t('acv.ver_newest', 'Always the newest version')
    : t('acv.ver_n', 'Version {version}', { version: tag });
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
    <summary>${iconSvg('chevron', 'aps-experts-ic')}${t('acv.tech', 'Technical details')}<span class="aps-experts-hint">${t('aps.experts_hint', 'image, ports and folders')}</span></summary>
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
function metaHtml(app) {
  const checked = isChecked(app);
  const source =
    checked === true
      ? html`<span class="aps-hero-checked">${iconSvg('shield', 'aps-hero-shield')}${t('aps.checked', 'Checked by Kiboto')}</span>`
      : checked === false
        ? t('aps.not_checked_long', 'Not checked: made by other people')
        : isPick(app)
          ? t('kpk.long', 'Kiboto pick: reviewed by Kiboto, made by other people')
          : '';
  return source ? html`${categoryLabel(categoryOf(app))} · ${source}` : html`${categoryLabel(categoryOf(app))}`;
}

/** How safe the app is, from what it can reach: [level words, the line under them, tone]. */
export function safetyOf(app, lines = reachLines(app)) {
  if (isChecked(app) === false)
    return [t('acv.safe_unchecked', 'Not checked'), t('acv.safe_unchecked_sub', 'Made by other people'), 'care'];
  if (lines.some((l) => l.tone === 'care'))
    return [t('acv.safe_care', 'Take care'), t('acv.safe_care_sub', 'Reaches more than its own folder'), 'care'];
  const shares = Object.keys((app && app.share_folders) || {}).length;
  return [
    t('acv.safe_low', 'Low risk'),
    shares ? t('acv.safe_low_shares', 'Only the folders you choose') : t('acv.safe_low_own', 'Its own folder only'),
    'ok',
  ];
}

/** Its web page in a few words, and whether its port is free on this machine: [value, line under, tone]. */
export function portFact(app, portUser = '') {
  if (app && (app.host_network || (app.trust?.privileges || []).some((p) => p && p.key === 'host_network')))
    return [t('acv.port_host', 'This Kiboto’s own network'), t('acv.port_host_sub', 'Devices at home can find it'), ''];
  if (!app || app.no_port || !app.default_port)
    return [t('acv.port_none', 'No web page'), t('acv.port_none_sub', 'It works by itself'), ''];
  return [
    t('acv.port_n', 'Port {port}', { port: String(app.default_port) }),
    portUser
      ? t('acv.port_used', 'Used by {name}: Kiboto offers another', { name: portUser })
      : t('acv.port_free', 'Free on this Kiboto'),
    portUser ? 'care' : 'ok',
  ];
}

/** Whether the app asks for the graphics chip (a /dev/dri device, its own or a part's). */
export const wantsGpu = (app) => devicesOf(app).some((d) => d.startsWith('/dev/dri'));

/** "Works on this NAS": yes, and the graphics chip speeds it up when the app asks for it and this NAS
 *  has one apps can use. The image's processor type is checked when it is installed, as before. */
export function worksFact(app, gpu = false) {
  return [
    t('acv.works_yes', 'Yes'),
    gpu && wantsGpu(app) ? t('acv.works_gpu', 'Your graphics chip speeds it up') : '',
    '',
  ];
}

/** The strip of facts under the name: how safe, the version, its web page, whether it works on
 *  this NAS, the category. */
function factsHtml(app, state) {
  const [safe, safeSub, safeTone] = safetyOf(app);
  const [port, portSub, portTone] = portFact(app, state.portUser || '');
  const [works, worksSub, worksTone] = worksFact(app, state.gpu === true);
  const n = Number(state.catCount) || 0;
  const cells = [
    [t('acv.f_safety', 'Safety'), safe, safeSub, safeTone],
    [t('acv.f_version', 'Version'), versionOf(app), t('acv.f_version_sub', 'What Kiboto installs'), ''],
    [t('acv.f_web', 'Web page'), port, portSub, portTone],
    [t('acv.f_works', 'Works on this Kiboto'), works, worksSub, worksTone],
    [
      t('acv.f_category', 'Category'),
      categoryLabel(categoryOf(app)),
      n ? t('acv.f_cat_n', '{count, plural, one {# app} other {# apps}} in it', { count: n }) : '',
      '',
    ],
  ];
  return html`<dl class="aps-strip">${cells.map(
    ([k, v, sub, tone]) =>
      html`<div class="aps-strip-cell"><dt>${k}</dt><dd><span class="aps-strip-v" data-tone="${tone}">${v}</span>${sub ? html`<span class="aps-strip-sub">${sub}</span>` : ''}</dd></div>`
  )}</dl>`;
}

/** What it can reach, as a card: how safe at the top, then each line with its sign. */
function reachHtml(app) {
  const lines = reachLines(app);
  const [safe, safeSub, tone] = safetyOf(app, lines);
  return html`<section class="aps-sec aps-reach-card" aria-labelledby="aps-reach-h">
    <h3 id="aps-reach-h">${t('aps.reach', 'What it can reach')}</h3>
    <div class="aps-reach-sum" data-tone="${tone}">${iconSvg(tone === 'ok' ? 'shield' : 'warn', 'aps-reach-sum-ic')}<span><strong>${safe}</strong><span>${safeSub}</span></span></div>
    <ul class="aps-reach">${lines.map((l) => html`<li class="aps-reach-line" data-tone="${l.tone}">${iconSvg(l.icon || 'check', 'aps-reach-ic')}<span>${l.text}</span></li>`)}</ul>
  </section>`;
}

/** Before you install: where its data goes, its port here, and its parts. Only what is known. */
function beforeHtml(app, state) {
  const items = [];
  const shares = Object.values(app.share_folders || {});
  if (shares.length)
    items.push([
      t('acv.b_shares', 'Keeps its {label} in a shared folder you choose', { label: shares.join(', ') }),
      t('acv.b_shares_sub', 'Its settings stay in a folder of its own'),
      'ok',
    ]);
  // where its own settings and data go, once App Center's data place is known (the board's line)
  if (foldersOf(app).length && state.dataPlace)
    items.push([
      t('acv.b_on', 'Keeps its data on {place}', { place: state.dataPlace.name }),
      state.dataPlace.where || t('acv.b_own', 'Keeps its data in a folder of its own'),
      'ok',
    ]);
  else if (foldersOf(app).length && !shares.length)
    items.push([
      t('acv.b_own', 'Keeps its data in a folder of its own'),
      t('acv.b_own_sub', 'In Apps’ app data place, set in its Settings'),
      'ok',
    ]);
  const [port, portSub, portTone] = portFact(app, state.portUser || '');
  if (app.default_port && portTone)
    items.push([
      t('acv.b_port', 'Opens on port {port} at home', { port: String(app.default_port) }),
      portSub,
      portTone,
    ]);
  else items.push([port, portSub, 'ok']);
  const parts = Object.keys(app.stack_services || {});
  if (parts.length)
    items.push([
      t('acv.b_parts', 'Installs {count, plural, one {# more part} other {# more parts}} with it', {
        count: parts.length,
      }),
      parts.join(', '),
      'ok',
    ]);
  return html`<section class="aps-sec" aria-labelledby="aps-before-h">
    <h3 id="aps-before-h">${t('acv.before', 'Before you install')}</h3>
    <ul class="aps-before">${items.map(
      ([text, sub, tone]) =>
        html`<li class="aps-before-item" data-tone="${tone}">${iconSvg(tone === 'care' ? 'warn' : 'check', 'aps-before-ic')}<span><span class="aps-before-t">${text}</span>${sub ? html`<span class="aps-before-sub">${sub}</span>` : ''}</span></li>`
    )}</ul>
  </section>`;
}

/**
 * The page of one app.
 * @param {any} app the catalog entry
 * @param {{ action?: string, openUrl?: string, pct?: number, canManage?: boolean, installed?: boolean, backLabel?: string, backName?: string, asks?: Array<any>, blurb?: string, portUser?: string, catCount?: number, dataPlace?: { name: string, where: string } | null, gpu?: boolean }} state
 */
export function appPageHtml(app, state = {}) {
  const parts = Object.keys(app.stack_services || {});
  const removable = state.canManage && (app.source_id === 'sideload' || app.source_id === 'community');
  const links = linksOf(app);
  const sig = signatureFact(app);
  const source =
    app.source_name && app.source_name !== 'Built-in'
      ? t('acv.from_named', 'From {name}', { name: app.source_name })
      : t('acv.from_kiboto', 'From Kiboto’s own catalog');
  return html`<div class="aps-page" data-app-id="${app.id}">
    <button type="button" class="aps-back" aria-label="${state.backLabel || t('aps.back', 'Back')}">${iconSvg('back', 'aps-back-ic')}${state.backName || state.backLabel || t('aps.back', 'Back')}</button>
    <header class="aps-hero">
      <span class="aps-hero-logo aps-tile" data-cat="${categoryOf(app)}" aria-hidden="true">${appLogoHtml(app)}</span>
      <div class="aps-hero-text">
        <h2 class="aps-hero-name" id="aps-page-title" tabindex="-1">${app.name || app.id}</h2>
        ${state.blurb ? html`<p class="aps-hero-line">${state.blurb}</p>` : ''}
        <p class="aps-hero-meta">${metaHtml(app)}</p>
      </div>
      <div class="aps-hero-act">
        <div class="aps-hero-main">${cardActionHtml(app, /** @type {any} */ ({ ...state, big: true }))}</div>
        <span class="aps-hero-ver">${versionLine(app)}</span>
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
    ${factsHtml(app, state)}
    <div class="aps-page-cols">
      <div class="aps-page-col">
        <section class="aps-sec" aria-labelledby="aps-about-h">
          <h3 id="aps-about-h">${t('aps.about', 'About')}</h3>
          <p class="aps-about">${app.description || ''}</p>
          ${
            parts.length
              ? html`<p class="aps-about">${t('aps.parts', 'It installs these parts, which work together: {parts}.', { parts: parts.join(', ') })}</p>`
              : ''
          }
        </section>
        ${expertsHtml(app)}
      </div>
      ${reachHtml(app)}
      <div class="aps-page-col">
        ${beforeHtml(app, state)}
        <section class="aps-sec" aria-labelledby="aps-links-h">
          <h3 id="aps-links-h">${t('acv.links', 'Links')}</h3>
          ${links.length ? html`<ul class="aps-links">${links.map((l) => html`<li><a class="aps-link-pill" href="${l.url}" target="_blank" rel="noopener noreferrer">${l.label}${iconSvg('link', 'aps-link-ic')}</a></li>`)}</ul>` : ''}
          <p class="aps-from">${source}${sig ? html` · <span class="aps-sig" data-sig-state="${app.trust.signature || (app.trust.signed ? 'verified' : '')}">${sig}</span>` : ''}</p>
          ${
            removable
              ? html`<button type="button" class="aps-link-btn catalog-remove-link" data-appid="${app.id}">${t('aps.remove', 'Take it out of the catalog')}</button>`
              : ''
          }
        </section>
      </div>
    </div>
  </div>`;
}
