/**
 * The new machine's first screen as its board (VMCreate): where the system comes from (the catalog,
 * an own disc image, or a disk to import), a grid of the catalog's systems with filters and a search,
 * what the chosen one is and what Kiboto will do, and the Express setup: its name, size and network
 * at a glance, with the checks, so a catalog system is made and started in one click. Rules and markup
 * only; the wizard (create-wizard.js) owns the state and the buttons.
 */
import { html, raw } from '../../html.js';
import { t } from '../../i18n.js';
import { formatBytes } from '../../format.js';
import { osHue, osLetter } from './card.js';
import { networkChoices } from './edit-extra.js';
import { networkChoiceWords } from './words.js';
import { routerAbout, routerName, routerTile, routerWarnHtml } from './create-router.js';
import { catalogMatch, shelfChipsHtml, shelfOf } from './catalog-shelves.js';
import { gamingTile, mayMakeGamingPc } from './gaming-pc.js';
import { choiceCards } from './create-choices.js';

/** A first choice's title and words, as the wizard's choices word them (create-choices.js). */
const choiceCard = (id) => choiceCards().find((c) => c.id === id) || { title: '', desc: '' };
const isHaos = (e) => e?.id === 'haos' || /home assistant/i.test(String(e?.distribution || e?.name || ''));
const isCloud = (e) => e?.kind === 'cloud' || e?.category === 'cloud' || !!e?.cloud_init;
const isWindowsEntry = (e) => !!e?.guided_url || e?.category === 'windows';
const isDrivers = (e) => e?.category === 'drivers' || e?.id === 'virtio-win';

/** Which of the wizard's ways a catalog entry takes. */
export function choiceForEntry(e) {
  if (e?.id === 'opnsense') return 'router'; // the router recipe: two networks, starts first
  if (isHaos(e)) return 'haos';
  if (isCloud(e)) return 'cloud';
  if (isWindowsEntry(e)) return 'windows';
  return 'download';
}

/**
 * The systems of the grid: every catalog entry but the driver disc, and Windows 11 even when the
 * catalog has no entry for it (its installer comes from Microsoft).
 * @param {any[]} catalog
 */
export function systemTiles(catalog) {
  const list = (Array.isArray(catalog) ? catalog : []).filter((e) => e && !isDrivers(e));
  const tiles = list.map((e) => {
    const choice = choiceForEntry(e);
    return {
      key: `${choice}:${e.id}`,
      choice,
      entry: e,
      name: String(e.name || e.id),
      // the version only when the name does not say it already
      version: String(e.name || '').includes(String(e.version || '')) ? '' : String(e.version || ''),
      note: String(e.description || ''),
      group: choice === 'windows' ? 'desktop' : shelfOf(e),
    };
  });
  if (!tiles.some((x) => x.choice === 'windows'))
    tiles.push({
      key: 'windows:',
      choice: 'windows',
      entry: null,
      name: choiceCard('windows').title,
      version: '',
      note: t('vmcv.win_note', 'Bring your own licence · drivers added'),
      group: 'desktop',
    });
  if (mayMakeGamingPc()) tiles.push(gamingTile()); // Windows with a graphics card (vm_gpu)
  // a router and firewall even when the catalog has no OPNsense (pfSense from the person's own disc)
  if (!tiles.some((x) => x.choice === 'router')) tiles.push(routerTile());
  // Android from the person's own disc: Kiboto bundles and downloads none
  tiles.push({
    key: 'android:',
    choice: 'android',
    entry: null,
    name: choiceCard('android').title,
    version: '',
    note: t('vmand.note', 'Bring your own disc · Android-x86 or BlissOS'),
    group: 'desktop',
  });
  return tiles;
}

/** The tiles on a shelf ("all" for every one) and under a search: the name, version or note, and
 *  a catalog system's other names and distribution ("mint", "pfsense"). */
