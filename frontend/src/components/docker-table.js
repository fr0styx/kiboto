/**
 * Kiboto - Docker Container Table Component & Keyed Reconciler
 * Unified container table row renderer and event binder for Containers Manager & Mission Control.
 * Conforms to AGENTS.md §1.3 (Keyed DOM Reconciliation & Row Dataset Invariant).
 */

import { escapeHtml } from '../utils.js';
import { t } from '../i18n.js';

import { api } from '../api.js';
import { signedUrl } from '../signed-url.js';
import { showToast, showConfirmToast, showDangerConfirm } from '../toast.js';
import { formatFixed } from '../format.js';
import { bulkSaid, canResume, canStop, condInfo, conditionOf, conditionView, statusLine } from './app-condition.js';
let _selectedContainerIds = new Set();

export function getSelectedContainerIds() {
  return Array.from(_selectedContainerIds);
}

export function isContainerSelected(cid) {
  return _selectedContainerIds.has(cid);
}

export function toggleContainerSelected(cid, selected) {
  if (selected === undefined) {
    if (_selectedContainerIds.has(cid)) _selectedContainerIds.delete(cid);
    else _selectedContainerIds.add(cid);
  } else if (selected) {
    _selectedContainerIds.add(cid);
  } else {
    _selectedContainerIds.delete(cid);
  }
}

export function clearSelectedContainers() {
  _selectedContainerIds.clear();
}

export function selectAllContainers(containerIds) {
  for (const id of containerIds) {
    if (id) _selectedContainerIds.add(id);
  }
}

/**
 * Computes a deterministic string signature representing the dynamic state of a container row.
 * Used by updateContainerRow to verify if tr.innerHTML must be re-rendered without a full page reload.
 */
export function computeContainerRowSignature(c, updateInfo) {
  // a database's major upgrade waiting draws another badge
  const hasUpdate = updateInfo?.has_update ? (updateInfo?.database_upgrade ? 'db' : '1') : '0';
  const portsSig = (c.ports || []).map((p) => `${p.public_port || ''}:${p.private_port || ''}`).join(',');
  const hwSig = (c.hardware_badges || []).map((b) => b.id || '').join(',');
  const stack = c.stack || '';
  const image = c.image || '';
  // the condition and its reason: a row that turns unhealthy, starts crashing or is dismissed is drawn again
  const info = condInfo(c);
  const condition = `${conditionOf(c)}:${info.kind}:${info.dismissed ? 1 : 0}:${c.reason || ''}:${info.exit_code ?? ''}:${info.restart_count || 0}`;
  const weak = c.weakness ? `${c.weakness.serious}:${c.weakness.look}` : '';
  return `${c.id || ''}|${c.name || ''}|${c.state || ''}|${hasUpdate}|${c.primary_port || ''}|${portsSig}|${hwSig}|${stack}|${image}|${condition}|${c.logo || ''}|${weak}|${c.kept_html || ''}|${c.label || ''}`;
}

/**
 * The known-weakness badge (ADR 0009): only for Critical or High weaknesses with a fixed version,
 * red for a fixable Critical or one being exploited, amber for High. It opens the app's details.
 * @param {any} c a row with the server's `weakness` ({serious, look, kev}), or none
 */
export function weaknessBadgeHtml(c) {
  const w = c && c.weakness;
  if (!w || !w.serious) return '';
  const look = w.look === 'red' ? 'is-red' : 'is-amber';
  const said = t('ascan.badge', '{count, plural, one {# serious, fix available} other {# serious, fix available}}', {
    count: w.serious,
  });
  const title = t('ascan.badge_title', 'Known weaknesses in its image have a fix in a newer one. Open the details.');
  const act = String(c.id || '').startsWith('app:') ? 'more-sheet' : 'inspect';
  return `<button type="button" class="cw-weak-badge ${look} btn-container-act" data-id="${escapeHtml(c.id)}" data-name="${escapeHtml(c.name)}" data-action="${act}" title="${escapeHtml(title)}">${escapeHtml(said)}</button>`;
}

