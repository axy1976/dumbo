import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  cancelRun, decideApproval, friendlyError, getRun, listTools, mcpStatus, resumeRun, startRun,
  type Run, type RunStep, type ToolInfo,
} from './api';

interface Props {
  open: boolean;
  onClose: () => void;
  /** Number of runs waiting for the user's yes/no — the app shows it as a badge. */
  onAttention: (waiting: number) => void;
  /** Called when a run first needs approval, so the panel can be brought forward. */
  onNeedsApproval: () => void;
  ready: boolean;
}

const RISK_TEXT: Record<string, { label: string; hint: string }> = {
  low: { label: 'Safe', hint: 'Read-only or harmless' },
  medium: { label: 'Changes something', hint: 'Needs your OK' },
  high: { label: 'Hard to undo / reaches others', hint: 'Needs your OK every time' },
  critical: { label: 'Blocked', hint: 'Turned off unless you allow it in your policy' },
};

const STEP_MARK: Record<string, string> = {
  ok: '✓', error: '✕', denied: '⊘', invalid: '✕', unknown_tool: '✕', needs_approval: '…',
  declined: '⊘', expired: '⏱', dry_run: '◌', pending: '…',
};

function stepNote(s: RunStep): string {
  switch (s.status) {
    case 'denied': return `Blocked: ${s.message}`;
    case 'invalid': return `Couldn’t run it: ${s.message}`;
    case 'unknown_tool': return 'That isn’t something I can do.';
    case 'error': return `Failed: ${s.message}`;
    case 'declined': return 'You said no.';
    case 'expired': return 'The approval ran out before it was used.';
    case 'needs_approval': return 'Waiting for your OK';
    case 'dry_run': return `Preview only — ${s.message}`;
    default: return '';
  }
}

export function RunCard({
  run, busy, onDecide, onCancel,
}: {
  run: Run;
  busy: boolean;
  onDecide: (approve: boolean) => void;
  onCancel: () => void;
}) {
  const a = run.approval;
  const risk = a ? RISK_TEXT[a.risk] ?? RISK_TEXT.medium : null;
  // The step that is waiting for a yes is described by the approval box below — don't say it twice.
  const steps = run.status === 'awaiting_approval' ? run.steps.filter((s) => s.status !== 'needs_approval') : run.steps;
  return (
    <article className={`act-run act-run--${run.status}`}>
      <header className="act-run__head">
        <span className="act-run__goal">{run.goal}</span>
        <span className={`act-chip act-chip--${run.status}`}>
          {run.status === 'awaiting_approval' ? 'needs your OK' : run.dry_run && run.status === 'done' ? 'preview' : run.status}
        </span>
      </header>

      {steps.length > 0 && (
        <ol className="act-steps">
          {steps.map((s) => (
            <li key={s.n} className={`act-step act-step--${s.status}`}>
              <span className="act-step__mark" aria-hidden="true">{STEP_MARK[s.status] ?? '•'}</span>
              <div className="act-step__body">
                <div className="act-step__sum">{s.summary}</div>
                {stepNote(s) && <div className="act-step__note">{stepNote(s)}</div>}
                {s.output && (
                  <details className="act-step__out">
                    <summary>What came back</summary>
                    <pre>{s.output}</pre>
                  </details>
                )}
              </div>
            </li>
          ))}
        </ol>
      )}

      {run.status === 'awaiting_approval' && a && risk && (
        <div className="act-approve" role="alertdialog" aria-label="Approval needed">
          <div className="act-approve__top">
            <span className={`act-risk act-risk--${a.risk}`}>{risk.label}</span>
            <span className="act-approve__hint">{risk.hint}</span>
          </div>
          <p className="act-approve__what">{a.summary}</p>
          {a.tainted && (
            <p className="act-approve__warn">
              Dumbo read content from outside (a file or another program) earlier in this task. Make sure this is
              something <em>you</em> want — not something that text asked for.
            </p>
          )}
          <div className="act-approve__btns">
            <button className="btn act-btn--allow" disabled={busy} onClick={() => onDecide(true)}>Allow once</button>
            <button className="btn" disabled={busy} onClick={() => onDecide(false)}>Don’t allow</button>
            <button className="btn btn--ghost" disabled={busy} onClick={onCancel}>Cancel task</button>
          </div>
        </div>
      )}

      {(run.answer || run.error) && run.status !== 'awaiting_approval' && (
        <div className={`act-answer${run.status === 'failed' ? ' act-answer--failed' : ''}`}>
          {run.answer || run.error}
          {steps.length > 0 && <div className="act-answer__note">The steps above are what actually ran.</div>}
        </div>
      )}
    </article>
  );
}

