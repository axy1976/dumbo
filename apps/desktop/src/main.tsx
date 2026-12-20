import React from 'react';
import ReactDOM from 'react-dom/client';
import App from './App';
import Pet from './Pet';
import './index.css';

// macOS uses an overlay title bar: leave room for the traffic lights.
if (/Mac/.test(navigator.platform)) document.documentElement.classList.add('is-mac');

// Show render errors instead of leaving a blank window.
class ErrorBoundary extends React.Component<
  { children: React.ReactNode },
  { error: Error | null }
> {
  state = { error: null as Error | null };
  static getDerivedStateFromError(error: Error) {
    return { error };
  }
  render() {
    if (this.state.error) {
      return (
        <div style={{ padding: '2rem', color: '#fca5a5', fontFamily: 'monospace' }}>
          <h2>Something went wrong</h2>
          <pre style={{ whiteSpace: 'pre-wrap' }}>{this.state.error.message}</pre>
        </div>
      );
    }
    return this.props.children;
  }
}

function isPetWindow(): boolean {
  try {
    const label = (window as unknown as { __TAURI_INTERNALS__?: { metadata?: { currentWindow?: { label?: string } } } }).__TAURI_INTERNALS__?.metadata?.currentWindow?.label;
    if (label) return label === 'pet';
  } catch {
    /* ignore */
  }
  return new URLSearchParams(location.search).has('pet');
}
const petMode = isPetWindow();
if (petMode) document.documentElement.classList.add('is-pet');

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <ErrorBoundary>
      {petMode ? <Pet /> : <App />}
    </ErrorBoundary>
  </React.StrictMode>,
);
