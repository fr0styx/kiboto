/** appcv-e: the container window inside an app's page ("Ports and folders", Terminal), and back. */
import { describe, it, expect, vi } from 'vitest';
import {
  embedContainerInspector,
  releaseContainerInspector,
  _resetContainerModalForTesting,
} from '../components/container-modal.js';
import { api } from '../api.js';

describe('the inspector inside an app’s page', () => {
  it('loses its title bar and the page’s tabs, then goes back as it was', async () => {
    _resetContainerModalForTesting();
    vi.spyOn(api, 'get').mockResolvedValue({
      cid: 'c1',
      overview: { id: 'c1', name: 'app', state: 'running', running: true },
      resources: {},
      mounts: [],
      ports: [],
      networks: [],
      env: [],
    });
    document.body.innerHTML = '<div id="host"></div>';
    const host = /** @type {HTMLElement} */ (document.getElementById('host'));
    await embedContainerInspector(host, 'c1', 'app', 'ports', ['overview', 'ports', 'mounts', 'env', 'edit']);
    const win = /** @type {HTMLElement} */ (document.getElementById('container-inspector-window'));
    expect(win.parentElement).toBe(host);
    expect(win.classList.contains('ci-embedded')).toBe(true);
    expect(/** @type {HTMLElement} */ (win.querySelector('#container-inspector-header')).style.display).toBe('none');
    const shown = [...win.querySelectorAll('.ci-tab-btn:not([hidden])')].map(
      (b) => /** @type {HTMLElement} */ (b).dataset.tab
    );
    expect(shown).toEqual(['overview', 'ports', 'mounts', 'env', 'edit']);
    expect(win.querySelector('.ci-tab-btn[data-tab="overview"]').textContent).toBe('Details');
    releaseContainerInspector();
    expect(win.parentElement?.id).toBe('container-inspector-overlay');
    expect(win.classList.contains('ci-embedded')).toBe(false);
    expect(/** @type {HTMLElement} */ (win.querySelector('#container-inspector-header')).style.display).toBe('flex');
    _resetContainerModalForTesting();
  });
});
