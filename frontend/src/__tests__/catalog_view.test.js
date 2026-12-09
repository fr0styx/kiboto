import { describe, it, expect } from 'vitest';
import {
  filterCatalog,
  categoryCounts,
  catalogCardHtml,
  cardActionHtml,
  isInstalled,
  imageRepo,
} from '../components/catalog-view.js';

const apps = [
  {
    id: 'caddy',
    name: 'Caddy',
    category: 'network',
    description: 'Reverse proxy with automatic HTTPS',
    image: 'caddy:2',
    tags: ['letsencrypt'],
    default_port: 80,
  },
  {
    id: 'npm',
    name: 'Nginx Proxy Manager',
    category: 'network',
    description: 'Reverse proxy with a web UI',
    image: 'jc21/nginx-proxy-manager:latest',
    default_port: 81,
  },
  {
    id: 'immich',
    name: 'Immich',
    category: 'photos',
    description: 'Photo backup',
    image: 'ghcr.io/immich-app/immich-server:release',
    type: 'stack',
    default_port: 2283,
  },
  {
    id: 'x',
    name: 'Community app',
    category: 'utilities',
    description: 'From a source',
    image: 'foo/bar:1',
    source_name: 'Community',
    security_rating: 'review_required',
    default_port: 1,
  },
];

describe('catalog view', () => {
  it('searches every word across name, description, image, tags and category', () => {
    expect(filterCatalog(apps, 'all', 'reverse proxy').map((a) => a.id)).toEqual(['caddy', 'npm']);
    expect(filterCatalog(apps, 'all', 'letsencrypt').map((a) => a.id)).toEqual(['caddy']);
    expect(filterCatalog(apps, 'all', 'network security').map((a) => a.id)).toEqual(['caddy', 'npm']);
    expect(filterCatalog(apps, 'photos', '').map((a) => a.id)).toEqual(['immich']);
  });

  it('counts the apps of each category, for the list beside the apps', () => {
    expect(categoryCounts(apps)).toEqual({ network: 2, photos: 1, utilities: 1 });
    expect(categoryCounts([{ id: 'a' }])).toEqual({ other: 1 });
    expect(categoryCounts(null)).toEqual({});
  });

  it('marks installed apps by image, ignoring tags and registry defaults; one button per state (appui-a)', () => {
    expect(imageRepo('docker.io/library/caddy:2.8')).toBe('caddy');
    expect(isInstalled(apps[0], [{ image: 'caddy:latest' }])).toBe(true);
    expect(isInstalled(apps[1], [{ image: 'caddy:latest' }])).toBe(false);
    const div = document.createElement('div');
    const buttons = (opts) => {
      div.innerHTML = catalogCardHtml(apps[0], opts);
      return [...div.querySelectorAll('.aps-card-act :is(a, button)')].map((b) => b.textContent);
    };
    expect(buttons({ action: 'install' })).toEqual(['Install']);
    expect(buttons({ action: 'open', openUrl: 'http://nas:80/' })).toEqual(['Open']);
    expect(div.querySelector('.catalog-app-card').classList.contains('is-installed')).toBe(true);
    expect(buttons({ action: 'show' })).toEqual(['Open']);
    expect(buttons({ action: 'update' })).toEqual(['Update']);
    expect(buttons({ action: 'installing', pct: 40 })).toEqual(['Installing… 40%']);
    expect(buttons({ action: '' })).toEqual([]); // someone who can't install sees no button
    expect(div.textContent).not.toContain('Install again');
    div.innerHTML = catalogCardHtml(apps[0], { action: 'install' });
    expect(div.querySelector('.btn-deploy-app').dataset.appid).toBe('caddy');
    // the whole card opens the app's page: its name is the link
    expect(div.querySelector('.aps-card-link').getAttribute('href')).toBe('#/apps/app/caddy');
    expect(cardActionHtml(apps[0], { action: 'open' }).toString()).toContain('aps-act-show'); // open without a page
  });

  it('carries no labels: no Stack, Built-in, Community or rating chips (owner: mark only exceptions)', () => {
    const div = document.createElement('div');
    div.innerHTML = catalogCardHtml(apps[2]) + catalogCardHtml(apps[3]);
    const [immich, community] = div.querySelectorAll('.catalog-app-card');
    for (const word of ['Stack', 'Built-in', 'Read first'])
      expect(immich.textContent + community.textContent).not.toContain(word);
    expect(div.querySelectorAll('[class*="badge"]')).toHaveLength(0);
    expect(community.querySelector('.aps-mark')).toBeNull(); // no trust facts from the server: nothing said
    div.innerHTML = catalogCardHtml({ ...apps[3], trust: { source: 'community' } });
    expect(div.querySelector('.aps-mark')?.textContent).toBe('Not checked');
  });
});
