/**
 * Container Network Map: Docker networks on the left, containers on the right,
 * one line per attachment labelled with the container's IP on that network.
 * Containers that use another container's network stack (network_mode:
 * container:X) get a dashed line to that container instead.
 */
import { api } from '../api.js';
import { isSwrSame, readSwr, writeSwr } from '../app-swr.js';
import { escapeHtml } from '../utils.js';
import { t } from '../i18n.js';
import { html } from '../html.js';
import '../styles/netmap-lazy.css'; // the map's own sheet loads with it

// a network's colour says only which network it is: none of the colours of a state (green, amber,
// red, orange) that the dots and warnings use (ui-app-network-colours); a network no app uses is grey
const NET_COLORS = ['#38bdf8', '#a78bfa', '#f472b6', '#2dd4bf', '#818cf8', '#22d3ee', '#e879f9', '#93c5fd'];
const MUTED = '#95a8ab';
const ROW = 30;
const PAD = 18;
const WIDTH = 680;
const NET_X = 12;
const NET_W = 170;
const CTR_X = 450;
const CTR_W = 218;

let _topology = null;
let _highlight = null;
let _openSeq = 0;

function trimLabel(text, max) {
  const s = String(text || '');
  return s.length > max ? `${s.slice(0, max - 1)}…` : s;
}

/** Pure layout: node positions and edges for a topology from /api/docker/networks/topology. */
export function layoutNetworkMap(topo) {
  const networks = Array.isArray(topo?.networks) ? topo.networks : [];
  const all = Array.isArray(topo?.containers) ? topo.containers : [];
  const netIndex = new Map(networks.map((n, i) => [n.name, i]));
  const byName = new Map(all.map((c) => [c.name, c]));

  // Order containers by their first network so lines cross as little as possible;
  // a container sharing another's stack sorts right after that container.
  const firstNet = (c, depth = 0) => {
    const idx = (c.networks || []).map((a) => netIndex.get(a.network) ?? Infinity);
    if (idx.length) return Math.min(...idx);
    const target = c.shares_with && byName.get(c.shares_with);
    return target && depth < 4 ? firstNet(target, depth + 1) + 0.5 : Infinity;
  };
  const containers = [...all].sort((a, b) => firstNet(a) - firstNet(b) || a.name.localeCompare(b.name));

  const rows = Math.max(networks.length, containers.length, 1);
  const height = PAD * 2 + rows * ROW;
  const netStep = (height - PAD * 2) / Math.max(networks.length, 1);

  let used = 0;
  const netNodes = networks.map((n, i) => ({
    ...n,
    color: !n.container_count ? MUTED : NET_COLORS[used++ % NET_COLORS.length],
    y: PAD + netStep * (i + 0.5),
  }));
  const netByName = new Map(netNodes.map((n) => [n.name, n]));
  const ctrNodes = containers.map((c, i) => ({ ...c, y: PAD + ROW * (i + 0.5) }));
  const ctrByName = new Map(ctrNodes.map((c) => [c.name, c]));

  const edges = [];
  for (const c of ctrNodes) {
    for (const a of c.networks || []) {
      const n = netByName.get(a.network);
      if (n)
        edges.push({
          kind: 'net',
          network: n.name,
          container: c.name,
          y1: n.y,
          y2: c.y,
          color: n.color,
          ip: a.ip || '',
        });
    }
    const target = c.shares_with && ctrByName.get(c.shares_with);
    if (target)
      edges.push({ kind: 'shares', network: null, container: c.name, target: target.name, y1: target.y, y2: c.y });
  }
  return { width: WIDTH, height, networks: netNodes, containers: ctrNodes, edges };
}

function edgePath(e) {
  if (e.kind === 'shares') {
    const x = CTR_X + CTR_W;
    const bulge = x + 26 + Math.min(40, Math.abs(e.y2 - e.y1) / 6);
    return `M ${x} ${e.y1} C ${bulge} ${e.y1}, ${bulge} ${e.y2}, ${x} ${e.y2}`;
  }
  const x1 = NET_X + NET_W;
  const x2 = CTR_X;
  const mid = (x1 + x2) / 2;
  return `M ${x1} ${e.y1} C ${mid} ${e.y1}, ${mid} ${e.y2}, ${x2} ${e.y2}`;
}

