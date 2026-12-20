import { useCallback, useEffect, useRef, useState } from 'react';
import {
  addKnowledgeSource, friendlyError, knowledgeOverview, removeKnowledgeSource, rescanKnowledge, searchKnowledge,
  type DocPassage, type KnowledgeOverview, type ScanReport,
} from './api';
import { when } from './when';

interface Props {
  open: boolean;
  onClose: () => void;
  ready: boolean;
}

/** One line about what the last read did — counts only, never file contents. */
function reportLine(r: ScanReport): string {
  const bits: string[] = [];
  if (r.added) bits.push(`${r.added} new`);
  if (r.updated) bits.push(`${r.updated} changed`);
  if (r.removed) bits.push(`${r.removed} gone`);
  if (!bits.length) bits.push('nothing new');
  return `${bits.join(', ')} · ${r.files_seen} ${r.files_seen === 1 ? 'file' : 'files'} read`;
}

function skippedLine(r: ScanReport): string {
  const parts = Object.entries(r.skipped).map(([why, n]) => `${n} ${why}`);
  return parts.length ? `Left out: ${parts.join(', ')}.` : '';
}

const basename = (p: string) => p.split('/').filter(Boolean).pop() ?? p;

/**
 * The passages Dumbo was shown for one answer. Labelled as what was *looked at*, not as proof:
 * a small local model may ignore them or misread them, so the reader can open the text and check.
 */
export function SourceChips({ passages }: { passages: DocPassage[] }) {
  const [openN, setOpenN] = useState<number | null>(null);
  if (!passages.length) return null;
  const shown = passages.find((p) => p.n === openN);
  // Two passages from one file would read as the same chip, so say which part of it.
  const files = passages.map((p) => basename(p.file));
  const label = (p: DocPassage) => {
    const f = basename(p.file);
    const part = p.heading.split('›').pop()?.trim();
    return files.filter((x) => x === f).length > 1 && part ? `${f} · ${part}` : f;
  };
  return (
    <div className="src" data-testid="doc-sources">
      <div className="src__label">Looked at in your documents</div>
      <div className="src__chips">
        {passages.map((p) => (
          <button
            key={p.n}
            className={`src__chip${openN === p.n ? ' is-open' : ''}`}
            aria-expanded={openN === p.n}
            title={`${p.file} › ${p.heading}`}
            onClick={() => setOpenN(openN === p.n ? null : p.n)}
          >
            <span className="src__n">{p.n}</span>
            {label(p)}
          </button>
        ))}
      </div>
      {shown && (
        <blockquote className="src__quote">
          <div className="src__where">{shown.file}{shown.heading ? ` › ${shown.heading}` : ''}</div>
          {shown.snippet}
          <div className="src__foot">This is what Dumbo was shown. The answer may not have used it — check it says what the answer claims.</div>
        </blockquote>
      )}
    </div>
  );
}

