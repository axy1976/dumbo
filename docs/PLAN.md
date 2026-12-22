# Dumbo — Master Plan (v0.2 "Make the brain real")

> Written 2026-12-19 after a full audit of the repo and a round of web research.
> This is the *why and in what order*. The *what happened* lives in `BUILD_LOG.md`.
> Tick boxes as work lands; add a line under "Decisions" whenever a choice is made.

## 0. Where we really are

The UI/brand layer is far ahead of the brain. The desktop app (mascot, pet, tray, voice, shortcuts)
is polished, but the core that makes Dumbo a *second brain* has defects that make the headline
promises untrue today. Measured, not guessed (`BUILD_LOG.md` Entry 19):

| Promise | Reality found in the audit |
|---|---|
| "Remembers what you tell it" | Embeddings are computed then **discarded** (`embedding=None` is stored). Search is `content LIKE '%<entire message>%'`, so a paraphrase finds **0** results. |
| "Conversational" | `chat()` sends **only the latest message** — no history. Prompt is a hand-made `system:/user:/assistant:` string, not the model's chat template. |
| "Acts on your behalf, safely" | The approval flags (`confirmed`, `explicit_approval`) are **booleans in the request body** — the caller approves itself. Policy rules use `eval()`. Linux/Android controllers use `shell=True` with interpolated paths. Planner is a keyword matcher. |
| "100% local, private" | Sidecar HTTP API has **no auth and no Origin/Host check** — any web page you visit can POST to `127.0.0.1:8765`, including `/api/autonomous`. |
| "Works" | `/api/speak` and `/api/autonomous` return **HTTP 500** (attribute errors). The test suite doesn't cover them and **writes into the real `~/.dumbo/memory.db`**. |
| "Fast" | `n_gpu_layers=0` — CPU only on an M-series Mac; `async def` endpoints run blocking inference on the event loop; no streaming. |

Everything else (MCP client, device control, HA bridge) is scaffolding that hasn't met reality yet.

## 1. Principles

1. **Fix the foundation before adding features.** Memory + chat quality are the product.
2. **Measure.** Every claim ("better recall", "faster") gets a number in the log, before and after.
3. **Local-first, fail-closed.** The model can *propose*; deterministic code *decides*; the human *approves*.
4. **Scale down gracefully.** Dev box is 64 GB / M5 Pro, but the product must run on modest hardware: pick models by detected RAM/GPU, keep the 1B model as the floor.
5. **Log the thinking.** Entries record alternatives considered and why they lost, not just what shipped.
6. **No surprises.** No multi-GB downloads, pushes, commits or publishing without the owner asking.

## 2. Research → decisions

