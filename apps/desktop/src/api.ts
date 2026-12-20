/**
 * Typed access to the Dumbo core. Every call goes through the Tauri shell, which holds the
 * per-launch API token and only proxies an allow-listed set of paths — the webview never sees
 * the token and cannot reach arbitrary URLs.
 */
import { Channel, invoke } from '@tauri-apps/api/core';

export async function api<T>(method: 'GET' | 'POST' | 'PATCH' | 'DELETE', path: string, body?: unknown): Promise<T> {
  return invoke<T>('dumbo_api', { method, path, body: body ?? null });
}

/** Strip Rust's "HTTP 409: " prefix etc. so the UI can show the server's own words. */
export function friendlyError(err: unknown): string {
  const raw = err instanceof Error ? err.message : String(err);
  const m = /^HTTP (\d+):\s*(.*)$/.exec(raw);
  if (!m) return raw;
  return m[2] || `The core answered with an error (${m[1]}).`;
}

// ── chat streaming ──────────────────────────────────────────────────────

export interface Emotion {
  valence: number;
  arousal: number;
  dominance: number;
}

/** A passage from the user's documents that was put in front of the model for one reply. */
export interface DocPassage {
  n: number;
  file: string;
  folder: string;
  heading: string;
  snippet: string;
  score: number;
}

/** A one-tap action Dumbo offers in a reply. Built by the core; nothing happens until the user taps. */
export interface ChatSuggestion {
  kind: 'reminder';
  /** The user's own sentence — saving sends it back and the core reads it again. */
  sentence: string;
  text: string;
  display: string;
}

export interface ChatDone {
  response: string;
  emotion: Emotion;
  memories_used: string[];
  fallback: boolean;
  suggestion?: ChatSuggestion | null;
  /** Built by the core from what was actually quoted — not from anything the model wrote. */
  sources?: DocPassage[];
}

type StreamEvent =
  | { event: 'token'; data: { t: string } }
  | { event: 'done'; data: ChatDone }
  | { event: 'error'; data: { message?: string; detail?: string } };

export interface ChatStream {
  /** Resolves when the stream is finished (done, error, or cancelled). */
  finished: Promise<void>;
  /** Stop generating. The partial reply is still saved in the conversation history. */
  cancel: () => void;
}

export function streamChat(
  message: string,
  h: { onToken: (t: string) => void; onDone: (d: ChatDone) => void; onError: (msg: string) => void },
): ChatStream {
  const streamId = crypto.randomUUID();
  const channel = new Channel<StreamEvent>();
  let settled = false;
  channel.onmessage = (ev) => {
    if (settled) return;
    if (ev.event === 'token') h.onToken(ev.data.t);
    else if (ev.event === 'done') {
      settled = true;
      h.onDone(ev.data);
    } else if (ev.event === 'error') {
      settled = true;
      h.onError(ev.data.message ?? ev.data.detail ?? 'The reply failed.');
    }
  };
  const finished = invoke<void>('dumbo_chat_stream', { message, streamId, onEvent: channel }).then(
    () => {
      if (!settled) {
        settled = true;
        h.onError('The connection closed before the reply finished.');
      }
    },
    (err) => {
      if (!settled) {
        settled = true;
        h.onError(friendlyError(err));
      }
    },
  );
  return {
    finished,
    cancel: () => {
      settled = true; // ignore anything still in flight
      void invoke('dumbo_chat_cancel', { streamId });
    },
  };
}

// ── actions: runs, approvals ────────────────────────────────────────────

export type StepStatus =
  | 'pending' | 'ok' | 'error' | 'denied' | 'invalid' | 'unknown_tool'
  | 'needs_approval' | 'declined' | 'expired' | 'dry_run';

export interface RunStep {
  n: number;
  tool: string;
  summary: string;
  status: StepStatus;
  message: string;
  output: string;
  approval_id: string | null;
}

export interface Approval {
  id: string;
  tool: string;
  params: Record<string, unknown>;
  summary: string;
  risk: 'low' | 'medium' | 'high' | 'critical';
  reason: string;
  run_id: string | null;
  status: 'pending' | 'approved' | 'denied' | 'consumed' | 'expired';
  tainted: boolean;
  expires: number;
}

export type RunStatus = 'running' | 'awaiting_approval' | 'done' | 'failed' | 'cancelled';

export interface Run {
  id: string;
  goal: string;
  status: RunStatus;
  answer: string;
  error: string | null;
  tainted: boolean;
  dry_run: boolean;
  steps: RunStep[];
  approval: Approval | null;
  created: number;
}

export interface ToolInfo {
  name: string;
  description: string;
  risk: 'low' | 'medium' | 'high' | 'critical';
  domain: string;
  server: string | null;
  untrusted_output: boolean;
}

export const startRun = (goal: string, dryRun = false) => api<Run>('POST', '/api/runs', { goal, dry_run: dryRun });
export const getRun = (id: string) => api<Run>('GET', `/api/runs/${encodeURIComponent(id)}`);
export const resumeRun = (id: string) => api<Run>('POST', `/api/runs/${encodeURIComponent(id)}/resume`);
export const cancelRun = (id: string) => api<Run>('POST', `/api/runs/${encodeURIComponent(id)}/cancel`);
export const decideApproval = (id: string, approve: boolean) =>
  api<Approval>('POST', `/api/approvals/${encodeURIComponent(id)}/${approve ? 'approve' : 'deny'}`);
export const listTools = () =>
  api<{ tools: ToolInfo[]; policy: string; policy_error: string | null; allowed_dirs: string[] }>('GET', '/api/tools');
export const mcpStatus = () =>
  api<{ servers: { name: string; state: string; error: string | null; tools: number }[]; error: string | null }>('GET', '/api/mcp');

