/**
 * The "Watch together" button in the player's controls. It sits in the right-hand group, before full
 * screen, and loads the panel (./together.js) the first time it is pressed, so a player that never
 * uses it pays nothing for it.
 *
 * host: {path, name, now(), duration(), playing(), play(), pause(), seek(s)} from the player.
 * slot: the player's "together" slot (player/slots.js); without one the button goes before full screen.
 */
import { html, raw } from '../../html.js';
import { t } from '../../i18n.js';
import { registerPlayerSlot } from './slots.js';

const ICON = raw(
  '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><circle cx="9" cy="8" r="3"/><circle cx="17" cy="9" r="2.5"/><path d="M3 19c0-3 2.7-5 6-5s6 2 6 5M15 14.5c2.8-.4 6 1.2 6 4.5"/></svg>'
);

export function mountTogether(root, host, load = () => import('./together.js'), slot = null) {
  const group =
    slot ||
    root.querySelector('#ql-video-fs-btn')?.parentElement ||
    root.querySelector('.quicklook-video-ctrl-group:last-child');
  if (!group) return { destroy() {} };
  const label = t('wtg.button', 'Watch together');
  const wrap = document.createElement('span');
  wrap.innerHTML = html`<button type="button" class="quicklook-vctrl-btn kbp-together-btn" id="kbp-together-btn" title="${label}" aria-label="${label}" aria-expanded="false" aria-controls="kbp-together">${ICON}</button>`;
  const btn = /** @type {HTMLButtonElement} */ (wrap.firstElementChild);
  if (slot) slot.append(btn);
  else group.insertBefore(btn, root.querySelector('#ql-video-fs-btn'));
  let panel = null;
  let loading = null;
  let gone = false;
  async function toggle(e) {
    e.stopPropagation();
    if (!panel) {
      loading = loading || load().then((m) => m.createTogether(root, host, btn));
      try {
        panel = await loading;
      } catch (err) {
        loading = null;
        console.warn('Watch together could not load:', err);
        return;
      }
      if (gone) return panel.destroy();
    }
    return panel.toggle();
  }
  btn.addEventListener('click', toggle);
  return {
    button: btn,
    /** The player closes: the session ends with it. */
    destroy() {
      gone = true;
      btn.removeEventListener('click', toggle);
      panel?.destroy();
      btn.remove();
    },
  };
}

// Every video player offers it, through the player's "together" slot (player/slots.js)
registerPlayerSlot('together', (slot, player) => {
  if (player.kind !== 'video') return undefined;
  const host = {
    path: player.path,
    name: player.name,
    now: player.now,
    duration: player.duration,
    playing: player.playing,
    play: player.play,
    pause: player.pause,
    seek: player.seekTo,
  };
  const together = mountTogether(player.root, host, undefined, slot);
  return () => together.destroy();
});
