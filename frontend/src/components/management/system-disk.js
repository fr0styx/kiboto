/**
 * Settings › System › System disk (Kiboto OS): how full the disk Kiboto and Debian are on is, what the
 * clean-up would remove with what really comes free, and the switch for doing it by itself.
 * Backed by GET /api/system/disk, POST /api/system/disk/clean and PUT /api/system/disk/by-itself.
 */
import { api } from '../../api.js';
import { formatBytes, formatDate, formatPercent, formatTime } from '../../format.js';
import { html } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { serverSaid } from '../../server-text.js';
import { showConfirmToast, showToast } from '../../toast.js';
import { stateBlock } from '../state-block.js';

import { mountDiskActions } from './system-disk-actions.js';

await loadTexts('sysdisk');

const DAY = 86400;
const KEPT = 5; // copies of the system that are kept (boot_environments.MAX_BOOT_ENVS)

/** "2.6 GB" and "137 GB": a disk's size as its maker counts it, no decimals once it is large. */
const size = (n) => formatBytes(n, { si: true, decimals: n >= 10e9 ? 0 : 1 });
const amount = (n, about) => (about && n > 0 ? t('sysdisk.about', 'about {size}', { size: size(n) }) : size(n));
const day = (ts) => {
  const year = new Date(ts * 1000).getFullYear() === new Date().getFullYear() ? {} : { year: 'numeric' };
  return formatDate(ts, /** @type {Intl.DateTimeFormatOptions} */ ({ day: 'numeric', month: 'long', ...year }));
};
const itemOf = (seen, id) =>
  (seen.items || []).find((i) => i.id === id) || { id, count: 0, bytes: 0, held: 0, about: false, copies: 0 };

const CHECK = html`<svg class="sdk-check" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5" /></svg>`;
const ALERT = html`<svg class="sdk-check" viewBox="0 0 24 24" aria-hidden="true">
  <path d="M12 4l9 16H3z" />
  <path d="M12 10v4M12 17v.5" />
</svg>`;

/** Why the clean-up can't start now; '' when it can. */
export function waitSaid(why) {
  const said = {
    debian: () =>
      t('sysdisk.wait_debian', 'Debian’s updates are being installed. The clean-up can start when they are finished.'),
    kiboto: () => t('sysdisk.wait_kiboto', 'Kiboto is changing its own files. Try again in a few minutes.'),
    copy: () =>
      t(
        'sysdisk.wait_copy',
        'This start is from a copy of the system, so nothing is removed. Restart to return to the current system first.'
      ),
    promote: () =>
      t('sysdisk.wait_promote', 'A copy becomes the main system at the next start. The clean-up can start after that.'),
    disk: () =>
      t('sysdisk.wait_disk', 'The system disk could not be read just now, so nothing is removed. Try again later.'),
    offline: () =>
      t('sysdisk.wait_offline', 'The packages from the installation are still needed. The clean-up can start later.'),
  };
  return why ? (said[why] || said.kiboto)() : '';
}

function driveName(drive) {
  if (!drive?.size) return t('machine.system_disk', 'System disk');
  const of = { size: formatBytes(drive.size, { si: true, decimals: 0 }) };
  if (drive.kind === 'nvme') return t('sysdisk.drive_nvme', 'NVMe SSD, {size}', of);
  if (drive.kind === 'ssd') return t('sysdisk.drive_ssd', 'SSD, {size}', of);
  if (drive.kind === 'virtual') return t('sysdisk.drive_virtual', 'Virtual disk, {size}', of);
  return t('sysdisk.drive_hdd', 'Hard drive, {size}', of);
}

function driveLine(drive) {
  const at = drive?.place;
  return [
    at &&
      (at.kind === 'm2'
        ? t('sysdisk.place_m2', 'M.2 slot {n}', { n: at.slot })
        : t('sysdisk.place_bay', 'Bay {n}', { n: at.slot })),
    drive?.count > 1 && t('sysdisk.drives', '{n, plural, one {# drive} other {# drives}}', { n: drive.count }),
    drive && drive.worn !== null && drive.worn !== undefined
      ? t('sysdisk.worn', '{pct} worn', { pct: formatPercent(drive.worn) })
      : '',
  ]
    .filter(Boolean)
    .join(' · ');
}

