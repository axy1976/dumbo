import { useEffect, useRef, useState } from 'react';

interface Props {
  text: string;
  /** Characters per second. */
  cps: number;
  /** When false the full text is shown immediately. */
  active: boolean;
  onProgress?: () => void;
  onDone?: () => void;
}

/**
 * Reveals `text` progressively with natural pauses at punctuation.
 * Click-to-skip is handled by the parent via `active`.
 */
export default function Typewriter({ text, cps, active, onProgress, onDone }: Props) {
  const [count, setCount] = useState(active ? 0 : text.length);
  const cpsRef = useRef(cps);
  const progressRef = useRef(onProgress);
  const doneRef = useRef(onDone);
  cpsRef.current = cps;
  progressRef.current = onProgress;
  doneRef.current = onDone;

  useEffect(() => {
    if (!active) {
      setCount(text.length);
      return;
    }
    let i = 0;
    let acc = 0;
    let timer: ReturnType<typeof setTimeout>;

    const step = () => {
      acc += cpsRef.current / 60;
      let k = Math.floor(acc);
      acc -= k;
      let pause = 0;
      while (k-- > 0 && i < text.length) {
        const c = text[i++];
        if ('.!?\n'.includes(c)) pause = Math.max(pause, 150);
        else if (',;:'.includes(c)) pause = Math.max(pause, 70);
      }
      setCount(i);
      progressRef.current?.();
      if (i >= text.length) {
        doneRef.current?.();
        return;
      }
      timer = setTimeout(step, 16 + pause);
    };
    step();
    return () => clearTimeout(timer);
  }, [active, text]);

  const typing = active && count < text.length;
  return (
    <>
      {text.slice(0, count)}
      {typing && <span className="caret" aria-hidden="true" />}
    </>
  );
}
