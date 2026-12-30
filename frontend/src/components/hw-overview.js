/**
 * Hardware -> Overview (owner, 30 Nov): the basics of this NAS from the live stats, and which of the
 * hardware with a tab of its own (fans, front screen, LED bar, Copy button) Kiboto found.
 */
import { t } from '../i18n.js';
import { formatFixed } from '../format.js';
import { KibotoEventBus } from '../event-bus.js';

/** Rows of [id, label, value] for what the stats say; words are the processor and graphics in words. */
export function hardwareFacts(stats, words = {}) {
  const s = stats || {};
  const out = [];
  if (words.processor) out.push(['processor', t('hw.f_processor', 'Processor'), words.processor]);
  const mem = Number(s.mem?.total_gb) || 0;
  if (mem) out.push(['memory', t('hwo.memory', 'Memory'), t('hwo.gb', '{n} GB', { n: formatFixed(mem, 0) })]);
  const mb = s.motherboard || {};
  const board = `${mb.vendor || ''} ${mb.board || ''}`.trim();
  if (board) out.push(['board', t('hw.f_board', 'Mainboard'), board]);
  if (words.graphics) out.push(['graphics', t('hw.f_graphics', 'Graphics'), words.graphics]);
  if (s.npu?.name) out.push(['npu', t('hwo.ai_chip', 'AI chip'), String(s.npu.name)]);
  const disks = (Array.isArray(s.disks) ? s.disks : []).filter(Boolean);
  const hdd = disks.filter((d) => !d.is_nvme).length;
  const nvme = disks.length - hdd;
  if (disks.length) {
    const said = [
      hdd ? t('hwo.n_drives', '{n, plural, one {# drive} other {# drives}}', { n: hdd }) : '',
      nvme ? t('hwo.n_fast', '{n, plural, one {# fast drive (NVMe)} other {# fast drives (NVMe)}}', { n: nvme }) : '',
    ];
    out.push(['drives', t('hwo.drives', 'Drives'), said.filter(Boolean).join(' · ')]);
  }
  return out;
}

/** Which hardware with its own tab this machine has, from the live stats. */
export function hardwarePresent(stats) {
  const s = stats || {};
  const p = s.peripherals || {};
  const h = s.hardware || {};
  const fans = Array.isArray(s.fans) ? s.fans : [];
  const slots = s.media_slots || {};
  return {
    fans: Boolean(fans.length && (s.fan_control?.driver_mode !== 'none' || fans.some((rpm) => rpm > 0))),
    lcd: Boolean(p.fb_active || h.has_lcd || s.lcd?.page !== undefined),
    led: Boolean(p.led_ready || h.has_mcu || p.led_port || h.is_zettlabs), // as the Front panel's light
    copy: Boolean(slots.sd?.dev || slots.tf?.dev || h.has_copy_button),
  };
}

const FOUND = () => [
  ['fans', t('hw.sec_fans', 'Fans')],
  ['lcd', t('hw.sec_screen', 'Front screen')],
  ['led', t('hwo.tab_led', 'LED bar')],
  ['copy', t('hwo.tab_copy', 'Copy button')],
];

function el(doc, tag, cls, text) {
  const n = doc.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined) n.textContent = text;
  return n;
}

/** Draws the Overview's facts and the hardware found; false when the page is not there. */
export function renderHardwareOverview(stats, words = {}, has = hardwarePresent(stats), doc = document) {
  const facts = doc.getElementById('hw-overview-facts');
  if (!facts) return false;
  facts.replaceChildren(
    ...hardwareFacts(stats, words).map(([id, label, value]) => {
      const li = el(doc, 'li', 'hwo-fact');
      li.dataset.fact = id;
      li.append(el(doc, 'span', 'hwo-label', label), el(doc, 'strong', 'hwo-value', value));
      return li;
    })
  );
  const found = doc.getElementById('hw-overview-found');
  if (found) {
    const items = FOUND().filter(([id]) => has[id]);
    found.replaceChildren(
      ...(items.length
        ? items.map(([id, label]) => {
            const li = el(doc, 'li', 'hwo-chip', label);
            li.dataset.found = id;
            return li;
          })
        : [el(doc, 'li', 'hwo-none', t('hwo.none', 'No fans, front screen, LED bar or Copy button were found.'))])
    );
  }
  renderHardwareJumpCards(stats, has, doc);
  return true;
}