export function filterTiles(tiles, filter = 'all', query = '') {
  return tiles.filter(
    (x) =>
      (filter === 'all' || x.group === filter) &&
      catalogMatch({ ...x.entry, name: x.name, version: x.version, description: x.note, section: x.group }, query)
  );
}

/** True when the chosen system needs nothing more to be made and started (Express setup). */
export const expressOk = (s) => !!s.entry && (s.choice === 'download' || s.choice === 'haos');

/**
 * Where new machines are made and its free space from the last reading (GET /api/vms/household: the
 * pool offered whose machines' folder is the one in use; no drive is woken to read it), or null on a
 * NAS whose pools Kiboto does not manage or before the pool was ever read.
 * @param {any} house
 * @returns {{ pool: string, free: number } | null}
 */
export function newMachinePlace(house) {
  const at = house?.places?.machines;
  const c = (house?.choices?.places || []).find((p) => p && p.machines === at);
  const free = c?.space?.free;
  return c && typeof free === 'number' ? { pool: String(c.pool || ''), free } : null;
}

/** The checks under the Express setup: free memory, the free space where the machine is made (the
 *  disk grows up to its size there), and what is downloaded first. */
export function expressChecks(s, telemetry, place = null) {
  const out = [];
  const free = Number(telemetry?.memory_budget?.safe_headroom_gb);
  const need = Number(s.hw?.ram_gb) || 0;
  if (Number.isFinite(free) && telemetry?.memory_budget?.safe_headroom_gb != null)
    out.push(
      need <= free
        ? { tone: 'ok', text: t('vmcv.mem_ok', 'Enough memory: {need} of {free} GB free', { need, free }) }
        : { tone: 'warn', text: t('vmcv.mem_short', 'Needs {need} GB of memory, {free} GB is free', { need, free }) }
    );
  if (place && place.pool) {
    const gb = Number(s.hw?.disk_size_gb) || 0;
    const size = formatBytes(place.free);
    out.push(
      place.free >= gb * 1024 ** 3
        ? { tone: 'ok', text: t('vmcv.pool_free', '{pool} has {size} free', { pool: place.pool, size }) }
        : {
            tone: 'warn',
            text: t('vmcv.pool_tight', '{pool} has {size} free, less than the {gb} GB disk', {
              pool: place.pool,
              size,
              gb,
            }),
          }
    );
  }
  if (s.entry && !s.entry.downloaded)
    out.push({
      tone: '',
      text: t('vmcv.dl_first', 'Downloads {size} first, then starts', { size: s.entry.size_formatted || '' }),
    });
  else if (s.entry) out.push({ tone: 'ok', text: t('vmx.dl_have', 'Already on this Kiboto') });
  return out;
}

const ICONS = {
  catalog: 'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
  own: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z M12 10a2 2 0 1 0 0 4 2 2 0 0 0 0-4z',
  import: 'M12 3v12 M7 10l5 5 5-5 M4 17v3h16v-3',
};
const icon = (d) =>
  html`<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${d}"/></svg>`;

function doorsHtml(s) {
  const isos = Array.isArray(s.data?.isos) ? s.data.isos.length : 0;
  const doors = [
    {
      door: 'catalog',
      choice: '',
      on: true,
      i: ICONS.catalog,
      title: t('vmcv.door_catalog', 'From the catalog'),
      sub: t('vmcv.door_catalog_d', 'Ready-made systems, kept up to date'),
    },
    {
      door: 'own',
      choice: 'own',
      on: false,
      i: ICONS.own,
      title: t('vmcv.door_own', 'From my own disc image'),
      sub: t('vmcv.door_own_d', 'An installer you have · {n} in Disc images', { n: isos }),
    },
    {
      door: 'import',
      choice: 'import',
      on: false,
      i: ICONS.import,
      title: t('vmcv.door_import', 'Import a disk'),
      sub: t('vmcv.door_import_d', 'A disk file or a machine from another program'),
    },
  ];
  return html`<div class="vmcr-doors" role="group" aria-label="${t('vmcv.doors', 'Where the system comes from')}" data-i18n-aria-label="vmcv.doors">
    ${doors.map(
      (
        d
      ) => html`<button type="button" class="vmcr-door" data-door="${d.door}" ${d.choice ? html`data-choice="${d.choice}"` : ''} aria-pressed="${d.on ? 'true' : 'false'}">
        <span class="vmcr-door-i">${icon(d.i)}</span><span class="vmcr-door-t"><strong>${d.title}</strong><span>${d.sub}</span></span></button>`
    )}
  </div>`;
}