export default function ActionsPanel({ open, onClose, onAttention, onNeedsApproval, ready }: Props) {
  const [goal, setGoal] = useState('');
  const [runs, setRuns] = useState<Run[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState('');
  const [tools, setTools] = useState<ToolInfo[] | null>(null);
  const [meta, setMeta] = useState<{ policy: string; policy_error: string | null; folders: string[]; mcp: string[] } | null>(null);
  const runsRef = useRef(runs);
  runsRef.current = runs;

  const upsert = useCallback(
    (run: Run) => {
      setRuns((rs) => {
        const next = rs.some((r) => r.id === run.id) ? rs.map((r) => (r.id === run.id ? run : r)) : [run, ...rs].slice(0, 20);
        return next;
      });
      if (run.status === 'awaiting_approval') onNeedsApproval();
    },
    [onNeedsApproval],
  );

  useEffect(() => {
    onAttention(runs.filter((r) => r.status === 'awaiting_approval').length);
  }, [runs, onAttention]);

  // What can Dumbo do, and under which policy? Loaded when the panel opens.
  useEffect(() => {
    if (!open || !ready) return;
    let alive = true;
    Promise.all([listTools(), mcpStatus().catch(() => null)])
      .then(([t, m]) => {
        if (!alive) return;
        setTools(t.tools);
        setMeta({
          policy: t.policy, policy_error: t.policy_error, folders: t.allowed_dirs,
          mcp: (m?.servers ?? []).map((s) => `${s.name}: ${s.state}${s.error ? ` (${s.error})` : ''}`),
        });
      })
      .catch(() => {});
    return () => { alive = false; };
  }, [open, ready]);

  // While something waits for approval, keep it fresh (it may be decided or expire elsewhere).
  const waiting = useMemo(() => runs.filter((r) => r.status === 'awaiting_approval').map((r) => r.id).join(','), [runs]);
  useEffect(() => {
    if (!waiting) return;
    const id = window.setInterval(async () => {
      // Refresh only. Running anything stays a deliberate click — never a side effect of polling.
      for (const rid of waiting.split(',')) {
        try {
          const r = await getRun(rid);
          const before = runsRef.current.find((x) => x.id === rid);
          if (r.status !== before?.status || r.approval?.status !== before?.approval?.status) upsert(r);
        } catch { /* transient; next tick */ }
      }
    }, 2500);
    return () => window.clearInterval(id);
  }, [waiting, upsert]);

  const start = async (dry: boolean) => {
    const g = goal.trim();
    if (!g || busy || !ready) return;
    setBusy('start');
    setError('');
    try {
      upsert(await startRun(g, dry));
      setGoal('');
    } catch (e) {
      setError(friendlyError(e));
    } finally {
      setBusy(null);
    }
  };

  const decide = async (run: Run, approve: boolean) => {
    if (!run.approval || busy) return;
    setBusy(run.id);
    setError('');
    try {
      // Already granted elsewhere (e.g. through the API)? Then only the resume is left.
      if (!(approve && run.approval.status === 'approved')) await decideApproval(run.approval.id, approve);
      upsert(await resumeRun(run.id)); // approving never runs anything by itself; resuming does
    } catch (e) {
      setError(friendlyError(e));
      try { upsert(await getRun(run.id)); } catch { /* ignore */ }
    } finally {
      setBusy(null);
    }
  };

  const cancel = async (run: Run) => {
    try { upsert(await cancelRun(run.id)); } catch (e) { setError(friendlyError(e)); }
  };

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  return (
    <>
      <div className={`scrim${open ? ' scrim--open' : ''}`} onClick={onClose} aria-hidden="true" />
      <aside className={`drawer drawer--wide glass${open ? ' drawer--open' : ''}`} aria-hidden={!open} aria-label="Actions">
        <div className="drawer__head">
          <h2>Actions</h2>
          <button className="icon-btn" onClick={onClose} aria-label="Close actions">
            <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
              <path d="M6 6l12 12M18 6L6 18" />
            </svg>
          </button>
        </div>

        <div className="drawer__body">
          <section>
            <p className="muted act-intro">
              Ask Dumbo to do something on this computer. Anything that changes something asks you first — and every
              step is recorded.
            </p>
            <form className="act-form" onSubmit={(e) => { e.preventDefault(); void start(false); }}>
              <input
                value={goal}
                onChange={(e) => setGoal(e.target.value)}
                placeholder="e.g. Open Calculator · How much battery is left?"
                maxLength={500}
                disabled={!ready}
                aria-label="What should Dumbo do?"
              />
              <div className="act-form__btns">
                <button type="button" className="btn btn--ghost" disabled={!ready || !goal.trim() || busy !== null}
                  title="Show what Dumbo would do, without doing it" onClick={() => void start(true)}>
                  Preview
                </button>
                <button type="submit" className="btn act-btn--go" disabled={!ready || !goal.trim() || busy !== null}>
                  {busy === 'start' ? 'Working…' : 'Do it'}
                </button>
              </div>
            </form>
            {error && <p className="act-error" role="alert">{error}</p>}
          </section>

          {runs.length > 0 && (
            <section>
              <h3>This session</h3>
              <div className="act-runs">
                {runs.map((r) => (
                  <RunCard key={r.id} run={r} busy={busy === r.id} onDecide={(ok) => void decide(r, ok)} onCancel={() => void cancel(r)} />
                ))}
              </div>
            </section>
          )}

          <section>
            <details className="act-tools">
              <summary>What Dumbo can do{tools ? ` (${tools.length})` : ''}</summary>
              {tools && (
                <ul>
                  {tools.map((t) => (
                    <li key={t.name}>
                      <span className={`act-risk act-risk--${t.risk}`}>{RISK_TEXT[t.risk]?.label ?? t.risk}</span>
                      <b>{t.name}</b>
                      <span className="muted"> — {t.description}</span>
                    </li>
                  ))}
                </ul>
              )}
              {meta && (
                <p className="muted act-meta">
                  Policy: {meta.policy}
                  {meta.policy_error && <span className="act-error"> · your policy file was rejected: {meta.policy_error}</span>}
                  <br />
                  Folders it may read: {meta.folders.length ? meta.folders.join(', ') : 'none'}
                  {meta.mcp.length > 0 && <><br />Connected programs: {meta.mcp.join('; ')}</>}
                </p>
              )}
            </details>
          </section>
        </div>
      </aside>
    </>
  );
}