// the main buttons a row can show (mainAction picks one); apps-columns-fit.js measures them all
const MAIN = {
  resume: { act: 'unpause', icon: '▶', key: 'appmenu.resume', english: 'Resume', cls: 'btn-docker-resume' },
  stop: { act: 'stop', icon: '⏹', key: 'appmenu.stop', english: 'Stop', cls: 'btn-docker-stop' },
  restart: { act: 'restart', icon: '↻', key: 'appmenu.restart', english: 'Restart', cls: 'btn-docker-restart' },
  start: { act: 'start', icon: '▶', key: 'appmenu.start', english: 'Start', cls: 'btn-docker-start' },
};
export const MAIN_ACTIONS = Object.values(MAIN);

/** The one thing a row offers beside Open: Start, Resume, Stop (a restart loop) or Restart.
 *  The rest (details, log, update, back up, remove…) is in the "···" menu. */
export function mainAction(c) {
  if (canResume(c)) return MAIN.resume;
  if (conditionOf(c) === 'restarting') return MAIN.stop;
  if (canStop(c)) return MAIN.restart;
  return MAIN.start;
}

/** A small square with the app's logo, or its first letter on one of six tints (no inline colour). */
export function appIconHtml(c) {
  const name = String(c.name || '?');
  let tone = 0;
  for (const ch of name) tone = (tone * 31 + ch.charCodeAt(0)) % 6;
  const letter = escapeHtml(
    name
      .replace(/^[^a-z0-9]+/i, '')
      .charAt(0)
      .toUpperCase() || '?'
  );
  const logo = c.logo
    ? `<img src="${escapeHtml(signedUrl(c.logo))}" alt="" loading="lazy" data-img-fallback="hide">`
    : '';
  return `<span class="cw-app-icon" data-tone="${tone}" aria-hidden="true">${logo}<span class="cw-app-letter">${letter}</span></span>`;
}

/** CPU and memory as one short line; '' when the app does not run. */
export function telemetryText(c) {
  if (c.state !== 'running') return null;
  return {
    cpu: `${formatFixed(c.cpu_pct || 0, 1)}%`,
    mem: !c.mem_used
      ? '--'
      : c.mem_used >= 1024 ** 3
        ? `${formatFixed(c.mem_used / 1024 ** 3, 1)} GB`
        : `${formatFixed(c.mem_used / (1024 * 1024), 0)} MB`,
  };
}

const DASH = '<span class="cw-dash" aria-hidden="true">—</span>';

/**
 * Generates the inner HTML for a container row, drawn like the phone card at every width: the app
 * (icon, name, hardware badge, id in its tooltip), with the Docker details its load and ports, its
 * state with the reason in words, Open, one main action and the "···" menu. Nine icon buttons and a
 * mostly empty Hardware column made the table scroll sideways at 1040 px.
 */
