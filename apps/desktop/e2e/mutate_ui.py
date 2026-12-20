"""Mutation-test the UI driver: break one behaviour in the React source, rebuild, run the driver; it must FAIL."""
import os, re, shutil, subprocess, sys
from pathlib import Path

import tempfile
SRC = Path(__file__).resolve().parent.parent
S = Path(tempfile.mkdtemp(prefix="dumbo-mut-"))
OUT = S / "dist-mut"
BAK = S / "src-bak"
files = ["App.tsx", "ActionsPanel.tsx", "MemoryPanel.tsx", "KnowledgePanel.tsx", "TodayPanel.tsx", "PhonePanel.tsx", "reminders.ts", "api.ts"]

M = [
  ("tokens are ignored (only `done` renders)", "App.tsx", "        pending += t;\n        if (raf === undefined) raf = requestAnimationFrame(flush);\n", ""),
  ("Stop never tells the core to stop", "api.ts", "      void invoke('dumbo_chat_cancel', { streamId });\n", ""),
  ("Allow once never resumes the run", "ActionsPanel.tsx", "upsert(await resumeRun(run.id)); // approving", "upsert(await getRun(run.id)); // approving"),
  ("Don't allow actually approves", "ActionsPanel.tsx", "await decideApproval(run.approval.id, approve);", "await decideApproval(run.approval.id, true);"),
  ("New chat doesn't start a new core session", "App.tsx", "      await newSession();\n", ""),
  ("history is never restored on launch", "App.tsx", "if (!h.messages.length) return;", "return;"),
  ("badge never counts", "ActionsPanel.tsx", "onAttention(runs.filter((r) => r.status === 'awaiting_approval').length);", "onAttention(0);"),
  ("Preview runs for real", "ActionsPanel.tsx", "upsert(await startRun(g, dry));", "upsert(await startRun(g, false));"),
  ("memory search ignores the query", "MemoryPanel.tsx", "listMemories({ q: query.trim() || undefined,", "listMemories({ q: undefined,"),
  ("Esc doesn't close the memory panel", "MemoryPanel.tsx", "      else onClose();", "      else void 0;"),
  ("thinking dots never go away", "App.tsx", "{sending && streamingId === null && (", "{sending && ("),
  ("a stopped reply isn't marked", "App.tsx", "bubble({ streaming: false, stopped: true });", "bubble({ streaming: false });"),
  ("paused step shown twice", "ActionsPanel.tsx", "run.status === 'awaiting_approval' ? run.steps.filter((s) => s.status !== 'needs_approval') : run.steps;", "run.steps;"),
  ("answers never show their document chips", "App.tsx", "!m.streaming && m.sources && m.sources.length > 0 && (", "false && ("),
  ("the stream's sources are dropped", "App.tsx", "            sources: d.sources ?? [],", "            sources: [],"),
  ("a chip doesn't open its quote", "KnowledgePanel.tsx", "onClick={() => setOpenN(openN === p.n ? null : p.n)}", "onClick={() => setOpenN(null)}"),
  ("removing a folder skips the confirmation", "KnowledgePanel.tsx", "onClick={() => setConfirmRemove(s.path)}", "onClick={() => void remove(s.path)}"),
  ("removing a folder never reaches the core", "KnowledgePanel.tsx", "      await removeKnowledgeSource(p);\n", ""),
  ("a refused folder's error is wiped by the refresh", "KnowledgePanel.tsx", "await load(); // refreshing never hides the error above", "await load(); setError('');"),
  ("document search ignores the question", "KnowledgePanel.tsx", "await searchKnowledge(text, 5);", "await searchKnowledge('', 5);"),
  ("Esc doesn't close the documents panel", "KnowledgePanel.tsx", "const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose();", "const onKey = (e: KeyboardEvent) => e.key === 'Escape' && void 0;"),
  ("'nothing relevant' is never said", "KnowledgePanel.tsx", "results && results.length === 0 && (", "false && ("),
  ("the summary of the last read is hidden", "KnowledgePanel.tsx", "Last read: {reportLine(report)}.", "Last read."),
  # ── reminders ──
  ("the chat never offers to set a reminder", "App.tsx", "m.suggestion?.kind === 'reminder' && (", "false && ("),
  ("the offer saves something other than what it shows", "TodayPanel.tsx", "await createReminder(s.sentence);", "await createReminder(s.text);"),
  ("a reply arriving mid-scroll lands below the fold", "App.tsx", "if (!el || Date.now() < glideUntil.current) return;", "if (!el) return;"),
  ("Add is enabled for a refused sentence", "TodayPanel.tsx", "disabled={!ready || saving || !preview?.ok}", "disabled={!ready || saving}"),
  # ("Return saves a refused sentence" is an equivalent mutant: Return can't submit a form whose submit button is disabled)
  ("the preview never shows the reason", "TodayPanel.tsx", "{preview && !preview.ok && <span className=\"muted\">{preview.say}</span>}", ""),
  ("the due list is never polled", "reminders.ts", "const id = window.setInterval(() => void refresh(), POLL_MS);", "const id = 0;"),
  ("the badge never counts", "App.tsx", "{due.length > 0 && <span className=\"icon-btn__badge\" data-testid=\"due-badge\">{due.length}</span>}", ""),
  ("the toast stays over the open drawer", "App.tsx", "const toast = !todayOpen ? due.find(", "const toast = true ? due.find("),
  ("toast Snooze asks for the wrong time", "App.tsx", "snoozeReminder(toast.id, 10)", "snoozeReminder(toast.id, 1)"),
  ("toast Done doesn't finish it", "App.tsx", "void doneReminder(toast.id).finally(() => void refreshDue())", "void refreshDue()"),
  ("toast × never hides it", "App.tsx", "onClick={() => setToastGone((g) => [...g, `${toast.id}@${toast.due_at}`])}", "onClick={() => void 0}"),
  ("drawer '1 hour' asks for 10 minutes", "TodayPanel.tsx", "snoozeReminder(r.id, 60)", "snoozeReminder(r.id, 10)"),
  ("drawer Done doesn't finish it", "TodayPanel.tsx", "void act(() => doneReminder(r.id))", "void act(() => Promise.resolve())"),
  ("Remove skips its confirmation", "TodayPanel.tsx", "onClick={() => setConfirmDel(r.id)}>Remove", "onClick={() => void act(() => deleteReminder(r.id))}>Remove"),
  ("Keep still removes", "TodayPanel.tsx", "<button className=\"linklike\" onClick={() => setConfirmDel(null)}>Keep</button>", "<button className=\"linklike\" onClick={() => { setConfirmDel(null); void act(() => deleteReminder(r.id)); }}>Keep</button>"),
  ("'Yes, remove' never reaches the core", "TodayPanel.tsx", "setConfirmDel(null); void act(() => deleteReminder(r.id));", "setConfirmDel(null); void act(() => Promise.resolve());"),
  ("Esc doesn't close Today", "TodayPanel.tsx", "const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose();", "const onKey = (e: KeyboardEvent) => e.key === 'Escape' && void 0;"),
  ("the summary sentence is dropped", "TodayPanel.tsx", "<strong>{brief.greeting}.</strong> {brief.summary}", "<strong>{brief.greeting}.</strong>"),
  ("overdue time isn't shown", "TodayPanel.tsx", "{kind === 'due' ? <strong>{overdue(r)}</strong> : r.when}", "{r.when}"),
  ("forget skips the confirmation", "MemoryPanel.tsx", "<button className=\"linklike mem-danger\" onClick={() => setConfirmDel(m.id)}>Forget</button>", "<button className=\"linklike mem-danger\" onClick={() => void guard(() => deleteMemory(m.id))}>Forget</button>"),
  # ── phone access ──
  ("phone: the header button never opens the drawer", "App.tsx", "onClick={() => openPanel('phone')}", "onClick={() => void 0}"),
  ("phone: Turn on does nothing", "PhonePanel.tsx", "run(async () => { setStatus(await enablePhone()); setStatusAt(Date.now()); });", "run(async () => { void 0; });"),
  ("phone: Turn off leaves it listening", "PhonePanel.tsx", "      setStatus(await disablePhone());\n", "      setStatus(await getPhone());\n"),
  ("phone: the pairing code is never shown", "PhonePanel.tsx", "{pairing ? (", "{false ? ("),
  ("phone: the code stays on screen after it was used", "PhonePanel.tsx", "      setPaired(`“${newest.name}” is paired.`);\n      setPairing(null);\n", "      setPaired(`“${newest.name}” is paired.`);\n"),
  ("phone: no 'is paired' notice", "PhonePanel.tsx", "setPaired(`“${newest.name}” is paired.`);", "setPaired('');"),
  ("phone: a pairing is never noticed (no polling)", "PhonePanel.tsx", "const id = window.setInterval(() => void load(), 3_000);", "const id = 0;"),
  ("phone: a stale status wipes the fresh code", "PhonePanel.tsx", "(status.pairing_expires_in === 0 && statusAt >= pairing.madeAt)", "status.pairing_expires_in === 0"),
  ("phone: the new phone is named after the wrong device", "PhonePanel.tsx", "const newest = status.devices[status.devices.length - 1];", "const newest = status.devices[0];"),
  ("phone: a second pairing is mistaken for the first", "PhonePanel.tsx", "count: status?.devices.length ?? 0,", "count: 0,"),
  ("phone: 'last used' is always never", "PhonePanel.tsx", "last used {ago(d.last_seen)}", "last used never"),
  ("phone: Remove skips its confirmation", "PhonePanel.tsx", "onClick={() => setConfirmDel(d.id)}>Remove", "onClick={() => void run(() => removePhone(d.id))}>Remove"),
  ("phone: Keep still removes", "PhonePanel.tsx", "<button className=\"linklike\" onClick={() => setConfirmDel(null)}>Keep</button>", "<button className=\"linklike\" onClick={() => { setConfirmDel(null); void run(() => removePhone(d.id)); }}>Keep</button>"),
  ("phone: 'Yes, remove' never reaches the core", "PhonePanel.tsx", "setConfirmDel(null); void run(() => removePhone(d.id));", "setConfirmDel(null); void run(() => Promise.resolve());"),
  ("phone: Remove takes away the first phone, not the clicked one", "PhonePanel.tsx", "void run(() => removePhone(d.id)); }}>Yes, remove", "void run(() => removePhone(status.devices[0].id)); }}>Yes, remove"),
  ("phone: Esc doesn't close the drawer", "PhonePanel.tsx", "const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose();", "const onKey = (e: KeyboardEvent) => e.key === 'Escape' && void 0;"),
  ("phone: the address to type is never shown", "PhonePanel.tsx", "const addresses = status?.enabled && status.port ? status.addresses.map((a) => `${a}:${status.port}`) : [];", "const addresses: string[] = [];"),
  ("phone: the limits of a phone aren't explained", "PhonePanel.tsx", "only a narrow window: chat, reminders and your daily brief — not your memories, documents or actions.", "chat, reminders and your daily brief."),
  ("phone: an old code reappears when turned on again", "PhonePanel.tsx", "      setStatusAt(Date.now());\n      setPairing(null);\n      setPaired('');\n", "      setStatusAt(Date.now());\n"),
]

