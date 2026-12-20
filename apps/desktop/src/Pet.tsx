import { useCallback, useEffect, useRef, useState } from 'react';
import { invoke } from '@tauri-apps/api/core';
import { emit, listen } from '@tauri-apps/api/event';
import { currentMonitor, getCurrentWindow } from '@tauri-apps/api/window';
import Mascot, { type MascotMood } from './Mascot';
import { readSettings, type Settings } from './settings';
import { IDLE_BURSTS, reactionFor } from './reactions';
import { playWavB64, speakWithBrowser, startRecorder, type Playback, type Recorder } from './voice';

/**
 * The floating desktop mascot. Lives in its own small transparent always-on-top window; the
 * window itself is moved around the screen by a tiny physics loop (gravity, bounce, throw).
 * All numbers below are in physical pixels, like the window APIs.
 */

const SIZE = 250; // CSS px
const G = 2600; // gravity, css px/s²
const WALK = 170; // css px/s
const BOUNCE_FLOOR = 0.3;
const BOUNCE_WALL = 0.55;
const LAND_IMPACT = 700; // css px/s — harder than this squashes on landing
const MAX_THROW = 5200;

type VoiceState = 'off' | 'listening' | 'processing' | 'speaking';
interface VoiceReply {
  transcription: string;
  response: string;
  emotion: { valence: number; arousal: number; dominance: number };
  memories_used: string[];
  fallback: boolean;
  audio_b64: string | null;
  error: string | null;
}

interface Phys {
  x: number; y: number; vx: number; vy: number;
  minX: number; maxX: number; minY: number; floorY: number;
  dragging: boolean; active: boolean;
  landUntil: number; walkUntil: number; walkDir: number; nextWander: number;
  sent: [number, number];
}

