/** Coordinated looks, shown separately from the original colour-only palettes. */
export const collections = [
  { id: 'classic', skin: 'matte-ceramic', name: 'Classic', mode: 'light' },
  { id: 'paper', skin: 'ink-paper', name: 'Paper', mode: 'light' },
  { id: 'alloy', skin: 'obsidian-carbon', name: 'Alloy', mode: 'dark' },
  { id: 'snow', skin: 'liquid-glass', name: 'First Snow', mode: 'light' },
  { id: 'bloom', skin: 'soft-vinyl', name: 'Bloom', mode: 'light' },
  { id: 'tide', skin: 'neo-flat', name: 'Tide', mode: 'dark' },
  { id: 'ember', skin: 'matte-ceramic', name: 'Ember', mode: 'dark' },
  { id: 'iris', skin: 'holo-prism', name: 'Iris', mode: 'dark' },
  { id: 'grove', skin: 'matte-ceramic', name: 'Grove', mode: 'light' },
  { id: 'eclipse', skin: 'pure-visor', name: 'Eclipse', mode: 'dark' },
  { id: 'terracotta', skin: 'matte-ceramic', name: 'Terracotta', mode: 'light' },
  { id: 'fern', skin: 'anodized-glass', name: 'Fern', mode: 'dark' },
  { id: 'flax', skin: 'soft-vinyl', name: 'Flax', mode: 'light' },
];

export const collectionPicture = (id) => 'scenic-collection-' + id;
export function collectionFor(theme) {
  return collections.find((item) => item.id === theme);
}