/** Whether the disk stays nearly full whatever the clean-up removes. */
export function staysFull(seen) {
  const { used = 0, free = 0 } = seen.disk || {};
  const goes = seen.done ? 0 : seen.bytes || 0;
  return used + free > 0 && (used - goes) / (used + free) >= (seen.full_at || 85) / 100;
}

function diskCard(seen) {
  const { used = 0, free = 0, pct = 0 } = seen.disk || {};
  const all = used + free || 1;
  const goes = seen.done ? 0 : Math.min(seen.bytes || 0, used);
  const { drive } = seen;
  const known = drive?.verdict && drive.verdict !== 'unknown';
  const full = t('sysdisk.full', '{pct} full', { pct: formatPercent(pct) });
  const line = driveLine(drive);
  return html`<section class="sth-card sdk-disk" data-tone="${staysFull(seen) ? 'crit' : 'ok'}">
    <div class="sth-card-head">
      <div>
        <h3 class="sth-card-title">${driveName(drive)}</h3>
        ${line ? html`<p class="sth-muted">${line}</p>` : ''}
      </div>
      ${known ? html`<span class="sdk-pill" data-verdict="${drive.verdict}">${t(`dh.label.${drive.label_key}`, drive.label)}</span>` : ''}
    </div>
    <div class="sdk-bar" role="img" aria-label="${full}">
      <span class="sdk-used" data-share="${((used - goes) / all) * 100}"></span>
      ${goes ? html`<span class="sdk-goes" data-share="${(goes / all) * 100}"></span>` : ''}
    </div>
    <p class="sdk-legend">
      <span><i class="sdk-used"></i>${t('sysdisk.in_use', 'In use {size}', { size: size(used) })}</span>
      ${goes ? html`<span><i class="sdk-goes"></i>${t('sysdisk.can_go', '{size} of it can go', { size: amount(goes, seen.about) })}</span>` : ''}
      <span><i></i>${t('sysdisk.free', '{size} free', { size: size(free) })}</span>
      <strong>${full}</strong>
    </p>
  </section>`;
}

const row = (title, note, value) =>
  html`<li>
    <span><strong>${title}</strong><span class="sth-muted">${note}</span></span>
    <span class="sdk-size">${value}</span>
  </li>`;

/** What an old copy of the system holds is known only once it is gone. */
const versionsSize = (item) => {
  if (!item.count) return t('sysdisk.none', 'none');
  if (item.copies && !item.bytes) return t('sysdisk.known_after', 'known afterwards');
  return amount(item.bytes, item.about || item.copies > 0);
};

function listed(seen) {
  const packages = itemOf(seen, 'packages');
  const logs = itemOf(seen, 'logs');
  const versions = itemOf(seen, 'versions');
  const none = t('sysdisk.none', 'none');
  const packagesNote = [
    t('sysdisk.packages_note', 'Installed already, or no longer needed.'),
    packages.held >= 50e6
      ? t('sysdisk.packages_held', '{size} more is held by the copies to start from.', { size: size(packages.held) })
      : '',
  ];
  return [
    row(
      t('sysdisk.packages', 'Downloaded update packages'),
      packagesNote.filter(Boolean).join(' '),
      packages.count ? amount(packages.bytes, packages.about) : none
    ),
    row(
      t('sysdisk.logs', 'Old system logs'),
      t('sysdisk.logs_note', 'The last month stays, up to 1 GB of it, and always the last 7 days.'),
      logs.count ? amount(logs.bytes, logs.about) : none
    ),
    row(
      t('sysdisk.versions', 'Old versions'),
      versions.copies
        ? t(
            'sysdisk.copies_more',
            '{n, plural, one {One copy of the system more than the {kept} that are kept.} other {# copies of the system more than the {kept} that are kept.}}',
            { n: versions.copies, kept: KEPT }
          )
        : t('sysdisk.versions_note', 'More than 3 versions of Kiboto, or more than {kept} copies of the system.', {
            kept: KEPT,
          }),
      versionsSize(versions)
    ),
  ];
}