// ── conversation + memory ───────────────────────────────────────────────

export const loadHistory = (limit = 100) =>
  api<{ session_id: string; messages: { role: 'user' | 'assistant'; content: string }[] }>('GET', `/api/history?limit=${limit}`);
export const newSession = () => api<{ session_id: string }>('POST', '/api/sessions/new');

export interface Memory {
  id: string;
  tier: 'working' | 'episodic' | 'semantic' | 'procedural' | 'knowledge';
  content: string;
  created_at: string;
  importance: number;
  pinned: boolean;
  superseded: boolean;
  score: number;
}

export const listMemories = (opts: { q?: string; tier?: string; limit?: number } = {}) => {
  const p = new URLSearchParams();
  if (opts.q) p.set('q', opts.q);
  if (opts.tier) p.set('tier', opts.tier);
  p.set('limit', String(opts.limit ?? 100));
  return api<Memory[]>('GET', `/api/memories?${p}`);
};
export const memoryStats = () => api<Record<string, unknown>>('GET', '/api/memories/stats');
/** The server only accepts these two tiers for hand-written memories. */
export type WritableTier = 'semantic' | 'procedural';
export const addMemory = (content: string, tier: WritableTier = 'semantic', pinned = false) =>
  api<Memory>('POST', '/api/memories', { content, tier, importance: 0.8, pinned });
export const patchMemory = (id: string, patch: Partial<Pick<Memory, 'content' | 'pinned' | 'importance'>>) =>
  api<Memory>('PATCH', `/api/memories/${encodeURIComponent(id)}`, patch);
export const deleteMemory = (id: string) => api<{ status: string }>('DELETE', `/api/memories/${encodeURIComponent(id)}`);

// ── documents ───────────────────────────────────────────────────────────

export interface KnowledgeSource {
  path: string;
  name: string;
  added_at: string;
  last_scan: string | null;
  error: string | null;
  files: number;
  chunks: number;
}

export interface ScanReport {
  files_seen: number;
  added: number;
  updated: number;
  removed: number;
  unchanged: number;
  chunks: number;
  skipped: Record<string, number>;
  errors: string[];
}

export interface ScanStatus {
  state: 'idle' | 'scanning';
  source: string | null;
  files_done: number;
  files_total: number;
  report: ScanReport | null;
  error: string | null;
}

export interface KnowledgeOverview {
  sources: KnowledgeSource[];
  status: ScanStatus;
  stats: { sources: number; files: number; chunks: number; embedding_model: string | null };
  /** Folders worth offering as one-click choices (the ones the user already lets Dumbo read). */
  suggestions: string[];
  pdf: boolean;
}

export const knowledgeOverview = () => api<KnowledgeOverview>('GET', '/api/knowledge');
export const addKnowledgeSource = (path: string) => api<KnowledgeSource>('POST', '/api/knowledge/sources', { path });
export const removeKnowledgeSource = (path: string) => api<{ status: string }>('POST', '/api/knowledge/sources/remove', { path });
export const rescanKnowledge = () => api<{ started: boolean; status: ScanStatus }>('POST', '/api/knowledge/scan');
export const searchKnowledge = (q: string, k = 5) =>
  api<{ results: DocPassage[] }>('POST', '/api/knowledge/search', { q, k });

// ── reminders and the daily brief ───────────────────────────────────────

export interface Reminder {
  id: string;
  text: string;
  due_at: string;
  repeat: 'daily' | 'weekly' | null;
  state: 'upcoming' | 'due' | 'done';
  source: 'user' | 'action';
  notified: boolean;
  overdue_minutes: number;
  /** "Today, 3:05 PM — every day": only in the brief, worded by the core. */
  when?: string;
}

export interface Brief {
  greeting: string;
  summary: string;
  due: Reminder[];
  today: Reminder[];
  later: Reminder[];
  waiting_approvals: number;
  recent_actions: string[];
}

export type ParsedReminder =
  | { ok: true; text: string; due_at: string; repeat: 'daily' | 'weekly' | null; display: string }
  | { ok: false; say: string };

export const dueReminders = () => api<{ reminders: Reminder[]; counts: { due: number; upcoming: number } }>('GET', '/api/reminders/due');
export const getBrief = () => api<Brief>('GET', '/api/brief');

export interface PhoneDevice { id: string; name: string; created_at: string; last_seen: string | null }
export interface PhoneStatus {
  available: boolean;
  enabled: boolean;
  port: number | null;
  addresses: string[];
  fingerprint: string | null;
  pairing_expires_in: number;
  devices: PhoneDevice[];
}
export interface PhonePairing { code: string; expires_in: number; port: number; addresses: string[] }
export const getPhone = () => api<PhoneStatus>('GET', '/api/phone');
export const enablePhone = () => api<PhoneStatus>('POST', '/api/phone/enable');
export const disablePhone = () => api<PhoneStatus>('POST', '/api/phone/disable');
export const makePairingCode = () => api<PhonePairing>('POST', '/api/phone/pairing');
export const removePhone = (id: string) => api<{ status: string }>('DELETE', `/api/devices/${encodeURIComponent(id)}`);
export const parseReminder = (text: string) => api<ParsedReminder>('POST', '/api/reminders/parse', { text });
export const createReminder = (text: string) => api<Reminder>('POST', '/api/reminders', { text });
export const doneReminder = (id: string) => api<Reminder>('POST', `/api/reminders/${encodeURIComponent(id)}/done`);
export const snoozeReminder = (id: string, minutes: number) =>
  api<Reminder>('POST', `/api/reminders/${encodeURIComponent(id)}/snooze`, { minutes });
export const deleteReminder = (id: string) => api<{ status: string }>('DELETE', `/api/reminders/${encodeURIComponent(id)}`);