/**
 * Renders calm summary jump cards in Settings -> Hardware pointing to Front Panel,
 * Cooling & Fans, and Drive Health without reparenting DOM across windows.
 */
export function renderHardwareJumpCards(stats, has = hardwarePresent(stats), doc = document) {
  const mount = doc.getElementById('hw-overview-jumps');
  if (!mount) return false;
  const s = stats || {};
  const cards = [];

  if (has.lcd || has.led || has.copy) {
    const parts = [
      has.lcd ? t('hw.sec_screen', 'Front screen') : '',
      has.led ? t('front.light', 'Front light') : '',
      has.copy ? t('hwo.tab_copy', 'Copy button') : '',
    ].filter(Boolean);
    cards.push({
      id: 'front-panel',
      title: t('front.title', 'Front Panel'),
      summary: parts.join(' · '),
      actionLabel: t('hwo.jump_front', 'Open Front Panel ›'),
      onClick: () => {
        import('./front-screen-app.js').then((m) => m.openFrontScreenApp({ tab: 'screen' })).catch(() => {});
      },
    });
  }

  if (has.fans) {
    const fans = Array.isArray(s.fans) ? s.fans.filter((r) => Number(r) > 0) : [];
    const fanText = fans.length
      ? t('hwo.fans_running', '{count, plural, one {# fan running} other {# fans running}}', { count: fans.length })
      : t('hw.sec_fans_desc', 'How fast the fans run now, the curve they follow and fan stop while the drives sleep.');
    cards.push({
      id: 'fans',
      title: t('hw.sec_fans', 'Fans'),
      summary: fanText,
      actionLabel: t('hwo.jump_fans', 'Manage Fans ›'),
      onClick: () => {
        const fansTab = /** @type {HTMLElement | null} */ (doc.getElementById('mgmt-tab-hw-fans'));
        if (fansTab && !fansTab.hidden) fansTab.click();
        else /** @type {any} */ (window).openManagementWindow?.('mgmt-pane-hardware-fans');
      },
    });
  }

  const disks = (Array.isArray(s.disks) ? s.disks : []).filter(Boolean);
  if (disks.length) {
    const temps = disks.map((d) => Number(d.temp)).filter((n) => Number.isFinite(n) && n > 0);
    const maxTemp = temps.length ? Math.max(...temps) : null;
    const driveSummary = maxTemp
      ? t('hwo.drives_temp', '{count, plural, one {# drive} other {# drives}} · hottest {temp} °C', {
          count: disks.length,
          temp: Math.round(maxTemp),
        })
      : t('hwo.n_drives', '{n, plural, one {# drive} other {# drives}}', { n: disks.length });
    cards.push({
      id: 'drives',
      title: t('dh.title', 'Drive Health'),
      summary: driveSummary,
      actionLabel: t('hwo.jump_drives', 'Open Drive Health ›'),
      onClick: () => KibotoEventBus.emit('app:open', { id: 'drive-health' }),
    });
  }

  if (!cards.length) {
    mount.replaceChildren();
    mount.hidden = true;
    return false;
  }

  mount.hidden = false;
  mount.replaceChildren(
    ...cards.map((c) => {
      const card = el(doc, 'div', 'hwo-jump-card');
      card.dataset.hwJump = c.id;
      const body = el(doc, 'div', 'hwo-jump-copy');
      body.append(el(doc, 'strong', 'hwo-jump-title', c.title), el(doc, 'span', 'hwo-jump-summary', c.summary));
      const btn = /** @type {HTMLButtonElement} */ (
        el(doc, 'button', 'btn-pill-toggle is-small is-ghost', c.actionLabel)
      );
      btn.type = 'button';
      btn.dataset.hwJumpBtn = c.id;
      btn.addEventListener('click', c.onClick);
      card.append(body, btn);
      return card;
    })
  );
  return true;
}
