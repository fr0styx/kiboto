/**
 * Desktop widget names, for the code that needs them before the widgets module loads
 * (the right-click menu). The widgets themselves load after the first paint (PERF-9).
 * Also the order of the cards: the person's list, app widgets (mkt-o) among the built-in ones.
 */
import { t } from '../i18n.js';

/** Each built-in widget's title key in the locale files, with its English words. */
export const WIDGET_NAMES = {
  clock: ['widget.clock', 'Clock'],
  ai_accelerator: ['widget.ai_accelerator', 'AI chips'],
  calendar: ['widget.calendar', 'Calendar'],
  weather: ['widget.weather', 'Weather'],
  system: ['widget.system', 'System status'],
  network: ['widget.network', 'Network IO'],
  storage: ['widget.storage', 'Storage pool'],
  uptime: ['widget.host', 'Host info'],
  drive_temp: ['widget.drive_temp', 'Drive temperatures'],
  net_dial: ['widget.net_dial', 'Network dial'],
  ups_gauge: ['widget.ups_gauge', 'UPS'],
  vms: ['widget.vms', 'Virtual machines at a glance'],
};

export function getWidgetKeyFromElement(el) {
  if (!el) return null;
  const widgetNode = el.closest ? el.closest('.desktop-widget') : null;
  if (!widgetNode || !widgetNode.id) return null;
  return widgetIdOf(widgetNode);
}

/** A widget's title in the language shown: a built-in one's from the locale files, an app's as its card says. */
export function getWidgetDisplayName(widgetKey) {
  if (!widgetKey) return t('widget.generic', 'Widget');
  if (widgetKey.startsWith('app-')) {
    const title = document.getElementById(`widget-${widgetKey}`)?.querySelector('.widget-title')?.textContent;
    return title?.trim() || t('widget.generic', 'Widget');
  }
  const name = WIDGET_NAMES[widgetKey];
  return name ? t(name[0], name[1]) : t('widget.generic', 'Widget');
}

/** The id a card's element has: widget-clock, widget-ai-accelerator, widget-app-<app>--<widget>. */
export const widgetDomId = (id) => `widget-${id.startsWith('app-') ? id : id.replace(/_/g, '-')}`;

/** The widget a card (or a Settings row) is: clock, ai_accelerator, app-<app>--<widget>. */
export function widgetIdOf(el) {
  if (el.dataset?.widgetId) return el.dataset.widgetId;
  const raw = String(el.id || '').replace(/^widget-/, '');
  return raw.startsWith('app-') ? raw : raw.replace(/-/g, '_');
}

/**
 * Puts the cards on the desktop, or the rows in Settings, in the person's order: the ones named
 * first, then the built-in ones not named, then app widgets not named (where they were before any
 * order named them). Moves nothing when they already stand so, so the keyboard order follows.
 */
export function placeWidgets(box, order) {
  const named = Array.isArray(order) ? order : [];
  const kids = /** @type {HTMLElement[]} */ ([...box.children]);
  const rank = (el, i) => {
    const at = named.indexOf(widgetIdOf(el));
    if (at >= 0) return at;
    return (widgetIdOf(el).startsWith('app-') ? 2e6 : 1e6) + i;
  };
  const sorted = kids.map((el, i) => [rank(el, i), el]).sort((a, b) => Number(a[0]) - Number(b[0]));
  if (sorted.every(([, el], i) => el === kids[i])) return false;
  for (const [, el] of sorted) box.appendChild(/** @type {HTMLElement} */ (el));
  return true;
}
