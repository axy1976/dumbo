import './mascot.css';
import { useEffect, useId, useRef } from 'react';
import { pointer, subscribe, wake } from './gaze';

/**
 * Dumbo — a pink textured brain with thin round glasses, navy arms and legs.
 * The body is a small rig: arms, hands, legs and props are driven from code, so every
 * mood has its own pose (dumbbells, light bulb, running, lying down, on fire…) and
 * reacts to what's around it (being dragged, falling, landing in the desktop pet).
 */

export type MascotMood =
  // functional
  | 'idle'
  | 'thinking'
  | 'talking'
  | 'listening'
  // emoji
  | 'smile' // 😊
  | 'happy' // 😄
  | 'laugh' // 😂
  | 'smirk' // 😏
  | 'wink' // 😉
  | 'deadpan' // 😑
  | 'sad' // 😔
  | 'surprised' // 😮
  | 'love' // 😍
  | 'sleepy' // 😴
  | 'angry' // 😠
  | 'cool' // 😎
  // situations
  | 'strong' // 💪 working hard (dumbbells)
  | 'worried' // 😰
  | 'idea' // 💡
  | 'tired' // 🥵
  | 'cheer' // 🙌
  | 'run' // 🏃
  | 'jump' // 🪢
  // desktop-pet physics
  | 'dragged'
  | 'falling'
  | 'land';

/** For pickers / galleries. */
export const MOODS: { mood: MascotMood; emoji: string; label: string }[] = [
  { mood: 'smile', emoji: '😊', label: 'Smile' },
  { mood: 'happy', emoji: '😄', label: 'Happy' },
  { mood: 'laugh', emoji: '😂', label: 'Laugh' },
  { mood: 'smirk', emoji: '😏', label: 'Smirk' },
  { mood: 'wink', emoji: '😉', label: 'Wink' },
  { mood: 'deadpan', emoji: '😑', label: 'Deadpan' },
  { mood: 'sad', emoji: '😔', label: 'Sad' },
  { mood: 'surprised', emoji: '😮', label: 'Surprised' },
  { mood: 'love', emoji: '😍', label: 'Love' },
  { mood: 'sleepy', emoji: '😴', label: 'Sleepy' },
  { mood: 'angry', emoji: '😠', label: 'Angry' },
  { mood: 'cool', emoji: '😎', label: 'Cool' },
  { mood: 'thinking', emoji: '🤔', label: 'Thinking' },
  { mood: 'idle', emoji: '🙂', label: 'Idle' },
  { mood: 'strong', emoji: '💪', label: 'Workout' },
  { mood: 'worried', emoji: '😰', label: 'Worried' },
  { mood: 'idea', emoji: '💡', label: 'Idea' },
  { mood: 'tired', emoji: '🥵', label: 'Exhausted' },
  { mood: 'cheer', emoji: '🙌', label: 'Cheer' },
  { mood: 'run', emoji: '🏃', label: 'Run' },
  { mood: 'jump', emoji: '🪢', label: 'Jump rope' },
];

interface Props {
  size?: number;
  mood?: MascotMood;
  /** Eyes follow the cursor, limbs animate. Off = a still illustration. */
  live?: boolean;
  /** Gentle floating (hero use). */
  float?: boolean;
  /** Arms + legs (default on from 56px; tiny avatars show just the brain). */
  limbs?: boolean;
  className?: string;
  onClick?: () => void;
}

// ── Palette ───────────────────────────────────────────────────
const NAVY = '#1c2258';
const NAVY_LINE = '#6f7cc0'; // finger lines on the hands
const PINK = '#f5a79d';
const PINK_LIGHT = '#fcc9bf';
const PINK_DARK = '#ea8b85';
const FOLD = '#e4807b';
const OUTLINE = '#df7973';
const LID = '#f7b4aa';
const WHITE = '#fffafa';
const CORAL = '#e8665f';
const TONGUE = '#f7958d';

// ── Face geometry ─────────────────────────────────────────────
const EYE_L = { x: 88, y: 104 };
const EYE_R = { x: 152, y: 104 };
const LENS_R = 27;
const RX = 12; // pupil travel
const RY = 10;

type EyeMode = 'open' | 'arc' | 'closed' | 'heart' | 'shade';
type Mouth = 'smile' | 'grin' | 'big' | 'smirk' | 'flat' | 'frown' | 'o' | 'scream' | 'oSmall' | 'think' | 'talk' | 'wavy' | 'grit' | 'tired';
type Extra =
  | 'thought' | 'zzz' | 'hearts' | 'tears' | 'tear' | 'sparkle' | 'anger' | 'sweat' | 'shake'
  | 'bulb' | 'swirl' | 'steam' | 'fire' | 'band' | 'dumbbell' | 'rope' | 'exclaim';

interface Face {
  eyeL: EyeMode;
  eyeR: EyeMode;
  lidL?: number;
  lidR?: number;
  pupil?: number;
  browL: [number, number]; // [dy, rotation°]
  browR: [number, number];
  mouth: Mouth;
  blush?: number;
  gaze?: [number, number];
  extras?: Extra[];
}