/** The three things as the dialog and the page after a clean-up name them; what is not there is left out. */
function named(items, note) {
  const seen = { items };
  const packages = itemOf(seen, 'packages');
  const logs = itemOf(seen, 'logs');
  const versions = itemOf(seen, 'versions');
  const from = day(logs.from || logs.to);
  const to = day(logs.to);
  return [
    packages.count &&
      row(
        t('sysdisk.n_packages', '{n, plural, one {# update package} other {# update packages}}', { n: packages.count }),
        note || t('sysdisk.packages_ask', 'Installed already, or no longer needed. Debian can download them again.'),
        amount(packages.bytes, packages.about)
      ),
    logs.count &&
      row(
        from === to
          ? t('sysdisk.logs_day', 'System logs of {day}', { day: to })
          : t('sysdisk.logs_days', 'System logs from {from} to {to}', { from, to }),
        note || t('sysdisk.logs_ask', 'Everything since {day} stays.', { day: day(logs.to + DAY) }),
        amount(logs.bytes, logs.about)
      ),
    versions.count &&
      row(
        t('sysdisk.n_versions', '{n, plural, one {# old version} other {# old versions}}', { n: versions.count }),
        note || t('sysdisk.versions_ask', 'The newest 3 of Kiboto and the newest {kept} copies stay.', { kept: KEPT }),
        versionsSize(versions)
      ),
  ].filter(Boolean);
}

/** The line beside "Clean up…": what comes free, or why it can't start. */
function footSaid(seen) {
  const copies = itemOf(seen, 'versions').copies;
  if (!seen.bytes)
    return copies
      ? t('sysdisk.frees_copy', 'What {n, plural, one {the old copy holds} other {the old copies hold}} comes free', {
          n: copies,
        })
      : t('sysdisk.frees_later', 'Nothing comes free yet: the copies to start from hold on to it');
  const what = { size: size(seen.bytes) };
  if (copies)
    return t(
      'sysdisk.frees_and_copy',
      '{size} comes free now, and what {n, plural, one {the old copy holds} other {the old copies hold}}',
      { ...what, n: copies }
    );
  return seen.about
    ? t('sysdisk.frees_about', 'About {size} comes free now', what)
    : t('sysdisk.frees', '{size} comes free now', what);
}

const cleaning = () => t('sysdisk.running', 'Cleaning up. On a very full disk this can take a few minutes.');

function roomCard(seen) {
  const any = (seen.items || []).some((i) => i.count);
  const wait = seen.running ? '' : waitSaid(seen.waits); // a clean-up that runs holds the update's lock itself
  let body;
  if (seen.done) body = named(seen.done.items, t('sysdisk.removed', 'Removed'));
  else if (any) body = listed(seen);
  else
    body = html`<li class="sdk-said">
      ${CHECK}<span
        ><strong>${t('sysdisk.nothing', 'Nothing to clean up')}</strong
        ><span class="sth-muted"
          >${t('sysdisk.nothing_note', 'What is left here is in use, or kept for going back.')}</span
        ></span
      >
    </li>`;
  const foot =
    !seen.done && any
      ? html`<div class="sdk-foot">
          <p class="sth-muted" id="sdk-foot-said" role="status" ${wait ? html`data-tone="warn"` : ''}>${wait || (seen.running ? cleaning() : footSaid(seen))}</p>
          <button
            type="button"
            class="btn-pill-toggle is-primary"
            id="sdk-clean"
            aria-describedby="sdk-foot-said"
            title="${wait}"
            ${wait || seen.running ? 'disabled' : ''}
          >
            ${t('sysdisk.clean', 'Clean up…')}
          </button>
        </div>`
      : '';
  return html`<section class="sth-box sdk-room">
    <div class="sdk-head">
      <h3 class="sth-card-title">${t('sysdisk.room', 'Make room')}</h3>
      <p class="sth-muted">
        ${
          seen.done
            ? t('sysdisk.room_done', 'This was removed just now.')
            : t(
                'sysdisk.room_note',
                'Kiboto can do without all of this. Your files, apps and settings are never part of it.'
              )
        }
      </p>
    </div>
    <ul class="sdk-rows">
      ${body}
    </ul>
    ${foot}
    <label class="sdk-foot">
      <span
        ><strong>${t('sysdisk.by_itself', 'Clean up by itself')}</strong
        ><span class="sth-muted"
          >${t('sysdisk.by_itself_note', 'Once the disk is {pct} full. You get a note saying what was removed.', {
            pct: formatPercent(seen.full_at || 85),
          })}</span
        ></span
      >
      <input type="checkbox" role="switch" class="sth-switch" id="sdk-by-itself" ${seen.by_itself ? 'checked' : ''} />
    </label>
  </section>`;
}