export default function Pet() {
  const dpr = window.devicePixelRatio || 1;
  const P = useRef<Phys>({
    x: 0, y: 0, vx: 0, vy: 0, minX: 0, maxX: 0, minY: 0, floorY: 0,
    dragging: false, active: false, landUntil: 0, walkUntil: 0, walkDir: 1, nextWander: 0, sent: [NaN, NaN],
  });
  const settings = useRef<Settings>(readSettings());

  const [phys, setPhys] = useState<MascotMood | null>(null);
  const physRef = useRef<MascotMood | null>(null);
  const [flash, setFlash] = useState<MascotMood | null>(null);
  const flashTimer = useRef<number>();
  const [flip, setFlip] = useState(false);
  const [voice, setVoiceS] = useState<VoiceState>('off');
  const voiceRef = useRef<VoiceState>('off');
  const [level, setLevel] = useState(0);
  const [bubble, setBubble] = useState<{ who: 'you' | 'dumbo' | 'note'; text: string } | null>(null);
  const bubbleTimer = useRef<number>();
  const rec = useRef<Recorder | null>(null);
  const play = useRef<Playback | null>(null);
  const emptyRuns = useRef(0);

  const setVoice = (v: VoiceState) => {
    voiceRef.current = v;
    setVoiceS(v);
  };
  const say = useCallback((who: 'you' | 'dumbo' | 'note', text: string, ms = 9000) => {
    setBubble({ who, text });
    window.clearTimeout(bubbleTimer.current);
    bubbleTimer.current = window.setTimeout(() => setBubble(null), ms);
  }, []);
  const react = useCallback((m: MascotMood, ms = 2400) => {
    setFlash(m);
    window.clearTimeout(flashTimer.current);
    flashTimer.current = window.setTimeout(() => setFlash(null), ms);
  }, []);

  // ── Voice ────────────────────────────────────────────────────
  const startListeningRef = useRef<(vad: boolean) => Promise<void>>(async () => {});

  const speakReply = useCallback(async (audio: string | null, text: string) => {
    setVoice('speaking');
    const pb = audio ? playWavB64(audio) : speakWithBrowser(text);
    play.current = pb;
    await pb.done;
    if (voiceRef.current === 'speaking') {
      play.current = null;
      setVoice('off');
      if (readSettings().handsFree) void startListeningRef.current(true);
    }
  }, []);

  const stopListening = useCallback(async () => {
    const r = rec.current;
    if (!r || voiceRef.current !== 'listening') return;
    rec.current = null;
    setLevel(0);
    setVoice('processing');
    const clip = await r.stop();
    if (!clip) {
      emptyRuns.current += 1;
      setVoice('off');
      say('note', 'Didn’t hear anything.', 3000);
      if (readSettings().handsFree && emptyRuns.current < 2) void startListeningRef.current(true);
      return;
    }
    try {
      const res = await invoke<VoiceReply>('dumbo_voice_b64', { input: { audio_b64: clip.wavB64 } });
      if ((voiceRef.current as VoiceState) !== 'processing') return; // cancelled
      if (!res.transcription.trim()) {
        emptyRuns.current += 1;
        setVoice('off');
        say('note', res.error ? `Couldn’t transcribe: ${res.error}` : 'Didn’t catch that — try again.', 5000);
        react('deadpan', 1800);
        return;
      }
      emptyRuns.current = 0;
      const reply = res.response.trim();
      say('dumbo', reply, 12000);
      react(reactionFor(reply, res.emotion), 3500);
      void emit('voice://exchange', {
        user: res.transcription.trim(),
        assistant: reply,
        emotion: res.emotion,
        memories: res.memories_used.length,
        fallback: res.fallback,
      });
      if (reply && readSettings().voiceReplies) await speakReply(res.audio_b64, reply);
      else setVoice('off');
    } catch (err) {
      setVoice('off');
      say('note', err instanceof Error ? err.message : String(err), 6000);
      react('worried', 3000);
    }
  }, [react, say, speakReply]);
  const stopListeningRef = useRef(stopListening);
  stopListeningRef.current = stopListening;

  const startListening = useCallback(
    async (vad: boolean) => {
      if (voiceRef.current === 'listening' || voiceRef.current === 'processing') return;
      play.current?.stop();
      play.current = null;
      setBubble(null);
      setVoice('listening');
      try {
        rec.current = await startRecorder({ vad, onLevel: setLevel, onAutoStop: () => void stopListeningRef.current() });
        if ((voiceRef.current as VoiceState) !== 'listening') {
          rec.current.cancel();
          rec.current = null;
        }
      } catch (err) {
        rec.current = null;
        setVoice('off');
        const name = err instanceof DOMException ? err.name : '';
        say(
          'note',
          name === 'NotAllowedError' || name === 'SecurityError'
            ? 'Microphone is blocked — allow it in System Settings › Privacy & Security › Microphone.'
            : `Couldn’t start the microphone${err instanceof Error ? `: ${err.message}` : ''}`,
          7000,
        );
        react('worried', 2500);
      }
    },
    [react, say],
  );
  startListeningRef.current = startListening;

  const cancelVoice = useCallback(() => {
    rec.current?.cancel();
    rec.current = null;
    play.current?.stop();
    play.current = null;
    window.speechSynthesis?.cancel();
    setLevel(0);
    setVoice('off');
  }, []);

  // ── Physics ──────────────────────────────────────────────────
  const measure = useCallback(async () => {
    const win = getCurrentWindow();
    const [pos, size, mon] = await Promise.all([win.outerPosition(), win.outerSize(), currentMonitor()]);
    const p = P.current;
    const wa = mon?.workArea ?? (mon ? { position: mon.position, size: mon.size } : null);
    const ox = wa ? wa.position.x : 0;
    const oy = wa ? wa.position.y : 0;
    const w = wa ? wa.size.width : window.screen.availWidth * dpr;
    const h = wa ? wa.size.height : window.screen.availHeight * dpr;
    p.minX = ox;
    p.maxX = ox + w - size.width;
    p.minY = oy;
    p.floorY = oy + h - size.height;
    return { x: pos.x, y: pos.y };
  }, [dpr]);

  const spawn = useCallback(async () => {
    settings.current = readSettings();
    try {
      const pos = await measure();
      const p = P.current;
      p.x = Math.min(Math.max(pos.x, p.minX), p.maxX);
      p.y = Math.min(pos.y, p.floorY);
      p.vx = (Math.random() - 0.5) * 300 * dpr; // a little sideways drift as it drops in
      p.vy = 0;
      p.sent = [NaN, NaN];
      p.nextWander = performance.now() + 15000;
      p.active = true;
    } catch (e) {
      console.warn('pet spawn failed', e);
    }
  }, [dpr, measure]);

  useEffect(() => {
    let raf = 0;
    let last = performance.now();
    const loop = (now: number) => {
      raf = requestAnimationFrame(loop);
      const p = P.current;
      const dt = Math.min(0.033, (now - last) / 1000);
      last = now;
      if (!p.active) return;

      const above = p.floorY - p.y;
      const onFloor = above < 3 * dpr && Math.abs(p.vy) < 60 * dpr;

      if (!p.dragging) {
        const idle = voiceRef.current === 'off' && !bubbleTimer.current;
        if (onFloor && settings.current.petWander && idle && now > p.nextWander && now > p.walkUntil) {
          p.walkDir = p.x < (p.minX + p.maxX) / 2 ? (Math.random() < 0.7 ? 1 : -1) : Math.random() < 0.7 ? -1 : 1;
          p.walkUntil = now + 1400 + Math.random() * 1600;
          p.nextWander = p.walkUntil + 20000 + Math.random() * 25000;
        }
        const walking = onFloor && now < p.walkUntil;
        if (walking) p.vx = p.walkDir * WALK * dpr;

        p.vy += G * dpr * dt;
        p.x += p.vx * dt;
        p.y += p.vy * dt;

        if (p.x < p.minX) { p.x = p.minX; p.vx = Math.abs(p.vx) * BOUNCE_WALL; if (walking) p.walkUntil = 0; }
        if (p.x > p.maxX) { p.x = p.maxX; p.vx = -Math.abs(p.vx) * BOUNCE_WALL; if (walking) p.walkUntil = 0; }
        if (p.y < p.minY) { p.y = p.minY; p.vy = Math.abs(p.vy) * 0.3; }
        if (p.y >= p.floorY) {
          const impact = p.vy;
          p.y = p.floorY;
          if (impact > LAND_IMPACT * dpr) p.landUntil = now + 520;
          p.vy = impact > 220 * dpr ? -impact * BOUNCE_FLOOR : 0;
          if (!walking) p.vx *= Math.exp(-9 * dt); // floor friction
        }
        if (p.walkUntil && now >= p.walkUntil && onFloor) p.walkUntil = 0;
      }

      // pose for the mascot
      let m: MascotMood | null = null;
      if (p.dragging) m = 'dragged';
      else if (p.floorY - p.y > 6 * dpr) m = 'falling';
      else if (now < p.landUntil) m = 'land';
      else if (now < p.walkUntil || Math.abs(p.vx) > 40 * dpr) m = 'run';
      if (m !== physRef.current) {
        physRef.current = m;
        setPhys(m);
      }
      if (Math.abs(p.vx) > 30 * dpr) setFlip((f) => (p.vx < 0) !== f ? p.vx < 0 : f);

      const rx = Math.round(p.x);
      const ry = Math.round(p.y);
      if (rx !== p.sent[0] || ry !== p.sent[1]) {
        p.sent = [rx, ry];
        void invoke('pet_move', { x: rx, y: ry });
      }
    };
    raf = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(raf);
  }, [dpr]);

  // ── Dragging / throwing / tapping ────────────────────────────
  const drag = useRef({ sx: 0, sy: 0, ox: 0, oy: 0, t: 0, moved: false, samples: [] as { t: number; x: number; y: number }[] });

  const onPointerDown = (e: React.PointerEvent) => {
    if (e.button !== 0) return;
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    const p = P.current;
    const d = drag.current;
    d.sx = e.screenX; d.sy = e.screenY; d.ox = p.x; d.oy = p.y; d.t = performance.now(); d.moved = false;
    d.samples = [{ t: d.t, x: p.x, y: p.y }];
    p.dragging = true;
    p.vx = 0; p.vy = 0; p.walkUntil = 0;
  };
  const onPointerMove = (e: React.PointerEvent) => {
    const p = P.current;
    if (!p.dragging) return;
    const d = drag.current;
    const nx = d.ox + (e.screenX - d.sx) * dpr;
    const ny = d.oy + (e.screenY - d.sy) * dpr;
    if (Math.hypot(nx - d.ox, ny - d.oy) > 8 * dpr) d.moved = true;
    p.x = Math.min(Math.max(nx, p.minX), p.maxX);
    p.y = Math.min(Math.max(ny, p.minY), p.floorY);
    const now = performance.now();
    d.samples.push({ t: now, x: p.x, y: p.y });
    while (d.samples.length > 2 && now - d.samples[0].t > 120) d.samples.shift();
  };
  const onPointerUp = (e: React.PointerEvent) => {
    const p = P.current;
    const d = drag.current;
    if (!p.dragging) return;
    p.dragging = false;
    try { (e.currentTarget as HTMLElement).releasePointerCapture(e.pointerId); } catch { /* already released */ }
    const now = performance.now();
    if (!d.moved && now - d.t < 450) {
      void invoke('show_main_window'); // tap → open the window
      return;
    }
    const a = d.samples[0];
    const b = d.samples[d.samples.length - 1];
    const sec = (b.t - a.t) / 1000;
    if (sec > 0.012) {
      const cap = (v: number) => Math.max(-MAX_THROW * dpr, Math.min(MAX_THROW * dpr, v));
      p.vx = cap((b.x - a.x) / sec);
      p.vy = cap((b.y - a.y) / sec);
    }
    p.nextWander = now + 20000;
  };

  // ── Events ───────────────────────────────────────────────────
  useEffect(() => {
    const offs = [
      listen('pet://spawn', () => {
        cancelVoice();
        void spawn();
      }),
      listen('pet://hide', () => {
        P.current.active = false;
        cancelVoice();
      }),
      listen<{ state: 'Pressed' | 'Released'; mode: 'hold' | 'toggle' }>('pet://talk', (e) => {
        if (!P.current.active) return;
        const { state, mode } = e.payload;
        if (state === 'Pressed') {
          if (mode === 'toggle' && voiceRef.current === 'listening') void stopListeningRef.current();
          else if (voiceRef.current === 'off' || voiceRef.current === 'speaking') void startListeningRef.current(mode === 'toggle');
        } else if (mode === 'hold' && voiceRef.current === 'listening') void stopListeningRef.current();
      }),
      listen('dumbo://talk', () => {
        if (P.current.active && (voiceRef.current === 'off' || voiceRef.current === 'speaking')) void startListeningRef.current(true);
      }),
    ];
    const onStorage = () => (settings.current = readSettings());
    window.addEventListener('storage', onStorage);
    // In case the window was shown before our listeners were ready.
    void getCurrentWindow().isVisible().then((v) => { if (v && !P.current.active) void spawn(); }).catch(() => {});
    return () => {
      offs.forEach((p) => p.then((u) => u()).catch(() => {}));
      window.removeEventListener('storage', onStorage);
    };
  }, [cancelVoice, spawn]);

  // Esc is not available (the window never takes the keyboard); idle expressions instead.
  useEffect(() => {
    const id = window.setInterval(() => {
      if (voiceRef.current === 'off' && !physRef.current && Math.random() < 0.55) {
        react(IDLE_BURSTS[Math.floor(Math.random() * IDLE_BURSTS.length)], 2000);
      }
    }, 7000);
    return () => window.clearInterval(id);
  }, [react]);

  const mood: MascotMood =
    phys ?? (voice === 'listening' ? 'listening' : voice === 'processing' ? 'thinking' : voice === 'speaking' ? 'talking' : (flash ?? 'idle'));

  return (
    <div className="pet">
      {bubble && (
        <div className={`pet__bubble pet__bubble--${bubble.who}`} onClick={() => setBubble(null)}>
          {bubble.who === 'you' ? '“' + bubble.text + '”' : bubble.text.length > 220 ? bubble.text.slice(0, 217) + '…' : bubble.text}
        </div>
      )}
      <div
        className="pet__body"
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={onPointerUp}
      >
        <div className="pet__flip" style={{ transform: flip ? 'scaleX(-1)' : undefined }}>
          <Mascot size={SIZE} mood={mood} live limbs />
        </div>
        <button
          type="button"
          className={`pet__mic pet__mic--${voice}`}
          style={{ '--lvl': level } as React.CSSProperties}
          onPointerDown={(e) => e.stopPropagation()}
          onClick={() => (voice === 'listening' ? void stopListening() : voice === 'off' || voice === 'speaking' ? void startListening(true) : cancelVoice())}
          aria-label={voice === 'listening' ? 'Send' : 'Talk to Dumbo'}
          title={voice === 'listening' ? 'Send' : 'Talk to Dumbo'}
        >
          <span className="pet__ring" />
          <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            <rect x="9" y="3" width="6" height="11" rx="3" />
            <path d="M5 11a7 7 0 0014 0M12 18v3" />
          </svg>
        </button>
      </div>
    </div>
  );
}
