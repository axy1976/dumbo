/**
 * Microphone capture (with simple voice-activity detection), WAV encoding and
 * playback. Everything stays on the device: audio is recorded in the webview,
 * handed to the local sidecar as base64 WAV, and the spoken reply comes back
 * the same way.
 */

export interface RecordingResult {
  /** 16 kHz mono 16-bit WAV, base64. */
  wavB64: string;
  durationMs: number;
}

export interface Recorder {
  /** Stop and return the audio, or null if nothing (or only silence) was captured. */
  stop: () => Promise<RecordingResult | null>;
  /** Stop and discard. */
  cancel: () => void;
}

interface RecorderOptions {
  /** Detect the end of an utterance and call `onAutoStop` (hands-free). */
  vad?: boolean;
  /** 0‥1 input level, ~20×/s, for the UI. */
  onLevel?: (level: number) => void;
  /** Fired once when speech has ended (VAD) or nobody spoke for `noSpeechMs`. */
  onAutoStop?: () => void;
  noSpeechMs?: number;
  maxMs?: number;
}

const TARGET_RATE = 16000;

function toBase64(bytes: Uint8Array): string {
  let bin = '';
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    bin += String.fromCharCode.apply(null, Array.from(bytes.subarray(i, i + chunk)));
  }
  return btoa(bin);
}

function downsample(input: Float32Array, from: number, to: number): Float32Array {
  if (from === to) return input;
  const ratio = from / to;
  const out = new Float32Array(Math.floor(input.length / ratio));
  for (let i = 0; i < out.length; i++) {
    const start = Math.floor(i * ratio);
    const end = Math.min(input.length, Math.floor((i + 1) * ratio));
    let sum = 0;
    for (let j = start; j < end; j++) sum += input[j];
    out[i] = sum / Math.max(1, end - start);
  }
  return out;
}

export function encodeWav(samples: Float32Array, rate: number): Uint8Array {
  const buf = new ArrayBuffer(44 + samples.length * 2);
  const v = new DataView(buf);
  const str = (o: number, s: string) => [...s].forEach((c, i) => v.setUint8(o + i, c.charCodeAt(0)));
  str(0, 'RIFF');
  v.setUint32(4, 36 + samples.length * 2, true);
  str(8, 'WAVE');
  str(12, 'fmt ');
  v.setUint32(16, 16, true);
  v.setUint16(20, 1, true); // PCM
  v.setUint16(22, 1, true); // mono
  v.setUint32(24, rate, true);
  v.setUint32(28, rate * 2, true);
  v.setUint16(32, 2, true);
  v.setUint16(34, 16, true);
  str(36, 'data');
  v.setUint32(40, samples.length * 2, true);
  for (let i = 0; i < samples.length; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]));
    v.setInt16(44 + i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true);
  }
  return new Uint8Array(buf);
}

export async function startRecorder(opts: RecorderOptions = {}): Promise<Recorder> {
  const { vad = false, onLevel, onAutoStop, noSpeechMs = 9000, maxMs = 60000 } = opts;

  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
  });
  const Ctx: typeof AudioContext = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
  const ctx = new Ctx();
  await ctx.resume();

  const source = ctx.createMediaStreamSource(stream);
  const proc = ctx.createScriptProcessor(4096, 1, 1);
  const mute = ctx.createGain();
  mute.gain.value = 0; // keep the graph alive without echoing the mic
  source.connect(proc);
  proc.connect(mute);
  mute.connect(ctx.destination);

  const chunks: Float32Array[] = [];
  const frameMs = (4096 / ctx.sampleRate) * 1000;
  const startedAt = performance.now();
  let noiseFloor = 0;
  let calibrated = 0;
  let voicedMs = 0;
  let silentMs = 0;
  let speechStarted = false;
  let speechFrames = 0;
  let fired = false;
  let closed = false;
  let lastLevelAt = 0;

  const fire = () => {
    if (fired) return;
    fired = true;
    onAutoStop?.();
  };

  proc.onaudioprocess = (e) => {
    if (closed) return;
    const data = e.inputBuffer.getChannelData(0);
    chunks.push(new Float32Array(data));

    let sum = 0;
    for (let i = 0; i < data.length; i++) sum += data[i] * data[i];
    const rms = Math.sqrt(sum / data.length);

    const now = performance.now();
    if (onLevel && now - lastLevelAt > 50) {
      lastLevelAt = now;
      onLevel(Math.min(1, rms * 9));
    }

    // Calibrate the noise floor on the first few frames.
    if (calibrated < 4) {
      noiseFloor = (noiseFloor * calibrated + rms) / (calibrated + 1);
      calibrated++;
      return;
    }
    const threshold = Math.max(0.018, noiseFloor * 3);
    if (rms > threshold) {
      voicedMs += frameMs;
      silentMs = 0;
      speechFrames++;
      if (voicedMs >= 160) speechStarted = true;
    } else {
      voicedMs = 0;
      if (speechStarted) silentMs += frameMs;
    }

    if (vad) {
      if (speechStarted && silentMs >= 1100) fire();
      else if (!speechStarted && now - startedAt > noSpeechMs) fire();
    }
    if (now - startedAt > maxMs) fire();
  };

  const teardown = () => {
    if (closed) return;
    closed = true;
    proc.onaudioprocess = null;
    try {
      source.disconnect();
      proc.disconnect();
      mute.disconnect();
    } catch {
      /* already disconnected */
    }
    stream.getTracks().forEach((t) => t.stop());
    void ctx.close();
  };

  return {
    async stop() {
      const rate = ctx.sampleRate;
      teardown();
      const total = chunks.reduce((n, c) => n + c.length, 0);
      if (total < rate * 0.3 || speechFrames < 2) return null; // too short / only silence
      const all = new Float32Array(total);
      let o = 0;
      for (const c of chunks) {
        all.set(c, o);
        o += c.length;
      }
      const pcm = downsample(all, rate, TARGET_RATE);
      return { wavB64: toBase64(encodeWav(pcm, TARGET_RATE)), durationMs: (pcm.length / TARGET_RATE) * 1000 };
    },
    cancel: teardown,
  };
}

// ── Playback ─────────────────────────────────────────────────

export interface Playback {
  /** Resolves when playback ends (or is stopped). */
  done: Promise<void>;
  stop: () => void;
}

export function playWavB64(b64: string): Playback {
  const bytes = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
  const url = URL.createObjectURL(new Blob([bytes], { type: 'audio/wav' }));
  const audio = new Audio(url);
  let finish: () => void = () => {};
  const done = new Promise<void>((resolve) => {
    finish = () => {
      URL.revokeObjectURL(url);
      resolve();
    };
    audio.onended = finish;
    audio.onerror = finish;
  });
  void audio.play().catch(finish);
  return {
    done,
    stop: () => {
      audio.pause();
      finish();
    },
  };
}

/** Browser/OS speech synthesis — local fallback when the core returned no audio. */
export function speakWithBrowser(text: string): Playback {
  const synth = window.speechSynthesis;
  if (!synth || !text.trim()) return { done: Promise.resolve(), stop: () => {} };
  let finish: () => void = () => {};
  const done = new Promise<void>((resolve) => {
    finish = resolve;
  });
  const u = new SpeechSynthesisUtterance(text);
  u.onend = finish;
  u.onerror = finish;
  synth.cancel();
  synth.speak(u);
  return {
    done,
    stop: () => {
      synth.cancel();
      finish();
    },
  };
}