export function buildContainerRowInner(c, currentHost, updateInfo = null) {
  const isRunning = c.state === 'running';
  const view = conditionView(c); // one word with an icon: green was all a running app could be (SET-14)
  const idShort = c.id && !String(c.id).startsWith('app:') ? c.id.slice(0, 12) : '';
  const isChecked = _selectedContainerIds.has(c.id);
  const checkedAttr = isChecked ? 'checked' : '';
  const name = escapeHtml(c.name);
  const id = escapeHtml(c.id);
  // the name in words in the household list (c.label, ui-apps-plain-app-names); the actions keep c.name
  const shown = c.label || c.name;

  const hwHtml = (c.hardware_badges || [])
    .map(
      (b) =>
        `<span class="docker-hw-badge docker-hw-${escapeHtml(b.id)} is-mini" title="${escapeHtml(t('apv.hw_title', 'Uses {what}', { what: b.label }))}">${escapeHtml(b.label)}</span>`
    )
    .join('');

  const telem = telemetryText(c);
  const telemHtml = telem
    ? `<span class="docker-telemetry-pill"><span class="telem-cpu">${telem.cpu}</span><span class="cw-dot" aria-hidden="true">•</span><span class="telem-mem">${telem.mem}</span></span>`
    : DASH;

  // Ports: the web page's port first, then the others (all of them are under Details)
  const portParts = [];
  if (c.webui_url && c.primary_port) {
    const resolvedUrl = c.webui_url.replace('[HOST]', currentHost);
    if (/^https?:\/\//i.test(resolvedUrl)) {
      portParts.push(
        `<a href="${escapeHtml(resolvedUrl)}" target="_blank" rel="noopener noreferrer" class="btn-webui-badge" title="${escapeHtml(t('dkt.webui', 'Open Web UI (Port {port})', { port: String(c.primary_port) }))}">:${escapeHtml(String(c.primary_port))}</a>`
      );
    }
  }
  const otherPorts = (c.ports || []).filter((p) => p.public_port && p.public_port !== c.primary_port);
  if (otherPorts.length > 0) {
    portParts.push(
      otherPorts
        .slice(0, 2)
        .map((p) => `<span class="docker-port-tag">:${escapeHtml(String(p.public_port))}</span>`)
        .join('')
    );
    if (otherPorts.length > 2) portParts.push(`<span class="docker-port-tag is-more">+${otherPorts.length - 2}</span>`);
  }
  const portsHtml = portParts.length ? portParts.join(' ') : DASH;

  // Open: the app's own page, while it runs (SET-25: it was a ":8096" chip under Ports & Web UI)
  let openHtml = '';
  if (isRunning && c.webui_url) {
    const openUrl = c.webui_url.replace('[HOST]', currentHost);
    if (/^https?:\/\//i.test(openUrl)) {
      openHtml = `<a class="btn-pill-toggle cw-open-btn" href="${escapeHtml(openUrl)}" target="_blank" rel="noopener noreferrer" aria-label="${escapeHtml(t('apps.open_name', 'Open {name}', { name: shown }))}">${escapeHtml(t('apps.open', 'Open'))}</a>`;
    }
  }

  // the app's condition; why, where the server knows it, else what Docker says. The reason shows in
  // the simple view too: "Stopped unexpectedly" alone left the person guessing.
  const seen = view.dismissed
    ? `<span class="cw-seen-tag" title="${escapeHtml(t('apv.seen_title', 'You said this stop is fine. It is not counted above the list.'))}" data-i18n-title="apv.seen_title">${escapeHtml(t('apv.seen', 'Seen'))}</span>`
    : '';
  const hasUpdate = Boolean(updateInfo?.has_update);
  // "Update ready" in the line under the name (appcv-a, the Installed board; the badge is the
  // Docker details')
  const updNote = hasUpdate
    ? `<span class="cw-upd-note">${escapeHtml(t('acv.update_ready', 'Update ready'))}</span>`
    : '';
  const statusHtml = `
    <div class="docker-condition is-${view.look}" title="${escapeHtml(c.status || '')}">
      <span class="docker-state-badge"><span aria-hidden="true">${view.icon}</span> ${escapeHtml(view.word)}</span>${seen}
      <span class="docker-status-text">${escapeHtml(view.why || statusLine(c))}</span>${updNote}
    </div>
  `;

  // a database's move to another major version waits for the person: the badge says so and asks.
  // A row named in words (the household view) says "Update ready" in its line instead: its badge was
  // hidden by a class, and a phone sheet that shows every button by force drew it again.
  const updateBadge = c.label
    ? ''
    : hasUpdate && updateInfo?.database_upgrade
      ? `<button class="ci-badge badge-update-ready btn-container-act btn-docker-update-badge" data-id="${id}" data-name="${name}" data-action="update-single" title="${escapeHtml(t('dkt.db_upgrade_title', 'A new major version of the database is waiting. Back the app up, then update it.'))}" data-i18n-title="dkt.db_upgrade_title">🗄️ ${escapeHtml(t('dkt.db_upgrade_badge', 'Database upgrade waiting'))}</button>`
      : hasUpdate
        ? `<button class="ci-badge badge-update-ready btn-container-act btn-docker-update-badge" data-id="${id}" data-name="${name}" data-action="update-single" title="${escapeHtml(t('dkt.click_update', 'Click to update {name} to latest image', { name: c.name }))}">⬆️ ${escapeHtml(t('dkt.update_badge', 'Update'))}</button>`
        : '';

  const main = mainAction(c);
  const mainLabel = t(main.key, main.english);
  const mainBtn = `<button class="btn-container-act cw-main-act ${main.cls}" data-id="${id}" data-name="${name}" data-action="${main.act}" aria-label="${escapeHtml(`${mainLabel}: ${shown}`)}" title="${escapeHtml(`${mainLabel}: ${shown}`)}"><span aria-hidden="true">${main.icon}</span><span class="cw-main-label">${escapeHtml(mainLabel)}</span></button>`;
  const moreLabel = t('apv.more_named', 'More for {name}', { name: shown });
  const moreBtn = `<button class="btn-container-act cw-more-btn" data-id="${id}" data-name="${name}" data-image="${escapeHtml(c.image || '')}" data-action="more-sheet" aria-haspopup="menu" aria-label="${escapeHtml(moreLabel)}" title="${escapeHtml(moreLabel)}">···</button>`;

  const tooltip = idShort ? t('apv.name_title', '{name} · ID {id}', { name: c.name, id: idShort }) : c.name;
  const sub =
    c.stack && !c.__app
      ? `<div class="cw-stack-note">${escapeHtml(t('apps.in_stack', 'In {stack}', { stack: c.stack }))}</div>`
      : '';
  const image =
    !c.__app && c.image ? `<div class="cw-image-note" title="${escapeHtml(c.image)}">${escapeHtml(c.image)}</div>` : '';

  return `
    <td class="docker-name-cell">
      <div class="cw-name-line">
        <input type="checkbox" class="docker-row-select" data-id="${id}" ${checkedAttr} aria-label="${escapeHtml(t('dkt.select', 'Select {name}', { name: shown }))}">
        ${appIconHtml(c)}
        <div class="cw-name-col">
          <div class="cw-name-top">
            <button class="btn-docker-name-link clickable-container-name" data-id="${id}" data-name="${name}" title="${escapeHtml(tooltip)}">${escapeHtml(shown)}</button>
            ${hwHtml}
            ${updateBadge}
            ${weaknessBadgeHtml(c)}
          </div>
          ${sub}${image}${c.kept_html || ''}
        </div>
      </div>
    </td>
    <td class="docker-telemetry-cell">${telemHtml}</td>
    <td class="docker-ports-cell">${portsHtml}</td>
    <td class="docker-status-cell">${statusHtml}</td>
    <td class="docker-open-cell">${openHtml}</td>
    <td class="docker-actions-cell"><div class="docker-actions-btn-group">${mainBtn}${moreBtn}</div></td>
    ${c.kept_html ? `<td class="docker-kept-cell">${c.kept_html}</td>` : ''}
  `;
}

