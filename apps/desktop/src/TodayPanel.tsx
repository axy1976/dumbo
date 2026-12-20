import { useCallback, useEffect, useRef, useState } from 'react';
import {
  createReminder, deleteReminder, doneReminder, friendlyError, getBrief, parseReminder, snoozeReminder,
  type Brief, type ChatSuggestion, type ParsedReminder, type Reminder,
} from './api';

interface Props {
  open: boolean;
  onClose: () => void;
  ready: boolean;
  /** Called after anything changes, so the header badge and the toast catch up at once. */
  onChanged: () => void;
  onOpenActions: () => void;
}

function overdue(r: Reminder): string {
  const m = r.overdue_minutes;
  if (m < 2) return 'due now';
  if (m < 90) return `${m} min ago`;
  if (m < 60 * 36) return `${Math.round(m / 60)} h ago`;
  return `${Math.round(m / 1440)} days ago`;
}

/** "Remind me…" in a reply: shows exactly what would be saved and saves it only when tapped. */
export function ReminderOffer({ s, onSaved }: { s: ChatSuggestion; onSaved: () => void }) {
  const [state, setState] = useState<'idle' | 'saving' | 'saved'>('idle');
  const [err, setErr] = useState('');
  const save = async () => {
    setState('saving');
    setErr('');
    try {
      await createReminder(s.sentence);
      setState('saved');
      onSaved();
    } catch (e) {
      setErr(friendlyError(e));
      setState('idle');
    }
  };
  return (
    <div className="offer" data-testid="reminder-offer">
      <div className="offer__what">
        <span className="offer__text">{s.text}</span>
        <span className="offer__when">{s.display}</span>
      </div>
      {state === 'saved' ? (
        <div className="offer__done" role="status">Reminder set ✓</div>
      ) : (
        <button className="btn" onClick={() => void save()} disabled={state === 'saving'}>
          {state === 'saving' ? 'Setting…' : 'Set reminder'}
        </button>
      )}
      {err && <p className="act-error" role="alert">{err}</p>}
    </div>
  );
}

