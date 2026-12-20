import { useCallback, useEffect, useRef, useState } from 'react';
import { invoke } from '@tauri-apps/api/core';
import { emit, listen } from '@tauri-apps/api/event';
import { getCurrentWindow } from '@tauri-apps/api/window';
import Mascot, { type MascotMood } from './Mascot';
import Typewriter from './Typewriter';
import SettingsPanel from './SettingsPanel';
import ActionsPanel from './ActionsPanel';
import KnowledgePanel, { SourceChips } from './KnowledgePanel';
import MemoryPanel from './MemoryPanel';
import PhonePanel from './PhonePanel';
import TodayPanel, { ReminderOffer } from './TodayPanel';
import { useDueReminders } from './reminders';
import WindowControls from './WindowControls';
import { doneReminder, friendlyError, loadHistory, newSession, snoozeReminder, streamChat, type ChatSuggestion, type DocPassage } from './api';
import { useSettings } from './settings';
import { IS_MAC, bindShortcut, prettyAccelerator } from './shortcuts';
import { IDLE_BURSTS, reactionFor } from './reactions';
import { playWavB64, speakWithBrowser, startRecorder, type Playback, type Recorder } from './voice';

interface Emotion {
  valence: number;
  arousal: number;
  dominance: number;
}

interface Message {
  id: number;
  role: 'user' | 'assistant';
  content: string;
  emotion?: Emotion;
  memoriesUsed?: number;
  /** Passages from the user's documents that Dumbo was shown for this reply (built by the core). */
  sources?: DocPassage[];
  /** A one-tap action the core offered in this reply (e.g. set a reminder). */
  suggestion?: ChatSuggestion | null;
  fallback?: boolean;
  error?: boolean;
  /** Reveal with the typing effect (cleared once finished). */
  animate?: boolean;
  /** Tokens are still arriving from the core. */
  streaming?: boolean;
  /** The user pressed Stop; what's shown is the part that had arrived. */
  stopped?: boolean;
}

export interface CoreConfig {
  provider: string;
  model_path: string | null;
  memory_db: string;
  emotions: boolean;
  stt_provider: string;
  tts_provider: string;
  kokoro_voice: string;
}

type Status = 'connecting' | 'ready' | 'error';
type VoiceState = 'off' | 'listening' | 'processing' | 'speaking';

interface VoiceReply {
  transcription: string;
  response: string;
  emotion: Emotion;
  memories_used: string[];
  fallback: boolean;
  audio_b64: string | null;
  error: string | null;
}


const SUGGESTIONS = [
  { tag: 'Recall', text: 'What do you remember about me?' },
  { tag: 'Plan', text: 'Help me plan my day' },
  { tag: 'Ideas', text: 'Give me three ideas for a weekend project' },
];

function greeting(): string {
  const h = new Date().getHours();
  if (h < 5) return 'Still up?';
  if (h < 12) return 'Good morning.';
  if (h < 18) return 'Good afternoon.';
  return 'Good evening.';
}

function moodLabel(e?: Emotion): string {
  if (!e) return 'neutral';
  if (e.valence > 0.3) return 'upbeat';
  if (e.valence < -0.3) return 'low';
  return 'neutral';
}

