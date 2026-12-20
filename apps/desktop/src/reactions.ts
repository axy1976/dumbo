import type { MascotMood } from './Mascot';

const EMOJI_MOODS: [RegExp, MascotMood][] = [
  [/😂|🤣|😆/u, 'laugh'],
  [/😄|😃|😁|🥳|🎉/u, 'happy'],
  [/😊|🙂|☺️|😌/u, 'smile'],
  [/😏|😼/u, 'smirk'],
  [/😉|😜/u, 'wink'],
  [/😑|😐|🙄/u, 'deadpan'],
  [/😔|😢|😭|☹️|🙁|😞/u, 'sad'],
  [/😮|😲|😯|🤯/u, 'surprised'],
  [/😍|🥰|😘|❤️|💖/u, 'love'],
  [/😴|💤|🥱/u, 'sleepy'],
  [/😠|😡|🤬/u, 'angry'],
  [/😎|🕶️/u, 'cool'],
  [/💡/u, 'idea'],
  [/😰|😨|😱|😬/u, 'worried'],
  [/💪/u, 'strong'],
  [/🙌|👍|👏/u, 'cheer'],
  [/🥵|😮‍💨/u, 'tired'],
  [/🏃/u, 'run'],
];

/** Pick an expression/pose that fits a reply: explicit emoji, then keywords, then mood valence. */
export function reactionFor(text: string, e?: { valence: number }): MascotMood {
  for (const [re, m] of EMOJI_MOODS) if (re.test(text)) return m;
  const t = text.toLowerCase();
  if (/\b(haha|lol|funny|hilarious)\b/.test(t)) return 'laugh';
  if (/\b(sorry|unfortunately|sadly|i'?m afraid)\b/.test(t)) return 'sad';
  if (/\b(error|failed|cannot|can'?t|unable|problem)\b/.test(t)) return 'worried';
  if (/\b(idea|suggest|how about|you could|try this)\b/.test(t)) return 'idea';
  if (/\b(done|finished|completed|all set|ready)\b/.test(t)) return 'cheer';
  if (/\b(wow|amazing|incredible|whoa)\b/.test(t)) return 'surprised';
  if (/\b(love|adore)\b/.test(t)) return 'love';
  if (/\b(great|awesome|congrat|nice|glad|yay)\b/.test(t)) return 'happy';
  if (/\b(good night|sleep|tired)\b/.test(t)) return 'sleepy';
  if (e && e.valence < -0.3) return 'sad';
  if (e && e.valence > 0.55) return 'happy';
  return 'smile';
}

export const IDLE_BURSTS: MascotMood[] = ['wink', 'smirk', 'smile', 'cool', 'happy', 'cheer', 'idea'];
