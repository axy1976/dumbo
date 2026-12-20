// A stand-in for the Tauri runtime the real app gets from its webview.
(() => {
  const cbs = {};
  let nextCb = 1;
  const streams = {};
  window.__calls = [];
  window.__TAURI_INTERNALS__ = {
    metadata: { currentWindow: { label: 'main' }, currentWebview: { windowLabel: 'main', label: 'main' } },
    transformCallback(cb) { const id = nextCb++; cbs[id] = cb; return id; },
    unregisterCallback(id) { delete cbs[id]; },
    convertFileSrc: (p) => p,
    async invoke(cmd, args = {}) {
      window.__calls.push(cmd);
      if (cmd === 'dumbo_chat_stream') {
        const ctl = new AbortController();
        streams[args.streamId] = ctl;
        const ch = cbs[args.onEvent.id];
        let i = 0;
        try {
          const res = await fetch('/__stream', { method: 'POST', body: JSON.stringify({ message: args.message }), signal: ctl.signal });
          const reader = res.body.getReader();
          const dec = new TextDecoder();
          let buf = '';
          for (;;) {
            const { value, done } = await reader.read();
            if (done) break;
            buf += dec.decode(value, { stream: true });
            let nl;
            while ((nl = buf.indexOf('\n')) >= 0) {
              const line = buf.slice(0, nl); buf = buf.slice(nl + 1);
              if (line.trim()) ch({ index: i++, message: JSON.parse(line) });
            }
          }
          ch({ index: i, end: true });
        } catch (e) {
          if (e.name !== 'AbortError') throw String(e);
        } finally { delete streams[args.streamId]; }
        return null;
      }
      if (cmd === 'dumbo_chat_cancel') { streams[args.streamId]?.abort(); return null; }
      const res = await fetch('/__invoke', { method: 'POST', body: JSON.stringify({ cmd, args }) });
      const j = await res.json();
      if ('error' in j) throw j.error;
      return j.ok;
    },
  };
  window.__TAURI_EVENT_PLUGIN_INTERNALS__ = { unregisterListener() {} };
})();