export default function KnowledgePanel({ open, onClose, ready }: Props) {
  const [ov, setOv] = useState<KnowledgeOverview | null>(null);
  const [error, setError] = useState(''); // from something the user did: stays until they act again
  const [loadError, setLoadError] = useState(''); // from looking at the core: clears when a look succeeds
  const [path, setPath] = useState('');
  const [adding, setAdding] = useState(false);
  const [confirmRemove, setConfirmRemove] = useState<string | null>(null);
  const [q, setQ] = useState('');
  const [results, setResults] = useState<DocPassage[] | null>(null);
  const [rev, setRev] = useState(0); // bumps when the index changes, so an open search refreshes
  const seq = useRef(0);
  const qSeq = useRef(0);
  const wasScanning = useRef(false);

  const load = useCallback(async () => {
    if (!ready) return;
    const mine = ++seq.current;
    try {
      const o = await knowledgeOverview();
      if (mine !== seq.current) return;
      setOv(o);
      setLoadError('');
    } catch (e) {
      if (mine === seq.current) setLoadError(friendlyError(e));
    }
  }, [ready]);

  const scanning = ov?.status.state === 'scanning';

  // Load when opened; while a read is running, keep looking at its progress.
  useEffect(() => {
    if (!open) return;
    void load();
  }, [open, load]);
  useEffect(() => {
    if (!open || !scanning) return;
    const id = window.setInterval(() => void load(), 700);
    return () => window.clearInterval(id);
  }, [open, scanning, load]);
  useEffect(() => {
    if (wasScanning.current && !scanning) setRev((r) => r + 1);
    wasScanning.current = scanning;
  }, [scanning]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  // "What would Dumbo find?" — debounced; answers to searches the user has typed past are dropped.
  useEffect(() => {
    if (!open) return;
    const text = q.trim();
    const mine = ++qSeq.current;
    if (!text) {
      setResults(null);
      return;
    }
    const t = window.setTimeout(async () => {
      try {
        const r = await searchKnowledge(text, 5);
        if (mine === qSeq.current) setResults(r.results);
      } catch (e) {
        if (mine === qSeq.current) setError(friendlyError(e));
      }
    }, 300);
    return () => window.clearTimeout(t);
  }, [q, open, rev]);

  const guard = async (fn: () => Promise<unknown>) => {
    setError('');
    try {
      await fn();
    } catch (e) {
      setError(friendlyError(e));
    } finally {
      await load(); // refreshing never hides the error above
    }
  };

  const add = (folder: string) =>
    guard(async () => {
      const p = folder.trim();
      if (!p) return;
      setAdding(true);
      try {
        await addKnowledgeSource(p);
        setPath('');
      } finally {
        setAdding(false);
      }
    });

  const remove = (p: string) =>
    guard(async () => {
      setConfirmRemove(null);
      await removeKnowledgeSource(p);
      setRev((r) => r + 1);
    });

  const report = ov?.status.report ?? null;
  const progress = ov && ov.status.files_total > 0 ? ov.status.files_done / ov.status.files_total : 0;
  const have = new Set((ov?.sources ?? []).map((s) => s.path));
  const suggestions = (ov?.suggestions ?? []).filter((d) => !have.has(d));

  return (
    <>
      <div className={`scrim${open ? ' scrim--open' : ''}`} onClick={onClose} aria-hidden="true" />
      <aside className={`drawer drawer--wide glass${open ? ' drawer--open' : ''}`} aria-hidden={!open} aria-label="Documents">
        <div className="drawer__head">
          <h2>Your documents</h2>
          <button className="icon-btn" onClick={onClose} aria-label="Close documents">
            <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
              <path d="M6 6l12 12M18 6L6 18" />
            </svg>
          </button>
        </div>

        <div className="drawer__body">
          <p className="muted mem-intro">
            Give Dumbo a folder of notes and it can look things up in them when you ask. Everything is read and kept on this
            computer. Hidden files, anything that looks like a password or key, and shortcuts to other places are left out.
          </p>

          <form className="kn-add" onSubmit={(e) => { e.preventDefault(); void add(path); }}>
            <input
              value={path}
              onChange={(e) => setPath(e.target.value)}
              placeholder="Folder to read, e.g. ~/Documents/Notes"
              aria-label="Folder to read"
              disabled={!ready || adding}
              spellCheck={false}
              autoCapitalize="off"
            />
            <button type="submit" className="btn" disabled={!ready || adding || !path.trim()}>
              {adding ? 'Adding…' : 'Add folder'}
            </button>
          </form>
          {suggestions.length > 0 && (
            <div className="kn-suggest">
              <span className="muted">Folders Dumbo can already use:</span>
              {suggestions.map((d) => (
                <button key={d} className="chip" title={d} onClick={() => setPath(d)} disabled={adding}>
                  {basename(d)}
                </button>
              ))}
            </div>
          )}

          {(error || loadError) && <p className="act-error" role="alert">{error || loadError}</p>}

          <div className="kn-status" role="status" aria-live="polite">
            {scanning ? (
              <>
                <div className="kn-progress" aria-hidden="true"><span style={{ width: `${Math.max(4, Math.round(progress * 100))}%` }} /></div>
                <span className="muted">
                  Reading{ov && ov.status.files_total > 0 ? ` — ${ov.status.files_done} of ${ov.status.files_total} files` : '…'}
                </span>
              </>
            ) : report ? (
              <span className="muted">
                Last read: {reportLine(report)}. {skippedLine(report)}
              </span>
            ) : null}
            {!scanning && report && report.errors.length > 0 && (
              <p className="act-error">{report.errors.length} {report.errors.length === 1 ? 'file' : 'files'} couldn’t be read.</p>
            )}
            {ov && !ov.pdf && <span className="muted kn-note">PDF files are skipped until the PDF reader is installed.</span>}
          </div>

          <h3 className="kn-h">Folders</h3>
          {ov && ov.sources.length === 0 && !error && !loadError && (
            <p className="muted mem-empty">No folders yet. Add one above and Dumbo will start reading it.</p>
          )}
          <ul className="mem-list">
            {(ov?.sources ?? []).map((s) => (
              <li key={s.path} className="mem-item">
                <div className="mem-item__meta">
                  <strong className="kn-name">{s.name}</strong>
                  <span className="muted mem-score">
                    {s.files} {s.files === 1 ? 'file' : 'files'} · {s.chunks} {s.chunks === 1 ? 'passage' : 'passages'}
                  </span>
                </div>
                <p className="muted kn-path" title={s.path}>{s.path}</p>
                <p className="muted kn-when">
                  {s.last_scan ? `Read ${when(s.last_scan)}` : scanning ? 'Reading now…' : 'Not read yet'}
                </p>
                {s.error && <p className="act-error">{s.error}</p>}
                <div className="mem-item__actions">
                  {confirmRemove === s.path ? (
                    <>
                      <span className="muted">Stop using this folder? Your files aren’t touched.</span>
                      <button className="linklike mem-danger" onClick={() => void remove(s.path)}>Yes, stop</button>
                      <button className="linklike" onClick={() => setConfirmRemove(null)}>Keep</button>
                    </>
                  ) : (
                    <button className="linklike mem-danger" onClick={() => setConfirmRemove(s.path)}>Remove</button>
                  )}
                </div>
              </li>
            ))}
          </ul>
          {ov && ov.sources.length > 0 && (
            <div className="mem-add__row">
              <button className="btn btn--ghost" disabled={scanning} onClick={() => void guard(() => rescanKnowledge())}>
                {scanning ? 'Reading…' : 'Read again now'}
              </button>
              <span className="muted kn-foot">
                {ov.stats.chunks} passages from {ov.stats.files} {ov.stats.files === 1 ? 'file' : 'files'}
              </span>
            </div>
          )}

          {ov && ov.stats.chunks > 0 && (
            <>
              <h3 className="kn-h">What would Dumbo find?</h3>
              <input
                value={q}
                onChange={(e) => setQ(e.target.value)}
                placeholder="Try a question, e.g. “when is the deadline?”"
                aria-label="Search your documents"
                maxLength={300}
              />
              {results && results.length === 0 && (
                <p className="muted mem-empty kn-none">
                  Nothing relevant. For a question like this Dumbo would answer without looking anything up.
                </p>
              )}
              {results && results.length > 0 && (
                <ul className="mem-list" data-testid="doc-search-results">
                  {results.map((r) => (
                    <li key={r.n} className="mem-item">
                      <div className="mem-item__meta">
                        <strong className="kn-name">{basename(r.file)}</strong>
                        <span className="muted mem-score" title="How closely this matches">{Math.round(r.score * 100)}% match</span>
                      </div>
                      {r.heading && <p className="muted kn-path">{r.heading}</p>}
                      <p className="mem-item__text">{r.snippet}</p>
                    </li>
                  ))}
                </ul>
              )}
            </>
          )}
        </div>
      </aside>
    </>
  );
}
