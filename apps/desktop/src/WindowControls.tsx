import { getCurrentWindow } from '@tauri-apps/api/window';
import { IS_MAC } from './shortcuts';

/** Custom window buttons for the frameless window (mac-style dots, or flat icons elsewhere). */
function run(action: 'close' | 'minimize' | 'toggleMaximize') {
  try {
    const w = getCurrentWindow();
    void w[action]();
  } catch (e) {
    console.warn('window control unavailable', e);
  }
}

export default function WindowControls() {
  if (IS_MAC) {
    return (
      <div className="wc wc--mac" role="group" aria-label="Window controls">
        <button className="wc__dot wc__dot--close" onClick={() => run('close')} aria-label="Close" title="Close">
          <svg viewBox="0 0 10 10"><path d="M2.5 2.5l5 5M7.5 2.5l-5 5" /></svg>
        </button>
        <button className="wc__dot wc__dot--min" onClick={() => run('minimize')} aria-label="Minimise" title="Minimise">
          <svg viewBox="0 0 10 10"><path d="M2 5h6" /></svg>
        </button>
        <button className="wc__dot wc__dot--max" onClick={() => run('toggleMaximize')} aria-label="Zoom" title="Zoom">
          <svg viewBox="0 0 10 10"><path d="M2.5 7.5v-5h5" /></svg>
        </button>
      </div>
    );
  }
  return (
    <div className="wc wc--flat" role="group" aria-label="Window controls">
      <button onClick={() => run('minimize')} aria-label="Minimise" title="Minimise">
        <svg viewBox="0 0 12 12"><path d="M2 6h8" /></svg>
      </button>
      <button onClick={() => run('toggleMaximize')} aria-label="Maximise" title="Maximise">
        <svg viewBox="0 0 12 12"><rect x="2.5" y="2.5" width="7" height="7" rx="1" /></svg>
      </button>
      <button className="wc__close" onClick={() => run('close')} aria-label="Close" title="Close">
        <svg viewBox="0 0 12 12"><path d="M2.5 2.5l7 7M9.5 2.5l-7 7" /></svg>
      </button>
    </div>
  );
}