const B0: [number, number] = [0, 0];
const FACES: Record<MascotMood, Face> = {
  idle: { eyeL: 'open', eyeR: 'open', browL: B0, browR: B0, mouth: 'smile', blush: 0.35 },
  smile: { eyeL: 'arc', eyeR: 'arc', browL: [-1, 0], browR: [-1, 0], mouth: 'smile', blush: 0.9 },
  happy: { eyeL: 'arc', eyeR: 'arc', browL: [-4, -3], browR: [-4, 3], mouth: 'grin', blush: 0.6, extras: ['sparkle'] },
  laugh: { eyeL: 'arc', eyeR: 'arc', browL: [-3, -4], browR: [-3, 4], mouth: 'big', blush: 0.7, extras: ['tears'] },
  smirk: { eyeL: 'open', eyeR: 'open', lidL: 0.42, lidR: 0.42, browL: [-6, -9], browR: [2, 5], mouth: 'smirk', blush: 0.15, gaze: [0.85, 0.05] },
  wink: { eyeL: 'open', eyeR: 'arc', browL: [-2, -2], browR: [4, 4], mouth: 'smile', blush: 0.5 },
  deadpan: { eyeL: 'open', eyeR: 'open', lidL: 0.5, lidR: 0.5, browL: [3, 0], browR: [3, 0], mouth: 'flat', gaze: [0, 0.15] },
  sad: { eyeL: 'open', eyeR: 'open', lidL: 0.3, lidR: 0.3, browL: [-1, -15], browR: [-1, 15], mouth: 'frown', gaze: [0, 0.85], extras: ['tear'] },
  surprised: { eyeL: 'open', eyeR: 'open', pupil: 0.7, browL: [-10, 0], browR: [-10, 0], mouth: 'o', extras: ['exclaim'] },
  love: { eyeL: 'heart', eyeR: 'heart', browL: [-4, -3], browR: [-4, 3], mouth: 'grin', blush: 0.9, extras: ['hearts'] },
  sleepy: { eyeL: 'closed', eyeR: 'closed', browL: [3, 0], browR: [3, 0], mouth: 'oSmall', blush: 0.2, extras: ['zzz'] },
  angry: { eyeL: 'open', eyeR: 'open', lidL: 0.32, lidR: 0.32, browL: [4, 19], browR: [4, -19], mouth: 'grit', blush: 0.5, extras: ['anger', 'steam', 'fire'], gaze: [0, 0.05] },
  cool: { eyeL: 'shade', eyeR: 'shade', browL: [-3, 0], browR: [-3, 0], mouth: 'smirk', extras: ['sparkle'] },
  thinking: { eyeL: 'open', eyeR: 'open', browL: [-8, -7], browR: [2, 3], mouth: 'think', extras: ['thought'] },
  talking: { eyeL: 'open', eyeR: 'open', browL: [-1, 0], browR: [-1, 0], mouth: 'talk', blush: 0.3 },
  listening: { eyeL: 'open', eyeR: 'open', browL: [-7, 0], browR: [-7, 0], mouth: 'oSmall', gaze: [0.2, 0.9] },
  strong: { eyeL: 'open', eyeR: 'open', browL: [2, 10], browR: [2, -10], mouth: 'frown', extras: ['sweat', 'shake', 'band', 'dumbbell'], gaze: [0.5, -0.5] },
  worried: { eyeL: 'open', eyeR: 'open', pupil: 0.8, browL: [-6, -12], browR: [-6, 12], mouth: 'wavy', extras: ['sweat', 'shake'] },
  idea: { eyeL: 'closed', eyeR: 'closed', browL: [-5, -4], browR: [-2, 6], mouth: 'smile', blush: 0.4, extras: ['bulb'] },
  tired: { eyeL: 'open', eyeR: 'open', lidL: 0.55, lidR: 0.55, browL: [0, -8], browR: [0, 8], mouth: 'tired', extras: ['sweat', 'swirl'], gaze: [0, 0.4] },
  cheer: { eyeL: 'open', eyeR: 'open', browL: [-6, -4], browR: [-6, 4], mouth: 'grin', blush: 0.5, extras: ['sparkle'], gaze: [0, -0.4] },
  run: { eyeL: 'open', eyeR: 'open', browL: [1, 8], browR: [1, -8], mouth: 'tired', extras: ['sweat', 'band'], gaze: [0.8, 0] },
  jump: { eyeL: 'open', eyeR: 'open', browL: [-2, 6], browR: [-2, -6], mouth: 'frown', extras: ['sweat', 'shake', 'rope'], gaze: [0, 0.2] },
  dragged: { eyeL: 'open', eyeR: 'open', pupil: 0.75, browL: [-7, -10], browR: [-7, 10], mouth: 'wavy', extras: ['sweat'], gaze: [0, -0.5] },
  falling: { eyeL: 'open', eyeR: 'open', pupil: 0.6, browL: [-10, -8], browR: [-10, 8], mouth: 'scream', extras: ['shake'] },
  land: { eyeL: 'closed', eyeR: 'closed', browL: [4, -6], browR: [4, 6], mouth: 'flat' },
};

// ── Pose rig ──────────────────────────────────────────────────
type Hand = 'mitt' | 'fist' | 'thumb';
interface Pose {
  lx: number; ly: number; lb: number; // left hand target (body space), elbow bend
  rx: number; ry: number; rb: number;
  fLx: number; fLy: number; fLk: number; // feet (world), knee bend
  fRx: number; fRy: number; fRk: number;
  tilt: number; dy: number; sx: number; sy: number;
}
interface PoseDef extends Partial<Pose> {
  lh?: Hand;
  rh?: Hand;
}

const PIV = 214; // ground pivot for squash / tilt
const HIP_L: [number, number] = [96, 150];
const HIP_R: [number, number] = [144, 150];
const SH_L: [number, number] = [46, 122];
const SH_R: [number, number] = [194, 122];

const DEF: Pose = {
  lx: 24, ly: 152, lb: 9, rx: 216, ry: 152, rb: -9,
  fLx: 92, fLy: 214, fLk: 5, fRx: 148, fRy: 214, fRk: -5,
  tilt: 0, dy: 0, sx: 1, sy: 1,
};
const KEYS = Object.keys(DEF) as (keyof Pose)[];

const LYING: PoseDef = { dy: 46, sy: 0.8, sx: 1.05, lx: 10, ly: 157, lb: 6, rx: 230, ry: 157, rb: -6, fLx: 62, fLy: 218, fLk: 3, fRx: 196, fRy: 196, fRk: -16 };

const POSES: Partial<Record<MascotMood, PoseDef>> = {
  idle: {},
  smile: {},
  thinking: { rx: 166, ry: 142, rb: -20, lx: 112, ly: 160, lb: 16, tilt: -1.5 },
  talking: { lx: 30, ly: 138, lb: 10, rx: 210, ry: 138, rb: -10 },
  listening: { rx: 206, ry: 86, rb: -22, tilt: 3 },
  happy: { lx: 38, ly: 44, lb: -16, rx: 202, ry: 44, rb: 16, fLx: 86, fRx: 154 },
  laugh: { lx: 96, ly: 152, lb: 22, rx: 144, ry: 152, rb: -22, fLx: 88, fRx: 152 },
  smirk: { rx: 188, ry: 138, rb: -30, tilt: -2.5 },
  wink: { rx: 220, ry: 72, rb: -8 },
  deadpan: { lx: 30, ly: 160, rx: 210, ry: 160 },
  sad: { lx: 38, ly: 168, lb: 3, rx: 202, ry: 168, rb: -3, fLx: 98, fRx: 142, dy: 4, sy: 0.97, tilt: -2 },
  surprised: { lx: 4, ly: 74, lb: -12, rx: 236, ry: 74, rb: 12, fLx: 80, fRx: 160, dy: -4 },
  love: { lx: 120, ly: 152, lb: 18, rx: 172, ry: 134, rb: -14, tilt: 2 },
  sleepy: LYING,
  angry: { lx: 30, ly: 62, lb: -14, lh: 'fist', rx: 210, ry: 62, rb: 14, rh: 'fist', fLx: 78, fRx: 162, tilt: 0 },
  cool: { rx: 216, ry: 104, rb: -12, rh: 'thumb', lx: 190, ly: 150, lb: -20, tilt: 2.5 },
  strong: { lx: 56, ly: 46, lb: -22, lh: 'fist', rx: 184, ry: 46, rb: 22, rh: 'fist', fLx: 72, fRx: 168 },
  worried: { lx: 108, ly: 140, lb: 26, rx: 132, ry: 140, rb: -26, fLx: 98, fRx: 142, fLk: 12, fRk: -12 },
  idea: { rx: 176, ry: 148, rb: -18, lx: 108, ly: 160, lb: 18, tilt: -2 },
  tired: LYING,
  cheer: { lx: 24, ly: 56, lb: -8, lh: 'thumb', rx: 216, ry: 56, rb: 8, rh: 'thumb', fLx: 78, fRx: 162 },
  run: { tilt: 7, lx: 54, ly: 150, rx: 186, ry: 150 },
  jump: { lx: 38, ly: 126, lb: 12, lh: 'fist', rx: 202, ry: 126, rb: -12, rh: 'fist' },
  dragged: { lx: 52, ly: 20, lb: -10, rx: 188, ry: 20, rb: 10, fLx: 94, fLy: 188, fRx: 146, fRy: 192, fLk: 10, fRk: -10 },
  falling: { lx: 28, ly: 22, lb: -14, rx: 212, ry: 22, rb: 14, fLx: 84, fRx: 156, fLy: 206, fRy: 206 },
  land: { sx: 1.13, sy: 0.84, lx: 6, ly: 158, rx: 234, ry: 158, fLx: 72, fRx: 168 },
};

