// Bundled by build-brand.mjs: renders the mascot (colour + menu-bar template) to static SVG strings.
import { renderToStaticMarkup } from 'react-dom/server';
import Mascot, { BRAIN_LUMPS, BODY } from '../src/Mascot';

export const svg = renderToStaticMarkup(<Mascot size={512} mood="smile" live={false} />);

/** Monochrome silhouette for the macOS menu bar (template image: black + transparency). */
export const trayMono = (() => {
  const lumps = BRAIN_LUMPS.map(([x, y, r]) => `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="${r.toFixed(1)}"/>`).join('');
  return `<svg xmlns="http://www.w3.org/2000/svg" width="288" height="226" viewBox="26 28 188 148">
<defs><mask id="m" maskUnits="userSpaceOnUse" x="26" y="28" width="188" height="148">
<rect x="26" y="28" width="188" height="148" fill="#000"/>
<g fill="#fff" stroke="#fff" stroke-width="5"><ellipse cx="${BODY.cx}" cy="${BODY.cy}" rx="${BODY.rx}" ry="${BODY.ry}"/>${lumps}</g>
<g fill="#000"><circle cx="88" cy="104" r="31"/><circle cx="152" cy="104" r="31"/></g>
<g fill="none" stroke="#fff" stroke-width="6"><circle cx="88" cy="104" r="27"/><circle cx="152" cy="104" r="27"/><path d="M114 101Q120 95 126 101"/></g>
<g fill="#000"><circle cx="88" cy="104" r="22"/><circle cx="152" cy="104" r="22"/></g>
<g fill="#fff"><circle cx="91" cy="106" r="11"/><circle cx="149" cy="106" r="11"/></g>
<path d="M104 142Q120 156 136 142" fill="none" stroke="#000" stroke-width="7" stroke-linecap="round"/>
</mask></defs>
<rect x="26" y="28" width="188" height="148" fill="#000" mask="url(#m)"/></svg>
`;
})();