/**
 * Creates a brand new <tr> container row element conforming to AGENTS.md §1.3.
 */
export function createContainerRow(c, currentHost, updateInfo = null) {
  const tr = document.createElement('tr');
  const key = c.id || c.name || '';
  tr.dataset.key = key;
  tr.dataset.id = c.id || '';
  tr.dataset.name = c.name || '';
  tr.dataset.state = c.state || '';
  const hasUpdate = updateInfo?.has_update ? '1' : '0';
  tr.dataset.hasUpdate = hasUpdate;
  tr.dataset.dbUpgrade = updateInfo?.database_upgrade ? '1' : '0';
  tr.dataset.rowSig = computeContainerRowSignature(c, updateInfo);
  tr.innerHTML = buildContainerRowInner(c, currentHost, updateInfo);
  if (_selectedContainerIds.has(c.id)) {
    tr.classList.add('docker-row-selected');
  }
  return tr;
}

/**
 * Updates an existing <tr> row element in place, honoring AGENTS.md §1.3.
 */
export function updateContainerRow(tr, c, currentHost, updateInfo = null) {
  const hasUpdate = Boolean(updateInfo?.has_update);
  const prevHasUpdate = tr.dataset.hasUpdate === '1';
  const newSig = computeContainerRowSignature(c, updateInfo);

  tr.dataset.id = c.id || '';
  tr.dataset.name = c.name || '';

  // Synchronize selection state on the row
  const isChecked = _selectedContainerIds.has(c.id);
  const chk = tr.querySelector('.docker-row-select');
  if (chk && chk.checked !== isChecked) {
    chk.checked = isChecked;
  }
  if (isChecked) {
    tr.classList.add('docker-row-selected');
  } else {
    tr.classList.remove('docker-row-selected');
  }

  // Check state and signature invariants
  if (
    tr.dataset.state !== c.state ||
    prevHasUpdate !== hasUpdate ||
    tr.dataset.rowSig !== newSig ||
    !tr.children.length
  ) {
    tr.dataset.state = c.state || '';
    tr.dataset.hasUpdate = hasUpdate ? '1' : '0';
    tr.dataset.dbUpgrade = updateInfo?.database_upgrade ? '1' : '0';
    tr.dataset.rowSig = newSig;
    tr.innerHTML = buildContainerRowInner(c, currentHost, updateInfo);
    if (isChecked) {
      tr.classList.add('docker-row-selected');
    }
    return;
  }

  // Fast-path in-place telemetry update if inner HTML is already stable: only the cells that changed
  patchContainerRow(tr, c);
}