/** SVG markup for a layout; `highlight` is a network name whose lines stay bright. */
export function renderNetworkMapSvg(layout, highlight = null) {
  const dim = (net) => (highlight && net !== highlight ? 0.12 : 1);
  const ctrLit = new Set(highlight ? layout.edges.filter((e) => e.network === highlight).map((e) => e.container) : []);

  const edges = layout.edges
    .map((e) => {
      if (e.kind === 'shares') {
        const op = highlight ? (ctrLit.has(e.container) || ctrLit.has(e.target) ? 0.9 : 0.12) : 0.8;
        return `<path class="nm-edge nm-edge-shares" d="${edgePath(e)}" fill="none" stroke="${MUTED}" stroke-width="1.4" stroke-dasharray="4 3" opacity="${op}"><title>${escapeHtml(t('cw.netmap_shares', 'uses network of {name}', { name: e.target }))}</title></path>`;
      }
      const label = e.ip
        ? `<text class="nm-ink" x="${CTR_X - 6}" y="${e.y2 - 4}" text-anchor="end" font-size="9" fill="${e.color}" opacity="${dim(e.network)}" font-family="monospace">${escapeHtml(e.ip)}</text>`
        : '';
      return `<path class="nm-edge" data-net="${escapeHtml(e.network)}" d="${edgePath(e)}" fill="none" stroke="${e.color}" stroke-width="1.6" opacity="${0.85 * dim(e.network)}"/>${label}`;
    })
    .join('');

  const nets = layout.networks
    .map((n) => {
      const meta = [n.driver, n.subnet].filter(Boolean).join(' · ');
      const op = highlight && n.name !== highlight ? 0.45 : n.container_count ? 1 : 0.55;
      return `
      <g class="nm-net" data-net="${escapeHtml(n.name)}" style="cursor:pointer" opacity="${op}">
        <title>${escapeHtml([n.name, meta, n.gateway && `gw ${n.gateway}`].filter(Boolean).join('\n'))}</title>
        <rect class="nm-box" x="${NET_X}" y="${n.y - 12}" width="${NET_W}" height="24" rx="6" fill="rgba(0,0,0,0.45)" stroke="${n.color}" stroke-width="${highlight === n.name ? 2.2 : 1.2}"/>
        <text class="nm-name" x="${NET_X + 10}" y="${n.y + 1}" font-size="11" font-weight="700" fill="#fff">${escapeHtml(trimLabel(n.name, 20))}</text>
        <text class="nm-ink" x="${NET_X + NET_W - 8}" y="${n.y + 1}" font-size="9" text-anchor="end" fill="${n.container_count ? n.color : MUTED}">${escapeHtml(appsCount(n.container_count))}</text>
        <text class="nm-meta" x="${NET_X + 10}" y="${n.y + 10}" font-size="7.5" fill="${MUTED}" font-family="monospace">${escapeHtml(trimLabel(meta, 30))}</text>
      </g>`;
    })
    .join('');

  const ctrs = layout.containers
    .map((c) => {
      const running = c.state === 'running';
      const op = highlight && !ctrLit.has(c.name) ? 0.35 : 1;
      const ports = (c.ports || []).filter((p) => p.public).map((p) => `${p.public}→${p.private}/${p.type}`);
      const tip = [
        c.name,
        c.state,
        c.compose_project && `stack ${c.compose_project}`,
        ports.length && `ports ${ports.join(', ')}`,
      ]
        .filter(Boolean)
        .join('\n');
      return `
      <g class="nm-ctr" data-ctr="${escapeHtml(c.name)}" opacity="${op}">
        <title>${escapeHtml(tip)}</title>
        <rect class="nm-box" x="${CTR_X}" y="${c.y - 11}" width="${CTR_W}" height="22" rx="5" fill="rgba(19,34,37,0.85)" stroke="rgba(255,255,255,0.1)"/>
        <circle class="nm-dot${running ? ' on' : ''}" cx="${CTR_X + 10}" cy="${c.y}" r="3.5" fill="${running ? '#34d399' : '#6c8084'}"/>
        <text class="nm-name" x="${CTR_X + 20}" y="${c.y + 4}" font-size="11" fill="#e6efef">${escapeHtml(trimLabel(c.name, 24))}</text>
        ${
          !running
            ? `<text class="nm-meta" x="${CTR_X + CTR_W - 7}" y="${c.y + 4}" font-size="8.5" text-anchor="end" fill="${MUTED}">${escapeHtml(t('cw.netmap_stopped', 'Stopped'))}</text>`
            : ports.length
              ? `<text class="nm-meta" x="${CTR_X + CTR_W - 7}" y="${c.y + 4}" font-size="8.5" text-anchor="end" fill="${MUTED}" font-family="monospace">:${escapeHtml(trimLabel(ports[0].split('→')[0], 6))}${ports.length > 1 ? '+' : ''}</text>`
              : ''
        }
      </g>`;
    })
    .join('');

  return `<svg class="nm-svg" viewBox="0 0 ${layout.width} ${layout.height}" width="100%" style="display:block; min-width:520px;" role="img" aria-label="${escapeHtml(t('cw.netmap_title', 'App Network'))}" data-i18n-aria-label="cw.netmap_title" aria-describedby="nm-text-list">${edges}${nets}${ctrs}</svg>`;
}

