// U13: a drive's health on the dashboard was told by colour alone (the dot, the tile's border), and a
// failing drive's warning only in a tooltip. The tile now says it in words when something is wrong, and
// a screen reader hears "Healthy" when nothing is.
import { describe, it, expect, beforeEach } from 'vitest';
import { diskTile, renderDisks, driveHealthWord } from '../components/dashboard.js';
import { state } from '../state.js';

const drive = (over = {}) => ({ name: 'sda', dev: 'sda', role: 'data', temp: 34, health: 'ok', ...over });

describe('drive health in words (U13)', () => {
  beforeEach(() => {
    document.body.innerHTML = '<div id="screen"><section class="disks card-disks" id="diskRow"></section></div>';
    state.lcdTheme = 'cyber';
  });

  it('names what is wrong, and says nothing extra on a healthy or sleeping drive', () => {
    expect(driveHealthWord(drive({ risk: 'high' }), 'ok')).toBe('Likely to fail');
    expect(driveHealthWord(drive({ risk: 'critical' }), 'crit')).toBe('Likely to fail');
    expect(driveHealthWord(drive(), 'crit')).toBe('Problem');
    expect(driveHealthWord(drive(), 'warn')).toBe('Needs a look');
    expect(driveHealthWord(drive(), 'ok')).toBe('');
    expect(driveHealthWord(drive({ risk: 'high' }), 'standby')).toBe('');
  });

  it('shows the word on the tile; the coloured dot is left out of what a screen reader hears', () => {
    const failing = diskTile(drive({ risk: 'high', health: 'warn' }));
    expect(failing.querySelector('.disk-health-word').textContent).toBe('Likely to fail');
    expect(failing.querySelector('.hdot').getAttribute('aria-hidden')).toBe('true');
    const fine = diskTile(drive());
    expect(fine.querySelector('.disk-health-word')).toBeNull();
    expect(fine.querySelector('.disk-health.sr-only').textContent).toBe('Healthy');
    expect(diskTile(drive({ standby: true })).querySelector('.disk-health')).toBeNull();
  });

  it('follows the drive as the stats update the tiles in place', () => {
    renderDisks([drive()]);
    const tile = () => document.querySelector('#diskRow .disk');
    expect(tile().querySelector('.disk-health').textContent).toBe('Healthy');
    renderDisks([drive({ health: 'crit', temp: 61 })]);
    expect(tile().querySelectorAll('.disk-health')).toHaveLength(1);
    expect(tile().querySelector('.disk-health-word').textContent).toBe('Problem');
    renderDisks([drive()]);
    expect(tile().querySelector('.disk-health-word')).toBeNull();
  });
});
