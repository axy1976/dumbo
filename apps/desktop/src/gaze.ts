/**
 * Shared pointer + animation ticker for mascots.
 * One window-level listener and one requestAnimationFrame loop that only
 * runs while something is still moving, so an idle app costs ~0 CPU.
 */

type Tick = (now: number) => boolean; // returns true while still moving

const subs = new Set<Tick>();
let raf = 0;

export const pointer = { x: 0, y: 0, inside: false, lastMove: 0 };

function loop(now: number) {
  let busy = false;
  subs.forEach((t) => {
    if (t(now)) busy = true;
  });
  raf = busy ? requestAnimationFrame(loop) : 0;
}

export function wake() {
  if (!raf && subs.size) raf = requestAnimationFrame(loop);
}

let listening = false;
function ensureListeners() {
  if (listening || typeof window === 'undefined') return;
  listening = true;
  window.addEventListener(
    'pointermove',
    (e) => {
      pointer.x = e.clientX;
      pointer.y = e.clientY;
      pointer.inside = true;
      pointer.lastMove = performance.now();
      wake();
    },
    { passive: true },
  );
  document.documentElement.addEventListener('mouseleave', () => {
    pointer.inside = false;
    wake();
  });
}

export function subscribe(tick: Tick): () => void {
  ensureListeners();
  subs.add(tick);
  wake();
  return () => {
    subs.delete(tick);
  };
}