| Question | What the research says | Decision |
|---|---|---|
| Vector store | `sqlite-vec` is the common single-file answer, but this Python build has **no `enable_load_extension`** (verified). FTS5 *is* available. Hybrid BM25 + vector with reciprocal-rank fusion (RRF) is the consistent recommendation for local agent memory ([MemX](https://arxiv.org/html/2603.16171v1), [SQLite memory stacks](https://dev.to/hypernexus/sqlite-vector-search-the-dependency-free-ai-memory-stack-28n3)). | Store float32 embeddings as BLOBs, score with **numpy** (fine to ~100k memories), **FTS5** for lexical, **RRF** to fuse, then recency/importance rerank. Keep a `VectorIndex` seam so `sqlite-vec` can slot in where loadable. |
| Memory vs Mem0/Letta/Zep | Those need Postgres/Qdrant/Docker or are cloud-first ([comparison](https://forum.letta.com/t/agent-memory-letta-vs-mem0-vs-zep-vs-cognee/88)); single-user local favours one SQLite file. | Build our own on SQLite; borrow Mem0's *ADD / UPDATE / NOOP* consolidation idea and the Generative-Agents relevance×recency×importance scoring. |
| Measuring memory | LongMemEval / LoCoMo test extraction, multi-session reasoning, knowledge updates, temporal reasoning, abstention ([overview](https://mem0.ai/blog/ai-memory-benchmarks)). | Ship a **small synthetic recall eval** (stated facts → paraphrased queries, update + abstain cases) so recall@k is a tracked number. |
| Tool calling on small models | llama.cpp native function-calling needs `--jinja` and a template that supports tools; reliability on ≤4B models varies ([docs](https://github.com/crc-org/llama.cpp/blob/main/docs/function-calling.md), [Docker eval](https://www.docker.com/blog/local-llm-tool-calling-a-practical-evaluation/)). | Don't depend on native tool templates. Use **grammar/JSON-schema-constrained decoding** to pick actions — works with *any* GGUF, including the 1B floor. |
| Runtime | MLX decodes ~1.3–1.8× faster than llama.cpp on Apple Silicon but is weaker at prompt prefill; sources conflict on size of gap ([yage.ai](https://yage.ai/share/mlx-apple-silicon-en-20260331.html), [compute-market](https://www.compute-market.com/blog/mlx-vs-llama-cpp-apple-silicon-2026)). | Keep **llama.cpp as default** (portable: macOS/Win/Linux), enable **Metal offload**, keep the `MLXLLM` seam, and benchmark on this machine before promoting MLX. |
| Which model | Qwen3-family 8B/14B are the most-cited for tool-calling accuracy; 64 GB fits 30B-class MoE at 4–8 bit. Sources are blogs, no clean leaderboard. | Hardware-tiered **model catalog + recommender + downloader** (no auto-download). Owner picks; `1B` stays the floor. |
| Localhost API security | `localhost` is not a boundary: DNS-rebinding + CSRF reach local servers ([GitHub Blog](https://github.blog/security/application-security/localhost-dangers-cors-and-dns-rebinding/)). Guidance: bind loopback, **Host allow-list, Origin check, per-launch bearer token** on every route. | Implement all four in the sidecar; Tauri generates the token per launch and injects it. |
| Agent safety | Prompt injection is unsolved; contain blast radius outside the model; fail closed; **approvals bound to exact tool+params, expiring, consumed once** ([OWASP AI Agent Security Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/AI_Agent_Security_Cheat_Sheet.html), [Sophos](https://www.sophos.com/en-us/blog/inside-the-lethal-trifecta-blast-radius-reduction-in-ai-agent-deployments)). "Lethal trifecta" = tools + untrusted input + sensitive data. | New **Policy Engine + Approval Broker**: server-side approvals the *UI* grants, never the request body. MCP/web/file content is tagged untrusted. Safe AST expression evaluator replaces `eval`. |
| MCP | Latest spec **2026-07-28** is stateless: no session id, per-request headers; HTTP+SSE deprecated ([changelog](https://modelcontextprotocol.io/specification/2026-07-28/changelog)). Our hand-rolled client skips the `initialized` handshake, uses fixed ids and one `readline` per call. | Replace with the **official `mcp` SDK**; MCP tools default to *require approval*; results treated as untrusted. |
| Voice | Cascaded VAD→STT→LLM→TTS, sentence-level streaming, <800 ms end-to-end is the bar; Parakeet is the cited real-time STT, Whisper hallucinates on silence ([overview](https://dev.to/dograh/the-open-source-voice-ai-stack-every-developer-should-know-in-2026-4363)). | Later phase: VAD gate (already energy-based), sentence-chunked TTS, measure latency; evaluate Parakeet vs faster-whisper on this machine. |
| Phone ↔ desktop | One-time short-lived QR → per-device token (store hash), mDNS only for *discovery*, revocation list ([patterns](https://v2.spacedrive.com/core/pairing)). | Pairing flow with per-device tokens; no shared secret. |
| Shipping | Tauri + PyInstaller: sign nested binaries **inside-out after bundling**; `codesign --deep` is not enough ([ActivityWatch write-up](https://timetobuildbob.github.io/blog/four-prs-to-sign-one-app), [Tauri signing](https://v2.tauri.app/distribute/sign/macos/)). | Phase 5; needs the owner's Apple Developer identity — prepare scripts, don't run signing. |

## 3. Phases (priority order)

### P0 — Trust the foundation  *(do first; all confirmed defects)*
- [x] **P0.1 Test isolation & config.** `conftest.py` sandboxes `DUMBO_DATA_DIR`; config reads env at *construction* (not import); remove hard-coded user path; model discovery (`DUMBO_MODEL_PATH` → `~/.dumbo/models` → legacy `~/AI-Models`).
- [x] **P0.2 Sidecar correctness.** Fix `/api/speak`, `/api/autonomous`; sync handlers off the event loop; secure temp files; request-size limits; structured errors.
- [x] **P0.3 Sidecar security.** Per-launch bearer token, Host + Origin checks, tight CORS; Tauri injects token; tests for rejection.
- [x] **P0.4 Baseline eval.** Memory-recall eval script; record the **before** number.

### P1 — The brain
- [x] **P1.1 LLM v2** (Entry 22). Real chat templates + message history, Metal offload, streaming generator, JSON-schema-constrained calls, token budgeting.
- [x] **P1.2a Memory v2 store** (done, Entry 21) — still open → **P1.2b**: LLM fact extraction, judged supersede, episodic consolidation.
- [x] **P1.2b** LLM fact extraction w/ grounding + pattern fallback, memory list/edit/forget/pin API (Entry 22). *Still open:* judged supersede and consolidation of old episodes into summaries.
- [x] **P1.3 Sessions + streaming** (Entry 22). Persisted conversation history, rolling summary, `/api/chat/stream` (SSE).
- [x] **P1.4 Re-run eval** (Entry 21: recall@5 0.00 → 0.95). Record the **after** number.
- [x] **P1.5 Remember what you were just told** (Entry 29) — the *write* path, which no earlier eval exercised. What the person says is kept by code, synchronously, in their own words (the model only adds or re-scores); "remember that …" gets a truthful code-written acknowledgement; notes sit beside the question, not in the system prompt. New `evals/just_told.py` (dev / held-out): told-then-asked in a **new chat 37 % → 87 %** on unseen items (66 % → 85 % overall). *Costs:* on unseen unanswerable personal questions the 1B model now over-answers ~10 points more often (honest "I don't know" 0.93/0.99 → 0.83/0.90). *Still open:* **judged supersede** (corrections in the same chat: 4 of 18); a bigger model would close most of the over-answering gap (owner's call).

### P2 — Safe action
- [x] **P2.1 Policy Engine + Approval Broker** (Entry 23) (server-side, fail-closed, bound/expiring/one-shot approvals, safe expression evaluator, audit log with hash chain).
- [x] **P2.2 Tool registry + agent loop** (Entry 23; 1B planner is weak — see numbers; critic optional, default off) (constrained-JSON action selection, max-steps, untrusted-content tagging).
- [x] **P2.3 Harden device control** (Entry 23; old packages deprecated, not deleted) (argv lists not `shell=True`, escape AppleScript, path scoping).
- [x] **P2.4 MCP via official SDK**, default-require-approval (Entry 24; stdio only, tools only).

> **Re-ordered (Entry 24):** P4-desktop comes before P3 — P1/P2 aren't visible until the shell streams, shows approvals and exposes actions.

### P3 — Second-brain features
- [x] **P3.1 Knowledge ingest** (Entry 26) (folders → chunks → hybrid search; code-built "looked at" chips; drawer UI; PDF via optional `pypdf`). *Still open:* reranker for needle-in-a-long-section misses; the 1B model still invents answers on 3 of 8 unanswerable-but-topical questions; native folder picker.
- [x] **P3.2 Proactive** (Entry 27) (reminders with a code-parsed time that refuses to guess, no scheduler thread, a code-built daily brief, tap-to-confirm in chat, approval-gated from Actions, desktop Today drawer + toast + badge, native notifier). *Still open:* native notifications never seen on screen; macOS only; the 1B planner can't be trusted with reminders, so they are routed by code.
- [x] **P3.3 Memory UI** ("what Dumbo knows about you": browse/edit/forget) — done in the desktop app (Entry 25).

### P4 — Clients
- [x] Desktop: streaming replies + Stop, approval dialogs, actions drawer, memory panel, token plumbing (Entry 25; first UI e2e test + strict typecheck). *Still open:* model manager; chat→action routing (owner's call); native-window checks.
- [x] **Mobile: pairing + per-device tokens, streaming** (Entry 28): opt-in TLS listener for phones, per-device revocable tokens, certificate-pinned pairing, a narrow allow-listed API, a rewritten Flutter app, an iOS-simulator build and live run. *Still open:* a real phone on a real network, the Keychain on a physical device, Android (toolchain incomplete), push notifications, voice on the phone.

### P5 — Ship
- [x] **Packaged app** (Entry 30): a frozen sidecar folder (860 MB; self-test-gated build; smoke test 17/17 on the real model), embedder inside it, Rust shell prefers the bundled sidecar (fixes a compile-time-path bug that would have broken every other Mac), `embed_sidecar.sh` (Tauri's own resource copy doubled the libraries: 1,282 MB vs 842 MB), signing/notarization script + entitlements (**dry-run only, never signed**), CI workflow (**never run**, makes only a draft), `docs/RELEASE.md`. Found and worked around a CPython 3.12.0 `code.replace()` bug that broke frozen torch/scipy. *Still open:* everything that needs an Apple identity, a first-run model download (the GGUF is not in the app), voice, a second Mac, and a smaller embedder runtime (torch = 459 of 860 MB). *Pushing/publishing is the owner's call.*

### P6 — Voice quality
- [ ] Sentence-streamed TTS, latency measurements, STT bake-off, voice cloning backend.

## 4. Definition of done (per item)
Code + test(s) + a BUILD_LOG entry stating: what was asked, what was found, alternatives rejected and why,
numbers, what was **not** verified. `pytest`, `tsc`, `cargo check` stay green.

## 5. Open decisions for the owner
- **Model upgrade:** this machine can run far bigger models than the 1B in use. The catalog/downloader will make it one command — which model, and when to download (multi-GB), is your call.
- **Commits:** ~24 files of Entry 15–18 work plus everything below are uncommitted. Nothing here commits or pushes.
- **Apple Developer identity** for signing/notarization (P5) — the signing script and CI are written and unproven without it.
- **Which model ships, and the first-run download** (P5 leftover): the packaged app has no language model and starts in mock mode.
- **Embedder runtime:** swap torch for ONNX/llama.cpp to roughly halve the app (needs a recall check and a one-time re-embed).
