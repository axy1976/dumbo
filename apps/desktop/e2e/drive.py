import datetime, http.client, json, os, sqlite3, ssl, subprocess, sys, time, urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright

BASE, UP, TOKEN = os.environ["BASE"], os.environ["UP"], os.environ["DUMBO_API_TOKEN"]
SHOTS = Path(os.environ.get("E2E_SHOTS") or Path(__file__).parent / "shots")
SHOTS.mkdir(parents=True, exist_ok=True)
BROWSER = os.environ.get("E2E_BROWSER")  # optional: path to a Chromium; default is Playwright's own
results = []
CALC_BEFORE = None  # was the user's own Calculator open when we started? (then we never touch it)


def _quit_calc_if_ours():
    if CALC_BEFORE is False and subprocess.run(["pgrep", "-x", "Calculator"], capture_output=True).returncode == 0:
        subprocess.run(["osascript", "-e", 'tell application "Calculator" to quit'], capture_output=True)


def _crash(t, v, tb):
    # A wait that times out or an unexpected error is a failure too, not a pass.
    last = results[-1][0] if results else "start"
    msg = (str(v).strip().splitlines() or [""])[0][:180]
    print(f"FAIL crashed after “{last}” — {t.__name__}: {msg}", flush=True)
    _quit_calc_if_ours()
    os._exit(1)


sys.excepthook = _crash


def check(name, ok, detail=""):
    results.append((name, bool(ok)))
    print(("PASS " if ok else "FAIL ") + name + ((" — " + str(detail)) if (detail and not ok) else ""), flush=True)


def sidecar(method, path, body=None):
    req = urllib.request.Request(UP + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read() or b"null")


def calc_running():
    return subprocess.run(["pgrep", "-x", "Calculator"], capture_output=True).returncode == 0


CALC_BEFORE = calc_running()


OBSERVER = """
window.__s = [];
const q = (s) => document.querySelector(s);
new MutationObserver(() => {
  const b = document.querySelectorAll('.msg--assistant .msg__body');
  const last = b[b.length - 1];
  window.__s.push({t: performance.now(), len: last ? last.innerText.length : 0, n: b.length,
                   thinking: !!q('.thinking'), stop: !!q('.send--stop')});
}).observe(document.body, {subtree: true, childList: true, characterData: true, attributes: true});
"""

# A clean slate: new conversation, no memories (this runs against a throwaway sandbox only).
sidecar("POST", "/api/sessions/new")
for m in sidecar("GET", "/api/memories?limit=200"):
    sidecar("DELETE", f"/api/memories/{m['id']}")

