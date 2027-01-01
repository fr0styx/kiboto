/**
 * The file viewer (~160 kB) loads the first time a file is opened, not with the page (PERF-5).
 * Until then window.openFilePreviewModal is a stub that loads it; the module replaces the
 * stub with the real function when it loads.
 */
let _loading = null;

export function loadFilePreview() {
  if (!_loading) {
    _loading = import('./components/file-preview-modal.js');
    _loading.catch(() => {
      _loading = null; // allow a retry, e.g. after a network blip
    });
  }
  return _loading;
}

// A video opens in the Videos app, in a window of its own (.ts only through the viewer: it is
// also TypeScript); a sleeping-disk preview from search stays in the viewer, so the disk sleeps on
const VIDEO_NAME = /\.(mp4|m4v|mkv|webm|mov|avi|m2ts|mts|wmv|mpe?g|3gp|ogv)$/i;

export function opensInVideos(path, name, aiMeta = null) {
  return VIDEO_NAME.test(name || path || '') && !(aiMeta && aiMeta.standbySafe);
}

// Keep deleted files in read-only Quick Look, even videos. Never list the raw bin as a gallery.
export function openTrashPreview(path, name, version = undefined) {
  return loadFilePreview().then((m) => m.openInViewer(path, name, { trash: true, version }, []));
}

export function openFilePreview(...args) {
  const [path, name, aiMeta, fileList] = args;
  if (opensInVideos(path, name, aiMeta)) {
    return import('./components/videos/videos-app.js').then((m) => m.openFromFiles(path, name, fileList));
  }
  return loadFilePreview().then((m) => m.openFilePreviewModal(...args));
}

if (typeof window !== 'undefined' && typeof window.openFilePreviewModal !== 'function') {
  window.openFilePreviewModal = (...args) => openFilePreview(...args);
}
