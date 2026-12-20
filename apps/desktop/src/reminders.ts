import { useCallback, useEffect, useRef, useState } from 'react';
import { dueReminders, type Reminder } from './api';

const POLL_MS = 15_000;

/**
 * Reminders that have come due. The core never pushes; "due" is whatever its clock says when asked,
 * so this just asks every few seconds (and when something changes). A reminder missed while the app
 * was closed is still there — marked overdue — the next time it opens.
 */
export function useDueReminders(ready: boolean) {
  const [due, setDue] = useState<Reminder[]>([]);
  const seq = useRef(0);
  const refresh = useCallback(async () => {
    if (!ready) return;
    const mine = ++seq.current; // an older answer must not overwrite a newer one
    try {
      const r = await dueReminders();
      if (mine === seq.current) setDue(r.reminders);
    } catch {
      /* the core may be restarting (or reminders are off): keep what we had */
    }
  }, [ready]);
  useEffect(() => {
    void refresh();
    const id = window.setInterval(() => void refresh(), POLL_MS);
    return () => window.clearInterval(id);
  }, [refresh]);
  return { due, refresh };
}