/** The live numbers of a row drawn before: the load and the state's words, nothing else is touched. */
export function patchContainerRow(tr, c) {
  const telemCell = tr.querySelector('.docker-telemetry-cell');
  if (telemCell) {
    const telem = telemetryText(c);
    const cpuEl = telemCell.querySelector('.telem-cpu');
    const memEl = telemCell.querySelector('.telem-mem');
    if (telem && cpuEl && memEl) {
      if (cpuEl.textContent !== telem.cpu) cpuEl.textContent = telem.cpu;
      if (memEl.textContent !== telem.mem) memEl.textContent = telem.mem;
    } else if (telem) {
      telemCell.innerHTML = `<span class="docker-telemetry-pill"><span class="telem-cpu">${telem.cpu}</span><span class="cw-dot" aria-hidden="true">•</span><span class="telem-mem">${telem.mem}</span></span>`;
    } else if (cpuEl) {
      telemCell.innerHTML = DASH;
    }
  }

  const statusText = tr.querySelector('.docker-status-text');
  const said = conditionView(c).why || statusLine(c);
  if (statusText && statusText.textContent !== said) statusText.textContent = said;
  const condition = tr.querySelector('.docker-condition');
  if (condition && condition.getAttribute('title') !== (c.status || ''))
    condition.setAttribute('title', c.status || '');
}

/**
 * Synchronizes horizontal scrolling between a table container and auxiliary top/bottom scrollbars.
 * Ensures that users at the top of long container lists immediately see and can use horizontal scrollbars.
 */