/** What came free, or that the disk stays nearly full: above everything else on a phone. */
function newsCard(seen) {
  const done = seen.done;
  if (done) {
    const pct = { was: formatPercent(done.before), now: formatPercent(done.after) };
    return html`<section class="sdk-news" data-tone="ok" role="status">
      ${CHECK}<span
        ><strong
          >${
            done.bytes
              ? t('sysdisk.came_free', '{size} came free', { size: amount(done.bytes, done.about) })
              : t('sysdisk.came_later', 'Removed, but nothing came free yet')
          }</strong
        ><span
          >${
            done.bytes
              ? t('sysdisk.was_now', 'The disk was {was} full and is now {now} full.', pct)
              : t('sysdisk.came_later_note', 'The copies to start from hold on to it. It comes free when they go.')
          }</span
        ></span
      >
    </section>`;
  }
  if (!staysFull(seen)) return '';
  return html`<section class="sdk-news" data-tone="crit">
    ${ALERT}<span
      ><strong>${t('sysdisk.almost_full', 'The system disk is almost full')}</strong
      ><span
        >${t(
          'sysdisk.almost_full_note',
          'The clean-up frees only a little of it. An update needs 4 GB free. The two pages below can free more.'
        )}</span
      ></span
    >
  </section>`;
}

function staysCard() {
  const lines = [
    t('sysdisk.stays_versions', 'The version that runs now, and the one before it'),
    t(
      'sysdisk.stays_copies',
      '{kept} copies to start from: the newest, and always the one from before the last Kiboto update',
      { kept: KEPT }
    ),
    t('sysdisk.stays_chosen', 'A copy you made the main system, or chose for the next start'),
    t('sysdisk.stays_yours', 'Your files, apps, settings and backups'),
  ];
  return html`<section class="sth-card">
    <h3 class="sth-card-title">${t('sysdisk.stays', 'What always stays')}</h3>
    <ul class="sdk-stays">
      ${lines.map((l) => html`<li>${CHECK}<span>${l}</span></li>`)}
    </ul>
  </section>`;
}

function lastSaid(last) {
  if (!last?.at) return '';
  const today = formatDate(last.at) === formatDate(Date.now() / 1000);
  const when = today ? t('sysdisk.today', 'today, {time}', { time: formatTime(last.at) }) : day(last.at);
  const said = { when, size: amount(last.bytes, last.about) };
  return last.by_itself
    ? t('sysdisk.last_itself', 'Last clean-up: {when}, by itself. {size} came free.', said)
    : t('sysdisk.last', 'Last clean-up: {when}. {size} came free.', said);
}

/** The whole page from what the server said; `seen.done` is a clean-up's answer, just now. */
export function systemDiskHtml(seen) {
  const link = (href, title, note) =>
    html`<a class="sth-link" href="${href}"
      ><span class="sth-link-text"><strong>${title}</strong><span class="sth-muted">${note}</span></span
      ><span class="sdk-go" aria-hidden="true">›</span></a
    >`;
  const last = seen.done ? '' : lastSaid(seen.last);
  return html`<div class="sth-col">${diskCard(seen)}${roomCard(seen)}</div>
    <div class="sth-col">
      ${newsCard(seen)} ${!seen.done && staysFull(seen) ? '' : staysCard()}
      <nav class="sth-box sth-links" aria-label="${t('sysdisk.more_room', 'More room')}">
        ${link('#/apps/settings', t('sysdisk.images', 'App images no app uses'), t('sysdisk.images_note', 'Free up space in App Center'))}
        ${link('#/settings/system/boot', t('sysdisk.copies', 'Copies to start from'), t('sysdisk.copies_note', 'Delete one you no longer need'))}
      </nav>
      ${last ? html`<p class="sth-muted">${last}</p>` : ''}
    </div>`;
}

