import { useState, useEffect, useRef } from 'react';
import { invoke } from '@tauri-apps/api/core';

interface Message {
  role: 'user' | 'assistant';
  content: string;
  emotion?: { valence: number; arousal: number; dominance: number };
  memoriesUsed?: number;
  fallback?: boolean;
  audioPath?: string;
}

export default function App() {
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState('');
  const [sending, setSending] = useState(false);
  const [status, setStatus] = useState('initializing…');
  const endRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages]);

  // Shut down the sidecar when the component unmounts
  useEffect(() => {
    return () => {
      invoke('dumbo_shutdown').catch(console.error);
    };
  }, []);

  const checkConfig = async () => {
    try {
      const cfg = await invoke<string>('dumbo_config');
      setStatus(`Dumbo ready — ${cfg}`);
    } catch (e) {
      setStatus('Dumbo core not available. Run `python -m dumbo chat --model mock` separately or start the sync API.');
    }
  };

  useEffect(() => {
    checkConfig();
  }, []);

  const sendMessage = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!input.trim()) return;

    const userMsg: Message = { role: 'user', content: input };
    setMessages([...messages, userMsg]);
    setInput('');
    setSending(true);

    try {
      const result = await invoke<{
        response: string;
        emotion: { valence: number; arousal: number; dominance: number };
        memories_used: string[];
        fallback: boolean;
        audio_path: string | null;
      }>('dumbo_chat', { message: input });

      const assistantMsg: Message = {
        role: 'assistant',
        content: result.response,
        emotion: result.emotion,
        memoriesUsed: result.memories_used.length,
        fallback: result.fallback,
        audioPath: result.audio_path,
      };
      setMessages([...messages, userMsg, assistantMsg]);
    } catch (err) {
      setMessages([
        ...messages,
        userMsg,
        {
          role: 'assistant',
          content: `Error: ${err instanceof Error ? err.message : String(err)}`,
        },
      ]);
    } finally {
      setSending(false);
    }
  };

  const moodIcon = (e: Message['emotion']) => {
    if (!e) return '🤖';
    if (e.valence > 0.3) return '😊';
    if (e.valence < -0.3) return '😔';
    return '😐';
  };

  return (
    <div className="app">
      <div className="header">
        <div className="logo">D</div>
        <div>
          <h1>Dumbo</h1>
          <div className="subtitle">Local-first second brain • {status}</div>
        </div>
      </div>

      <div className="chat">
        {messages.length === 0 && (
          <div className="empty">
            Start a conversation. Dumbo remembers what you tell it.
          </div>
        )}
        {messages.map((m, i) => (
          <div
            key={i}
            className={`message ${m.role}`}
          >
            {m.content}
            {m.role === 'assistant' && (
              <>
                <meta>{moodIcon(m.emotion)} {m.memoriesUsed} memory(s) used</meta>
                {m.fallback && <meta>Running in mock mode (install a real LLM for live inference)</meta>}
              </>
            )}
          </div>
        ))}
        <div ref={endRef} />
      </div>

      <div className="status-bar">{status}</div>

      <form className="input-area" onSubmit={sendMessage}>
        <div className="input-wrapper">
          <input
            type="text"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="Ask Dumbo anything…"
            disabled={sending}
          />
          <button type="submit" className="send" disabled={sending}>
            {sending ? <span className="spinner" /> : 'Send'}
          </button>
        </div>
      </form>
    </div>
  );
}
