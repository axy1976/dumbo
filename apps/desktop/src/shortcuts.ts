import { isRegistered, register, unregister } from '@tauri-apps/plugin-global-shortcut';

export type KeyState = 'Pressed' | 'Released';

export const IS_MAC = typeof navigator !== 'undefined' && /Mac/.test(navigator.platform);

/** Register a system-wide shortcut. Returns a function that removes it. */
export async function bindShortcut(accelerator: string, handler: (state: KeyState) => void): Promise<() => void> {
  if (!accelerator) return () => {};
  try {
    if (await isRegistered(accelerator)) await unregister(accelerator);
    await register(accelerator, (e) => handler(e.state === 'Released' ? 'Released' : 'Pressed'));
  } catch (err) {
    console.warn(`Could not register shortcut ${accelerator}:`, err);
    return () => {};
  }
  return () => {
    unregister(accelerator).catch(() => {});
  };
}

const CODE_NAMES: Record<string, string> = {
  Space: 'Space', Enter: 'Enter', Tab: 'Tab', Backspace: 'Backspace',
  ArrowUp: 'Up', ArrowDown: 'Down', ArrowLeft: 'Left', ArrowRight: 'Right',
  Backquote: '`', Minus: '-', Equal: '=', BracketLeft: '[', BracketRight: ']',
  Semicolon: ';', Quote: "'", Comma: ',', Period: '.', Slash: '/', Backslash: '\\',
};

/** Turn a keydown into a Tauri accelerator ("Command+Shift+Space"), or null while incomplete. */
export function acceleratorFromEvent(e: KeyboardEvent): string | null {
  const mods: string[] = [];
  if (e.metaKey) mods.push(IS_MAC ? 'Command' : 'Super');
  if (e.ctrlKey) mods.push('Control');
  if (e.altKey) mods.push('Alt');
  if (e.shiftKey) mods.push('Shift');

  let key: string | null = null;
  if (/^Key[A-Z]$/.test(e.code)) key = e.code.slice(3);
  else if (/^Digit[0-9]$/.test(e.code)) key = e.code.slice(5);
  else if (/^F([1-9]|1[0-9]|2[0-4])$/.test(e.code)) key = e.code;
  else if (CODE_NAMES[e.code]) key = CODE_NAMES[e.code];
  if (!key) return null;

  // Need a real modifier (Shift alone would hijack typing), except for F-keys.
  const hasMod = e.metaKey || e.ctrlKey || e.altKey;
  if (!hasMod && !/^F\d+$/.test(key)) return null;
  return [...mods, key].join('+');
}

/** "CommandOrControl+Shift+Space" → "⌘ ⇧ Space" */
export function prettyAccelerator(acc: string): string {
  if (!acc) return 'Not set';
  const sym: Record<string, string> = IS_MAC
    ? { CommandOrControl: '⌘', Command: '⌘', Cmd: '⌘', Control: '⌃', Ctrl: '⌃', Alt: '⌥', Option: '⌥', Shift: '⇧', Super: '⌘' }
    : { CommandOrControl: 'Ctrl', Command: 'Win', Control: 'Ctrl', Ctrl: 'Ctrl', Alt: 'Alt', Shift: 'Shift', Super: 'Win' };
  return acc
    .split('+')
    .map((p) => sym[p] ?? p)
    .join(IS_MAC ? ' ' : '+');
}