const sin = Math.sin;
type Anim = (t: number, p: Pose) => void;
const ANIMS: Partial<Record<MascotMood, Anim>> = {
  idle: (t, p) => { p.sy += sin(t * 2.1) * 0.008; p.tilt += sin(t * 0.9) * 0.4; },
  smile: (t, p) => { p.sy += sin(t * 2.1) * 0.008; p.ly += sin(t * 2.1) * 1.5; },
  thinking: (t, p) => { p.tilt += sin(t * 1.6) * 1.6; p.ry += sin(t * 3) * 2; },
  talking: (t, p) => {
    p.ly += sin(t * 7) * 9; p.ry += sin(t * 7 + 2.4) * 9;
    p.lx += sin(t * 5) * 4; p.rx -= sin(t * 5 + 1) * 4;
    p.dy += -Math.abs(sin(t * 7)) * 1.5; p.tilt += sin(t * 3.5) * 1.1;
  },
  listening: (t, p) => { p.tilt += sin(t * 1.8) * 1.2; p.ry += sin(t * 2.5) * 2; },
  happy: (t, p) => {
    const h = Math.abs(sin(t * 6)); p.dy -= h * 15; p.fLy -= h * 9; p.fRy -= h * 9;
    p.ly += sin(t * 12) * 6; p.ry += sin(t * 12 + 1.5) * 6; p.sy += (1 - h) * -0.02;
  },
  laugh: (t, p) => {
    p.tilt += sin(t * 20) * 2.2; p.dy += sin(t * 40) * 1.6;
    p.ly += sin(t * 20) * 3; p.ry -= sin(t * 20) * 3;
  },
  smirk: (t, p) => { p.tilt += sin(t * 1.4) * 0.8; },
  wink: (t, p) => { p.rx += sin(t * 7) * 10; p.ry += sin(t * 7 + 1.6) * 3; p.tilt += sin(t * 2) * 0.6; },
  sad: (t, p) => { p.dy += sin(t * 1.5) * 1.5; p.sy += sin(t * 1.5) * 0.006; },
  surprised: (t, p) => { p.ly += sin(t * 14) * 2; p.ry += sin(t * 14 + 1) * 2; p.dy += sin(t * 5) * 1; },
  love: (t, p) => { p.tilt += sin(t * 2.4) * 3; p.dy += -Math.abs(sin(t * 2.4)) * 3; p.ry += sin(t * 4.8) * 2; },
  sleepy: (t, p) => { p.sy += sin(t * 1.6) * 0.018; p.fRy += sin(t * 1.6) * 1.5; },
  angry: (t, p) => {
    p.tilt += sin(t * 38) * 1.1; p.dy += sin(t * 45) * 0.8;
    p.ly += sin(t * 9) * 5; p.ry += sin(t * 9 + 3) * 5;
  },
  cool: (t, p) => { p.tilt += sin(t * 1.2) * 1; p.rb += sin(t * 3) * 3; },
  strong: (t, p) => {
    const s = sin(t * 3.6); p.ly += s * 20 + 6; p.ry += s * 20 + 6;
    p.dy += -s * 3; p.fLk += s * 3; p.fRk -= s * 3; p.tilt += sin(t * 28) * 0.5;
  },
  worried: (t, p) => {
    p.tilt += sin(t * 30) * 1.3; p.fLx += sin(t * 34) * 1.6; p.fRx += sin(t * 34 + 1) * 1.6;
    p.ly += sin(t * 28) * 2; p.ry += sin(t * 28 + 2) * 2;
  },
  idea: (t, p) => { p.tilt += sin(t * 2) * 1.2; p.ry += sin(t * 3) * 2; },
  tired: (t, p) => { p.sy += sin(t * 2.2) * 0.025; p.fRy += sin(t * 2.2) * 3; p.fRx += sin(t * 2.2) * 2; },
  cheer: (t, p) => {
    p.ly += sin(t * 6) * 8; p.ry += sin(t * 6 + 3.1) * 8;
    const h = Math.abs(sin(t * 3)); p.dy -= h * 8; p.fLy -= h * 5; p.fRy -= h * 5;
  },
  run: (t, p) => {
    const s = sin(t * 10), c = Math.cos(t * 10);
    p.fLx += s * 22; p.fLy -= Math.max(0, c) * 16;
    p.fRx -= s * 22; p.fRy -= Math.max(0, -c) * 16;
    p.lx += -s * 24; p.ly -= Math.abs(c) * 6; p.rx += s * 24; p.ry -= Math.abs(c) * 6;
    p.dy += -Math.abs(s) * 6; p.tilt += s * 1.2; p.fLk = 12; p.fRk = -12;
  },
  jump: (t, p) => {
    const j = Math.max(0, sin(t * 5.5));
    p.dy -= j * 34; p.fLy -= j * 28; p.fRy -= j * 28; p.fLk += j * 10; p.fRk -= j * 10;
    p.lx += sin(t * 11) * 6; p.rx -= sin(t * 11) * 6; p.sy -= (1 - j) * 0.02;
  },
  dragged: (t, p) => {
    p.ly += sin(t * 9) * 12; p.ry += sin(t * 9 + 2.2) * 12;
    p.lx += sin(t * 7) * 8; p.rx += sin(t * 7 + 1) * 8;
    p.fLx += sin(t * 6) * 9; p.fRx += sin(t * 6 + 2.6) * 9; p.fLy += sin(t * 6) * 4; p.fRy += sin(t * 6 + 2.6) * 4;
    p.tilt += sin(t * 4) * 4; p.dy -= 6;
  },
  falling: (t, p) => {
    p.ly += sin(t * 24) * 10; p.ry += sin(t * 24 + 2) * 10;
    p.fLx += sin(t * 20) * 8; p.fRx += sin(t * 20 + 2) * 8; p.fLy += sin(t * 20) * 6; p.fRy += sin(t * 20 + 2) * 6;
    p.tilt += sin(t * 12) * 3; p.dy -= 4;
  },
};

