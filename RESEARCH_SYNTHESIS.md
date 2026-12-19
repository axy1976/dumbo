# Dumbo Research Synthesis (Dec 2026)

> All findings synthesized into Dumbo's architecture. Every resource is free, open-source, and commercial-use friendly.

---

## 1. LLM Models (Local, CPU-First)

| Model | Size | RAM | Speed | License | Dumbo Role |
|-------|------|-----|-------|---------|------------|
| **Llama 3.2 1B Q4_K_M** | ~800 MB | ~1 GB | 15.9 tok/s | Llama Community | Default (user already has it) |
| **Qwen3.5 4B Q4_K_M** | ~3.3 GB | ~3.2 GB | 4.2 tok/s | Apache 2.0 | Upgrade path (better quality) |
| **Gemma 4 E2B Q4_K_M** | ~4.6 GB | ~3.9 GB | 7.1 tok/s | Apache 2.0 | Upgrade path (best balance) |
| **Phi-4-mini Q4_K_M** | ~2.5 GB | ~3.0 GB | 5.3 tok/s | MIT | Maths/code/reasoning |

**Source:** AI Tool Labs benchmark (Oct 2026), BeingNeuron (Dec 2026), MA-NO (Nov 2026)

**Dumbo decision:** Ship with Llama 3.2 1B (user has it). Auto-detect RAM and suggest upgrades.

---

## 2. TTS / Voice Cloning (All Free, CPU-Compatible)

| Engine | Size | License | Cloning | Reference Needed | RTF (CPU) | Best For |
|--------|------|---------|---------|------------------|-----------|----------|
| **Kokoro-82M** | 327 MB | Apache 2.0 | No (preset) | None | Fast | Default TTS, best quality |
| **Pocket TTS** | 209 MB | CC-BY-4.0 | Yes | 25s | 0.48x | Commercial-friendly cloning |
| **Sopro V2 Turbo** | 120M params | Apache 2.0 | Yes | 5-20s | 0.24x | Fastest cloning on M3/M5 |
| **Chatterbox Nano** | 110M params | MIT | Yes | 10s | 3x RTF | MIT license, 23 languages |
| **Qwen3-TTS 0.6B** | ~2 GB | Apache 2.0 | Yes | 3s + transcript | GPU | Multilingual cloning |
| **VoxCPM2-ONNX** | ~2B params | Apache 2.0 | Yes | 3-10s | 4.5x RTF | CPU-only ONNX cloning |
| **KokoClone** | Kokoro-ONNX | Apache 2.0 | Yes | 3-10s | Real-time | Multilingual, no transcription |
| **QORA-TTS 1.7B** | Pure Rust | Apache 2.0 | Yes | 3-10s | ~15-20s | Single binary, no Python |

**Dumbo decision:** Default TTS = Kokoro-82M (Apache 2.0, preset voices, no cloning needed). For voice cloning with user's reference WAV: Sopro V2 Turbo or QORA-TTS (both Apache 2.0, CPU-only, work with short reference audio).

**User's situation:** piper-tts and TTS (Coqui) failed to install. Solution: Use Kokoro-82M via ONNX or QORA-TTS (Pure Rust binary, no Python dependency hell).

---

## 3. STT (Speech-to-Text)

| Engine | Size | License | CPU? | Best For |
|--------|------|---------|------|----------|
| **faster-whisper base.en** | ~150 MB | MIT | Yes (int8) | General speech-to-text |
| **faster-whisper tiny.en** | ~80 MB | MIT | Yes | Fastest, lowest RAM |

**Dumbo decision:** faster-whisper base.en with int8 quantization (already implemented).

---

## 4. MCP Servers (Model Context Protocol)

| Server | Tools | License | Best For | Dumbo Integration |
|--------|-------|---------|----------|-------------------|
| **Home Assistant built-in MCP** | ~15 intent tools | Apache-2.0 | Smart home control (read-only safe) | MCP client → Home Assistant |
| **ha-mcp** | 87 tools | MIT | Home Assistant automation/dashboards | MCP client → ha-mcp |
| **ha-nexus-agent** | 354 tools | MIT | Most complete HA control | MCP client → ha-nexus-agent |
| **Filesystem MCP** | Read/write files | MIT | Local file access | MCP client → filesystem |
| **Git MCP** | Read/search/commit | MIT | Local git repos | MCP client → git |
| **GitHub MCP** | Repos, issues, PRs, CI/CD | MIT | GitHub integration | MCP client → GitHub |
| **Fetch MCP** | Web page to text | MIT | Web browsing | MCP client → fetch |

**Dumbo decision:** MCP client already implemented. Add preset MCP server configs for Home Assistant, filesystem, GitHub, fetch.

---

## 5. Smart Home (Matter / Thread / Home Assistant)

| Component | Role | Setup | Cost |
|-----------|------|-------|------|
| **Home Assistant** | Smart home hub + MCP server | Docker or OS | Free |
| **Matter Server** | Matter controller (WebSocket) | Docker container, host networking | Free |
| **Thread Border Router** | Thread mesh to LAN bridge | Apple TV/HomePod/eero/nRF52840 dongle | $0-50 |
| **Matter integration** | Control Matter devices locally | Home Assistant integration | Free |

