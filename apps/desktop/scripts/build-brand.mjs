#!/usr/bin/env node
/**
 * Builds the brand assets from the React mascot so logo, favicon and app icons
 * always match what's on screen.
 *
 *   node scripts/build-brand.mjs
 *
 * Writes:   assets/brand/dumbo-mascot.svg   (transparent logo)
 *           assets/brand/dumbo-icon.svg     (app icon tile, 1024)
 *           apps/desktop/public/favicon.svg
 * Then run: scripts/build-icons.sh          (rasterises + runs `tauri icon`)
 */
import { build } from 'esbuild';
import { mkdirSync, writeFileSync, readFileSync, rmSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));
const desktop = resolve(here, '..');
const root = resolve(desktop, '../..');
const tmp = resolve(here, '.brand-tmp.cjs');

await build({
  entryPoints: [resolve(here, 'brand-entry.tsx')],
  bundle: true,
  platform: 'node',
  format: 'cjs',
  outfile: tmp,
  jsx: 'automatic',
  loader: { '.css': 'empty' },
  external: [],
  nodePaths: [resolve(desktop, 'node_modules')],
  logLevel: 'error',
});
const { createRequire } = await import('node:module');
const { svg: raw, trayMono } = createRequire(import.meta.url)(tmp);
rmSync(tmp);

// The static markup has no stylesheet, so bake in the few rules that choose the idle face.
const STYLE = '<style>.m-grin{transform-origin:120px 138px}</style>';

const inner = raw
  .replace(/<svg[^>]*>/, '')
  .replace(/<\/svg>$/, '')
  .replace(/:R[^:]*:/g, (m) => m.replace(/:/g, ''))
  .replace(/ class="[^"]*"/g, (m) => m); // keep classes: the style above targets them

const NS = 'xmlns="http://www.w3.org/2000/svg"';

// Logo crop: brain + arms + legs (x -20…264, y 14…266) with a little air.
const mascotSvg = `<svg ${NS} width="512" height="442" viewBox="-4 24 248 214" fill="none" stroke-linecap="round" stroke-linejoin="round" class="mascot">${STYLE}${inner}</svg>\n`;

// App icon: Apple-style 824px squircle on a 1024 canvas, cream → blush.
const iconSvg = `<svg ${NS} width="1024" height="1024" viewBox="0 0 1024 1024" fill="none">
<defs>
  <linearGradient id="bg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#fffaf5"/><stop offset="1" stop-color="#ffdfe8"/></linearGradient>
  <filter id="sh" x="-20%" y="-20%" width="140%" height="150%"><feDropShadow dx="0" dy="14" stdDeviation="16" flood-color="#5a2a3c" flood-opacity="0.28"/></filter>
</defs>
<rect x="100" y="100" width="824" height="824" rx="190" fill="url(#bg)" filter="url(#sh)"/>
<rect x="101" y="101" width="822" height="822" rx="189" stroke="#ffffff" stroke-opacity="0.7" stroke-width="2"/>
<svg x="172" y="${(1024 - 680 * 214 / 248) / 2 + 6}" width="680" height="${(680 * 214 / 248).toFixed(1)}" viewBox="-4 24 248 214" stroke-linecap="round" stroke-linejoin="round" class="mascot">${STYLE}${inner}</svg>
</svg>
`;

const brand = resolve(root, 'assets/brand');
mkdirSync(brand, { recursive: true });
mkdirSync(resolve(desktop, 'public'), { recursive: true });
writeFileSync(resolve(brand, 'dumbo-mascot.svg'), mascotSvg);
writeFileSync(resolve(brand, 'dumbo-icon.svg'), iconSvg);
writeFileSync(resolve(desktop, 'public/favicon.svg'), mascotSvg);
writeFileSync(resolve(brand, 'dumbo-tray.svg'), trayMono);
console.log('wrote assets/brand/{dumbo-mascot,dumbo-icon,dumbo-tray}.svg and apps/desktop/public/favicon.svg');