// ── Geometry helpers ──────────────────────────────────────────
const f1 = (n: number) => n.toFixed(1);
const rad = (d: number) => (d * Math.PI) / 180;

function bodyXf(p: Pose): string {
  return `translate(0 ${f1(p.dy)}) translate(120 ${PIV}) rotate(${p.tilt.toFixed(2)}) scale(${p.sx.toFixed(3)} ${p.sy.toFixed(3)}) translate(-120 ${-PIV})`;
}

function toWorld(x: number, y: number, p: Pose): [number, number] {
  const x1 = (x - 120) * p.sx;
  const y1 = (y - PIV) * p.sy;
  const c = Math.cos(rad(p.tilt));
  const s = Math.sin(rad(p.tilt));
  return [120 + x1 * c - y1 * s, PIV + x1 * s + y1 * c + p.dy];
}

/** Tube from a to b, bulging sideways by `bend`. Returns the path + the control point. */
function tube(a: [number, number], b: [number, number], bend: number): { d: string; c: [number, number] } {
  const mx = (a[0] + b[0]) / 2;
  const my = (a[1] + b[1]) / 2;
  const dx = b[0] - a[0];
  const dy = b[1] - a[1];
  const len = Math.hypot(dx, dy) || 1;
  const c: [number, number] = [mx - (dy / len) * bend, my + (dx / len) * bend];
  return { d: `M${f1(a[0])} ${f1(a[1])}Q${f1(c[0])} ${f1(c[1])} ${f1(b[0])} ${f1(b[1])}`, c };
}

function handXf(c: [number, number], h: [number, number]): string {
  const dx = h[0] - c[0];
  const dy = h[1] - c[1];
  const ang = (Math.atan2(-dx, dy) * 180) / Math.PI;
  return `translate(${f1(h[0])} ${f1(h[1])}) rotate(${f1(ang)}) scale(1.22)`;
}

interface Geom {
  body: string;
  armL: string; armR: string;
  handL: string; handR: string;
  legL: string; legR: string;
  footL: string; footR: string;
  dbL: string; dbR: string;
  rope: string;
  shadow: { rx: number; o: number };
}

function geom(p: Pose): Geom {
  const aL = tube(SH_L, [p.lx, p.ly], p.lb);
  const aR = tube(SH_R, [p.rx, p.ry], p.rb);
  const hipL = toWorld(HIP_L[0], HIP_L[1], p);
  const hipR = toWorld(HIP_R[0], HIP_R[1], p);
  const lL = tube(hipL, [p.fLx, p.fLy - 4], p.fLk);
  const lR = tube(hipR, [p.fRx, p.fRy - 4], p.fRk);
  const hL = toWorld(p.lx, p.ly, p);
  const hR = toWorld(p.rx, p.ry, p);
  const lift = Math.max(0, 214 - Math.min(p.fLy, p.fRy));
  // jump rope: over the head while airborne, under the feet when landing
  const ropeY = p.dy < -4 ? 262 : -40;
  return {
    body: bodyXf(p),
    armL: aL.d, armR: aR.d,
    handL: handXf(aL.c, [p.lx, p.ly]), handR: handXf(aR.c, [p.rx, p.ry]),
    legL: lL.d, legR: lR.d,
    footL: `translate(${f1(p.fLx)} ${f1(p.fLy)}) scale(-1 1)`,
    footR: `translate(${f1(p.fRx)} ${f1(p.fRy)})`,
    dbL: `translate(${f1(p.lx)} ${f1(p.ly - 8)})`, dbR: `translate(${f1(p.rx)} ${f1(p.ry - 8)})`,
    rope: `M${f1(hL[0])} ${f1(hL[1])}C${f1(hL[0] - 70)} ${ropeY} ${f1(hR[0] + 70)} ${ropeY} ${f1(hR[0])} ${f1(hR[1])}`,
    shadow: { rx: 66 - lift * 0.5 - Math.max(0, -p.dy) * 0.6, o: 0.16 - Math.min(0.1, (lift + Math.max(0, -p.dy)) / 400) },
  };
}

function poseFor(mood: MascotMood): { pose: Pose; lh: Hand; rh: Hand } {
  const d = POSES[mood] ?? {};
  const pose = { ...DEF, ...d } as Pose;
  return { pose, lh: d.lh ?? 'mitt', rh: d.rh ?? 'mitt' };
}