export default function App() {
  const { settings, update, reset } = useSettings();
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState('');
  const [sending, setSending] = useState(false);
  const [composing, setComposing] = useState(false); // user is actively typing
  const [status, setStatus] = useState<Status>('connecting');
  const [statusText, setStatusText] = useState('Waking up…');
  const [config, setConfig] = useState<CoreConfig | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [actionsOpen, setActionsOpen] = useState(false);
  const [memoryOpen, setMemoryOpen] = useState(false);
  const [docsOpen, setDocsOpen] = useState(false);
  const [todayOpen, setTodayOpen] = useState(false);
  const [phoneOpen, setPhoneOpen] = useState(false);
  const [toastGone, setToastGone] = useState<string[]>([]);
  const [waiting, setWaiting] = useState(0); // tasks waiting for the user's OK
  const [streamingId, setStreamingId] = useState<number | null>(null); // the reply that is arriving right now
  const stopRef = useRef<(() => void) | null>(null); // stops the reply that is arriving, if any
  const historyLoaded = useRef(false);
  const panelOpenRef = useRef(false);
  panelOpenRef.current = settingsOpen || actionsOpen || memoryOpen || docsOpen || todayOpen || phoneOpen;

  const nextId = useRef(1);
  const chatRef = useRef<HTMLDivElement>(null);
  const stickRef = useRef(true);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const composeTimer = useRef<number>();

  // ── Expressions ────────────────────────────────────────────
  const [flash, setFlash] = useState<MascotMood | null>(null);
  const flashTimer = useRef<number>();
  const flashMood = useCallback((m: MascotMood, ms = 2200) => {
    setFlash(m);
    window.clearTimeout(flashTimer.current);
    flashTimer.current = window.setTimeout(() => setFlash(null), ms);
  }, []);

  // ── Voice ──────────────────────────────────────────────────
  const [voice, setVoice] = useState<VoiceState>('off');
  const [level, setLevel] = useState(0);
  const [holding, setHolding] = useState(false); // push-to-talk: release the keys to send
  const [voiceNote, setVoiceNote] = useState('');
  const recRef = useRef<Recorder | null>(null);
  const playRef = useRef<Playback | null>(null);
  const emptyRuns = useRef(0);
  const voiceRef = useRef<VoiceState>('off');
  voiceRef.current = voice;
  const settingsRef = useRef(settings);
  settingsRef.current = settings;
  const messagesRef = useRef<Message[]>([]);
  messagesRef.current = messages;

  const setVoiceState = (v: VoiceState) => {
    voiceRef.current = v;
    setVoice(v);
  };

  const addMessage = useCallback((msg: Omit<Message, 'id'>) => {
    stickRef.current = true;
    setMessages((m) => [...m, { ...msg, id: nextId.current++ }]);
  }, []);

  const stopSpeaking = useCallback(() => {
    playRef.current?.stop();
    playRef.current = null;
    window.speechSynthesis?.cancel();
  }, []);

  const showWindow = useCallback(async () => {
    try {
      await invoke('show_main_window'); // also tucks the floating mascot away
    } catch {
      /* not running inside Tauri */
    }
  }, []);

  const startListeningRef = useRef<(opts?: { vad?: boolean }) => Promise<void>>(async () => {});

  /** Play the reply (core audio if we have it, otherwise the OS voice), then maybe keep listening. */
  const speak = useCallback(async (audioB64: string | null, text: string, thenListen: boolean) => {
    setVoiceState('speaking');
    try {
      let b64 = audioB64;
      if (!b64 && text) {
        try {
          const r = await invoke<{ audio_b64: string | null }>('dumbo_speak_b64', { text });
          b64 = r.audio_b64;
        } catch {
          /* fall back to the webview voice below */
        }
      }
      if (voiceRef.current !== 'speaking') return; // interrupted while synthesising
      const pb = b64 ? playWavB64(b64) : speakWithBrowser(text);
      playRef.current = pb;
      await pb.done;
    } finally {
      if (voiceRef.current === 'speaking') {
        playRef.current = null;
        setVoiceState('off');
        if (thenListen && settingsRef.current.handsFree) void startListeningRef.current({ vad: true });
      }
    }
  }, []);

  const handleVoiceReply = useCallback(
    async (wavB64: string) => {
      setVoiceState('processing');
      setVoiceNote('Thinking…');
      try {
        const r = await invoke<VoiceReply>('dumbo_voice_b64', { input: { audio_b64: wavB64 } });
        if (voiceRef.current !== 'processing') return; // cancelled
        if (!r.transcription.trim()) {
          emptyRuns.current += 1;
          setVoiceState('off');
          setVoiceNote(r.error ? `Couldn’t transcribe: ${r.error}` : 'Didn’t catch that — try again.');
          flashMood('deadpan', 1800);
          if (settingsRef.current.handsFree && emptyRuns.current < 2 && !r.error) void startListeningRef.current({ vad: true });
          else if (emptyRuns.current >= 2) update('handsFree', false);
          return;
        }
        emptyRuns.current = 0;
        addMessage({ role: 'user', content: r.transcription.trim() });
        const reply = r.response.trim();
        const animate = settingsRef.current.typingEffect;
        addMessage({
          role: 'assistant',
          content: reply,
          emotion: r.emotion,
          memoriesUsed: r.memories_used.length,
          fallback: r.fallback,
          animate,
          error: !reply && !!r.error,
        });
        if (!animate && settingsRef.current.reactions) flashMood(reactionFor(reply, r.emotion));
        setVoiceNote('');
        if (reply && settingsRef.current.voiceReplies) await speak(r.audio_b64, reply, true);
        else {
          setVoiceState('off');
          if (settingsRef.current.handsFree) void startListeningRef.current({ vad: true });
        }
      } catch (err) {
        setVoiceState('off');
        setVoiceNote('');
        addMessage({ role: 'assistant', content: err instanceof Error ? err.message : String(err), error: true });
      }
    },
    [addMessage, flashMood, speak, update],
  );

  const stopListening = useCallback(async () => {
    const rec = recRef.current;
    if (!rec || voiceRef.current !== 'listening') return;
    recRef.current = null;
    setLevel(0);
    setVoiceState('processing');
    setVoiceNote('Transcribing…');
    const clip = await rec.stop();
    if (!clip) {
      emptyRuns.current += 1;
      setVoiceState('off');
      setVoiceNote(emptyRuns.current >= 2 && settingsRef.current.handsFree ? 'Conversation paused — no one spoke.' : 'Didn’t hear anything.');
      if (settingsRef.current.handsFree && emptyRuns.current < 2) void startListeningRef.current({ vad: true });
      else if (emptyRuns.current >= 2) update('handsFree', false);
      return;
    }
    void handleVoiceReply(clip.wavB64);
  }, [handleVoiceReply, update]);

  const stopListeningRef = useRef(stopListening);
  stopListeningRef.current = stopListening;

  const startListening = useCallback(
    async (opts: { vad?: boolean } = {}) => {
      if (voiceRef.current === 'listening' || voiceRef.current === 'processing') return;
      stopSpeaking();
      setVoiceNote('');
      setHolding(opts.vad === false);
      setVoiceState('listening');
      try {
        recRef.current = await startRecorder({
          vad: opts.vad ?? true,
          onLevel: setLevel,
          onAutoStop: () => void stopListeningRef.current(),
        });
        if ((voiceRef.current as VoiceState) !== 'listening') {
          recRef.current.cancel(); // cancelled while the mic was starting
          recRef.current = null;
        }
      } catch (err) {
        recRef.current = null;
        setVoiceState('off');
        update('handsFree', false);
        const name = err instanceof DOMException ? err.name : '';
        setVoiceNote(
          name === 'NotAllowedError' || name === 'SecurityError'
            ? 'Microphone access is blocked — allow it in System Settings › Privacy & Security › Microphone.'
            : name === 'NotFoundError'
              ? 'No microphone found.'
              : `Couldn’t start the microphone: ${err instanceof Error ? err.message : String(err)}`,
        );
      }
    },
    [stopSpeaking, update],
  );
  startListeningRef.current = startListening;

  const cancelVoice = useCallback(() => {
    recRef.current?.cancel();
    recRef.current = null;
    stopSpeaking();
    setLevel(0);
    setVoiceState('off');
    setVoiceNote('');
  }, [stopSpeaking]);

  const toggleMic = () => {
    if (voice === 'listening') void stopListening();
    else if (voice === 'off' || voice === 'speaking') void startListening({ vad: true });
    else cancelVoice();
  };

  const toggleHandsFree = () => {
    const on = !settings.handsFree;
    update('handsFree', on);
    emptyRuns.current = 0;
    if (on) {
      settingsRef.current = { ...settingsRef.current, handsFree: true };
      void startListening({ vad: true });
    } else if (voice === 'listening') cancelVoice();
  };

  // Esc interrupts voice.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && voiceRef.current !== 'off') {
        e.preventDefault();
        update('handsFree', false);
        cancelVoice();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [cancelVoice, update]);

  // Global shortcuts (work while another app is focused).
  useEffect(() => {
    let off: (() => void) | undefined;
    let dead = false;
    bindShortcut(settings.talkShortcut, (state) => {
      const mode = settingsRef.current.talkMode;
      void (async () => {
        // Window hidden + floating mascot on → the mascot does the listening.
        let hidden = false;
        try {
          hidden = !(await getCurrentWindow().isVisible());
        } catch {
          /* not in Tauri */
        }
        if (hidden && settingsRef.current.floatingMascot) {
          void emit('pet://talk', { state, mode });
          return;
        }
        handleTalkKey(state, mode);
      })();
    }).then((u) => (dead ? u() : (off = u)));
    const handleTalkKey = (state: 'Pressed' | 'Released', mode: 'hold' | 'toggle') => {
      if (state === 'Pressed') {
        void showWindow();
        if (mode === 'toggle' && voiceRef.current === 'listening') void stopListeningRef.current();
        else if (voiceRef.current === 'off' || voiceRef.current === 'speaking') void startListeningRef.current({ vad: mode === 'toggle' });
      } else if (mode === 'hold' && voiceRef.current === 'listening') {
        void stopListeningRef.current();
      }
    };
    return () => {
      dead = true;
      off?.();
    };
  }, [settings.talkShortcut, showWindow]);

  useEffect(() => {
    let off: (() => void) | undefined;
    let dead = false;
    bindShortcut(settings.toggleShortcut, async (state) => {
      if (state !== 'Pressed') return;
      try {
        const w = getCurrentWindow();
        if ((await w.isVisible()) && (await w.isFocused())) await invoke('hide_main_window');
        else await showWindow();
      } catch {
        /* not in Tauri */
      }
    }).then((u) => (dead ? u() : (off = u)));
    return () => {
      dead = true;
      off?.();
    };
  }, [settings.toggleShortcut, showWindow]);

  // Menu-bar icon ↔ settings, and tray-menu events.
  useEffect(() => {
    invoke('set_tray_visible', { visible: settings.showMenuBarIcon }).catch(() => {});
  }, [settings.showMenuBarIcon]);
  useEffect(() => {
    invoke('set_close_to_tray', { enabled: settings.closeToMenuBar && settings.showMenuBarIcon }).catch(() => {});
  }, [settings.closeToMenuBar, settings.showMenuBarIcon]);
  useEffect(() => {
    const offs: Promise<() => void>[] = [
      listen('dumbo://talk', async () => {
        try {
          if (!(await getCurrentWindow().isVisible())) return; // the floating mascot handles it
        } catch {
          /* not in Tauri */
        }
        if (voiceRef.current === 'off' || voiceRef.current === 'speaking') void startListeningRef.current({ vad: true });
      }),
      // A voice exchange that happened with the floating mascot while this window was hidden.
      listen<{ user: string; assistant: string; emotion?: Emotion; memories?: number; fallback?: boolean }>('voice://exchange', (e) => {
        const x = e.payload;
        addMessage({ role: 'user', content: x.user });
        addMessage({ role: 'assistant', content: x.assistant, emotion: x.emotion, memoriesUsed: x.memories ?? 0, fallback: x.fallback });
      }),
      listen('dumbo://settings', () => {
        void showWindow();
        setActionsOpen(false);
        setMemoryOpen(false);
        setDocsOpen(false);
        setTodayOpen(false);
        setSettingsOpen(true);
      }),
    ];
    return () => offs.forEach((p) => p.then((u) => u()).catch(() => {}));
  }, [showWindow, addMessage]);

  useEffect(() => {
    invoke('set_pet_enabled', { enabled: settings.floatingMascot }).catch(() => {});
  }, [settings.floatingMascot]);

  useEffect(() => () => recRef.current?.cancel(), []);

  // Little expression bursts while idle.
  useEffect(() => {
    if (!settings.idleExpressions || !settings.mascotReacts) return;
    const id = window.setInterval(() => {
      if (voiceRef.current === 'off' && !document.hidden && Math.random() < 0.6) {
        flashMood(IDLE_BURSTS[Math.floor(Math.random() * IDLE_BURSTS.length)], 1700);
      }
    }, 9000);
    return () => window.clearInterval(id);
  }, [settings.idleExpressions, settings.mascotReacts, flashMood]);

  const connect = useCallback(async () => {
    setStatus('connecting');
    setStatusText('Waking up…');
    try {
      const cfg = await invoke<CoreConfig>('dumbo_config');
      setConfig(cfg);
      setStatus('ready');
      setStatusText(`Online · ${cfg.provider}`);
      // Pick the conversation back up where it was left — once, and never over something already on screen.
      if (!historyLoaded.current) {
        historyLoaded.current = true;
        loadHistory(100)
          .then((h) => {
            if (!h.messages.length) return;
            const restored: Message[] = h.messages.map((m) => ({ id: nextId.current++, role: m.role, content: m.content }));
            stickRef.current = true;
            setMessages((cur) => (cur.length ? cur : restored));
          })
          .catch(() => {
            historyLoaded.current = false; // try again on the next connect
          });
      }
    } catch (e) {
      setStatus('error');
      setStatusText('Offline — retry');
      console.error(e);
    }
  }, []);

  useEffect(() => {
    connect();
  }, [connect]);

  // While our own smooth scroll is gliding, its scroll events say "far from the bottom". Read as the
  // user scrolling away they would switch following off, and a reply arriving mid-glide would land
  // below the fold. So events inside this window don't count; a wheel or touch ends the window.
  const glideUntil = useRef(0);
  const scrollToEnd = useCallback((smooth = false) => {
    const el = chatRef.current;
    if (!el || !stickRef.current) return;
    if (smooth) glideUntil.current = Date.now() + 700;
    el.scrollTo({ top: el.scrollHeight, behavior: smooth ? 'smooth' : 'auto' });
  }, []);

  useEffect(() => {
    scrollToEnd(streamingId === null); // smooth-scrolling on every token would judder
  }, [messages, sending, streamingId, scrollToEnd]);

  const onScroll = () => {
    const el = chatRef.current;
    if (!el || Date.now() < glideUntil.current) return;
    stickRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
  };

  useEffect(() => {
    const ta = inputRef.current;
    if (!ta) return;
    ta.style.height = 'auto';
    ta.style.height = `${Math.min(ta.scrollHeight, 160)}px`;
  }, [input]);

  const finishTyping = useCallback(
    (id: number) => {
      const msg = messagesRef.current.find((x) => x.id === id);
      if (msg?.animate && !msg.error && settingsRef.current.reactions) flashMood(reactionFor(msg.content, msg.emotion));
      setMessages((m) => m.map((x) => (x.id === id ? { ...x, animate: false } : x)));
    },
    [flashMood],
  );

  const onInput = (v: string) => {
    setInput(v);
    setComposing(v.length > 0);
    window.clearTimeout(composeTimer.current);
    composeTimer.current = window.setTimeout(() => setComposing(false), 1600);
  };

  /**
   * Send a message and show the reply as it is written. The core streams tokens; they are
   * gathered per animation frame (a fast model can emit hundreds a second) and appended to one
   * bubble that appears at the first token. `done` carries the final text and is authoritative.
   */
  const send = (override?: string) => {
    const text = (override ?? input).trim();
    if (!text || sending) return;

    stickRef.current = true;
    setMessages((m) => [...m, { id: nextId.current++, role: 'user', content: text }]);
    setInput('');
    setComposing(false);
    setSending(true);

    let replyId: number | null = null; // the assistant bubble; made lazily so "thinking" shows until it exists
    let pending = '';
    let raf: number | undefined;

    const dropFrame = () => {
      if (raf !== undefined) cancelAnimationFrame(raf);
      raf = undefined;
    };
    /** Create the bubble or patch it. */
    const bubble = (patch: Partial<Message>, append = '') => {
      if (replyId === null) {
        const id = (replyId = nextId.current++);
        setStreamingId(id);
        setMessages((m) => [...m, { id, role: 'assistant', content: append, ...patch }]);
      } else {
        const id = replyId;
        setMessages((m) => m.map((x) => (x.id === id ? { ...x, ...patch, content: x.content + append } : x)));
      }
    };
    const flush = () => {
      dropFrame();
      if (!pending) return;
      const chunk = pending;
      pending = '';
      bubble({ streaming: true }, chunk);
    };
    const end = () => {
      dropFrame();
      pending = '';
      stopRef.current = null;
      setStreamingId(null);
      setSending(false);
      inputRef.current?.focus();
    };

    const stream = streamChat(text, {
      onToken: (t) => {
        pending += t;
        if (raf === undefined) raf = requestAnimationFrame(flush);
      },
      onDone: (d) => {
        dropFrame();
        const reply = d.response.trim();
        if (reply) {
          const final: Partial<Message> = {
            streaming: false,
            emotion: d.emotion,
            memoriesUsed: d.memories_used.length,
            sources: d.sources ?? [],
            suggestion: d.suggestion ?? null,
            fallback: d.fallback,
          };
          if (replyId === null) bubble(final, reply);
          else {
            const id = replyId;
            setMessages((m) => m.map((x) => (x.id === id ? { ...x, ...final, content: reply } : x)));
          }
        } else {
          if (replyId !== null) {
            const id = replyId;
            setMessages((m) => m.filter((x) => x.id !== id));
          }
          addMessage({ role: 'assistant', content: 'I came up blank — try asking another way.', error: true });
        }
        end();
        if (reply && settingsRef.current.reactions) flashMood(reactionFor(reply, d.emotion));
        if (reply && settingsRef.current.speakReplies) void speak(null, reply, false);
      },
      onError: (msg) => {
        flush(); // keep whatever had arrived
        if (replyId !== null) bubble({ streaming: false });
        addMessage({ role: 'assistant', content: msg, error: true });
        end();
        flashMood('worried', 3500);
      },
    });

    stopRef.current = () => {
      stream.cancel(); // the core keeps the partial reply in the conversation
      flush();
      if (replyId !== null) bubble({ streaming: false, stopped: true });
      end();
    };
  };

  const onKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key !== 'Enter' || e.nativeEvent.isComposing) return;
    const wantsSend = settings.enterToSend ? !e.shiftKey : e.metaKey || e.ctrlKey;
    if (wantsSend) {
      e.preventDefault();
      send();
    }
  };

  /** A new chat is a new conversation in the core too — otherwise Dumbo would still "see" the old one. */
  const clearChat = async () => {
    stopRef.current?.();
    try {
      await newSession();
    } catch (err) {
      addMessage({ role: 'assistant', content: `Couldn’t start a new chat: ${friendlyError(err)}`, error: true });
      return;
    }
    setMessages([]);
    stickRef.current = true;
    inputRef.current?.focus();
  };

  // Esc stops a reply that is being written (unless a panel is open — then Esc closes the panel).
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && stopRef.current && !panelOpenRef.current && voiceRef.current === 'off') stopRef.current();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);
  useEffect(() => () => stopRef.current?.(), []);

  /** Only one drawer at a time. */
  const openPanel = useCallback((which: 'settings' | 'actions' | 'memory' | 'docs' | 'today' | 'phone' | null) => {
    setSettingsOpen(which === 'settings');
    setActionsOpen(which === 'actions');
    setMemoryOpen(which === 'memory');
    setDocsOpen(which === 'docs');
    setTodayOpen(which === 'today');
    setPhoneOpen(which === 'phone');
  }, []);
  const closePanels = useCallback(() => openPanel(null), [openPanel]);
  const closeActions = useCallback(() => setActionsOpen(false), []);
  const closeMemory = useCallback(() => setMemoryOpen(false), []);
  const closeDocs = useCallback(() => setDocsOpen(false), []);
  const closeToday = useCallback(() => setTodayOpen(false), []);
  const closePhone = useCallback(() => setPhoneOpen(false), []);
  const { due, refresh: refreshDue } = useDueReminders(status === 'ready');
  // One reminder at a time pops up; dismissing it leaves the badge. A snoozed one comes back (its time changed).
  const toast = !todayOpen ? due.find((r) => !toastGone.includes(`${r.id}@${r.due_at}`)) : undefined;
  const needsApproval = useCallback(() => openPanel('actions'), [openPanel]);

  // Slow answer → Dumbo starts working out (dumbbells) instead of just thinking.
  const [longWait, setLongWait] = useState(false);
  useEffect(() => {
    if (!sending && voice !== 'processing') return setLongWait(false);
    const id = window.setTimeout(() => setLongWait(true), 6000);
    return () => window.clearTimeout(id);
  }, [sending, voice]);

  const hasMessages = messages.length > 0;
  const typingId = messages.find((m) => m.animate)?.id;
  const activeId = streamingId ?? typingId; // the bubble whose text is being written right now

  // What the mascot is doing right now (voice > thinking > talking > typing > reaction > idle).
  // "Thinking" ends at the first token: from then on Dumbo is talking.
  const mood: MascotMood = !settings.mascotReacts
    ? 'idle'
    : voice === 'listening'
      ? 'listening'
      : voice === 'processing' || (sending && streamingId === null)
        ? longWait
          ? 'strong'
          : 'thinking'
        : voice === 'speaking' || activeId !== undefined
          ? 'talking'
          : composing
            ? 'listening'
            : (flash ?? 'idle');
  const live = settings.mascotReacts && !settings.reduceMotion;

  return (
    <div className="shell">
      <div className="wallpaper" aria-hidden="true" />

      <div className="app">
        <header className="topbar" data-tauri-drag-region>
          {IS_MAC && <WindowControls />}
          <div className="brand" data-tauri-drag-region>
            <Mascot size={46} mood={mood} live={live} className="brand__mascot" onClick={() => flashMood(IDLE_BURSTS[Math.floor(Math.random() * IDLE_BURSTS.length)], 1800)} />
            <span className="brand__name">Dumbo</span>
            <button
              className={`status status--${status}`}
              onClick={status === 'error' ? connect : undefined}
              title={status === 'error' ? 'Retry connection' : 'Connection status'}
            >
              <span className="status__dot" />
              {statusText}
            </button>
          </div>

          <div className="topbar__actions">
            <button className="icon-btn" onClick={() => void clearChat()} disabled={!hasMessages} title="New chat" aria-label="New chat">
              <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
                <path d="M12 20h9" />
                <path d="M16.5 3.5a2.1 2.1 0 013 3L7 19l-4 1 1-4z" />
              </svg>
            </button>
            <button
              className="icon-btn icon-btn--badged"
              onClick={() => openPanel('actions')}
              title={waiting ? `${waiting} waiting for your OK` : 'Actions'}
              aria-label={waiting ? `Actions — ${waiting} waiting for your OK` : 'Actions'}
            >
              <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
                <path d="M13 3L5 13.5h6L10 21l8-10.5h-6z" />
              </svg>
              {waiting > 0 && <span className="icon-btn__badge">{waiting}</span>}
            </button>
            <button
              className="icon-btn icon-btn--badged"
              onClick={() => openPanel('today')}
              title={due.length ? `${due.length} reminder${due.length === 1 ? '' : 's'} due` : 'Today'}
              aria-label={due.length ? `Today — ${due.length} due` : 'Today'}
            >
              <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
                <circle cx="12" cy="12" r="8.5" />
                <path d="M12 7.5V12l3 2" />
              </svg>
              {due.length > 0 && <span className="icon-btn__badge" data-testid="due-badge">{due.length}</span>}
            </button>
            <button className="icon-btn" onClick={() => openPanel('docs')} title="Your documents" aria-label="Documents">
              <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
                <path d="M3 7.5A1.5 1.5 0 014.5 6H9l2 2.5h8.5A1.5 1.5 0 0121 10v8.5a1.5 1.5 0 01-1.5 1.5h-15A1.5 1.5 0 013 18.5z" />
              </svg>
            </button>
            <button className="icon-btn" onClick={() => openPanel('phone')} title="Use Dumbo from your phone" aria-label="Phone">
              <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
                <rect x="7" y="3" width="10" height="18" rx="2.2" />
                <path d="M11 18h2" />
              </svg>
            </button>
            <button className="icon-btn" onClick={() => openPanel('memory')} title="What Dumbo remembers" aria-label="Memory">
              <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
                <path d="M5 4.5A1.5 1.5 0 016.5 3H19v15H6.5A1.5 1.5 0 005 19.5z" />
                <path d="M5 19.5A1.5 1.5 0 006.5 21H19v-3" />
                <path d="M9 8h6M9 12h4" />
              </svg>
            </button>
            <button className="icon-btn" onClick={() => openPanel('settings')} title="Settings" aria-label="Settings">
              <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round">
                <path d="M4 7h10M18 7h2M4 17h2M10 17h10" />
                <circle cx="16" cy="7" r="2" />
                <circle cx="8" cy="17" r="2" />
              </svg>
            </button>
          </div>
          {!IS_MAC && <WindowControls />}
        </header>

        <main className="chat" ref={chatRef} onScroll={onScroll} onWheel={() => { glideUntil.current = 0; }} onTouchStart={() => { glideUntil.current = 0; }}>
          <div className="column">
            {!hasMessages && (
              <div className="hero">
                <Mascot size={290} mood={mood} live={live} />
                <h2>{greeting()}</h2>
                <p>What’s on your mind? I’ll remember it for next time.</p>
                <div className="cards">
                  {SUGGESTIONS.map((s) => (
                    <button key={s.text} className="card" onClick={() => send(s.text)} disabled={sending || status !== 'ready'}>
                      <span className="card__tag">{s.tag}</span>
                      <span className="card__text">{s.text}</span>
                    </button>
                  ))}
                </div>
              </div>
            )}

            {messages.map((m) => (
              <div key={m.id} className={`msg msg--${m.role}`}>
                {m.role === 'assistant' && (
                  <div className="msg__avatar">
                    <Mascot size={34} mood={m.id === activeId ? mood : 'idle'} live={live && m.id === activeId} />
                  </div>
                )}
                <div className="msg__main">
                  {m.role === 'assistant' && <div className="msg__who">Dumbo</div>}
                  <div
                    className={`msg__body${m.error ? ' msg__body--error' : ''}${m.animate ? ' is-typing' : ''}${m.streaming ? ' is-streaming' : ''}`}
                    onClick={m.animate ? () => finishTyping(m.id) : undefined}
                    title={m.animate ? 'Click to skip' : undefined}
                  >
                    {m.role === 'assistant' ? (
                      <Typewriter
                        text={m.content}
                        cps={settings.typingSpeed}
                        active={!!m.animate}
                        onProgress={() => scrollToEnd()}
                        onDone={() => finishTyping(m.id)}
                      />
                    ) : (
                      m.content
                    )}
                  </div>
                  {m.role === 'assistant' && !m.error && !m.animate && !m.streaming && m.sources && m.sources.length > 0 && (
                    <SourceChips passages={m.sources} />
                  )}
                  {m.role === 'assistant' && !m.error && !m.animate && !m.streaming && m.suggestion?.kind === 'reminder' && (
                    <ReminderOffer s={m.suggestion} onSaved={() => void refreshDue()} />
                  )}
                  {m.stopped && (
                    <div className="msg__meta">
                      <span>Stopped</span>
                    </div>
                  )}
                  {m.role === 'assistant' && !m.error && settings.showDetails && !m.animate && !m.streaming && !m.stopped && (
                    <div className="msg__meta">
                      <span>Mood: {moodLabel(m.emotion)}</span>
                      <span>·</span>
                      <span>
                        {m.memoriesUsed ?? 0} {m.memoriesUsed === 1 ? 'memory' : 'memories'} used
                      </span>
                      {m.fallback && <span className="msg__warn">· mock mode</span>}
                    </div>
                  )}
                </div>
              </div>
            ))}

            {sending && streamingId === null && (
              <div className="msg msg--assistant">
                <div className="msg__avatar">
                  <Mascot size={34} mood="thinking" live={live} />
                </div>
                <div className="msg__main">
                  <div className="msg__who">Dumbo</div>
                  <div className="thinking" aria-label="Dumbo is thinking">
                    <span /><span /><span />
                  </div>
                </div>
              </div>
            )}
          </div>
        </main>

        <form
          className="composer"
          onSubmit={(e) => {
            e.preventDefault();
            send();
          }}
        >
          <div className="column">
            <div className="composer__box">
              <textarea
                ref={inputRef}
                rows={1}
                value={input}
                onChange={(e) => onInput(e.target.value)}
                onKeyDown={onKeyDown}
                placeholder="Message Dumbo…"
                autoFocus
                spellCheck
              />
              <button
                type="button"
                className={`mic mic--${voice}${settings.handsFree ? ' mic--hf' : ''}`}
                style={{ '--lvl': level } as React.CSSProperties}
                onClick={toggleMic}
                disabled={status !== 'ready'}
                aria-label={voice === 'listening' ? 'Stop and send' : 'Talk to Dumbo'}
                title={voice === 'listening' ? 'Stop and send' : `Talk (${prettyAccelerator(settings.talkShortcut)} anywhere)`}
              >
                <span className="mic__ring" />
                <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                  <rect x="9" y="3" width="6" height="11" rx="3" />
                  <path d="M5 11a7 7 0 0014 0M12 18v3" />
                </svg>
              </button>
              {sending ? (
                <button type="button" className="send send--stop" onClick={() => stopRef.current?.()} aria-label="Stop" title="Stop (Esc)">
                  <svg viewBox="0 0 24 24" width="14" height="14" fill="currentColor">
                    <rect x="6" y="6" width="12" height="12" rx="2.5" />
                  </svg>
                </button>
              ) : (
                <button type="submit" className="send" disabled={!input.trim()} aria-label="Send message">
                  <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
                    <path d="M12 19V5" />
                    <path d="M5 12l7-7 7 7" />
                  </svg>
                </button>
              )}
            </div>
            <div className={`composer__hint${voice !== 'off' || voiceNote ? ' composer__hint--voice' : ''}`} role="status">
              {voice === 'listening' ? (
                <span>
                  <i className="rec-dot" /> Listening… {holding ? 'release the keys to send' : 'a pause sends it'} · Esc to cancel
                </span>
              ) : voice === 'processing' ? (
                <span>{voiceNote || 'Thinking…'}</span>
              ) : voice === 'speaking' ? (
                <span>Speaking… · Esc to interrupt</span>
              ) : voiceNote ? (
                <span>{voiceNote}</span>
              ) : (
                <>
                  {settings.enterToSend ? 'Return to send · Shift+Return for a new line' : '⌘ Return to send · Return for a new line'}
                  {' · '}
                  <button type="button" className="linklike" onClick={toggleHandsFree}>
                    {settings.handsFree ? 'Stop conversation' : 'Start conversation'}
                  </button>
                </>
              )}
            </div>
          </div>
        </form>
      </div>

      <SettingsPanel
        open={settingsOpen}
        onClose={closePanels}
        settings={settings}
        update={update}
        reset={reset}
        config={config}
        onClear={() => {
          void clearChat();
          closePanels();
        }}
        canClear={hasMessages}
      />
      <ActionsPanel
        open={actionsOpen}
        onClose={closeActions}
        onAttention={setWaiting}
        onNeedsApproval={needsApproval}
        ready={status === 'ready'}
      />
      <MemoryPanel open={memoryOpen} onClose={closeMemory} ready={status === 'ready'} />
      <KnowledgePanel open={docsOpen} onClose={closeDocs} ready={status === 'ready'} />
      <PhonePanel open={phoneOpen} onClose={closePhone} ready={status === 'ready'} />
      <TodayPanel
        open={todayOpen}
        onClose={closeToday}
        ready={status === 'ready'}
        onChanged={() => void refreshDue()}
        onOpenActions={() => openPanel('actions')}
      />
      {toast && (
        <div className="toast" role="alert" data-testid="reminder-toast">
          <div className="toast__body">
            <span className="toast__label">Reminder</span>
            <span className="toast__text">{toast.text}</span>
          </div>
          <div className="toast__btns">
            <button className="btn" onClick={() => void doneReminder(toast.id).finally(() => void refreshDue())}>Done</button>
            <button className="btn btn--ghost" onClick={() => void snoozeReminder(toast.id, 10).finally(() => void refreshDue())}>Snooze 10 min</button>
            <button className="btn btn--ghost" onClick={() => openPanel('today')}>Open</button>
            <button className="icon-btn" aria-label="Dismiss" onClick={() => setToastGone((g) => [...g, `${toast.id}@${toast.due_at}`])}>
              <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><path d="M6 6l12 12M18 6L6 18" /></svg>
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
