// The phone test of this NAS's own remote access server (frontend/port-test/index.html): the words,
// then the test itself, which is the setup window's part (components/hs-port-test.js).
import { initI18n } from './i18n.js';

initI18n()
  .then(() => import('./components/hs-port-test.js'))
  .then((m) => m.start())
  .catch(() => {});