**Architecture:** Matter device → Thread radio → Border router → IPv6 LAN → Matter Server → Home Assistant → Dumbo MCP client

**Dumbo decision:** Document Matter/Thread setup. Dumbo connects via MCP client to Home Assistant's built-in MCP server or ha-mcp.

---

## 6. Tauri + Python Bridge (Desktop App)

**Best pattern: Sidecar `llama-server` + HTTP API**

```
Tauri Rust → spawns → llama-server sidecar → HTTP (OpenAI-compatible) on localhost
                    ↑
           Python dumbo-core (glue, health check, model management)
```

**Key learnings from research:**
- Never shell out to `llama-cli` per request (10-14s model load tax). Use persistent `llama-server` sidecar.
- Health check via `GET /health` (poll every 0.5s until 200).
- Port: use `127.0.0.1:0` to find free port, then pass to llama-server.
- Read stdout/stderr in dedicated threads to prevent pipe deadlock.
- Use Tauri job objects (Windows) to kill llama-server when app exits.
- PyInstaller bundles Python + llama.cpp DLLs into single executable (no Python install needed on user machine).
- External binaries in `src-tauri/runtime/` with `externalBin` in tauri.conf.json.

**Dumbo decision:** Refactor Tauri commands to use persistent Python sidecar (FastAPI/HTTP) instead of subprocess-per-call.

---

## 7. Flutter + Python Bridge (Mobile App)

**Pattern: Local HTTP sidecar + reciprocal heartbeat**

```
Flutter app → HTTP POST → Python sidecar (localhost:8000) → llama-server → LLM
       ↑                                              ↓
   health check /5s                              watches PPID, dies if Flutter gone
```

**Key learnings:**
- Never put API keys in Flutter app (extractable from APK/IPA).
- Backend proxy pattern: Flutter → own backend → LLM provider.
- Streaming: SSE from backend, Dart `http.Client().send()` with LineSplitter.
- `localhost` doesn't work on real mobile device; use computer's local IP (e.g., 192.168.1.50).
- Reciprocal heartbeat: Python watches PPID, Flutter watches /health endpoint.
- Bind to 127.0.0.1 (not 0.0.0.0) for security.

**Dumbo decision:** Flutter app talks to local Python sidecar via HTTP. For real device testing, use computer's local IP.

---

## 7. Agent Safety / Guardrails (Autonomous Actions)

| Tool | License | Key Feature | Dumbo Use |
|------|---------|-------------|-----------|
| **Agent Governance Toolkit** (Microsoft) | MIT | OWASP Agentic Top 10, deterministic policy, <0.1ms checks | SafetyGuard enhancement |
| **OpenGuardrail** (Alibaba) | - | Evidence-based admission gates, validity windows | Future enhancement |
| **NeMo Guardrails** (NVIDIA) | Apache-2.0 | Colang DSL, tool rails, input/output checks | Future enhancement |
| **Aegis** | MIT | Runtime firewall, cryptographic audit, kill switch | Audit log enhancement |
| **BRACE Framework** | Apache-2.0 | Build-time + run-time controls, kill switch | Security docs |

**Dumbo decision:** Enhance SafetyGuard with policy-based rules (YAML config), audit log, kill switch, confirmation gates for destructive actions.

---

## 8. Desktop App Packaging

| Challenge | Solution |
|-----------|----------|
| User doesn't have Python | PyInstaller bundles Python interpreter + deps |
| llama.cpp DLLs missing | `collect_dynamic_libs('llama_cpp')` in PyInstaller spec |
| Model download | App downloads GGUF on first run to `~/.dumbo/models/` |
| Installer size | ~40MB Python + model downloads separately |
| Auto-update | Tauri updater + GitHub releases |

---

## 9. Dumbo's Unique Position (vs 9 competitors)

All competitors are **memory-only** or **chat-only**. Dumbo is the only one that:
- ✅ Executes autonomous tasks on user's behalf
- ✅ Controls devices across macOS/Windows/Linux/iPhone/Android
- ✅ Manages smart home (Matter/Home Assistant/HomeKit)
- ✅ Clones user's voice from short reference audio
- ✅ Has emotion-aware responses
- ✅ Has MCP client for any MCP server
- ✅ MIT license (commercial OK)
- ✅ Zero cloud dependency, 100% local

---

## 10. Implementation Priority (Free Resources Only)

```
Phase 1 (Now): Core agent + mock TTS + Llama 3.2 1B + Tauri shell
Phase 2: Kokoro-82M TTS + faster-whisper STT + voice cloning (QORA-TTS/Sopro)
Phase 3: MCP client presets (Home Assistant, filesystem, GitHub, fetch)
Phase 4: Home Automation bridge (Matter/Thread via Home Assistant MCP)
Phase 5: Flutter mobile app with local HTTP sidecar
Phase 6: Agent Governance Toolkit integration for safety
Phase 7: PyInstaller bundling + GitHub releases
```