/** "5 apps", "1 app" or "Not used": what a network carries. */
export function appsCount(n) {
  return n
    ? t('cw.netmap_apps', '{count, plural, one {# app} other {# apps}}', { count: n })
    : t('cw.netmap_unused', 'Not used');
}

/** Whether the map is drawn for a phone: as a list of the networks with their apps (the
 *  AppsNetworkPhone board), as the picture does not fit a phone's width. */
function phoneList() {
  return typeof matchMedia === 'function' && matchMedia('(max-width: 600px)').matches;
}

/** A phone's map: each network as a block in its colour with its apps (a dot for running or not, the
 *  app's address on the network), "Not used" for a network no app uses, then the apps that use
 *  another app's network. */
export function networkMapPhoneHtml(layout) {
  const byNet = new Map(layout.networks.map((n) => [n.name, []]));
  const states = new Map(layout.containers.map((c) => [c.name, c.state === 'running']));
  const shares = [];
  for (const e of layout.edges) {
    if (e.kind === 'net') byNet.get(e.network)?.push(e);
    else shares.push(t('apv.nm_shares', '{app} uses the network of {other}', { app: e.container, other: e.target }));
  }
  return html`<div class="nm-phone">${layout.networks.map((n) => {
    const apps = byNet.get(n.name) || [];
    return html`<section class="nm-group" data-net="${n.name}" data-color="${n.color}">
      <h3 class="nm-group-h">${n.name}</h3>
      ${
        apps.length
          ? html`<ul class="nm-apps">${apps.map((e) => {
              const on = states.get(e.container);
              return html`<li class="nm-app"><span class="nm-app-dot${on ? ' on' : ''}" aria-hidden="true"></span><span class="nm-app-name">${e.container}${on ? '' : html`<span class="nm-app-off"> · ${t('cw.netmap_stopped', 'Stopped')}</span>`}</span><span class="nm-app-ip">${e.ip}</span></li>`;
            })}</ul>`
          : html`<p class="nm-unused">${appsCount(0)}</p>`
      }
    </section>`;
  })}${shares.map((x) => html`<p class="nm-shares">${x}</p>`)}</div>`;
}

function ensureOverlay() {
  let overlay = document.getElementById('netmap-overlay');
  if (overlay) return overlay;
  overlay = document.createElement('div');
  overlay.id = 'netmap-overlay';
  overlay.className = 'smart-modal-backdrop';
  overlay.hidden = true;
  overlay.innerHTML = `
    <div class="nm-phonebar">
      <button type="button" class="nm-back" id="netmap-back-btn"><span aria-hidden="true">‹</span> ${escapeHtml(t('setup.back', 'Back'))}</button>
      <span class="nm-phonebar-title" aria-hidden="true">${escapeHtml(t('cw.netmap_title', 'App Network'))}</span>
    </div>
    <div class="smart-modal-window nm-window" role="dialog" aria-labelledby="netmap-title">
      <div class="smart-modal-header nm-head">
        <div class="nm-title-line">
          <svg class="ic nm-title-ic" aria-hidden="true"><use href="#i-net" /></svg>
          <span class="nm-title" id="netmap-title" data-i18n="cw.netmap_title">${escapeHtml(t('cw.netmap_title', 'App Network'))}</span>
          <span class="nm-summary" id="netmap-summary"></span>
        </div>
        <div class="nm-controls">
          <button class="win-btn close-btn" id="netmap-close-btn" title="${t('diagnostics.close_btn', 'Close')}" data-i18n-title="diagnostics.close_btn" aria-label="${t('diagnostics.close_btn', 'Close')}" data-i18n-aria-label="diagnostics.close_btn"></button>
        </div>
      </div>
      <div class="nm-hint" data-i18n="cw.netmap_hint">${escapeHtml(t('cw.netmap_hint', 'Click a network to highlight its apps.'))}</div>
      <div id="netmap-body" class="nm-body"></div>
    </div>`;
  document.body.appendChild(overlay);

  const close = () => {
    /** @type {any} */ (window).kibotoPhoneShell?.clearHeader?.('netmap-overlay');
    overlay.hidden = true;
    overlay.classList.remove('open');
  };
  /** @type {any} */ (overlay).pageBack = () => {
    if (overlay.hidden) return false;
    close();
    return true;
  };
  overlay.querySelector('#netmap-close-btn').addEventListener('click', close);
  overlay.querySelector('#netmap-back-btn').addEventListener('click', close);
  overlay.addEventListener('click', (e) => {
    if (e.target === overlay) close();
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && !overlay.hidden) close();
  });
  overlay.querySelector('#netmap-body').addEventListener('click', (e) => {
    const net = /** @type {HTMLElement} */ (e.target).closest?.('.nm-net');
    if (!net || !_topology) return;
    _highlight = _highlight === net.dataset.net ? null : net.dataset.net;
    renderBody(overlay);
  });
  return overlay;
}