export default function TodayPanel({ open, onClose, ready, onChanged, onOpenActions }: Props) {
  const [brief, setBrief] = useState<Brief | null>(null);
  const [error, setError] = useState('');
  const [loadError, setLoadError] = useState('');
  const [text, setText] = useState('');
  const [preview, setPreview] = useState<ParsedReminder | null>(null);
  const [saving, setSaving] = useState(false);
  const [confirmDel, setConfirmDel] = useState<string | null>(null);
  const seq = useRef(0);
  const pseq = useRef(0);

  const load = useCallback(async () => {
    if (!ready) return;
    const mine = ++seq.current;
    try {
      const b = await getBrief();
      if (mine !== seq.current) return;
      setBrief(b);
      setLoadError('');
    } catch (e) {
      if (mine === seq.current) setLoadError(friendlyError(e));
    }
  }, [ready]);

  useEffect(() => {
    if (!open) return;
    void load();
    const id = window.setInterval(() => void load(), 20_000); // times pass while it is open
    return () => window.clearInterval(id);
  }, [open, load]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  // Show what the sentence would become before anything is saved (the core reads it, not the browser).
  useEffect(() => {
    const t = text.trim();
    const mine = ++pseq.current;
    if (!t) {
      setPreview(null);
      return;
    }
    const id = window.setTimeout(async () => {
      try {
        const p = await parseReminder(t);
        if (mine === pseq.current) setPreview(p);
      } catch (e) {
        if (mine === pseq.current) setPreview({ ok: false, say: friendlyError(e) });
      }
    }, 250);
    return () => window.clearTimeout(id);
  }, [text]);

  const act = async (fn: () => Promise<unknown>) => {
    setError('');
    try {
      await fn();
    } catch (e) {
      setError(friendlyError(e));
    } finally {
      await load();
      onChanged();
    }
  };

  const add = () =>
    act(async () => {
      const t = text.trim();
      if (!t) return;
      setSaving(true);
      try {
        await createReminder(t);
        setText('');
        setPreview(null);
      } finally {
        setSaving(false);
      }
    });

  const row = (r: Reminder, kind: 'due' | 'later') => (
    <li key={r.id} className={`mem-item td-item${kind === 'due' ? ' td-item--due' : ''}`} data-testid={`reminder-${kind}`}>
      <p className="mem-item__text">{r.text}</p>
      <p className="muted td-when">
        {kind === 'due' ? <strong>{overdue(r)}</strong> : r.when}
        {kind === 'due' && r.repeat ? ` · repeats ${r.repeat === 'daily' ? 'every day' : 'every week'}` : ''}
      </p>
      <div className="mem-item__actions">
        {kind === 'due' ? (
          <>
            <button className="linklike" onClick={() => void act(() => doneReminder(r.id))}>Done</button>
            <button className="linklike" onClick={() => void act(() => snoozeReminder(r.id, 10))}>Snooze 10 min</button>
            <button className="linklike" onClick={() => void act(() => snoozeReminder(r.id, 60))}>1 hour</button>
          </>
        ) : confirmDel === r.id ? (
          <>
            <span className="muted">Remove this reminder?</span>
            <button className="linklike mem-danger" onClick={() => { setConfirmDel(null); void act(() => deleteReminder(r.id)); }}>Yes, remove</button>
            <button className="linklike" onClick={() => setConfirmDel(null)}>Keep</button>
          </>
        ) : (
          <button className="linklike mem-danger" onClick={() => setConfirmDel(r.id)}>Remove</button>
        )}
      </div>
    </li>
  );

  const nothing = brief && !brief.due.length && !brief.today.length && !brief.later.length;

  return (
    <>
      <div className={`scrim${open ? ' scrim--open' : ''}`} onClick={onClose} aria-hidden="true" />
      <aside className={`drawer drawer--wide glass${open ? ' drawer--open' : ''}`} aria-hidden={!open} aria-label="Today">
        <div className="drawer__head">
          <h2>Today</h2>
          <button className="icon-btn" onClick={onClose} aria-label="Close today">
            <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
              <path d="M6 6l12 12M18 6L6 18" />
            </svg>
          </button>
        </div>

        <div className="drawer__body">
          {brief && (
            <p className="mem-intro td-summary" data-testid="brief-summary">
              <strong>{brief.greeting}.</strong> {brief.summary}
            </p>
          )}
          {(error || loadError) && <p className="act-error" role="alert">{error || loadError}</p>}

          <form className="td-add" onSubmit={(e) => { e.preventDefault(); if (preview?.ok) void add(); }}>
            <div className="kn-add">
              <input
                value={text}
                onChange={(e) => setText(e.target.value)}
                placeholder="Remind me… e.g. call Mum tomorrow at 9am"
                aria-label="New reminder"
                maxLength={300}
                disabled={!ready || saving}
              />
              <button type="submit" className="btn" disabled={!ready || saving || !preview?.ok}>
                {saving ? 'Adding…' : 'Add'}
              </button>
            </div>
            <div className="td-preview" role="status" aria-live="polite">
              {preview?.ok && (
                <span><span className="muted">I’ll remind you:</span> <strong>{preview.text}</strong> <span className="muted">—</span> {preview.display}</span>
              )}
              {preview && !preview.ok && <span className="muted">{preview.say}</span>}
            </div>
          </form>

          {brief && brief.waiting_approvals > 0 && (
            <button className="btn btn--ghost td-waiting" onClick={onOpenActions}>
              {brief.waiting_approvals} {brief.waiting_approvals === 1 ? 'task is' : 'tasks are'} waiting for your OK →
            </button>
          )}

          {brief && brief.due.length > 0 && (
            <>
              <h3 className="kn-h">Due now</h3>
              <ul className="mem-list">{brief.due.map((r) => row(r, 'due'))}</ul>
            </>
          )}
          {brief && brief.today.length > 0 && (
            <>
              <h3 className="kn-h">Later today</h3>
              <ul className="mem-list">{brief.today.map((r) => row(r, 'later'))}</ul>
            </>
          )}
          {brief && brief.later.length > 0 && (
            <>
              <h3 className="kn-h">Coming up</h3>
              <ul className="mem-list">{brief.later.map((r) => row(r, 'later'))}</ul>
            </>
          )}
          {nothing && !error && <p className="muted mem-empty">No reminders. Add one above, or just ask in the chat.</p>}

          {brief && brief.recent_actions.length > 0 && (
            <>
              <h3 className="kn-h">Dumbo did for you (last 24 hours)</h3>
              <ul className="td-recent">{brief.recent_actions.map((a, i) => <li key={i}>{a}</li>)}</ul>
            </>
          )}
        </div>
      </aside>
    </>
  );
}