/** The grid of systems, as the filters and the search leave it. */
export function gridHtml(s) {
  const pick = s.pick || { filter: 'all', query: '' };
  const tiles = filterTiles(systemTiles(s.data?.catalog), pick.filter, pick.query);
  const on = (x) =>
    x.choice === s.choice &&
    !!x.gaming === !!s.gaming &&
    (!x.entry || x.choice === 'windows' || (x.entry?.id || '') === (s.entry?.id || ''));
  if (!tiles.length) return html`<p class="vmx-muted vmcr-none">${t('vmcv.sys_none', 'No system matches.')}</p>`;
  return html`${tiles.map(
    (
      x
    ) => html`<button type="button" class="vmcr-sys" data-choice="${x.choice}" data-entry="${x.entry?.id || ''}" ${x.gaming ? html`data-gaming="1"` : ''} aria-pressed="${on(x) ? 'true' : 'false'}">
      <span class="vmx-os vmcr-letter" data-hue="${osHue({ name: x.name })}" aria-hidden="true">${osLetter({ name: x.name })}</span>
      <span class="vmcr-sys-t"><strong>${x.name}</strong>${x.version ? html`<span class="vmcr-ver">${x.version}</span>` : ''}<span class="vmcr-note">${x.note}</span></span>
    </button>`
  )}`;
}

/** The choices the about box and the Express setup are drawn for. */
const SHOWN = ['download', 'cloud', 'haos', 'windows', 'android', 'router'];

/** What the chosen system is, and the steps Kiboto takes for it. */
function aboutHtml(s, planned) {
  if (!SHOWN.includes(s.choice)) return '';
  const android = s.choice === 'android';
  const windows = s.gaming ? t('vmgpu.tile', 'Gaming PC') : choiceCard('windows').title;
  const router = s.choice === 'router';
  const name = s.entry?.name || (android ? choiceCard('android').title : router ? routerName() : windows);
  const spec = s.entry?.recommended_specs || (android ? { min_vcpus: 2, min_ram_gb: 4, min_disk_gb: 32 } : {});
  const rec = [
    spec.min_vcpus ? t('vmcv.rec_cpu', '{n} CPU', { n: spec.min_vcpus }) : '',
    spec.min_ram_gb ? t('vmcv.gb', '{gb} GB', { gb: spec.min_ram_gb }) : '',
    spec.min_disk_gb ? t('vmcv.rec_disk', '{gb} GB or more', { gb: spec.min_disk_gb }) : '',
  ].filter(Boolean);
  return html`<section class="vmcr-about" aria-label="${t('vmcv.about', 'About {name}', { name })}">
    <div><h3>${t('vmcv.about', 'About {name}', { name })}</h3>
      ${router ? routerWarnHtml() : ''}
      <p>${(router && !s.entry ? routerAbout() : '') || s.entry?.description || (android ? t('vmand.about', 'Android-x86, BlissOS or a similar build, installed from a disc you bring. Kiboto bundles and downloads none.') : '') || (s.gaming ? t('vmgpu.about', 'Windows 11 with one of this Kiboto’s graphics cards, for games streamed to your computer, TV or phone. You download Windows from Microsoft.') : '') || choiceCard('windows').desc}</p>
      ${rec.length ? html`<span class="vmx-muted">${t('vmcv.rec', 'Recommended: {list}', { list: rec.join(' · ') })}</span>` : ''}</div>
    <div><h3>${t('vmcv.will', 'Kiboto will')}</h3>
      <ol class="vmcr-will">${planned.map((p) => html`<li>${p}</li>`)}</ol></div>
  </section>`;
}

