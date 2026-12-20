import { useEffect, useState } from 'react';

export type ThemeKey = 'paper' | 'ink' | 'glass' | 'sage';
export type AccentKey = 'bubblegum' | 'tangerine' | 'forest' | 'cobalt' | 'plum';
export type TextSize = 'small' | 'medium' | 'large';

export interface Settings {
  theme: ThemeKey;
  accent: AccentKey;
  textSize: TextSize;
  typingEffect: boolean;
  typingSpeed: number; // characters per second
  mascotReacts: boolean; // eyes follow the cursor + expressions
  showDetails: boolean; // mood + memories under replies
  enterToSend: boolean;
  reduceMotion: boolean;
  // desktop integration
  showMenuBarIcon: boolean; // tray / menu-bar icon
  closeToMenuBar: boolean; // closing the window keeps Dumbo running in the menu bar
  floatingMascot: boolean; // desktop pet when the window is closed
  petWander: boolean; // pet strolls along the bottom of the screen now and then
  talkShortcut: string; // global push-to-talk accelerator
  toggleShortcut: string; // global show/hide accelerator
  talkMode: 'hold' | 'toggle';
  // voice
  voiceReplies: boolean; // speak the answer after a spoken question
  speakReplies: boolean; // also speak answers to typed questions
  handsFree: boolean; // keep listening after each reply (conversation mode)
  // expressions
  idleExpressions: boolean; // random winks / smirks while idle
  reactions: boolean; // react to replies with emoji-style expressions
}

export const DEFAULT_SETTINGS: Settings = {
  theme: 'paper',
  accent: 'bubblegum',
  textSize: 'medium',
  typingEffect: true,
  typingSpeed: 70,
  mascotReacts: true,
  showDetails: true,
  enterToSend: true,
  reduceMotion: false,
  showMenuBarIcon: true,
  closeToMenuBar: true,
  floatingMascot: true,
  petWander: true,
  talkShortcut: 'CommandOrControl+Shift+Space',
  toggleShortcut: 'CommandOrControl+Shift+D',
  talkMode: 'hold',
  voiceReplies: true,
  speakReplies: false,
  handsFree: false,
  idleExpressions: true,
  reactions: true,
};

/** Preview swatches for the theme picker: [canvas, surface, line, text]. */
export const THEMES: Record<ThemeKey, { label: string; note: string; preview: [string, string, string, string] }> = {
  paper: { label: 'Paper', note: 'Warm & editorial', preview: ['#f6f3ee', '#fffdfa', '#e4ddd3', '#231f20'] },
  ink: { label: 'Ink', note: 'Quiet dark', preview: ['#151314', '#1d1b1c', '#2c2829', '#f3eeea'] },
  glass: { label: 'Glass', note: 'Frosted pastels', preview: ['#e9dcf0', '#f6f1f8', '#ffffff', '#2a2433'] },
  sage: { label: 'Sage', note: 'Calm green-grey', preview: ['#eef1ea', '#f9faf6', '#d9dfd2', '#1f2a24'] },
};

export const ACCENTS: Record<AccentKey, { label: string; color: string; dark: string }> = {
  bubblegum: { label: 'Bubblegum', color: '#e4507c', dark: '#ff7aa0' },
  tangerine: { label: 'Tangerine', color: '#e8651a', dark: '#ff8a47' },
  forest: { label: 'Forest', color: '#2b7a56', dark: '#4cc28a' },
  cobalt: { label: 'Cobalt', color: '#3558d6', dark: '#7a96ff' },
  plum: { label: 'Plum', color: '#8a42b0', dark: '#c58aee' },
};

export const TEXT_SIZES: Record<TextSize, number> = { small: 13.5, medium: 15, large: 16.5 };

const KEY = 'dumbo.settings.v2';
const LEGACY_KEY = 'dumbo.settings.v1';

export function readSettings(): Settings {
  try {
    const raw = localStorage.getItem(KEY);
    if (raw) return { ...DEFAULT_SETTINGS, ...JSON.parse(raw) };

    // Migrate v1 (dark/light + gradient accents).
    const old = localStorage.getItem(LEGACY_KEY);
    if (old) {
      const o = JSON.parse(old);
      const { theme: _t, accent: _a, ...rest } = o;
      return { ...DEFAULT_SETTINGS, ...rest, theme: o.theme === 'dark' ? 'ink' : 'paper' };
    }
  } catch {
    /* ignore corrupt storage */
  }
  return DEFAULT_SETTINGS;
}

/** Settings persisted to localStorage and applied to <html> as data attributes + CSS variables. */
export function useSettings() {
  const [settings, setSettings] = useState<Settings>(readSettings);

  useEffect(() => {
    localStorage.setItem(KEY, JSON.stringify(settings));
    const root = document.documentElement;
    const accent = ACCENTS[settings.accent] ?? ACCENTS.bubblegum;
    const dark = settings.theme === 'ink';
    root.dataset.theme = settings.theme;
    root.dataset.motion = settings.reduceMotion ? 'reduced' : 'full';
    root.style.setProperty('--accent', dark ? accent.dark : accent.color);
    root.style.setProperty('--fs', `${TEXT_SIZES[settings.textSize] ?? 15}px`);
  }, [settings]);

  const update = <K extends keyof Settings>(key: K, value: Settings[K]) =>
    setSettings((s) => ({ ...s, [key]: value }));
  const reset = () => setSettings(DEFAULT_SETTINGS);

  return { settings, update, reset };
}