// ── Cartoon brain: bumpy ellipse + soft folds ─────────────────
function rng(seed: number) {
  return () => {
    seed |= 0;
    seed = (seed + 0x6d2b79f5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export const BODY = { cx: 120, cy: 98, rx: 80, ry: 58 };

const LUMPS: [number, number, number][] = (() => {
  const rand = rng(21);
  const N = 28;
  const out: [number, number, number][] = [];
  for (let i = 0; i < N; i++) {
    const a = ((i + 0.4) / N) * Math.PI * 2;
    out.push([BODY.cx + Math.cos(a) * BODY.rx, BODY.cy + Math.sin(a) * BODY.ry, 9 + rand() * 4]);
  }
  return out;
})();
/** Silhouette lobes — reused by the tray-icon generator. */
export const BRAIN_LUMPS = LUMPS;

function smooth(pts: [number, number][]): string {
  let d = `M${f1(pts[0][0])} ${f1(pts[0][1])}`;
  for (let i = 0; i < pts.length - 1; i++) {
    const p0 = pts[i - 1] ?? pts[i];
    const p1 = pts[i];
    const p2 = pts[i + 1];
    const p3 = pts[i + 2] ?? p2;
    d += `C${f1(p1[0] + (p2[0] - p0[0]) / 6)} ${f1(p1[1] + (p2[1] - p0[1]) / 6)} ${f1(p2[0] - (p3[0] - p1[0]) / 6)} ${f1(p2[1] - (p3[1] - p1[1]) / 6)} ${f1(p2[0])} ${f1(p2[1])}`;
  }
  return d;
}

const FOLDS: string[] = (() => {
  const rand = rng(5);
  const out: string[] = [];
  for (const hx of [80, 160]) {
    for (let k = 1; k <= 7; k++) {
      const rx = k * 11.5;
      const ry = k * 9.5;
      let a = rand() * 50;
      while (a < 360) {
        const span = 36 + rand() * 70;
        const steps = Math.max(3, Math.round(span / 16));
        const pts: [number, number][] = [];
        for (let s = 0; s <= steps; s++) {
          const ang = rad(a + (span * s) / steps);
          const w = (s % 2 ? 1 : -1) * (1.5 + rand() * 3);
          pts.push([hx + Math.cos(ang) * (rx + w), BODY.cy + Math.sin(ang) * (ry + w)]);
        }
        out.push(smooth(pts));
        a += span + 20 + rand() * 40;
      }
    }
  }
  return out;
})();
const FISSURE = 'M120 36C115 46 125 52 119 62C114 70 124 76 120 84';

function Body({ fill, stroke, sw }: { fill: string; stroke?: string; sw?: number }) {
  return (
    <>
      <ellipse cx={BODY.cx} cy={BODY.cy} rx={BODY.rx} ry={BODY.ry} fill={fill} stroke={stroke} strokeWidth={sw} />
      {LUMPS.map(([cx, cy, r], i) => (
        <circle key={i} cx={cx} cy={cy} r={r} fill={fill} stroke={stroke} strokeWidth={sw} />
      ))}
    </>
  );
}

// ── Small art pieces ──────────────────────────────────────────
const HEART = 'M0 7C-11 -2 -10 -12 0 -6C10 -12 11 -2 0 7Z';
const DROP = 'M0 0C4 6 6 10 0 13C-6 10 -4 6 0 0Z';
const STAR = 'M0-12Q2-2 12 0Q2 2 0 12Q-2 2-12 0Q-2-2 0-12Z';
const SPIRAL = (() => {
  let d = 'M0 0';
  for (let i = 1; i <= 36; i++) {
    const a = i * 0.55;
    const r = 0.55 * a;
    d += `L${f1(Math.cos(a) * r)} ${f1(Math.sin(a) * r)}`;
  }
  return d;
})();
const CLOUD = 'M-14 6C-22 6-22-6-12-7C-12-17 4-19 8-10C18-14 24-2 16 6Z';
const FLAME = 'M0 0C-14-16-6-30-12-48C4-38 4-24 10-34C20-18 14-6 0 0Z';
const GRIN = 'M102 138Q120 143 138 138C138 152 130 158 120 158C110 158 102 152 102 138Z';

function Hand({ shape, refEl }: { shape: Hand; refEl?: React.Ref<SVGGElement> }) {
  // local space: wrist at (0,0), fingers toward +y
  return (
    <g ref={refEl}>
      {shape === 'mitt' && (
        <>
          <path d="M-8 2C-12 10-10 22-2 24C6 26 12 20 11 10C10 3 6 0 0 0Z" fill={NAVY} />
          <ellipse cx="-9" cy="9" rx="3.6" ry="7" fill={NAVY} transform="rotate(18 -9 9)" />
          <path d="M-3 16Q-3 21-2 23M3 15Q3 20 4 22" stroke={NAVY_LINE} strokeWidth="1.6" />
        </>
      )}
      {shape === 'fist' && (
        <>
          <rect x="-10" y="1" width="21" height="19" rx="8" fill={NAVY} />
          <path d="M-5 12Q-5 16-4 18M1 12Q1 16 2 18M7 12Q7 16 8 18" stroke={NAVY_LINE} strokeWidth="1.6" />
        </>
      )}
      {shape === 'thumb' && (
        <>
          <rect x="-10" y="1" width="21" height="17" rx="8" fill={NAVY} />
          <rect x="-3.5" y="14" width="8" height="16" rx="4" fill={NAVY} />
          <path d="M-6 8Q-6 11-5 13M0 8Q0 11 1 13M6 8Q6 11 7 13" stroke={NAVY_LINE} strokeWidth="1.6" />
        </>
      )}
    </g>
  );
}

const SHOE = 'M-11 -6C-11 -13 2 -14 6 -8C14 -7 21 -2 20 4C19 9 14 10 10 10H-8C-13 10-14 0-11 -6Z';

export default function Mascot({ size = 96, mood = 'idle', live = true, float = false, limbs, className = '', onClick }: Props) {
  const showLimbs = limbs ?? size >= 56;
  const uid = useId().replace(/:/g, '');
  const svgRef = useRef<SVGSVGElement>(null);
  const pupilL = useRef<SVGGElement>(null);
  const pupilR = useRef<SVGGElement>(null);
  const bodyG = useRef<SVGGElement>(null);
  const armL = useRef<SVGPathElement>(null);
  const armR = useRef<SVGPathElement>(null);
  const handL = useRef<SVGGElement>(null);
  const handR = useRef<SVGGElement>(null);
  const legL = useRef<SVGPathElement>(null);
  const legR = useRef<SVGPathElement>(null);
  const footL = useRef<SVGGElement>(null);
  const footR = useRef<SVGGElement>(null);
  const dbL = useRef<SVGGElement>(null);
  const dbR = useRef<SVGGElement>(null);
  const rope = useRef<SVGPathElement>(null);
  const shadow = useRef<SVGEllipseElement>(null);

  const moodRef = useRef<MascotMood>(mood);
  moodRef.current = mood;
  const face = FACES[mood] ?? FACES.idle;
  const faceRef = useRef(face);
  faceRef.current = face;

  const { pose: targetPose, lh, rh } = poseFor(mood);
  // Live mascots are driven by the rAF loop; their first-render geometry must not change with props.
  const initial = useRef(geom(targetPose));
  const g = live ? initial.current : geom(targetPose);
  const gaze0 = useRef({ x: 0, y: 0 });

  useEffect(() => {
    if (!live) return;
    const cur: Pose = { ...targetPose };
    const eye = gaze0.current;
    let phase = 0;
    let glance: [number, number] = [0, 0];
    let last = performance.now();
    const t0 = last;

    const timers = [
      window.setInterval(() => {
        if (moodRef.current === 'thinking') {
          phase = (phase + 1) % THINK.length;
          wake();
        }
      }, 1300),
      window.setInterval(() => {
        const away = !pointer.inside || performance.now() - pointer.lastMove > 7000;
        if (moodRef.current === 'idle' && away) {
          glance = Math.random() < 0.35 ? [0, 0] : [Math.random() * 1.6 - 0.8, Math.random() * 0.9 - 0.35];
          wake();
        }
      }, 2600),
    ];

    const tick = (now: number) => {
      if (document.hidden) return true;
      const dt = Math.min(0.05, (now - last) / 1000);
      last = now;
      const t = (now - t0) / 1000;
      const m = moodRef.current;
      const f = faceRef.current;

      // ── pose: ease toward the mood's pose, plus its procedural motion
      const base = poseFor(m).pose;
      const want: Pose = { ...base };
      ANIMS[m]?.(t, want);
      const k = 1 - Math.exp(-dt * 13);
      for (const key of KEYS) cur[key] += (want[key] - cur[key]) * k;
      const gm = geom(cur);

      // ── eyes
      let tx = 0;
      let ty = 0;
      if (m === 'thinking') {
        [tx, ty] = THINK[phase];
      } else if (f.gaze) {
        [tx, ty] = f.gaze;
      } else if (m === 'sleepy') {
        ty = 0.4;
      } else {
        const away = !pointer.inside || now - pointer.lastMove > 7000;
        if (away) {
          [tx, ty] = glance;
        } else if (svgRef.current) {
          const r = svgRef.current.getBoundingClientRect();
          const dx = pointer.x - (r.left + r.width / 2);
          const dy = pointer.y - (r.top + r.height * 0.4);
          const d = Math.hypot(dx, dy) || 1;
          const mag = Math.min(1, d / 90);
          tx = (dx / d) * mag;
          ty = (dy / d) * mag;
        }
        if (m === 'talking') {
          tx *= 0.45;
          ty = ty * 0.45 + 0.1;
        }
      }
      eye.x += (tx - eye.x) * 0.2;
      eye.y += (ty - eye.y) * 0.2;
      const pt = `translate(${(eye.x * RX).toFixed(2)} ${(eye.y * RY).toFixed(2)})`;
      pupilL.current?.setAttribute('transform', pt);
      pupilR.current?.setAttribute('transform', pt);

      // ── apply
      bodyG.current?.setAttribute('transform', `${gm.body} translate(${(eye.x * 2).toFixed(2)} ${(eye.y * 1.2).toFixed(2)})`);
      armL.current?.setAttribute('d', gm.armL);
      armR.current?.setAttribute('d', gm.armR);
      handL.current?.setAttribute('transform', gm.handL);
      handR.current?.setAttribute('transform', gm.handR);
      legL.current?.setAttribute('d', gm.legL);
      legR.current?.setAttribute('d', gm.legR);
      footL.current?.setAttribute('transform', gm.footL);
      footR.current?.setAttribute('transform', gm.footR);
      dbL.current?.setAttribute('transform', gm.dbL);
      dbR.current?.setAttribute('transform', gm.dbR);
      if (m === 'jump') rope.current?.setAttribute('d', gm.rope);
      if (shadow.current) {
        shadow.current.setAttribute('rx', gm.shadow.rx.toFixed(1));
        shadow.current.setAttribute('opacity', gm.shadow.o.toFixed(3));
      }
      return true; // limbs breathe continuously
    };

    const unsub = subscribe(tick);
    return () => {
      unsub();
      timers.forEach(clearInterval);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [live]);

  useEffect(() => {
    if (live) wake();
  }, [mood, live]);

  const has = (e: Extra) => !!face.extras?.includes(e);
  const mode = (side: 'L' | 'R') => (side === 'L' ? face.eyeL : face.eyeR);
  const lid = (side: 'L' | 'R') => (side === 'L' ? face.lidL : face.lidR) ?? 0;

  const eye = (side: 'L' | 'R') => {
    const c = side === 'L' ? EYE_L : EYE_R;
    const pr = side === 'L' ? pupilL : pupilR;
    const m = mode(side);
    return (
      <g key={side}>
        <circle cx={c.x} cy={c.y} r={LENS_R} fill={WHITE} fillOpacity="0.94" />
        <g clipPath={`url(#${uid}-lens${side})`}>
          <g className="mascot__eye" style={{ opacity: m === 'open' ? 1 : 0 }}>
            <g ref={pr}>
              <g className="mascot__pupil" style={{ transform: `scale(${face.pupil ?? 1})`, transformOrigin: `${c.x}px ${c.y}px` }}>
                <circle cx={c.x} cy={c.y} r="12.5" fill={NAVY} />
                <circle cx={c.x - 4} cy={c.y - 5} r="4" fill="#fff" />
                <circle cx={c.x + 4.5} cy={c.y + 4.5} r="1.9" fill="#fff" opacity="0.85" />
              </g>
            </g>
          </g>
          <rect
            className="mascot__lid"
            x={c.x - LENS_R - 1} y={c.y - LENS_R - 1} width={LENS_R * 2 + 2} height={LENS_R * 2 + 2}
            fill={LID}
            style={{ transform: `scaleY(${lid(side)})`, transformOrigin: `0 ${c.y - LENS_R - 1}px` }}
          />
          <rect
            className="mascot__blink"
            x={c.x - LENS_R - 1} y={c.y - LENS_R - 1} width={LENS_R * 2 + 2} height={LENS_R * 2 + 2}
            fill={LID}
            style={{ transform: 'scaleY(0)', transformOrigin: `0 ${c.y - LENS_R - 1}px` }}
          />
          <g className="mascot__shade" style={{ opacity: m === 'shade' ? 1 : 0 }}>
            <circle cx={c.x} cy={c.y} r={LENS_R} fill="#1b1d38" />
            <path d={`M${c.x - 18} ${c.y - 9}Q${c.x - 7} ${c.y - 19} ${c.x + 4} ${c.y - 17}`} stroke="#fff" strokeOpacity="0.55" strokeWidth="3.6" />
          </g>
        </g>
        <path className="mascot__eyeline" d={`M${c.x - 14} ${c.y + 6}Q${c.x} ${c.y - 11} ${c.x + 14} ${c.y + 6}`} stroke={NAVY} strokeWidth="4.2" style={{ opacity: m === 'arc' ? 1 : 0 }} />
        <path className="mascot__eyeline" d={`M${c.x - 14} ${c.y - 2}Q${c.x} ${c.y + 10} ${c.x + 14} ${c.y - 2}`} stroke={NAVY} strokeWidth="4.2" style={{ opacity: m === 'closed' ? 1 : 0 }} />
        <g className="mascot__heart" style={{ opacity: m === 'heart' ? 1 : 0, transformOrigin: `${c.x}px ${c.y}px` }}>
          <path d={HEART} transform={`translate(${c.x} ${c.y}) scale(2.2)`} fill="#f2616f" stroke="#c63a4c" strokeWidth="1.1" />
        </g>
      </g>
    );
  };

  const mouthOn = (...keys: Mouth[]) => (keys.includes(face.mouth) ? 1 : 0);
  const mouthLine = { stroke: NAVY, strokeWidth: 3 } as const;
  const ex = (e: Extra) => ({ className: `mascot__x mascot__x--${e}`, style: { opacity: has(e) ? 1 : 0 } });

  const viewBox = showLimbs ? '-24 -54 288 306' : '24 18 192 168';

  return (
    <svg
      ref={svgRef}
      className={`mascot mascot--${mood}${live ? ' mascot--live' : ''}${float ? ' mascot--float' : ''}${onClick ? ' mascot--click' : ''} ${className}`}
      width={size}
      height={size}
      viewBox={viewBox}
      fill="none"
      role="img"
      aria-label={`Dumbo, a cartoon brain wearing round glasses (${mood})`}
      strokeLinecap="round"
      strokeLinejoin="round"
      onClick={onClick}
    >
      <defs>
        <clipPath id={`${uid}-body`}>
          <Body fill="#000" />
        </clipPath>
        <radialGradient id={`${uid}-fill`} cx="0.38" cy="0.3" r="0.8">
          <stop offset="0" stopColor={PINK_LIGHT} />
          <stop offset="0.55" stopColor={PINK} />
          <stop offset="1" stopColor={PINK_DARK} />
        </radialGradient>
        <clipPath id={`${uid}-lensL`}><circle cx={EYE_L.x} cy={EYE_L.y} r={LENS_R - 1} /></clipPath>
        <clipPath id={`${uid}-lensR`}><circle cx={EYE_R.x} cy={EYE_R.y} r={LENS_R - 1} /></clipPath>
        <linearGradient id={`${uid}-metal`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#b9bcc4" />
          <stop offset="1" stopColor="#6d7079" />
        </linearGradient>
      </defs>

      {/* ground shadow */}
      {showLimbs && <ellipse ref={shadow} cx="120" cy="226" rx={g.shadow.rx} ry="7" fill="#1a1a2e" opacity={g.shadow.o} />}

      {/* flames behind the character (angry) */}
      {showLimbs && (
        <g {...ex('fire')} className="mascot__x mascot__x--fire">
          {[[30, 224, 1.5], [62, 230, 1.9], [120, 232, 2.3], [178, 230, 1.9], [212, 224, 1.5]].map(([x, y, s], i) => (
            <g key={i} transform={`translate(${x} ${y}) scale(${s})`}>
              <path className={`flame flame${i % 3}`} d={FLAME} fill={i % 2 ? '#ffb02e' : '#ff8a1f'} />
              <path className={`flame flame${(i + 1) % 3}`} d={FLAME} fill="#ffe066" transform="scale(.55)" />
            </g>
          ))}
        </g>
      )}

      {/* legs + feet (world space, behind the body) */}
      {showLimbs && (
        <g>
          <path ref={legL} d={g.legL} stroke={NAVY} strokeWidth="13" />
          <path ref={legR} d={g.legR} stroke={NAVY} strokeWidth="13" />
          <g ref={footL} transform={g.footL}><path d={SHOE} fill={NAVY} /></g>
          <g ref={footR} transform={g.footR}><path d={SHOE} fill={NAVY} /></g>
        </g>
      )}

      {/* jump rope (world space) */}
      {showLimbs && <path ref={rope} {...ex('rope')} d={g.rope} stroke="#2c3a78" strokeWidth="2.2" />}

      <g ref={bodyG} transform={g.body} className="mascot__body">
        {/* arms sit behind the brain; the hands (below) come in front */}
        {showLimbs && (
          <>
            <path ref={armL} d={g.armL} stroke={NAVY} strokeWidth="13" />
            <path ref={armR} d={g.armR} stroke={NAVY} strokeWidth="13" />
          </>
        )}

        {/* ── brain ── */}
        <Body fill={OUTLINE} stroke={OUTLINE} sw={5} />
        <Body fill={`url(#${uid}-fill)`} />
        <g clipPath={`url(#${uid}-body)`}>
          <g stroke={PINK_LIGHT} strokeWidth="3.2" opacity="0.75" transform="translate(1 1.4)">
            {FOLDS.filter((_, i) => size >= 64 || i % 3 === 0).map((d, i) => <path key={i} d={d} />)}
          </g>
          <g stroke={FOLD} strokeWidth={size >= 64 ? 1.7 : 2.6} opacity="0.95">
            {FOLDS.filter((_, i) => size >= 64 || i % 3 === 0).map((d, i) => <path key={i} d={d} />)}
          </g>
          <path d={FISSURE} stroke={FOLD} strokeWidth="2.6" />
          <path d={FISSURE} stroke={PINK_LIGHT} strokeWidth="2" transform="translate(2 1)" opacity="0.8" />
        </g>

        {/* headband */}
        <g {...ex('band')}>
          <path d="M42 60Q120 36 198 60L198 72Q120 48 42 72Z" fill="#fdf6f0" stroke="#e9d8cf" strokeWidth="1.4" />
          <path d="M196 62C214 52 226 50 236 56C226 62 214 66 198 70ZM198 66C214 72 224 80 232 92C216 90 206 82 196 72Z" fill="#fdf6f0" stroke="#e9d8cf" strokeWidth="1.4" />
        </g>

        {/* cheeks */}
        <g className="mascot__blush" style={{ opacity: face.blush ?? 0 }}>
          <ellipse cx="70" cy="136" rx="11" ry="6.5" fill="#f2737a" opacity="0.55" />
          <ellipse cx="170" cy="136" rx="11" ry="6.5" fill="#f2737a" opacity="0.55" />
        </g>

        {/* brows */}
        <path className="mascot__brow" d="M66 72Q88 62 110 70" stroke={NAVY} strokeWidth="3.4" style={{ transform: `translateY(${face.browL[0]}px) rotate(${face.browL[1]}deg)`, transformOrigin: '88px 68px' }} />
        <path className="mascot__brow" d="M130 70Q152 62 174 72" stroke={NAVY} strokeWidth="3.4" style={{ transform: `translateY(${face.browR[0]}px) rotate(${face.browR[1]}deg)`, transformOrigin: '152px 68px' }} />

        {/* glasses */}
        <path d="M61 99L44 94M179 99L196 94" stroke={NAVY} strokeWidth="3" />
        {eye('L')}
        {eye('R')}
        <circle cx={EYE_L.x} cy={EYE_L.y} r={LENS_R} stroke={NAVY} strokeWidth="3.4" />
        <circle cx={EYE_R.x} cy={EYE_R.y} r={LENS_R} stroke={NAVY} strokeWidth="3.4" />
        <path d="M114 101Q120 96 126 101" stroke={NAVY} strokeWidth="3" />
        <path d="M70 92Q74 84 82 81" stroke="#fff" strokeWidth="2.6" opacity="0.85" />
        <path d="M134 92Q138 84 146 81" stroke="#fff" strokeWidth="2.6" opacity="0.85" />

        {/* mouths */}
        <g>
          <path className="m-mouth" style={{ opacity: mouthOn('smile') }} d="M105 140Q120 152 135 140" {...mouthLine} />
          <g className={`m-mouth m-grin${face.mouth === 'talk' ? ' m-grin--talk' : ''}${face.mouth === 'big' ? ' m-grin--big' : ''}`} style={{ opacity: mouthOn('grin', 'talk', 'big', 'tired') }}>
            <path d={GRIN} fill={CORAL} />
            <clipPath id={`${uid}-mouth`}><path d={GRIN} /></clipPath>
            <ellipse cx="120" cy="158" rx="12" ry="7" fill={TONGUE} clipPath={`url(#${uid}-mouth)`} />
            <path d={GRIN} {...mouthLine} />
          </g>
          <path className="m-mouth" style={{ opacity: mouthOn('smirk') }} d="M106 146Q122 150 134 140Q138 137 141 133" {...mouthLine} />
          <path className="m-mouth" style={{ opacity: mouthOn('flat') }} d="M107 145H133" {...mouthLine} />
          <path className="m-mouth" style={{ opacity: mouthOn('frown') }} d="M104 150Q120 136 136 150" {...mouthLine} />
          <path className="m-mouth" style={{ opacity: mouthOn('wavy') }} d="M102 146Q107 140 112 146T122 146T132 146T138 143" {...mouthLine} />
          <path className="m-mouth" style={{ opacity: mouthOn('think') }} d="M107 146Q122 148 135 140" {...mouthLine} />
          <g className="m-mouth" style={{ opacity: mouthOn('grit') }}>
            <path d="M100 138H140L136 154H104Z" fill="#fff" stroke={NAVY} strokeWidth="3" />
            <path d="M110 138V154M120 138V154M130 138V154M102 146H138" stroke={NAVY} strokeWidth="1.8" />
          </g>
          <ellipse className="m-mouth" style={{ opacity: mouthOn('o') }} cx="120" cy="144" rx="8" ry="10" fill={CORAL} stroke={NAVY} strokeWidth="3" />
          <ellipse className="m-mouth" style={{ opacity: mouthOn('scream') }} cx="120" cy="146" rx="11" ry="14" fill="#8e2c38" stroke={NAVY} strokeWidth="3" />
          <ellipse className="m-mouth m-snore" style={{ opacity: mouthOn('oSmall'), transformOrigin: '120px 144px' }} cx="120" cy="144" rx="5" ry="5" fill={CORAL} stroke={NAVY} strokeWidth="2.6" />
        </g>

        {/* arms (front) + hands */}
        {showLimbs && (
          <>
            <g ref={handL} transform={g.handL}><Hand shape={lh} /></g>
            <g ref={handR} transform={g.handR}><Hand shape={rh} /></g>
            <g {...ex('dumbbell')}>
              {([['L', dbL, g.dbL], ['R', dbR, g.dbR]] as const).map(([k, r, xf]) => (
                <g key={k} ref={r} transform={xf}>
                  <rect x="-34" y="-3.5" width="68" height="7" rx="3" fill="#7d808a" />
                  <rect x="-40" y="-17" width="12" height="34" rx="4" fill={`url(#${uid}-metal)`} />
                  <rect x="28" y="-17" width="12" height="34" rx="4" fill={`url(#${uid}-metal)`} />
                  <rect x="-29" y="-12" width="8" height="24" rx="3" fill="#9a9da6" />
                  <rect x="21" y="-12" width="8" height="24" rx="3" fill="#9a9da6" />
                </g>
              ))}
            </g>
          </>
        )}

        {/* ── extras ── */}
        <g {...ex('thought')} fill={NAVY}>
          <circle cx="104" cy="12" r="4.5" /><circle cx="122" cy="5" r="4.5" /><circle cx="140" cy="12" r="4.5" />
        </g>
        <g {...ex('sweat')} fill="#c9ecff" stroke="#7cc2ea" strokeWidth="1.4">
          <g transform="translate(98 48) scale(1.1)"><path className="sw sw1" d={DROP} /></g>
          <g transform="translate(128 42) scale(1.3)"><path className="sw sw2" d={DROP} /></g>
          <g transform="translate(150 54)"><path className="sw sw3" d={DROP} /></g>
        </g>
        <g {...ex('shake')} stroke={NAVY} strokeWidth="2.4">
          <path className="sk" d="M30 70Q24 78 30 86M22 66Q14 78 22 90M210 70Q216 78 210 86M218 66Q226 78 218 90" />
        </g>
        <g {...ex('bulb')}>
          <g className="bulb" transform="translate(120 -8)">
            <path className="glow" d="M0-26V-34M-20-18L-26-24M20-18L26-24M-26 0H-34M26 0H34" stroke="#ffc933" strokeWidth="3" />
            <path d="M-10 14C-10 8-17 4-17-6C-17-17-9-24 0-24C9-24 17-17 17-6C17 4 10 8 10 14Z" fill="#ffd54a" stroke="#f0a800" strokeWidth="1.6" />
            <path d="M-6 -6Q0 4 6 -6" stroke="#fff" strokeWidth="2.4" opacity="0.9" />
            <rect x="-8" y="14" width="16" height="7" rx="2" fill="#a9acb5" />
            <rect x="-6" y="21" width="12" height="5" rx="2" fill="#7d808a" />
          </g>
        </g>
        <g {...ex('hearts')} fill="#f4838a">
          <g transform="translate(70 18) scale(1.4)"><path className="h h1" d={HEART} /></g>
          <g transform="translate(122 -2) scale(2)"><path className="h h2" d={HEART} /></g>
          <g transform="translate(176 18) scale(1.3)"><path className="h h3" d={HEART} /></g>
        </g>
        <g {...ex('swirl')} stroke={NAVY} strokeWidth="1.8">
          {[[70, 10], [122, -6], [172, 10]].map(([x, y], i) => (
            <g key={i} transform={`translate(${x} ${y})`}><path className={`sp sp${i}`} d={SPIRAL} /></g>
          ))}
        </g>
        <g {...ex('steam')} fill="#fff" stroke="#9aa0b4" strokeWidth="1.6">
          {[[66, 14, 1.2], [122, -4, 1.5], [176, 14, 1.2]].map(([x, y, s], i) => (
            <g key={i} transform={`translate(${x} ${y}) scale(${s})`}><path className={`puff puff${i}`} d={CLOUD} /></g>
          ))}
        </g>
        <g {...ex('anger')} stroke="#d9304a" strokeWidth="2.6">
          <path className="vein" d="M150 52Q154 56 158 52M150 62Q154 58 158 62M150 52Q146 57 150 62M158 52Q162 57 158 62" />
        </g>
        <g {...ex('zzz')} fill="#6b4a8a" fontFamily="ui-rounded, 'SF Pro Rounded', system-ui, sans-serif" fontWeight="800">
          <text className="z z1" x="182" y="40" fontSize="20">z</text>
          <text className="z z2" x="198" y="22" fontSize="26">z</text>
          <text className="z z3" x="214" y="2" fontSize="32">Z</text>
        </g>
        <g {...ex('tears')} fill="#bfe6fb" stroke="#6fb8e6" strokeWidth="1.4">
          <g transform="translate(62 126) scale(1.4)"><path className="t t1" d={DROP} /></g>
          <g transform="translate(178 126) scale(1.4)"><path className="t t2" d={DROP} /></g>
        </g>
        <g {...ex('tear')} fill="#bfe6fb" stroke="#6fb8e6" strokeWidth="1.4">
          <g transform="translate(72 128) scale(1.3)"><path className="t t3" d={DROP} /></g>
        </g>
        <g {...ex('sparkle')} fill="#ffd23f" stroke="#f0a800" strokeWidth="1.2">
          <g transform="translate(14 14)"><path className="s s1" d={STAR} /></g>
          <g transform="translate(226 14) scale(1.2)"><path className="s s2" d={STAR} /></g>
          <g transform="translate(232 70) scale(.7)"><path className="s s3" d={STAR} /></g>
        </g>
        <g {...ex('exclaim')} stroke={NAVY} strokeWidth="3.4">
          <path className="ex" d="M120 -2V-18M96 6L88 -6M144 6L152 -6" />
        </g>
      </g>
    </svg>
  );
}

// Where the eyes wander while thinking (unit vectors).
const THINK: [number, number][] = [
  [-0.85, -0.9],
  [0.9, -0.8],
  [0.25, -1],
];
