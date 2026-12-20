import { useCallback, useEffect, useRef, useState } from 'react';
import {
  disablePhone, enablePhone, friendlyError, getPhone, makePairingCode, removePhone,
  type PhonePairing, type PhoneStatus,
} from './api';
import { when } from './when';

interface Props {
  open: boolean;
  onClose: () => void;
  ready: boolean;
}

/** "just now", "12 min ago", "3 h ago" — then the day-level wording from `when`. */
export function ago(iso: string | null | undefined, now = Date.now()): string {
  if (!iso) return 'never';
  const t = new Date(iso).getTime();
  if (Number.isNaN(t)) return 'never';
  const min = Math.floor((now - t) / 60_000);
  if (min < 1) return 'just now';
  if (min < 60) return `${min} min ago`;
  if (min < 24 * 60) return `${Math.floor(min / 60)} h ago`;
  return when(iso);
}

function clock(seconds: number): string {
  const s = Math.max(0, seconds);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

/**
 * Phone access: off until the person turns it on, for as long as Dumbo is running. Shows how to
 * pair (a short-lived code, made here, typed on the phone) and which phones are paired.
 */
export default function PhonePanel({ open, onClose, ready }: Props) {
  const [status, setStatus] = useState<PhoneStatus | null>(null);
  const [statusAt, setStatusAt] = useState(0); // when the request behind `status` was sent
  const [error, setError] = useState('');
  const [loadError, setLoadError] = useState('');
  const [busy, setBusy] = useState(false);
  const [pairing, setPairing] = useState<(PhonePairing & { until: number; count: number; madeAt: number }) | null>(null);
  const [paired, setPaired] = useState('');
  const [now, setNow] = useState(Date.now());
  const [confirmDel, setConfirmDel] = useState<string | null>(null);
  const seq = useRef(0);

  const load = useCallback(async () => {
    if (!ready) return;
    const mine = ++seq.current;
    const sentAt = Date.now();
    try {
      const s = await getPhone();
      if (mine !== seq.current) return;
      setStatus(s);
      setStatusAt(sentAt);
      setLoadError('');
    } catch (e) {
      if (mine === seq.current) setLoadError(friendlyError(e));
    }
  }, [ready]);

  useEffect(() => {
    if (!open) return;
    void load();
    const id = window.setInterval(() => void load(), 3_000); // a phone pairing shows up by itself
    return () => window.clearInterval(id);
  }, [open, load]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  useEffect(() => {
    if (!pairing) return;
    const id = window.setInterval(() => setNow(Date.now()), 1_000);
    return () => window.clearInterval(id);
  }, [pairing]);

  // A code is gone once it was used (the core clears it) or ran out; say which.
  useEffect(() => {
    if (!pairing || !status) return;
    const left = Math.round((pairing.until - now) / 1000);
    if (status.devices.length > pairing.count) {
      const newest = status.devices[status.devices.length - 1];
      setPaired(`“${newest.name}” is paired.`);
      setPairing(null);
    } else if (left <= 0 || (status.pairing_expires_in === 0 && statusAt >= pairing.madeAt)) {
      // "no live code" only counts if that status was asked for after the code was made —
      // the one in hand when the button was pressed predates it and says nothing is live.
      setPairing(null);
    }
  }, [pairing, status, statusAt, now]);

  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    setError('');
    try {
      await fn();
    } catch (e) {
      setError(friendlyError(e));
    } finally {
      setBusy(false);
      await load();
    }
  };

  const turnOn = () => run(async () => { setStatus(await enablePhone()); setStatusAt(Date.now()); });
  const turnOff = () =>
    run(async () => {
      setStatus(await disablePhone());
      setStatusAt(Date.now());
      setPairing(null);
      setPaired('');
    });
  const newCode = () =>
    run(async () => {
      const p = await makePairingCode();
      setPaired('');
      setNow(Date.now());
      setPairing({ ...p, until: Date.now() + p.expires_in * 1000, count: status?.devices.length ?? 0, madeAt: Date.now() });
    });

  const left = pairing ? Math.max(0, Math.round((pairing.until - now) / 1000)) : 0;
  const addresses = status?.enabled && status.port ? status.addresses.map((a) => `${a}:${status.port}`) : [];

  return (
    <>
      <div className={`scrim${open ? ' scrim--open' : ''}`} onClick={onClose} aria-hidden="true" />
      <aside className={`drawer drawer--wide glass${open ? ' drawer--open' : ''}`} aria-hidden={!open} aria-label="Phone">
        <div className="drawer__head">
          <h2>Phone</h2>
          <button className="icon-btn" onClick={onClose} aria-label="Close phone">
            <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
              <path d="M6 6l12 12M18 6L6 18" />
            </svg>
          </button>
        </div>

        <div className="drawer__body">
          <p className="mem-intro">
            Chat with Dumbo from your phone while you’re on the same Wi-Fi. Nothing goes through the internet, and a phone gets
            only a narrow window: chat, reminders and your daily brief — not your memories, documents or actions.
          </p>
          {(error || loadError) && <p className="act-error" role="alert">{error || loadError}</p>}
          {status && !status.available && (
            <p className="act-error" role="alert">Phone access needs an extra package: <code>pip install 'dumbo-core[phone]'</code></p>
          )}

          {status && status.available && !status.enabled && (
            <div className="ph-switch">
              <button className="btn" onClick={() => void turnOn()} disabled={busy} data-testid="phone-on">
                {busy ? 'Turning on…' : 'Turn on phone access'}
              </button>
              <p className="muted ph-note">Only on a network you trust, like your home Wi-Fi. It switches itself off when Dumbo quits.</p>
            </div>
          )}

          {status?.enabled && (
            <>
              <div className="ph-switch">
                <p data-testid="phone-listening">
                  <strong>On</strong> — {addresses.length ? <>reachable at {addresses.map((a, i) => <span key={a}>{i > 0 && ', '}<code>{a}</code></span>)}</> : 'listening'}
                </p>
                <button className="btn btn--ghost" onClick={() => void turnOff()} disabled={busy} data-testid="phone-off">Turn off</button>
              </div>

              <h3 className="kn-h">Pair a phone</h3>
              {paired && <p className="ph-done" role="status" data-testid="phone-paired">{paired}</p>}
              {pairing ? (
                <div className="ph-pair">
                  <div className="ph-code" data-testid="pairing-code" aria-label={`Pairing code ${pairing.code}`}>{pairing.code}</div>
                  <p className="muted ph-note">
                    Works once, for another {clock(left)}. On your phone open Dumbo → Connect, type {addresses.length ? <code>{addresses[0]}</code> : 'this computer’s address'} and this code.
                    Keep this screen to yourself until it’s done.
                  </p>
                  <button className="linklike" onClick={() => void newCode()} disabled={busy}>Make a new code</button>
                </div>
              ) : (
                <button className="btn" onClick={() => void newCode()} disabled={busy} data-testid="pair-new">Make a pairing code</button>
              )}

              <h3 className="kn-h">Paired phones</h3>
              {status.devices.length === 0 ? (
                <p className="muted mem-empty" data-testid="no-phones">No phones paired yet.</p>
              ) : (
                <ul className="mem-list">
                  {status.devices.map((d) => (
                    <li key={d.id} className="mem-item" data-testid="phone-device">
                      <p className="mem-item__text">{d.name}</p>
                      <p className="muted td-when">Paired {when(d.created_at)} · last used {ago(d.last_seen)}</p>
                      <div className="mem-item__actions">
                        {confirmDel === d.id ? (
                          <>
                            <span className="muted">Remove this phone? It stops working at once.</span>
                            <button className="linklike mem-danger" onClick={() => { setConfirmDel(null); void run(() => removePhone(d.id)); }}>Yes, remove</button>
                            <button className="linklike" onClick={() => setConfirmDel(null)}>Keep</button>
                          </>
                        ) : (
                          <button className="linklike mem-danger" onClick={() => setConfirmDel(d.id)}>Remove</button>
                        )}
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </>
          )}

          {status && status.available && !status.enabled && status.devices.length > 0 && (
            <>
              <h3 className="kn-h">Paired phones</h3>
              <p className="muted">{status.devices.length} paired. They can connect again when phone access is on.</p>
            </>
          )}
        </div>
      </aside>
    </>
  );
}