export function initSynchronizedTableScrollbars(tableWrapEl, topScrollEl, stickyScrollEl) {
  if (!tableWrapEl) return { update: () => {}, destroy: () => {} };

  if (tableWrapEl._syncScrollbarsController) {
    tableWrapEl._syncScrollbarsController.update();
    return tableWrapEl._syncScrollbarsController;
  }

  const topInner = topScrollEl
    ? topScrollEl.querySelector('.docker-table-top-scroll-inner') || topScrollEl.firstElementChild
    : null;
  const stickyInner = stickyScrollEl
    ? stickyScrollEl.querySelector('.docker-table-sticky-scroll-inner') || stickyScrollEl.firstElementChild
    : null;

  let isSyncing = false;
  let rafId = null;

  function update() {
    const table = tableWrapEl.querySelector('table');
    if (!table) return;

    const scrollWidth = Math.max(table.scrollWidth || 0, table.offsetWidth || 0, tableWrapEl.scrollWidth || 0);
    const clientWidth = tableWrapEl.clientWidth || 0;
    const needsScroll = clientWidth > 0 && scrollWidth > clientWidth + 3;

    if (topScrollEl && topInner) {
      if (needsScroll) {
        topInner.style.width = `${scrollWidth}px`;
        topScrollEl.style.display = 'block';
        topScrollEl.scrollLeft = tableWrapEl.scrollLeft;
      } else {
        topScrollEl.style.display = 'none';
      }
    }

    if (stickyScrollEl && stickyInner) {
      if (needsScroll) {
        stickyScrollEl.style.display = 'block';
        // the bar may be as wide as the window rather than the table: the same scroll range
        const barWidth = stickyScrollEl.clientWidth || clientWidth;
        stickyInner.style.width = `${scrollWidth - clientWidth + barWidth}px`;
        stickyScrollEl.scrollLeft = tableWrapEl.scrollLeft;
      } else {
        stickyScrollEl.style.display = 'none';
      }
    }
  }

  const syncFrom = (source, targets) => {
    if (isSyncing) return;
    isSyncing = true;
    const pos = source.scrollLeft;
    for (const t of targets) {
      if (t && t.scrollLeft !== pos) {
        t.scrollLeft = pos;
      }
    }
    if (rafId) cancelAnimationFrame(rafId);
    rafId = requestAnimationFrame(() => {
      isSyncing = false;
    });
  };

  const onTableScroll = () => syncFrom(tableWrapEl, [topScrollEl, stickyScrollEl]);
  const onTopScroll = () => {
    if (topScrollEl) syncFrom(topScrollEl, [tableWrapEl, stickyScrollEl]);
  };
  const onStickyScroll = () => {
    if (stickyScrollEl) syncFrom(stickyScrollEl, [tableWrapEl, topScrollEl]);
  };

  tableWrapEl.addEventListener('scroll', onTableScroll, { passive: true });
  if (topScrollEl) topScrollEl.addEventListener('scroll', onTopScroll, { passive: true });
  if (stickyScrollEl) stickyScrollEl.addEventListener('scroll', onStickyScroll, { passive: true });

  let resizeObserver = null;
  let roRaf = 0;
  if (typeof ResizeObserver !== 'undefined') {
    const table = tableWrapEl.querySelector('table');
    let lastWrapW = tableWrapEl.clientWidth || 0;
    let lastScrollW = tableWrapEl.scrollWidth || 0;
    let lastTableW = table ? table.clientWidth || 0 : 0;
    const flushResize = () => {
      roRaf = 0;
      if (!tableWrapEl.isConnected) return;
      update();
    };
    resizeObserver = new ResizeObserver(() => {
      const wrapW = tableWrapEl.clientWidth || 0;
      const scrollW = tableWrapEl.scrollWidth || 0;
      const tableW = table ? table.clientWidth || 0 : 0;
      if (wrapW === lastWrapW && scrollW === lastScrollW && tableW === lastTableW) return;
      lastWrapW = wrapW;
      lastScrollW = scrollW;
      lastTableW = tableW;
      if (roRaf) return;
      if (typeof requestAnimationFrame === 'function') roRaf = requestAnimationFrame(flushResize);
      else flushResize();
    });
    resizeObserver.observe(tableWrapEl);
    if (table) resizeObserver.observe(table);
  }

  // Initial update
  update();

  const controller = {
    update,
    destroy() {
      tableWrapEl.removeEventListener('scroll', onTableScroll);
      if (topScrollEl) topScrollEl.removeEventListener('scroll', onTopScroll);
      if (stickyScrollEl) stickyScrollEl.removeEventListener('scroll', onStickyScroll);
      if (resizeObserver) resizeObserver.disconnect();
      resizeObserver = null;
      if (roRaf && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(roRaf);
      roRaf = 0;
      if (rafId) cancelAnimationFrame(rafId);
      rafId = null;
      delete tableWrapEl._syncScrollbarsController;
    },
  };

  tableWrapEl._syncScrollbarsController = controller;
  return controller;
}

/**
 * Bulk start/stop/restart/delete for the selected containers, shared by Mission Control
 * and the Containers window (FE-12). `view` tells it how to redraw that view:
 * { rerender(), refresh(), updateBar() }.
 */
export async function runBulkContainerAction(action, view) {
  const selectedIds = getSelectedContainerIds();
  if (selectedIds.length === 0) {
    showToast(t('toast.no_containers_selected', 'No containers selected.'), 'info');
    return;
  }
  if (action === 'cancel') {
    clearSelectedContainers();
    view.rerender();
    view.updateBar();
    return;
  }
  const run = () => _runBulk(action, selectedIds, view);
  const count = selectedIds.length;
  if (action === 'delete') {
    // one question that names every app, then each goes through the single delete, with its
    // archive and its audit entry (SET-07). The bulk route forced every delete and asked for
    // less than a single one.
    const names = selectedIds.map(containerName);
    showDangerConfirm(
      t('docker.bulk_delete_title', 'Delete {count, plural, one {# container} other {# containers}}', { count }),
      t(
        'apv.bulk_delete_confirm',
        'Remove these apps: {names}? A copy of each app’s set-up and folders is kept under Backup first. Their folders stay where they are, and so does their unnamed storage (storage Docker made for them without a folder) unless you tick it below.',
        { names: names.join(', ') }
      ),
      (/** @type {{ticked?: boolean}|undefined} */ answer) => _deleteEach(selectedIds, view, Boolean(answer?.ticked)),
      null,
      {
        okText: t('docker.bulk_delete_ok', 'Delete'),
        cancelText: t('common.cancel', 'Cancel'),
        // the single delete's "also delete its unnamed storage", off, saying how many apps' storage goes
        tick: {
          label: t('apv.bulk_opt_anon', 'Also delete their unnamed storage'),
          note: (/** @type {boolean} */ on) =>
            on
              ? t('apv.bulk_anon_note', 'Apps whose unnamed storage is deleted too: {count}. What is in it is lost.', {
                  count,
                })
              : '',
        },
      }
    );
    return;
  }
  if (action === 'stop') {
    showConfirmToast(
      t('docker.bulk_stop_title', 'Stop {count} containers', { count }),
      t('docker.bulk_stop_confirm', 'Stop the {count} selected containers?', { count }),
      run,
      null,
      { okText: t('docker.bulk_stop_ok', 'Stop'), cancelText: t('common.cancel', 'Cancel') }
    );
    return;
  }
  await run();
}

/** The name of an app in the table, for a question about a selection; its short id when it is not drawn. */
export function containerName(cid) {
  const btn = /** @type {HTMLElement | null} */ (
    document.querySelector(`.btn-container-act[data-id="${CSS.escape(cid)}"][data-name]`)
  );
  return btn?.dataset.name || String(cid).slice(0, 12);
}

/** Removes the selected apps one by one, each as a single delete would: stopped first, archived, logged;
 *  `volumes`: their unnamed storage goes too (the tick in the question). */
async function _deleteEach(selectedIds, view, volumes = false) {
  let done = 0;
  const failed = [];
  for (const cid of selectedIds) {
    const name = containerName(cid);
    try {
      await api.delete(
        `/api/docker/containers/${encodeURIComponent(cid)}?force=true&remove_volumes=${volumes}&archive_data=true`,
        { confirmed: true }
      );
      done += 1;
    } catch (err) {
      failed.push(`${name}: ${err.message}`);
    }
  }
  if (failed.length)
    showToast(
      t('docker.bulk_delete_some', '{done} removed. Not removed: {failed}', { done, failed: failed.join('; ') }),
      'error'
    );
  else
    showToast(
      t('docker.bulk_delete_done', '{count, plural, one {# app removed.} other {# apps removed.}}', { count: done }),
      'success'
    );
  clearSelectedContainers();
  await view.refresh();
  view.updateBar();
}

async function _runBulk(action, selectedIds, view) {
  try {
    showToast(bulkSaid(action, 'doing', { count: selectedIds.length }), 'info');
    const res = await api.post('/api/docker/containers/bulk-action', {
      action,
      container_ids: selectedIds,
    });
    const successful = res.successful || 0;
    const total = res.total || selectedIds.length;
    showToast(bulkSaid(action, 'done', { successful, total }), successful === total ? 'success' : 'warn');
    clearSelectedContainers();
    await view.refresh();
    view.updateBar();
  } catch (err) {
    showToast(bulkSaid(action, 'failed', { error: err.message }), 'error');
  }
}
