/**
 * Kiboto Reactive Event Bus
 * Extends EventTarget with ergonomic on/off/emit helper methods.
 * Debounces high-frequency telemetry events via requestAnimationFrame and pauses delivery
 * during active window drag/resize or when the tab is hidden to prevent mid-frame stutters.
 */
const COALESCED_EVENTS = new Set(['stats:updated', 'stats_tick']);

function isWindowInteracting() {
  return typeof document !== 'undefined' && Boolean(document.body?.classList?.contains('kb-window-interacting'));
}

let _lcdDirectCheck = null;

function isLcdDirectMode() {
  if (typeof _lcdDirectCheck === 'function' && _lcdDirectCheck()) return true;
  return (
    (typeof window !== 'undefined' && Boolean(window.location?.search?.includes('mode=lcd'))) ||
    (typeof document !== 'undefined' && Boolean(document.body?.classList?.contains('lcd-direct')))
  );
}

function isPageHidden() {
  return typeof document !== 'undefined' && Boolean(document.hidden) && !isLcdDirectMode();
}

class EventBus extends EventTarget {
  setLcdDirectCheck(fn) {
    _lcdDirectCheck = typeof fn === 'function' ? fn : null;
  }

  constructor() {
    super();
    this._handlerMap = new Map();
    this._rafPending = new Map();
    this._held = new Map();
    this._flushScheduled = false;

    this.on('window:interact', (detail) => {
      if (!detail || detail.active === false) {
        this._scheduleFlush();
      }
    });
    if (typeof document !== 'undefined') {
      document.addEventListener('visibilitychange', () => {
        if (!document.hidden) {
          this._scheduleFlush();
        }
      });
    }
  }

  _scheduleFlush() {
    if (this._held.size === 0) return;
    if (isWindowInteracting() || isPageHidden()) return;
    if (this._flushScheduled) return;
    const flush = () => {
      this._flushScheduled = false;
      if (this._held.size === 0) return;
      if (isWindowInteracting() || isPageHidden()) return;
      const entries = [...this._held.entries()];
      this._held.clear();
      for (const [ev, det] of entries) {
        this.dispatchEvent(new CustomEvent(ev, { detail: det }));
      }
    };
    if (typeof window !== 'undefined' && typeof window.requestAnimationFrame === 'function') {
      this._flushScheduled = true;
      window.requestAnimationFrame(flush);
    } else {
      flush();
    }
  }

  on(event, handler) {
    if (typeof handler !== 'function') return;
    const wrapped = (e) => handler(e.detail, e);
    let handlers = this._handlerMap.get(handler);
    if (!handlers) {
      handlers = new Map();
      this._handlerMap.set(handler, handlers);
    }
    handlers.set(event, wrapped);
    this.addEventListener(event, wrapped);
    return () => this.off(event, handler);
  }

  off(event, handler) {
    const handlers = this._handlerMap.get(handler);
    if (handlers && handlers.has(event)) {
      const wrapped = handlers.get(event);
      this.removeEventListener(event, wrapped);
      handlers.delete(event);
      if (handlers.size === 0) {
        this._handlerMap.delete(handler);
      }
    } else {
      this.removeEventListener(event, handler);
    }
  }

  once(event, handler) {
    if (typeof handler !== 'function') return;
    const wrapped = (e) => {
      this.off(event, handler);
      handler(e.detail, e);
    };
    let handlers = this._handlerMap.get(handler);
    if (!handlers) {
      handlers = new Map();
      this._handlerMap.set(handler, handlers);
    }
    handlers.set(event, wrapped);
    this.addEventListener(event, wrapped, { once: true });
    return () => this.off(event, handler);
  }

  emit(event, detail = null) {
    // For high-frequency telemetry events, hold during drag/resize or hidden tab,
    // otherwise coalesce to the next animation frame.
    if (COALESCED_EVENTS.has(event)) {
      if (isWindowInteracting() || isPageHidden()) {
        if (
          this._rafPending.has(event) &&
          typeof window !== 'undefined' &&
          typeof window.cancelAnimationFrame === 'function'
        ) {
          window.cancelAnimationFrame(this._rafPending.get(event));
          this._rafPending.delete(event);
        }
        this._held.set(event, detail);
        return;
      }
      this._held.delete(event);
      if (typeof window !== 'undefined' && typeof window.requestAnimationFrame === 'function') {
        if (this._rafPending.has(event)) {
          window.cancelAnimationFrame(this._rafPending.get(event));
        }
        const handle = window.requestAnimationFrame(() => {
          this._rafPending.delete(event);
          if (isWindowInteracting() || isPageHidden()) {
            this._held.set(event, detail);
            return;
          }
          this.dispatchEvent(new CustomEvent(event, { detail }));
        });
        this._rafPending.set(event, handle);
        return;
      }
    }

    this.dispatchEvent(new CustomEvent(event, { detail }));
  }

  createScope() {
    const unsubs = [];
    return {
      on: (event, handler) => {
        const unsub = this.on(event, handler);
        if (unsub) unsubs.push(unsub);
        return unsub;
      },
      once: (event, handler) => {
        const unsub = this.once(event, handler);
        if (unsub) unsubs.push(unsub);
        return unsub;
      },
      emit: (event, detail) => this.emit(event, detail),
      destroy: () => {
        while (unsubs.length > 0) {
          try {
            unsubs.pop()();
          } catch (e) {
            console.warn('[EventBus] Error destroying scoped listener:', e);
          }
        }
      },
    };
  }
}

export const KibotoEventBus = new EventBus();
export default KibotoEventBus;
