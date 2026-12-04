/**
 * A small world map drawn here, with a marker where a photo was taken. No map tiles are fetched
 * from the internet: the outline is a rough sketch of the continents (equirectangular, about
 * five degrees of detail), enough to see the place at a glance. "Open in a map" links to a full map.
 */

// [lon, lat] corners, clockwise; rough on purpose
const LAND = [
  // North America
  [
    [-168, 66],
    [-156, 71],
    [-128, 70],
    [-95, 72],
    [-80, 70],
    [-64, 60],
    [-55, 50],
    [-67, 44],
    [-76, 35],
    [-81, 26],
    [-82, 30],
    [-90, 29],
    [-97, 26],
    [-97, 20],
    [-87, 21],
    [-83, 10],
    [-78, 8],
    [-92, 15],
    [-105, 20],
    [-112, 30],
    [-117, 33],
    [-124, 40],
    [-124, 48],
    [-135, 58],
    [-150, 60],
    [-165, 60],
  ],
  // Greenland
  [
    [-73, 78],
    [-45, 82],
    [-20, 80],
    [-20, 70],
    [-43, 60],
    [-53, 66],
    [-58, 75],
  ],
  // South America
  [
    [-80, 8],
    [-72, 12],
    [-60, 10],
    [-50, 0],
    [-35, -6],
    [-39, -15],
    [-48, -26],
    [-58, -38],
    [-65, -42],
    [-68, -52],
    [-72, -50],
    [-74, -40],
    [-71, -30],
    [-70, -18],
    [-76, -12],
    [-81, -5],
  ],
  // Africa
  [
    [-17, 21],
    [-10, 30],
    [-6, 36],
    [10, 37],
    [20, 32],
    [32, 31],
    [35, 27],
    [43, 12],
    [51, 12],
    [40, -5],
    [40, -15],
    [35, -25],
    [28, -33],
    [20, -35],
    [17, -29],
    [12, -17],
    [13, -5],
    [9, 4],
    [-7, 4],
    [-15, 10],
    [-17, 15],
  ],
  // Europe and Asia
  [
    [-9, 37],
    [-9, 43],
    [-2, 44],
    [-5, 48],
    [2, 51],
    [8, 54],
    [10, 58],
    [5, 62],
    [15, 69],
    [25, 71],
    [40, 67],
    [60, 69],
    [80, 73],
    [100, 77],
    [120, 73],
    [140, 72],
    [160, 70],
    [180, 68],
    [180, 65],
    [165, 60],
    [160, 55],
    [142, 54],
    [135, 43],
    [129, 35],
    [122, 31],
    [121, 25],
    [110, 20],
    [105, 10],
    [100, 3],
    [98, 15],
    [92, 21],
    [88, 22],
    [80, 15],
    [77, 8],
    [72, 20],
    [66, 25],
    [57, 25],
    [56, 24],
    [59, 22],
    [52, 16],
    [43, 13],
    [35, 28],
    [35, 33],
    [36, 36],
    [27, 37],
    [26, 40],
    [23, 37],
    [20, 40],
    [13, 45],
    [16, 38],
    [9, 44],
    [3, 43],
  ],
  // Great Britain
  [
    [-6, 50],
    [2, 51],
    [0, 55],
    [-3, 59],
    [-6, 57],
  ],
  // Japan
  [
    [130, 31],
    [136, 34],
    [141, 37],
    [142, 43],
    [140, 41],
    [136, 36],
    [131, 34],
  ],
  // Australia
  [
    [114, -22],
    [122, -18],
    [130, -12],
    [137, -12],
    [142, -11],
    [146, -19],
    [153, -26],
    [150, -37],
    [141, -38],
    [131, -31],
    [116, -35],
    [114, -28],
  ],
  // Antarctica
  [
    [-180, -72],
    [-120, -73],
    [-60, -64],
    [0, -70],
    [60, -67],
    [120, -66],
    [180, -72],
    [180, -90],
    [-180, -90],
  ],
];

const W = 360;
const H = 180;
const x = (/** @type {number} */ lon) => (lon + 180) * (W / 360);
const y = (/** @type {number} */ lat) => (90 - lat) * (H / 180);

let _landPath = '';
function landPath() {
  if (!_landPath) {
    _landPath = LAND.map(
      (poly) => `M${poly.map(([lon, lat]) => `${Math.round(x(lon))} ${Math.round(y(lat))}`).join('L')}Z`
    ).join('');
  }
  return _landPath;
}

/** The map as SVG markup, with the marker at lat/lon. */
export function worldMapSvg(/** @type {number} */ lat, /** @type {number} */ lon) {
  const mx = Math.round(x(Math.max(-180, Math.min(180, lon))) * 10) / 10;
  const my = Math.round(y(Math.max(-90, Math.min(90, lat))) * 10) / 10;
  const grid =
    [-60, -30, 0, 30, 60].map((l) => `M0 ${y(l)}H${W}`).join('') +
    [-120, -60, 0, 60, 120].map((l) => `M${x(l)} 0V${H}`).join('');
  return `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="xMidYMid meet" aria-hidden="true" focusable="false"><rect class="iv-map-sea" width="${W}" height="${H}" rx="8"/><path class="iv-map-grid" d="${grid}"/><path class="iv-map-land" d="${landPath()}"/><circle class="iv-map-halo" cx="${mx}" cy="${my}" r="9"/><circle class="iv-map-dot" cx="${mx}" cy="${my}" r="3.6"/></svg>`;
}

/**
 * The map with many places (the Photos app's map): a dot per place, larger for more photos, each
 * marked with data-key so a click can open that place's photos.
 * @param {{key: string, lat: number, lon: number, count: number, place?: string}[]} points
 */
export function worldMapPointsSvg(points) {
  const most = Math.max(1, ...points.map((p) => p.count || 1));
  const dots = points
    .map((p) => {
      const mx = Math.round(x(Math.max(-180, Math.min(180, p.lon))) * 10) / 10;
      const my = Math.round(y(Math.max(-90, Math.min(90, p.lat))) * 10) / 10;
      const r = Math.round((2.4 + 5 * Math.sqrt((p.count || 1) / most)) * 10) / 10;
      const key = String(p.key).replace(/[^0-9:-]/g, '');
      return `<circle class="iv-map-halo" cx="${mx}" cy="${my}" r="${r + 2}"/><circle class="iv-map-dot" data-key="${key}" cx="${mx}" cy="${my}" r="${r}"/>`;
    })
    .join('');
  return `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="xMidYMid meet" aria-hidden="true" focusable="false"><rect class="iv-map-sea" width="${W}" height="${H}" rx="8"/><path class="iv-map-land" d="${landPath()}"/>${dots}</svg>`;
}