with sync_playwright() as p:
    browser = p.chromium.launch(**({"executable_path": BROWSER} if BROWSER else {}), headless=True)
    ctx = browser.new_context(viewport={"width": 1100, "height": 820}, device_scale_factor=1)
    ctx.add_init_script(path=str(Path(__file__).parent / "init.js"))
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)
    page.goto(BASE)
    page.wait_for_selector(".status--ready", timeout=30000)
    check("connects and shows Online", "Online" in page.inner_text(".status"))
    check("fresh sandbox: empty conversation shows the hero", page.locator(".hero").count() == 1 and page.locator(".msg").count() == 0)
    page.screenshot(path=str(SHOTS / "01-hero.png"))
    page.evaluate(OBSERVER)

    def assistant_count():
        return page.locator(".msg--assistant .msg__body").count()

    def send(text):
        before_users = page.locator(".msg--user").count()
        page.fill(".composer textarea", text)
        page.keyboard.press("Enter")
        page.wait_for_function("n => document.querySelectorAll('.msg--user').length > n", arg=before_users, timeout=5000)

    def wait_idle(timeout=120000):
        page.wait_for_selector(".send:not(.send--stop)", timeout=timeout)

    # ── A. streaming ────────────────────────────────────────────
    page.evaluate("window.__s = []")
    n0 = assistant_count()
    send("Say hello in one short sentence.")
    check("composer clears and the send button turns into Stop while the reply is written",
          page.locator(".composer textarea").input_value() == "")
    wait_idle()
    s = page.evaluate("window.__s")
    with_bubble = [x for x in s if x["n"] == n0 + 1]
    lens = [x["len"] for x in with_bubble]
    check("a reply bubble appears", assistant_count() == n0 + 1, f"count={assistant_count()}")
    check("thinking dots shown before the first token", any(x["thinking"] and x["n"] == n0 for x in s))
    check("dots are gone as soon as the bubble exists", not any(x["thinking"] for x in with_bubble))
    check("Stop button was shown during the reply", any(x["stop"] for x in s))
    check("text grew incrementally (>=3 distinct lengths, never shrinking)",
          len(set(lens)) >= 3 and all(a <= b for a, b in zip(lens, lens[1:])), f"lens sample={lens[:12]}")
    shown = page.locator(".msg--assistant .msg__body").last.inner_text().strip()
    hist = sidecar("GET", "/api/history?limit=100")["messages"]
    check("final bubble text equals what the core saved", hist and hist[-1]["role"] == "assistant" and hist[-1]["content"].strip() == shown,
          f"shown={shown!r} saved={hist[-1] if hist else None}")
    page.screenshot(path=str(SHOTS / "02-chat.png"))

    # ── B. stop mid-reply ───────────────────────────────────────
    n1 = assistant_count()
    send("Write a very long, detailed story about a dragon who learns to bake bread. At least 700 words.")
    page.wait_for_function("n => { const b=document.querySelectorAll('.msg--assistant .msg__body'); return b.length>n && b[b.length-1].innerText.length>25 }",
                           arg=n1, timeout=60000)
    page.click(".send--stop")
    wait_idle(10000)
    check("Stop returns the composer to Send", page.locator(".send--stop").count() == 0)
    L = page.locator(".msg--assistant .msg__body").last.inner_text()
    check("the partial reply stays on screen", len(L.strip()) > 20, f"len={len(L)}")
    check("it is marked as stopped", "Stopped" in page.locator(".msg__meta").last.inner_text())
    time.sleep(1.5)
    L2 = page.locator(".msg--assistant .msg__body").last.inner_text()
    check("no more text arrives after Stop", L2 == L, f"{len(L)} -> {len(L2)}")
    time.sleep(5)  # long enough for a core that ignored the cancel to finish the whole story
    hist = sidecar("GET", "/api/history?limit=100")["messages"]
    saved = hist[-1]["content"] if hist and hist[-1]["role"] == "assistant" else ""
    check("the core kept the partial reply in the conversation", saved.strip() != "" and saved.strip().startswith(L.strip()[:15]),
          f"saved={saved[:60]!r}")
    check("…and really stopped generating (the saved reply is just what had arrived)", len(saved) <= len(L) + 250,
          f"shown {len(L)} chars, saved {len(saved)}")
    page.screenshot(path=str(SHOTS / "03-stopped.png"))
    send("Reply with only the word: ok")
    wait_idle()
    check("a new message works right after Stop", "ok" in page.locator(".msg--assistant .msg__body").last.inner_text().lower())

    # ── C. new chat + history restore ───────────────────────────
    page.click('button[aria-label="New chat"]')
    page.wait_for_selector(".hero", timeout=10000)
    check("New chat clears the screen", page.locator(".msg").count() == 0)
    check("…and starts a new session in the core", sidecar("GET", "/api/history?limit=100")["messages"] == [])
    send("Remember this marker phrase: purple walrus.")
    wait_idle()
    page.reload()
    page.wait_for_selector(".status--ready", timeout=30000)
    page.wait_for_selector(".msg--user", timeout=10000)
    texts = page.locator(".msg--user .msg__body").all_inner_texts()
    check("after a restart the conversation is restored", any("purple walrus" in t for t in texts), f"{texts}")
    check("restored reply is there too", page.locator(".msg--assistant .msg__body").count() >= 1)
    page.evaluate(OBSERVER)

    # ── D. memory panel ─────────────────────────────────────────
    page.click('button[aria-label="Memory"]')
    page.wait_for_selector('aside[aria-label="Memory"].drawer--open')
    page.click("text=+ Add a memory")
    page.fill(".mem-add textarea", "I am allergic to peanuts and cashews.")
    page.click("button:has-text('Remember')")
    page.wait_for_selector(".mem-item:has-text('allergic to peanuts')", timeout=15000)
    check("add a memory → it is listed", True)
    page.click("text=+ Add a memory")
    page.fill(".mem-add textarea", "My favourite colour is green.")
    page.click("button:has-text('Remember')")
    page.wait_for_selector(".mem-item:has-text('favourite colour')", timeout=15000)
    check("newest memory is listed first when not searching", "colour" in page.locator(".mem-item").first.inner_text())
    check("hand-written memory is pinned", page.locator(".mem-item--pinned:has-text('allergic')").count() == 1)
    page.fill('input[aria-label="Search memories"]', "which foods can't I eat?")
    page.wait_for_function("() => document.querySelector('.mem-item')?.innerText.includes('peanuts')", timeout=15000)
    check("search by meaning finds it first", "peanuts" in page.locator(".mem-item").first.inner_text())
    page.screenshot(path=str(SHOTS / "04-memory.png"))
    page.fill('input[aria-label="Search memories"]', "")
    page.wait_for_selector(".mem-item:has-text('allergic to peanuts')")
    item = page.locator(".mem-item:has-text('allergic to peanuts')")
    item.get_by_text("Edit", exact=True).click()
    page.fill(".mem-item textarea", "I am allergic to peanuts, cashews and shellfish.")
    page.click("button:has-text('Save')")
    page.wait_for_selector(".mem-item:has-text('shellfish')", timeout=10000)
    check("edit a memory → text updated", True)
    page.locator(".mem-item:has-text('shellfish')").get_by_text("Unpin", exact=True).click()
    page.wait_for_selector(".mem-item:has-text('shellfish'):not(.mem-item--pinned)", timeout=10000)
    check("unpin works", True)
    page.locator(".mem-item:has-text('shellfish')").get_by_text("Forget", exact=True).click()
    check("forget asks first", page.locator("text=Forget this?").count() == 1)
    page.locator(".mem-item:has-text('shellfish')").get_by_text("Yes, forget").click()
    page.wait_for_function("() => !document.body.innerText.includes('shellfish')", timeout=10000)
    check("forget removes it", True)
    mems = sidecar("GET", "/api/memories?limit=200")
    check("…and the core really deleted it", not any("shellfish" in m["content"] for m in mems))
    page.keyboard.press("Escape")
    page.wait_for_selector('aside[aria-label="Memory"]:not(.drawer--open)', state="attached")
    check("Esc closes the panel", page.locator('aside[aria-label="Memory"].drawer--open').count() == 0)

    # ── D2. documents ───────────────────────────────────────────
    DOCS = os.environ["E2E_DOCS"]
    page.click('button[aria-label="Documents"]')
    page.wait_for_selector('aside[aria-label="Documents"].drawer--open')
    page.wait_for_selector("text=No folders yet")
    check("documents panel opens and starts empty", page.locator("aside[aria-label='Documents'] .mem-item").count() == 0)
    page.fill('input[aria-label="Folder to read"]', "/")
    page.click("button:has-text('Add folder')")
    page.wait_for_selector(".act-error", timeout=15000)
    check("a too-broad folder is refused with the reason", "too broad" in page.locator("aside[aria-label='Documents'] .act-error").first.inner_text(),
          page.locator("aside[aria-label='Documents'] .act-error").first.inner_text())
    check("…and nothing was added", sidecar("GET", "/api/knowledge")["sources"] == [])
    page.fill('input[aria-label="Folder to read"]', DOCS)
    page.click("button:has-text('Add folder')")
    page.wait_for_selector(".mem-item:has-text('Notes')", timeout=30000)
    page.wait_for_selector(".kn-status:has-text('Last read')", timeout=60000)
    check("adding a folder lists it and reads it", "2 files" in page.locator(".mem-item:has-text('Notes')").inner_text(),
          page.locator(".mem-item:has-text('Notes')").inner_text())
    check("…the earlier error is cleared", page.locator("aside[aria-label='Documents'] > .drawer__body > .act-error").count() == 0)
    check("the last read is summarised in counts", "2 new" in page.locator(".kn-status").inner_text(), page.locator(".kn-status").inner_text())
    page.fill('input[aria-label="Search your documents"]', "when is the Hollyhock launch review?")
    page.wait_for_selector('[data-testid="doc-search-results"] .mem-item', timeout=15000)
    check("the document search finds the right passage first", "Room Calypso" in page.locator('[data-testid="doc-search-results"] .mem-item').first.inner_text(),
          page.locator('[data-testid="doc-search-results"] .mem-item').first.inner_text())
    page.fill('input[aria-label="Search your documents"]', "quantum pastry recipe for martian bakeries")
    page.wait_for_selector(".kn-none", timeout=15000)
    check("an unrelated question finds nothing and says so", page.locator('[data-testid="doc-search-results"]').count() == 0)
    page.screenshot(path=str(SHOTS / "03b-documents.png"))
    page.fill('input[aria-label="Search your documents"]', "")
    page.keyboard.press("Escape")
    page.wait_for_selector('aside[aria-label="Documents"]:not(.drawer--open)', state="attached")

    docs_before = page.locator('[data-testid="doc-sources"]').count()
    send("When is the Hollyhock Project launch review?")
    wait_idle()
    page.wait_for_selector('[data-testid="doc-sources"]', timeout=10000)
    chips = page.locator('[data-testid="doc-sources"]').last
    check("an answer that used documents shows what it looked at", docs_before == 0 and chips.locator(".src__chip").count() >= 1)
    check("…naming the real file", "hollyhock.md" in chips.inner_text(), chips.inner_text())
    check("…the chips sit under the reply, not elsewhere",
          page.locator(".msg--assistant").last.locator('[data-testid="doc-sources"]').count() == 1)
    chips.locator(".src__chip").first.click()
    check("opening a chip shows the quoted text to check", "Room Calypso" in chips.locator(".src__quote").inner_text(), chips.inner_text())
    check("…with a note that the answer may not have used it", "may not have used it" in chips.locator(".src__quote").inner_text())
    page.screenshot(path=str(SHOTS / "03c-doc-sources.png"))
    chips.locator(".src__chip").first.click()
    check("clicking the chip again closes it", chips.locator(".src__quote").count() == 0)
    send("Say hello in one short sentence.")
    wait_idle()
    check("small talk shows no document chips", not page.locator(".msg--assistant").last.locator('[data-testid="doc-sources"]').count())

    page.click('button[aria-label="Documents"]')
    page.wait_for_selector('aside[aria-label="Documents"].drawer--open')
    page.locator(".mem-item:has-text('Notes')").get_by_text("Remove", exact=True).click()
    check("removing a folder asks first", page.locator("text=Stop using this folder?").count() == 1 and len(sidecar("GET", "/api/knowledge")["sources"]) == 1)
    page.locator(".mem-item:has-text('Notes')").get_by_text("Yes, stop").click()
    page.wait_for_selector("text=No folders yet", timeout=15000)
    check("…and then the core forgets the folder", sidecar("GET", "/api/knowledge")["sources"] == [] and sidecar("GET", "/api/knowledge")["stats"]["chunks"] == 0)
    check("…but the user's files are untouched", (Path(DOCS) / "hollyhock.md").is_file() and (Path(DOCS) / "garden.md").is_file())
    page.keyboard.press("Escape")
    page.wait_for_selector('aside[aria-label="Documents"]:not(.drawer--open)', state="attached")
    n_chip_before = page.locator('[data-testid="doc-sources"]').count()
    send("When is the Hollyhock Project launch review?")
    wait_idle()
    check("after removing the folder, answers stop looking at it", page.locator('[data-testid="doc-sources"]').count() == n_chip_before)
    page.evaluate(OBSERVER)

    # ── D3. reminders: chat offer → Today drawer → a reminder comes due ─────────────
    def due_in_the_past(text_like, minutes=25):
        """Test-only: reminders can't be created in the past, so move one back in the sandbox's own database."""
        db = sqlite3.connect(os.path.join(os.environ["E2E_DATA"], "reminders.db"), timeout=10)
        late = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
        db.execute("UPDATE reminders SET due_at = ?, notified_at = NULL WHERE text LIKE ? AND status = 'pending'", (late, f"%{text_like}%"))
        db.commit()
        db.close()

    def reminder_of(text, state=None):
        rows = sidecar("GET", "/api/reminders" + (f"?state={state}" if state else ""))["reminders"]
        return next((r for r in rows if r["text"] == text), None)

    def minutes_ahead(r):
        due = datetime.datetime.fromisoformat(r["due_at"].replace("Z", "+00:00"))
        return (due - datetime.datetime.now(datetime.timezone.utc)).total_seconds() / 60

    offers0 = page.locator('[data-testid="reminder-offer"]').count()
    send("Remind me to call Mum tomorrow at 9am")
    wait_idle()
    page.wait_for_selector('[data-testid="reminder-offer"]', timeout=10000)
    reply = page.locator(".msg--assistant").last
    check("a reminder request in the chat gets an offer showing exactly what would be saved",
          offers0 == 0 and "call Mum" in reply.locator('[data-testid="reminder-offer"]').inner_text()
          and "Tomorrow, 9:00 AM" in reply.locator('[data-testid="reminder-offer"]').inner_text(), reply.inner_text())
    check("…the reply is code-written, not a promise", reply.locator(".msg__body").inner_text().startswith("I can set that reminder"), reply.inner_text())
    check("…and nothing is saved before the tap", sidecar("GET", "/api/reminders")["reminders"] == [])
    page.wait_for_timeout(700)
    in_view = page.evaluate("""() => {
        const o = document.querySelector('[data-testid="reminder-offer"]').getBoundingClientRect();
        const c = document.querySelector('textarea').getBoundingClientRect();
        return o.bottom <= c.top + 1;
    }""")
    check("…and the card scrolls into view by itself, above the message box", in_view)
    page.screenshot(path=str(SHOTS / "12-reminder-offer.png"))
    reply.locator("button:has-text('Set reminder')").click()
    page.wait_for_selector("text=Reminder set ✓", timeout=10000)
    saved = sidecar("GET", "/api/reminders")["reminders"]
    check("tapping saves it", len(saved) == 1 and saved[0]["text"] == "call Mum" and saved[0]["state"] == "upcoming", saved)

    send("Remind me to call Mum")
    wait_idle()
    check("a request with no time is answered with what is missing, and offers nothing",
          "I need a time" in page.locator(".msg--assistant").last.inner_text() and page.locator('[data-testid="reminder-offer"]').count() == 1)
    send("Remind me what I told you about my sister")
    wait_idle()
    check("recall questions still go to the model (no offer)", page.locator('[data-testid="reminder-offer"]').count() == 1
          and "I can set that reminder" not in page.locator(".msg--assistant").last.inner_text())

    page.click('button[aria-label^="Today"]')
    page.wait_for_selector('aside[aria-label="Today"].drawer--open')
    page.wait_for_selector('[data-testid="brief-summary"]', timeout=10000)
    check("the Today drawer opens with a plain-sentence summary: nothing due yet",
          "nothing is due" in page.locator('[data-testid="brief-summary"]').inner_text().lower(), page.locator('[data-testid="brief-summary"]').inner_text())
    check("…and lists the reminder under today/coming up", page.locator('[data-testid="reminder-later"]:has-text("call Mum")').count() == 1)
    page.fill('input[aria-label="New reminder"]', "stretch every day at 7am")
    page.wait_for_selector(".td-preview strong", timeout=10000)
    check("typing a sentence previews what would be saved",
          "stretch" in page.locator(".td-preview").inner_text() and "every day" in page.locator(".td-preview").inner_text(), page.locator(".td-preview").inner_text())
    page.fill('input[aria-label="New reminder"]', "call Sam at 9")
    page.wait_for_function("() => document.querySelector('.td-preview')?.innerText.includes('morning or evening')", timeout=10000)
    check("an ambiguous time is refused with the reason, and Add stays disabled", page.locator(".td-add button[type=submit]").is_disabled())
    page.press('input[aria-label="New reminder"]', "Enter")
    page.wait_for_timeout(600)
    check("…and Return in the box doesn't try to save it either",
          page.locator(".act-error").count() == 0 and reminder_of("call Sam") is None)
    page.fill('input[aria-label="New reminder"]', "stretch every day at 7am")
    page.wait_for_function("() => document.querySelector('.td-preview strong')", timeout=10000)
    page.click(".td-add button[type=submit]")
    page.wait_for_selector('[data-testid="reminder-later"]:has-text("stretch")', timeout=10000)
    mine = [r for r in sidecar("GET", "/api/reminders")["reminders"] if r["text"] == "stretch"]
    check("Add saves a repeating reminder", len(mine) == 1 and mine[0]["repeat"] == "daily" and mine[0]["source"] == "user", mine)
    page.wait_for_timeout(500)
    page.screenshot(path=str(SHOTS / "13-today.png"))
    page.keyboard.press("Escape")
    page.wait_for_selector('aside[aria-label="Today"]:not(.drawer--open)', state="attached")

    # cycle 1: it comes due while the window is open → toast + badge → Snooze 10 min
    due_in_the_past("call Mum")
    page.wait_for_selector('[data-testid="reminder-toast"]', timeout=40000)
    check("a reminder that comes due pops up while the window is open", "call Mum" in page.locator('[data-testid="reminder-toast"]').inner_text())
    check("…and the header shows a badge", page.locator('[data-testid="due-badge"]').inner_text() == "1")
    page.screenshot(path=str(SHOTS / "14-reminder-toast.png"))
    page.locator('[data-testid="reminder-toast"] button:has-text("Snooze 10 min")').click()
    page.wait_for_function("() => !document.querySelector('[data-testid=\"reminder-toast\"]')", timeout=15000)
    snoozed = reminder_of("call Mum")
    check("Snooze 10 min moves it about 10 minutes ahead and the toast goes", snoozed["state"] == "upcoming" and 9 <= minutes_ahead(snoozed) <= 11, snoozed)
    page.wait_for_function("() => !document.querySelector('[data-testid=\"due-badge\"]')", timeout=15000)
    check("…and so does the badge", page.locator('[data-testid="due-badge"]').count() == 0)

    # cycle 2: due again → open Today (the toast gives way) → "1 hour" from the drawer
    due_in_the_past("call Mum")
    page.wait_for_selector('[data-testid="reminder-toast"]', timeout=40000)
    page.click('button[aria-label^="Today"]')
    page.wait_for_selector('aside[aria-label="Today"].drawer--open')
    page.wait_for_selector('[data-testid="reminder-due"]:has-text("call Mum")', timeout=10000)
    first_due = page.locator('[data-testid="reminder-due"]').first.inner_text()
    check("a due reminder is listed under Due now, saying how late it is", "25 min ago" in first_due, first_due)
    check("…and the summary says so", "due now" in page.locator('[data-testid="brief-summary"]').inner_text(), page.locator('[data-testid="brief-summary"]').inner_text())
    check("the toast gives way to the open drawer", page.locator('[data-testid="reminder-toast"]').count() == 0)
    page.wait_for_timeout(500)  # let the drawer finish sliding in
    page.screenshot(path=str(SHOTS / "15-today-due.png"))
    page.locator('[data-testid="reminder-due"]:has-text("call Mum")').get_by_text("1 hour", exact=True).click()
    page.wait_for_function("() => !document.querySelector('[data-testid=\"reminder-due\"]')", timeout=15000)
    later1 = reminder_of("call Mum")
    check("'1 hour' moves it an hour ahead and it leaves Due now", later1["state"] == "upcoming" and 59 <= minutes_ahead(later1) <= 61, later1)

    # cycle 3: with the drawer open it shows up in the list on its own (the drawer refreshes), and Done finishes it
    due_in_the_past("call Mum")
    page.wait_for_selector('[data-testid="reminder-due"]:has-text("call Mum")', timeout=40000)
    page.locator('[data-testid="reminder-due"]:has-text("call Mum")').get_by_text("Done", exact=True).click()
    page.wait_for_function("() => !document.querySelector('[data-testid=\"reminder-due\"]')", timeout=15000)
    check("Done finishes it for good", reminder_of("call Mum")["state"] == "done")

    page.locator('[data-testid="reminder-later"]:has-text("stretch")').get_by_text("Remove", exact=True).click()
    check("removing asks first", page.locator("text=Remove this reminder?").count() == 1 and reminder_of("stretch") is not None)
    page.locator('[data-testid="reminder-later"]:has-text("stretch")').get_by_text("Keep", exact=True).click()
    check("…and Keep leaves it alone", page.locator("text=Remove this reminder?").count() == 0 and reminder_of("stretch") is not None)
    page.locator('[data-testid="reminder-later"]:has-text("stretch")').get_by_text("Remove", exact=True).click()
    page.locator('[data-testid="reminder-later"]:has-text("stretch")').get_by_text("Yes, remove").click()
    page.wait_for_function("() => !document.body.innerText.includes('stretch')", timeout=10000)
    check("…then it is gone from the core", reminder_of("stretch") is None)
    page.keyboard.press("Escape")
    page.wait_for_selector('aside[aria-label="Today"]:not(.drawer--open)', state="attached")

    # cycle 4: two come due at once → the toast shows one at a time; × moves on to the next, Done finishes it
    sidecar("POST", "/api/reminders", {"text": "water the plants in 3 hours"})
    sidecar("POST", "/api/reminders", {"text": "feed the cat in 2 hours"})
    due_in_the_past("water the plants", minutes=40)
    due_in_the_past("feed the cat", minutes=20)
    page.wait_for_selector('[data-testid="reminder-toast"]:has-text("water the plants")', timeout=40000)
    check("with two due, the badge counts both", page.locator('[data-testid="due-badge"]').inner_text() == "2")
    page.locator('[data-testid="reminder-toast"] button[aria-label="Dismiss"]').click()
    page.wait_for_selector('[data-testid="reminder-toast"]:has-text("feed the cat")', timeout=10000)
    check("× hides that one for now (it is still due) and the next one shows",
          page.locator('[data-testid="due-badge"]').inner_text() == "2" and reminder_of("water the plants")["state"] == "due", reminder_of("water the plants"))
    page.locator('[data-testid="reminder-toast"] button:has-text("Done")').click()
    page.wait_for_function("() => !document.querySelector('[data-testid=\"reminder-toast\"]')", timeout=15000)
    check("Done on the toast finishes it, and the dismissed one doesn't come back",
          reminder_of("feed the cat", "done") is not None and page.locator('[data-testid="due-badge"]').inner_text() == "1")
    page.evaluate(OBSERVER)

    # ── D4. phone access: turn on → pairing code → a "phone" pairs over real TLS → use → remove ──────
    ALPHA = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"

    def pin_of(fp_hex):  # an independent re-implementation of dumbo.phone.pin_of / the phone app's pinOf
        n = int(fp_hex[:10], 16)
        return "".join(ALPHA[(n >> (35 - 5 * i)) & 31] for i in range(8))

    def phone_https(method, port, path, body=None, token=None):
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        conn = http.client.HTTPSConnection("127.0.0.1", port, context=ctx, timeout=30)
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        conn.request(method, path, json.dumps(body) if body is not None else None, headers)
        resp = conn.getresponse()
        raw = resp.read()
        conn.close()
        return resp.status, raw

    page.click('button[aria-label="Phone"]')
    page.wait_for_selector('aside[aria-label="Phone"].drawer--open')
    page.wait_for_selector('[data-testid="phone-on"]', timeout=10000)
    check("phone access is off until the person turns it on", sidecar("GET", "/api/phone")["enabled"] is False
          and page.locator('[data-testid="pairing-code"]').count() == 0 and page.locator('[data-testid="phone-off"]').count() == 0)
    check("…and the drawer says what a phone can and can't do", "narrow window" in page.locator('aside[aria-label="Phone"]').inner_text()
          and "not your memories" in page.locator('aside[aria-label="Phone"]').inner_text())
    page.wait_for_timeout(500)
    page.screenshot(path=str(SHOTS / "16-phone-off.png"))
    page.click('[data-testid="phone-on"]')
    page.wait_for_selector('[data-testid="phone-listening"]', timeout=20000)
    st = sidecar("GET", "/api/phone")
    check("Turn on starts the listener (TLS, with a certificate fingerprint)", st["enabled"] is True and st["port"] and len(st["fingerprint"]) == 64, {k: st[k] for k in ("enabled", "port")})
    check("…and nothing is paired yet", page.locator('[data-testid="no-phones"]').count() == 1)
    where = f"127.0.0.1:{st['port']}"  # the sandbox binds loopback; a Wi-Fi address here would be a lie
    check("the drawer shows the address the phone must type — the one it really listens on",
          st["addresses"] == ["127.0.0.1"] and where in page.locator('[data-testid="phone-listening"]').inner_text(),
          page.locator('[data-testid="phone-listening"]').inner_text())

    page.click('[data-testid="pair-new"]')
    page.wait_for_selector('[data-testid="pairing-code"]', timeout=10000)
    code = page.locator('[data-testid="pairing-code"]').inner_text().strip()
    import re as _re
    check("a pairing code is shown: 16 characters in four groups", _re.fullmatch(r"[0-9A-Z]{4}(-[0-9A-Z]{4}){3}", code) is not None, code)
    check("…whose second half is the certificate's pin", code.replace("-", "")[8:] == pin_of(st["fingerprint"]), code)
    check("…with a countdown, and the address to type", "another 2:" in page.locator(".ph-pair").inner_text() or "another 3:00" in page.locator(".ph-pair").inner_text(), page.locator(".ph-pair").inner_text()[:120])
    check("…and the pairing instructions repeat that address", where in page.locator(".ph-pair").inner_text(), page.locator(".ph-pair").inner_text()[:160])
    page.wait_for_timeout(300)
    page.screenshot(path=str(SHOTS / "17-phone-code.png"))

    bad_status, _ = phone_https("POST", st["port"], "/api/pair", {"code": "0" * 8, "name": "Intruder"})
    check("a wrong code pairs nothing", bad_status == 403 and sidecar("GET", "/api/phone")["devices"] == [])
    ok_status, raw = phone_https("POST", st["port"], "/api/pair", {"code": code.replace("-", "")[:8], "name": "E2E iPhone"})
    check("the right code (first half) pairs a phone over real TLS", ok_status == 201, raw[:80])
    token = json.loads(raw)["token"]
    page.wait_for_selector('[data-testid="phone-paired"]', timeout=15000)
    check("the drawer notices by itself, names the phone and retires the code",
          "E2E iPhone" in page.locator('[data-testid="phone-paired"]').inner_text() and page.locator('[data-testid="pairing-code"]').count() == 0)
    page.wait_for_selector('[data-testid="phone-device"]:has-text("E2E iPhone")', timeout=10000)
    check("…and lists it, not yet used", "last used never" in page.locator('[data-testid="phone-device"]').first.inner_text(), page.locator('[data-testid="phone-device"]').first.inner_text())
    check("the same code can't pair a second phone", phone_https("POST", st["port"], "/api/pair", {"code": code.replace("-", "")[:8], "name": "Copy"})[0] == 403)

    h_status, h_raw = phone_https("GET", st["port"], "/api/history", token=token)
    check("the phone's token works for the history", h_status == 200)
    check("…but not for memories or the phone settings", phone_https("GET", st["port"], "/api/memories", token=token)[0] == 404
          and phone_https("POST", st["port"], "/api/phone/pairing", token=token)[0] == 404)
    page.wait_for_function("() => document.querySelector('[data-testid=\"phone-device\"]')?.innerText.includes('last used just now')", timeout=15000)
    check("using it shows up as 'last used just now'", "last used just now" in page.locator('[data-testid="phone-device"]').first.inner_text())
    page.wait_for_timeout(300)
    page.screenshot(path=str(SHOTS / "18-phone-paired.png"))

    # A second phone, so Remove can be shown to take away the phone that was clicked and nobody else.
    page.click('[data-testid="pair-new"]')
    page.wait_for_selector('[data-testid="pairing-code"]', timeout=10000)
    code2 = page.locator('[data-testid="pairing-code"]').inner_text().strip()
    st2, raw2 = phone_https("POST", st["port"], "/api/pair", {"code": code2.replace("-", "")[:8], "name": "E2E Android"})
    check("a second phone pairs while the first is already paired", st2 == 201, raw2[:80])
    token2 = json.loads(raw2)["token"]
    page.wait_for_selector('[data-testid="phone-paired"]:has-text("E2E Android")', timeout=15000)
    page.wait_for_selector('[data-testid="phone-device"]:has-text("E2E Android")', timeout=10000)
    check("…the drawer names the new one, lists both and retires the code",
          page.locator('[data-testid="phone-device"]').count() == 2 and page.locator('[data-testid="pairing-code"]').count() == 0)
    page.locator('[data-testid="phone-device"]:has-text("E2E Android")').get_by_text("Remove", exact=True).click()
    page.locator('[data-testid="phone-device"]:has-text("E2E Android")').get_by_text("Yes, remove").click()
    page.wait_for_selector('[data-testid="phone-device"]:has-text("E2E Android")', state="detached", timeout=10000)
    check("removing the second phone takes away that one only",
          phone_https("GET", st["port"], "/api/history", token=token2)[0] == 401
          and phone_https("GET", st["port"], "/api/history", token=token)[0] == 200
          and [d["name"] for d in sidecar("GET", "/api/phone")["devices"]] == ["E2E iPhone"])

    page.locator('[data-testid="phone-device"]').get_by_text("Remove", exact=True).click()
    check("removing asks first, and says it stops working at once", "stops working at once" in page.locator('[data-testid="phone-device"]').inner_text()
          and len(sidecar("GET", "/api/phone")["devices"]) == 1)
    page.locator('[data-testid="phone-device"]').get_by_text("Keep", exact=True).click()
    check("Keep leaves it alone", page.locator("text=stops working at once").count() == 0 and len(sidecar("GET", "/api/phone")["devices"]) == 1)
    page.locator('[data-testid="phone-device"]').get_by_text("Remove", exact=True).click()
    page.locator('[data-testid="phone-device"]').get_by_text("Yes, remove").click()
    page.wait_for_selector('[data-testid="no-phones"]', timeout=10000)
    check("Yes, remove forgets it in the core", sidecar("GET", "/api/phone")["devices"] == [])
    check("…and the phone is refused at once", phone_https("GET", st["port"], "/api/history", token=token)[0] == 401)

    page.keyboard.press("Escape")
    page.wait_for_selector('aside[aria-label="Phone"]:not(.drawer--open)', state="attached")
    page.click('button[aria-label="Phone"]')
    page.wait_for_selector('aside[aria-label="Phone"].drawer--open')
    page.wait_for_selector('[data-testid="phone-off"]', timeout=10000)
    page.click('[data-testid="phone-off"]')
    page.wait_for_selector('[data-testid="phone-on"]', timeout=15000)
    check("Turn off stops the listener", sidecar("GET", "/api/phone")["enabled"] is False)
    try:
        phone_https("GET", st["port"], "/api/health")
        refused = False
    except OSError:
        refused = True
    check("…nothing answers on the phone port any more", refused)
    page.keyboard.press("Escape")
    page.wait_for_selector('aside[aria-label="Phone"]:not(.drawer--open)', state="attached")
    page.evaluate(OBSERVER)

    # ── E. actions panel ────────────────────────────────────────
    was_running = calc_running()
    check("precondition: Calculator is not already running", not CALC_BEFORE)
    if CALC_BEFORE:  # never touch an app the user has open
        print("Calculator is already running — skipping the launch tests so it is left alone.")
        sys.exit(2)

    def open_actions():
        page.click('button[aria-label^="Actions"]')
        page.wait_for_selector('aside[aria-label="Actions"].drawer--open')

    def run_goal(goal, dry=False):
        page.fill('input[aria-label="What should Dumbo do?"]', goal)
        page.click("button:has-text('Preview')" if dry else "button:has-text('Do it')")

    open_actions()
    run_goal("How much battery is left?")
    page.wait_for_selector(".act-run .act-chip--done", timeout=90000)
    check("a safe action runs at once and is shown with its step", "battery" in page.locator(".act-run").first.inner_text().lower(),
          page.locator(".act-run").first.inner_text())
    page.screenshot(path=str(SHOTS / "05-actions-done.png"))

    run_goal("Open the Calculator app")
    page.wait_for_selector(".act-approve", timeout=90000)
    check("an app launch waits for approval", page.locator(".act-approve").count() == 1)
    check("…and the approval text names the app", "calculator" in page.locator(".act-approve__what").inner_text().lower(),
          page.locator(".act-approve__what").inner_text())
    check("…nothing has run yet", not calc_running())
    check("the waiting action is described once, by the approval box", page.locator(".act-run--awaiting_approval").inner_text().count("Open the app") == 1,
          page.locator(".act-run--awaiting_approval").inner_text())
    page.screenshot(path=str(SHOTS / "06-actions-approval.png"))
    page.click("button:has-text('Allow once')")
    page.wait_for_selector(".act-run--done .act-step--ok", timeout=60000)
    time.sleep(1.0)
    check("Allow once → it ran", calc_running())
    check("approval box is gone afterwards", page.locator(".act-approve").count() == 0)
    subprocess.run(["osascript", "-e", 'tell application "Calculator" to quit'], capture_output=True)

    run_goal("Open the Calculator app")
    page.wait_for_selector(".act-approve", timeout=90000)
    page.click("button:has-text('Don’t allow')")
    page.wait_for_function("() => document.body.innerText.includes('I didn’t do that') || document.body.innerText.includes(\"I didn't do that\")", timeout=30000)
    time.sleep(0.8)
    check("Don’t allow → it did not run", not calc_running())

    # badge when the panel is closed
    run_goal("Open the Calculator app")
    page.wait_for_selector(".act-approve", timeout=90000)
    page.keyboard.press("Escape")
    page.wait_for_selector('aside[aria-label="Actions"]:not(.drawer--open)', state="attached")
    check("badge counts a task waiting for OK", page.locator('button[aria-label^="Actions"] .icon-btn__badge').inner_text() == "1")
    page.screenshot(path=str(SHOTS / "07-badge.png"))
    open_actions()
    check("the waiting approval is still there on re-open", page.locator(".act-approve").count() == 1)
    page.click("button:has-text('Cancel task')")
    page.wait_for_function("() => !document.querySelector('.act-approve')", timeout=15000)
    page.wait_for_function("""() => !document.querySelector('button[aria-label^="Actions"] .icon-btn__badge')""", timeout=15000)
    check("cancelling clears the badge and nothing ran", not calc_running())

    run_goal("Open the Calculator app", dry=True)
    page.wait_for_selector(".act-chip:has-text('preview')", timeout=90000)
    time.sleep(0.6)
    check("Preview never runs anything", not calc_running())
    page.locator(".act-tools summary").click()
    page.wait_for_selector(".act-tools li")
    check("tool list is shown with risk labels", "device.battery" in page.locator(".act-tools").inner_text() and "Safe" in page.locator(".act-tools").inner_text())
    page.screenshot(path=str(SHOTS / "08-actions-tools.png"))
    run_goal("Remind me to check the oven in 2 hours")
    page.wait_for_selector(".act-approve", timeout=90000)
    check("a reminder asked for in Actions waits for approval, worded by code",
          "Remind you: “check the oven”" in page.locator(".act-approve__what").inner_text(), page.locator(".act-approve__what").inner_text())
    check("…nothing is saved yet", not [r for r in sidecar("GET", "/api/reminders")["reminders"] if r["text"] == "check the oven"])
    page.click("button:has-text('Allow once')")
    page.wait_for_selector(".act-run--done:has-text('Reminder set')", timeout=60000)
    ra = [r for r in sidecar("GET", "/api/reminders")["reminders"] if r["text"] == "check the oven"]
    check("Allow once → the reminder exists and is marked as made by an action", len(ra) == 1 and ra[0]["source"] == "action", ra)

    audit = sidecar("GET", "/api/audit?limit=200")
    check("the audit chain verifies after all of this", audit["verify"].get("ok") is True, audit["verify"])

    # ── F. look, in the dark theme too ──────────────────────────
    page.evaluate("document.documentElement.dataset.theme = 'ink'")
    page.screenshot(path=str(SHOTS / "09-actions-dark.png"))
    page.keyboard.press("Escape")
    page.click('button[aria-label="Memory"]')
    page.wait_for_selector('aside[aria-label="Memory"].drawer--open')
    page.wait_for_timeout(500)
    page.screenshot(path=str(SHOTS / "10-memory-dark.png"))
    page.keyboard.press("Escape")
    page.click('button[aria-label="Documents"]')
    page.wait_for_selector('aside[aria-label="Documents"].drawer--open')
    page.wait_for_timeout(500)
    page.screenshot(path=str(SHOTS / "10b-documents-dark.png"))
    page.keyboard.press("Escape")
    page.wait_for_timeout(500)
    page.screenshot(path=str(SHOTS / "11-chat-dark.png"))

    bad = [e for e in errors if "favicon" not in e]
    check("no console errors or uncaught exceptions", not bad, bad[:5])
    browser.close()

_quit_calc_if_ours()
fails = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(fails)}/{len(results)} passed")
sys.exit(1 if fails else 0)
