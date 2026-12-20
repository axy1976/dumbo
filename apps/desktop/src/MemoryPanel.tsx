import { useCallback, useEffect, useRef, useState } from 'react';
import {
  addMemory, deleteMemory, friendlyError, listMemories, memoryStats, patchMemory,
  type Memory, type WritableTier,
} from './api';
import { when } from './when';

interface Props {
  open: boolean;
  onClose: () => void;
  ready: boolean;
}

const TIERS: { id: string; label: string; hint: string }[] = [
  { id: '', label: 'All', hint: 'Everything Dumbo remembers' },
  { id: 'semantic', label: 'Facts', hint: 'Things that are true about you or your world' },
  { id: 'procedural', label: 'Habits', hint: 'How you like things done' },
  { id: 'episodic', label: 'Moments', hint: 'Things that happened' },
];

const TIER_NAME: Record<string, string> = {
  semantic: 'Fact', procedural: 'Habit', episodic: 'Moment', knowledge: 'Document', working: 'Recent',
};

interface Stats {
  total?: number;
  by_tier?: Record<string, number>;
  embedded?: number;
  embedding_model?: string;
}

export default function MemoryPanel({ open, onClose, ready }: Props) {
  const [query, setQuery] = useState('');
  const [tier, setTier] = useState('');
  const [items, setItems] = useState<Memory[]>([]);
  const [stats, setStats] = useState<Stats>({});
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [editing, setEditing] = useState<{ id: string; text: string } | null>(null);
  const [confirmDel, setConfirmDel] = useState<string | null>(null);
  const [draft, setDraft] = useState('');
  const [draftTier, setDraftTier] = useState<WritableTier>('semantic');
  const [adding, setAdding] = useState(false);
  const seq = useRef(0); // ignore answers to searches the user has already typed past

  const load = useCallback(async () => {
    if (!ready) return;
    const mine = ++seq.current;
    setLoading(true);
    try {
      const [list, st] = await Promise.all([
        listMemories({ q: query.trim() || undefined, tier: tier || undefined, limit: 100 }),
        memoryStats().catch(() => ({})),
      ]);
      if (mine !== seq.current) return;
      setItems(list);
      setStats(st as Stats);
      setError('');
    } catch (e) {
      if (mine === seq.current) setError(friendlyError(e));
    } finally {
      if (mine === seq.current) setLoading(false);
    }
  }, [ready, query, tier]);

  // Reload when opened or filters change; debounce typing so each keystroke isn't a search.
  useEffect(() => {
    if (!open) return;
    const t = window.setTimeout(() => void load(), query ? 250 : 0);
    return () => window.clearTimeout(t);
  }, [open, load, query]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      if (editing) setEditing(null);
      else onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose, editing]);

  const guard = async (fn: () => Promise<unknown>) => {
    setError('');
    try {
      await fn();
      await load();
    } catch (e) {
      setError(friendlyError(e));
    }
  };

  const add = () =>
    guard(async () => {
      const text = draft.trim();
      if (!text) return;
      await addMemory(text, draftTier, true);
      setDraft('');
      setAdding(false);
    });

  const saveEdit = () =>
    guard(async () => {
      if (!editing) return;
      const text = editing.text.trim();
      if (!text) return;
      await patchMemory(editing.id, { content: text });
      setEditing(null);
    });

  const total = stats.total ?? items.length;
  const searching = query.trim().length > 0;

  return (
    <>
      <div className={`scrim${open ? ' scrim--open' : ''}`} onClick={onClose} aria-hidden="true" />
      <aside className={`drawer drawer--wide glass${open ? ' drawer--open' : ''}`} aria-hidden={!open} aria-label="Memory">
        <div className="drawer__head">
          <h2>What Dumbo remembers</h2>
          <button className="icon-btn" onClick={onClose} aria-label="Close memory">
            <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
              <path d="M6 6l12 12M18 6L6 18" />
            </svg>
          </button>
        </div>

        <div className="drawer__body">
          <p className="muted mem-intro">
            {total > 0 ? `${total} ${total === 1 ? 'memory' : 'memories'} — ` : ''}
            all of it stays on this computer, and you can fix or forget any of it.
          </p>

          <div className="mem-search">
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search by meaning, e.g. “what do I drink in the morning?”"
              aria-label="Search memories"
              disabled={!ready}
            />
          </div>

          <div className="segmented mem-tiers" role="tablist" aria-label="Kind of memory">
            {TIERS.map((t) => (
              <button
                key={t.id || 'all'}
                role="tab"
                aria-selected={tier === t.id}
                className={tier === t.id ? 'is-active' : ''}
                title={t.hint}
                onClick={() => setTier(t.id)}
              >
                {t.label}
                {t.id && stats.by_tier?.[t.id] ? <span className="mem-count">{stats.by_tier[t.id]}</span> : null}
              </button>
            ))}
          </div>

          {error && <p className="act-error" role="alert">{error}</p>}

          <div className="mem-add">
            {adding ? (
              <form onSubmit={(e) => { e.preventDefault(); void add(); }}>
                <textarea
                  value={draft}
                  onChange={(e) => setDraft(e.target.value)}
                  placeholder="Tell Dumbo something to remember — e.g. “I’m allergic to peanuts.”"
                  rows={3}
                  maxLength={2000}
                  autoFocus
                />
                <div className="mem-add__row">
                  <select value={draftTier} onChange={(e) => setDraftTier(e.target.value as WritableTier)} aria-label="Kind of memory">
                    <option value="semantic">A fact</option>
                    <option value="procedural">A habit or preference</option>
                  </select>
                  <button type="submit" className="btn" disabled={!draft.trim()}>Remember</button>
                  <button type="button" className="btn btn--ghost" onClick={() => { setAdding(false); setDraft(''); }}>Cancel</button>
                </div>
              </form>
            ) : (
              <button className="btn btn--ghost" onClick={() => setAdding(true)} disabled={!ready}>+ Add a memory</button>
            )}
          </div>

          <ul className="mem-list">
            {items.map((m) => {
              const isEditing = editing?.id === m.id;
              return (
                <li key={m.id} className={`mem-item${m.pinned ? ' mem-item--pinned' : ''}`}>
                  <div className="mem-item__meta">
                    <span className={`mem-tier mem-tier--${m.tier}`}>{TIER_NAME[m.tier] ?? m.tier}</span>
                    <span className="muted">{when(m.created_at)}</span>
                    {searching && m.score > 0 && <span className="muted mem-score" title="How closely this matches your search">{Math.round(m.score * 100)}% match</span>}
                  </div>

                  {isEditing ? (
                    <form onSubmit={(e) => { e.preventDefault(); void saveEdit(); }}>
                      <textarea
                        value={editing.text}
                        onChange={(e) => setEditing({ id: m.id, text: e.target.value })}
                        rows={3}
                        maxLength={2000}
                        autoFocus
                      />
                      <div className="mem-add__row">
                        <button type="submit" className="btn" disabled={!editing.text.trim()}>Save</button>
                        <button type="button" className="btn btn--ghost" onClick={() => setEditing(null)}>Cancel</button>
                      </div>
                    </form>
                  ) : (
                    <p className="mem-item__text">{m.content}</p>
                  )}

                  {!isEditing && (
                    <div className="mem-item__actions">
                      <button className="linklike" onClick={() => void guard(() => patchMemory(m.id, { pinned: !m.pinned }))}
                        title={m.pinned ? 'Let Dumbo forget this over time if it stops being useful' : 'Always keep this'}>
                        {m.pinned ? 'Unpin' : 'Pin'}
                      </button>
                      {(m.tier === 'semantic' || m.tier === 'procedural') && (
                        <button className="linklike" onClick={() => setEditing({ id: m.id, text: m.content })}>Edit</button>
                      )}
                      {confirmDel === m.id ? (
                        <>
                          <span className="muted">Forget this?</span>
                          <button className="linklike mem-danger" onClick={() => { setConfirmDel(null); void guard(() => deleteMemory(m.id)); }}>Yes, forget</button>
                          <button className="linklike" onClick={() => setConfirmDel(null)}>Keep</button>
                        </>
                      ) : (
                        <button className="linklike mem-danger" onClick={() => setConfirmDel(m.id)}>Forget</button>
                      )}
                    </div>
                  )}
                </li>
              );
            })}
          </ul>

          {!loading && items.length === 0 && !error && (
            <p className="muted mem-empty">
              {searching ? 'Nothing matches that.' : tier ? 'Nothing of this kind yet.' : 'Nothing yet. Chat with Dumbo — or add something above.'}
            </p>
          )}
          {loading && items.length === 0 && <p className="muted mem-empty">Loading…</p>}

          {stats.embedding_model && (
            <p className="muted mem-foot">
              Search model: {stats.embedding_model}
              {stats.embedded !== undefined && stats.total ? ` · ${stats.embedded}/${stats.total} indexed` : ''}
            </p>
          )}
        </div>
      </aside>
    </>
  );
}
