/**
 * jsdom never loads pictures: an <img> or new Image() gets its src and nothing happens. Tests of the
 * picture viewer that need a picture to arrive call fakeImageLoads(): every src set afterwards
 * "loads" on the next timer turn with the given size, or fails when `fail(url)` says so.
 * Returns a function that puts the real src back.
 */
export function fakeImageLoads({ width = 1600, height = 1200, fail = (/** @type {string} */ _url) => false } = {}) {
  const proto = HTMLImageElement.prototype;
  const desc = /** @type {PropertyDescriptor} */ (Object.getOwnPropertyDescriptor(proto, 'src'));
  Object.defineProperty(proto, 'src', {
    configurable: true,
    enumerable: desc.enumerable,
    get() {
      return desc.get?.call(this);
    },
    set(/** @type {string} */ v) {
      desc.set?.call(this, v);
      const url = String(v);
      setTimeout(() => {
        if (this.getAttribute('src') !== url) return; // replaced meanwhile
        if (fail(url)) {
          this.dispatchEvent(new Event('error'));
          return;
        }
        Object.defineProperty(this, 'naturalWidth', { configurable: true, value: width });
        Object.defineProperty(this, 'naturalHeight', { configurable: true, value: height });
        Object.defineProperty(this, 'complete', { configurable: true, value: true });
        this.dispatchEvent(new Event('load'));
      }, 0);
    },
  });
  return () => Object.defineProperty(proto, 'src', desc);
}

/** Gives an element a layout size (jsdom has none). */
export function sizeOf(/** @type {HTMLElement} */ el, /** @type {number} */ w, /** @type {number} */ h) {
  Object.defineProperty(el, 'clientWidth', { configurable: true, value: w });
  Object.defineProperty(el, 'clientHeight', { configurable: true, value: h });
}

/** A pointer event as a finger or the mouse sends it. */
export function pointer(
  /** @type {string} */ type,
  /** @type {number} */ x,
  /** @type {number} */ y,
  { id = 1, kind = 'touch', button = 0 } = {}
) {
  return new PointerEvent(type, {
    clientX: x,
    clientY: y,
    pointerId: id,
    pointerType: kind,
    button,
    bubbles: true,
    cancelable: true,
  });
}

/**
 * A 2D canvas context where every drawing call is a recorded no-op (setup.js's mock lacks rect,
 * clip, translate and the like). Returns the calls made, as [name, ...args], and a restore function.
 */
export function fakeCanvas() {
  const proto = HTMLCanvasElement.prototype;
  const real = proto.getContext;
  /** @type {any[][]} */
  const calls = [];
  proto.getContext = /** @type {any} */ (
    function () {
      return new Proxy(
        {},
        {
          get:
            (_o, name) =>
            (/** @type {any[]} */ ...args) => {
              calls.push([name, ...args]);
            },
        }
      );
    }
  );
  return { calls, restore: () => (proto.getContext = real) };
}
