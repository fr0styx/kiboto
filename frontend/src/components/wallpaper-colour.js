/** The picture's average colour, shown under it while it loads after a hard refresh (index.html).
 *  Apart from the first page's code: wallpapers.js loads it once a new picture is in. */
export function keepColour(img) {
  const ctx = document.createElement('canvas').getContext('2d');
  if (!ctx) return;
  ctx.drawImage(img, 0, 0, 1, 1);
  const [r, g, b] = ctx.getImageData(0, 0, 1, 1).data;
  const colour = `#${((r << 16) | (g << 8) | b).toString(16).padStart(6, '0')}`;
  localStorage.setItem('kiboto_wallpaper_colour', colour);
  document.documentElement.style.setProperty('--wallpaper-colour', colour);
}