BAK.mkdir(exist_ok=True)
for f in files:
    shutil.copy(SRC / "src" / f, BAK / f)

def restore():
    for f in files:
        shutil.copy(BAK / f, SRC / "src" / f)

only = sys.argv[1:]  # optional substrings to select mutants
results = []
try:
    for name, f, a, b in M:
        if only and not any(o in name for o in only):
            continue
        restore()
        txt = (SRC / "src" / f).read_text()
        if txt.count(a) != 1:
            print(f"SKIP (pattern matches {txt.count(a)}×): {name}"); results.append((name, "SKIP")); continue
        (SRC / "src" / f).write_text(txt.replace(a, b))
        r = subprocess.run(["npx", "vite", "build", "--outDir", str(OUT), "--emptyOutDir"], cwd=SRC, capture_output=True, text=True)
        if r.returncode != 0:
            print(f"BUILD FAILED: {name}\n{r.stderr[-400:]}"); results.append((name, "BUILD")); continue
        if subprocess.run(["pgrep", "-x", "Calculator"], capture_output=True).returncode == 0:
            print("Calculator is open before a run — stopping rather than touching it."); break
        env = dict(os.environ, DIST=str(OUT))
        r = subprocess.run([str(SRC / "e2e/run.sh")], capture_output=True, text=True, env=env, timeout=600)
        fails = [l[5:] for l in r.stdout.splitlines() if l.startswith("FAIL ")]
        status = "KILLED " if (fails or r.returncode != 0) else "SURVIVED"
        print(f"{status} {name}" + (f"\n         ↳ {fails[0][:120]}" + (f" (+{len(fails)-1} more)" if len(fails) > 1 else "") if fails else (f"\n         ↳ exit {r.returncode}: {r.stdout.strip().splitlines()[-1][:100] if r.stdout.strip() else 'no output'}" if r.returncode else "")), flush=True)
        results.append((name, status.strip()))
finally:
    restore()
print("\nsources restored:", all((BAK / f).read_text() == (SRC / "src" / f).read_text() for f in files))
print(f"{sum(1 for _, s in results if s == 'KILLED')}/{len(results)} killed; survivors: {[n for n, s in results if s == 'SURVIVED']}")