function renderBody(overlay) {
  const body = overlay.querySelector('#netmap-body');
  const summary = overlay.querySelector('#netmap-summary');
  const layout = layoutNetworkMap(_topology);
  if (!layout.networks.length && !layout.containers.length) {
    body.innerHTML = `<div class="netmap-empty nm-note">${escapeHtml(t('cw.netmap_empty', 'No Docker networks found.'))}</div>`;
    summary.textContent = '';
    return;
  }
  summary.textContent = t('cw.netmap_summary', '{networks} networks · {containers} apps', {
    networks: layout.networks.length,
    containers: layout.containers.length,
  });
  if (phoneList()) {
    body.innerHTML = String(networkMapPhoneHtml(layout));
    // each block's colour is its network's (a custom property: the sheet draws the bar with it)
    for (const el of /** @type {NodeListOf<HTMLElement>} */ (body.querySelectorAll('.nm-group[data-color]')))
      el.style.setProperty('--nm-c', el.dataset.color || '');
    return;
  }
  body.innerHTML = renderNetworkMapSvg(layout, _highlight);
  body.insertAdjacentHTML('beforeend', String(networkMapListHtml(layout))); // the picture's words
}

/** The map as words, for a screen reader and for a quick read: each network with its apps, and the
 *  apps that use another app's network. The picture alone was a role="img" with only a title. */
export function networkMapListHtml(layout) {
  const byNet = new Map(layout.networks.map((n) => [n.name, []]));
  const shares = [];
  for (const e of layout.edges) {
    if (e.kind === 'net') byNet.get(e.network)?.push(e.ip ? `${e.container} (${e.ip})` : e.container);
    else shares.push(t('apv.nm_shares', '{app} uses the network of {other}', { app: e.container, other: e.target }));
  }
  return html`<details class="nm-text" id="nm-text-list"><summary>${t('apv.nm_list', 'The map as a list')}</summary>
    <ul class="nm-text-list">${[...byNet.entries()].map(
      ([net, apps]) =>
        html`<li><strong>${net}</strong>: ${apps.length ? apps.join(', ') : t('apv.nm_empty', 'no apps')}</li>`
    )}${shares.map((x) => html`<li>${x}</li>`)}</ul></details>`;
}

export async function openNetworkMap() {
  const overlay = ensureOverlay();
  const body = overlay.querySelector('#netmap-body');
  const seq = ++_openSeq;
  overlay.hidden = false;
  overlay.classList.add('open');
  if (document.body?.classList.contains('phone-shell')) {
    /** @type {any} */ (window).kibotoPhoneShell?.setHeader?.({
      pageId: 'netmap-overlay',
      title: t('cw.netmap_title', 'App Network'),
      onBack: () => {
        /** @type {HTMLElement | null} */ (overlay.querySelector('#netmap-close-btn'))?.click();
      },
    });
  }
  _highlight = null;
  const cached = readSwr('apps:netmap')?.data;
  if (cached) {
    _topology = cached;
    renderBody(overlay);
  } else {
    body.innerHTML = `<div class="nm-note">${escapeHtml(t('cw.netmap_loading', 'Loading networks…'))}</div>`;
  }
  try {
    const fresh = await api.get('/api/docker/networks/topology');
    if (seq !== _openSeq || overlay.hidden) return;
    writeSwr('apps:netmap', fresh);
    if (!cached || !isSwrSame(_topology, fresh)) {
      _topology = fresh;
      renderBody(overlay);
    }
  } catch (err) {
    if (seq !== _openSeq || overlay.hidden) return;
    const status = Number(/** @type {any} */ (err)?.status || 0);
    if (cached && status !== 401 && status !== 403) {
      if (!body.querySelector('.netmap-error')) {
        const note = document.createElement('div');
        note.className = 'netmap-error nm-note';
        note.setAttribute('role', 'status');
        note.textContent = t('cw.netmap_failed', 'Could not load Docker networks.');
        body.prepend(note);
      }
      return;
    }
    _topology = null;
    body.innerHTML = `<div class="netmap-error nm-note">${escapeHtml(t('cw.netmap_failed', 'Could not load Docker networks.'))}</div>`;
  }
}