/**
 * The first screen. `planned` is the wizard's plannedSteps for the choice.
 * @param {any} s the wizard's state
 * @param {string[]} planned
 */
export function pickerHtml(s, planned) {
  const pick = s.pick || { filter: 'all', query: '' };
  return html`<div class="vmcr">
    ${doorsHtml(s)}
    <div class="vmcr-bar">
      <h3>${t('vmcv.pick', 'Pick a system')}</h3>
      <span class="vmx-muted">${t('vmcv.tested', 'Tested with Kiboto')}</span>
      <span class="vmx-top-gap"></span>
      ${shelfChipsHtml([...new Set(systemTiles(s.data?.catalog).map((x) => x.group))], pick.filter, 'data-filter')}
      <label class="vmx-search vmcr-search"><span class="vmx-sr">${t('vmcv.search_sys', 'Search systems')}</span>
        <input type="search" id="vmcr-search" value="${pick.query}" placeholder="${t('vmcv.search_sys', 'Search systems')}" autocomplete="off" /></label>
    </div>
    <div class="vmcr-grid" role="group" aria-label="${t('vmcv.systems', 'Systems')}" data-i18n-aria-label="vmcv.systems">${gridHtml(s)}</div>
    ${aboutHtml(s, planned)}
    <button type="button" class="vmx-link vmcr-empty" data-choice="own">${t('vmcv.empty_machine', 'Or make an empty machine and install it later')}</button>
  </div>`;
}

const CHECK_PATHS = {
  ok: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
  warn: '<path d="M12 4l9 16H3z"/><path d="M12 10v4M12 17v.5"/>',
  '': '<path d="M12 4v11M7 10.5l5 5 5-5M5 20h14"/>',
};

/** A check's mark, as the board draws it: a tick when it is fine, a warning sign, or an arrow for what
 *  is downloaded first. */
export function checkIcon(tone) {
  return raw(
    `<svg class="vmcr-chk" viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${CHECK_PATHS[tone] ?? CHECK_PATHS['']}</svg>`
  );
}

/** The Express setup in the footer: the chips (each opens Customize) and the checks. */
export function expressHtml(s, telemetry, place = null) {
  if (!SHOWN.includes(s.choice)) return '';
  const net = networkChoices().find((n) => n.id === s.network) || { id: s.network };
  const chips = [
    [t('vmd.name_label', 'Machine name *'), s.name],
    [t('vmx.cpu', 'Processor'), t('vmcv.rec_cpu', '{n} CPU', { n: s.hw.vcpus })],
    [t('vm.memory', 'Memory'), t('vmx.ram_gb', '{gb} GB memory', { gb: s.hw.ram_gb })],
    [t('vmcv.disk', 'Disk size'), t('vmx.disk_gb', '{gb} GB disk', { gb: s.hw.disk_size_gb })],
    [t('vmx.f_network', 'Network'), networkChoiceWords(net)],
  ];
  return html`<div class="vmcr-express">
    <div class="vmcr-chips"><span class="vmcr-x">${t('vmcv.express', 'Express setup')}</span>
      ${chips.map(([k, v]) => html`<button type="button" class="vmcr-chip" data-wiz="next" aria-label="${t('vmcv.change_x', 'Change {what}: {value}', { what: k, value: v })}">${v}</button>`)}</div>
    <div class="vmcr-checks">${expressChecks(s, telemetry, place).map((c) => html`<span data-tone="${c.tone}">${checkIcon(c.tone)}${c.text}</span>`)}</div>
    ${expressOk(s) ? '' : html`<p class="vmx-muted">${t('vmcv.needs_more', 'This system needs a few answers first: Customize first asks them.')}</p>`}
    <div class="vmx-progress" hidden><progress class="vmx-progress-bar" max="100"></progress><p class="vmx-progress-words" role="status" aria-live="polite"></p></div>
  </div>`;
}