/** What the dialog says goes, and what the button then does. */
export function askHtml(seen) {
  return String(html`<div class="sdk-ask">
    <p>${t('sysdisk.ask_goes', 'This goes, and does not come back:')}</p>
    <ul class="sdk-rows">
      ${named(seen.items)}
    </ul>
    <p>${t('sysdisk.ask_stays', 'Nothing of yours is touched, and no version you can go back to.')}</p>
  </div>`);
}

const askButton = (seen) => {
  if (!seen.bytes) return t('sysdisk.clean_now', 'Clean up');
  return t('sysdisk.free_btn', 'Free {size}', { size: amount(seen.bytes, seen.about) });
};

/**
 * Draws the page into its mount.
 * @param {HTMLElement | null} [mount]
 */
export async function renderSystemDisk(mount = document.getElementById('system-disk-mount')) {
  if (!mount) return null;
  const why = (err) => serverSaid(err?.body, err instanceof Error ? err.message : String(err));
  const again = async () => {
    await renderSystemDisk(mount);
    /** @type {HTMLElement | null} */ (mount.querySelector('#sdk-clean, [data-try-again]'))?.focus();
  };

  const clean = async (seen, button) => {
    button.disabled = true;
    button.setAttribute('aria-busy', 'true');
    /** @type {HTMLElement} */ (mount.querySelector('#sdk-foot-said')).textContent = cleaning();
    try {
      const done = await api.post('/api/system/disk/clean', {}, { confirmed: true, timeout: 0 });
      if (done.waits) {
        show({ ...seen, waits: done.waits });
        return;
      }
      show({ ...seen, disk: done.disk, done });
      /** @type {HTMLElement | null} */ (mount.querySelector('#sdk-by-itself'))?.focus();
    } catch (err) {
      showToast(t('sysdisk.failed', 'The clean-up did not finish: {why}', { why: why(err) }), 'error');
      await again();
    }
  };

  const show = (seen) => {
    const page = document.createElement('div');
    page.className = 'sth-grid sdk-page';
    page.innerHTML = String(systemDiskHtml(seen));
    for (const part of /** @type {NodeListOf<HTMLElement>} */ (page.querySelectorAll('[data-share]')))
      part.style.width = `${part.dataset.share}%`;
    const button = /** @type {HTMLButtonElement | null} */ (page.querySelector('#sdk-clean'));
    button?.addEventListener('click', () =>
      showConfirmToast(
        t('sysdisk.clean_disk', 'Clean up the system disk'),
        askHtml(seen),
        () => clean(seen, button),
        undefined,
        { allowHtml: true, destructive: false, okText: askButton(seen) }
      )
    );
    const itself = /** @type {HTMLInputElement} */ (page.querySelector('#sdk-by-itself'));
    itself.addEventListener('change', async () => {
      itself.disabled = true;
      try {
        await api.put('/api/system/disk/by-itself', { on: itself.checked });
        seen.by_itself = itself.checked;
      } catch (err) {
        itself.checked = !itself.checked;
        showToast(t('sysdisk.not_saved', 'Not saved: {why}', { why: why(err) }), 'error');
      }
      itself.disabled = false;
      itself.focus();
    });
    const slot = document.createElement('section');
    slot.className = 'sth-box sdk-head sdk-maintain';
    page.querySelector('.sth-col:last-child')?.append(slot);
    mountDiskActions(slot);
    mount.replaceChildren(page);
    mount.hidden = false;
  };

  if (!mount.firstElementChild) {
    mount.replaceChildren(stateBlock('loading'));
    mount.hidden = false;
  }
  try {
    show(await api.get('/api/system/disk'));
  } catch (err) {
    const text = t('sysdisk.read_failed', "Couldn't look at the system disk: {why}", { why: why(err) });
    mount.replaceChildren(stateBlock('failed', { text, retry: again }));
    mount.hidden = false;
  }
  return mount;
}
