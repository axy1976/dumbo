"""The release scripts and configs that nothing here may run for real (no Apple identity, no network).

``sign_and_notarize.sh`` is exercised with stand-ins for ``codesign``/``xcrun``/``ditto``/… placed first on
PATH, so what is checked is the *orchestration* — order, flags, what is refused — never a signature.
The cross-file tests catch the drift that would only show on release day: the Rust shell, the Tauri
resource map and the PyInstaller spec must agree on where the sidecar lives and what it is called.
"""

from __future__ import annotations

import json
import os
import plistlib
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

CORE = Path(__file__).resolve().parents[1]
PACKAGING = CORE / "packaging"
REPO = CORE.parents[1]
SCRIPT = PACKAGING / "sign_and_notarize.sh"
TAURI = REPO / "apps" / "desktop" / "src-tauri"

needs_macos = pytest.mark.skipif(sys.platform != "darwin", reason="needs real Mach-O files and macOS tools")


# ---- stand-in tools -------------------------------------------------------------------------------------------------
@pytest.fixture
def shims(tmp_path):
    """A directory of fake release tools that only write down how they were called."""
    log = tmp_path / "calls.log"
    bin_dir = tmp_path / "shims"
    bin_dir.mkdir()
    for tool in ("codesign", "xcrun", "ditto", "spctl", "hdiutil"):
        path = bin_dir / tool
        path.write_text(f'#!/bin/bash\nprintf "%s" "$(basename "$0")" >> "{log}"; printf " %q" "$@" >> "{log}"; echo >> "{log}"\n')
        path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return bin_dir, log


@pytest.fixture
def fake_app(tmp_path):
    """A Dumbo.app with a sidecar made of copies of real Mach-O files at different depths, plus non-code files."""
    app = tmp_path / "Dumbo.app"
    sidecar = app / "Contents" / "Resources" / "sidecar"
    (app / "Contents" / "MacOS").mkdir(parents=True)
    (app / "Contents" / "MacOS" / "dumbo-desktop").write_bytes(b"x")
    (sidecar / "_internal" / "lib" / "deep").mkdir(parents=True)
    macho = Path("/bin/echo")
    shutil.copy(macho, sidecar / "dumbo-sidecar")
    shutil.copy(macho, sidecar / "_internal" / "libtop.dylib")
    shutil.copy(macho, sidecar / "_internal" / "lib" / "deep" / "deeper.so")
    (sidecar / "_internal" / "notes.txt").write_text("not code")
    (sidecar / "_internal" / "weights.safetensors").write_bytes(b"\x00" * 64)
    return app


def run_script(shims_dir, *args, env_extra=None):
    env = {"PATH": f"{shims_dir}:/usr/bin:/bin:/usr/sbin", "HOME": str(shims_dir), "LC_ALL": "C"}
    env.update(env_extra or {})
    return subprocess.run(["/bin/bash", str(SCRIPT), *args], capture_output=True, text=True, env=env, timeout=60)


def calls(log: Path) -> list[str]:
    return log.read_text().splitlines() if log.exists() else []


# ---- the signing script ---------------------------------------------------------------------------------------------
@needs_macos
def test_dry_run_prints_the_plan_and_runs_nothing(shims, fake_app):
    bin_dir, log = shims
    done = run_script(bin_dir, "--app", str(fake_app), "--dmg", "x.dmg", "--dry-run")
    assert done.returncode == 0, done.stderr
    assert calls(log) == [], "a dry run must not call a single release tool"
    planned = [line for line in done.stdout.splitlines() if line.startswith("+ codesign")]
    assert planned and "dry run: nothing was signed" in done.stdout


@needs_macos
def test_libraries_are_signed_before_the_sidecar_and_the_sidecar_before_the_app(shims, fake_app):
    bin_dir, log = shims
    done = run_script(bin_dir, "--app", str(fake_app), "--skip-notarize",
                      env_extra={"DUMBO_SIGN_IDENTITY": "Test Identity"})
    assert done.returncode == 0, done.stderr
    signed = [c for c in calls(log) if c.startswith("codesign") and "--sign" in c]
    targets = [c.split()[-1].replace("\\", "") for c in signed]
    names = [Path(t).name for t in targets]
    assert names == ["deeper.so", "libtop.dylib", "dumbo-sidecar", "Dumbo.app"], names     # deepest first, app last
    assert not any("notes.txt" in c or "safetensors" in c for c in signed), "only Mach-O files are signed"
    for command in signed:
        assert "--options runtime" in command and "--timestamp" in command and "--force" in command
        assert "--deep" not in command
    by_name = dict(zip(names, signed))
    assert "entitlements.sidecar.plist" in by_name["dumbo-sidecar"]
    assert "entitlements.app.plist" in by_name["Dumbo.app"]
    assert "--entitlements" not in by_name["libtop.dylib"]
    assert any(c.startswith("codesign --verify") for c in calls(log))


@needs_macos
def test_a_full_run_notarizes_then_staples_then_checks_gatekeeper(shims, fake_app, tmp_path):
    bin_dir, log = shims
    dmg = tmp_path / "Dumbo.dmg"
    done = run_script(bin_dir, "--app", str(fake_app), "--dmg", str(dmg),
                      env_extra={"DUMBO_SIGN_IDENTITY": "Test Identity", "DUMBO_NOTARY_PROFILE": "profile"})
    assert done.returncode == 0, done.stderr
    kinds = []
    for line in calls(log):
        if line.startswith("xcrun"):
            kinds.append(" ".join(line.split()[1:3]))
        elif not line.startswith("codesign"):
            kinds.append(line.split()[0])
        elif "--verify" in line:
            kinds.append("verify")
    assert kinds == ["verify", "ditto", "notarytool submit", "stapler staple", "stapler validate", "spctl",
                     "hdiutil", "notarytool submit", "stapler staple", "stapler validate"], kinds
    submit = [c for c in calls(log) if "notarytool" in c]
    assert all("--wait" in c and "--keychain-profile" in c for c in submit)


@needs_macos
def test_the_app_specific_password_never_reaches_the_log(shims, fake_app):
    bin_dir, log = shims
    secret = "abcd-efgh-ijkl-mnop"
    done = run_script(bin_dir, "--app", str(fake_app), "--dry-run",
                      env_extra={"APPLE_ID": "me@example.com", "APPLE_TEAM_ID": "TEAM123", "APPLE_APP_PASSWORD": secret})
    assert done.returncode == 0
    assert secret not in done.stdout + done.stderr
    real = run_script(bin_dir, "--app", str(fake_app),
                      env_extra={"DUMBO_SIGN_IDENTITY": "x", "APPLE_ID": "me@example.com", "APPLE_TEAM_ID": "TEAM123",
                                 "APPLE_APP_PASSWORD": secret})
    assert real.returncode == 0, real.stderr
    assert secret not in real.stdout + real.stderr, "the script echoes every command: the password must be masked"
    assert any(secret in c for c in calls(log)), "…but the tool itself must still receive it"
    assert all("--wait" in c for c in calls(log) if "notarytool" in c)


@needs_macos
@pytest.mark.parametrize("env", [
    {},
    {"DUMBO_NOTARY_PROFILE": "p"},                                                                # everything but the identity
    {"DUMBO_SIGN_IDENTITY": "x"},                                                                 # no notary credentials at all
    {"DUMBO_SIGN_IDENTITY": "x", "APPLE_ID": "a@b.c"},                                            # no team
    {"DUMBO_SIGN_IDENTITY": "x", "APPLE_ID": "a@b.c", "APPLE_TEAM_ID": "T"},                      # no password
], ids=["nothing", "no identity", "no notary credentials", "no team", "no password"])
def test_missing_credentials_stop_it_before_anything_is_touched(shims, fake_app, env):
    bin_dir, log = shims
    done = run_script(bin_dir, "--app", str(fake_app), env_extra=env)
    assert done.returncode != 0
    assert calls(log) == []


@needs_macos
def test_it_refuses_an_app_without_the_bundled_sidecar(shims, tmp_path):
    (tmp_path / "Bare.app" / "Contents" / "MacOS").mkdir(parents=True)
    bin_dir, log = shims
    done = run_script(bin_dir, "--app", str(tmp_path / "Bare.app"), "--dry-run")
    assert done.returncode == 1 and "no bundled sidecar" in done.stderr
    assert calls(log) == []


def test_the_script_is_valid_bash_and_executable():
    assert os.access(SCRIPT, os.X_OK)
    assert subprocess.run(["/bin/bash", "-n", str(SCRIPT)], capture_output=True).returncode == 0
    for script in ("build_sidecar.sh", "embed_sidecar.sh"):
        assert subprocess.run(["/bin/bash", "-n", str(PACKAGING / script)], capture_output=True).returncode == 0


@pytest.mark.parametrize("name,key", [("entitlements.app.plist", "com.apple.security.device.audio-input"),
                                      ("entitlements.sidecar.plist", "com.apple.security.cs.allow-unsigned-executable-memory")])
def test_entitlements_are_well_formed_property_lists(name, key):
    with open(PACKAGING / name, "rb") as handle:
        data = plistlib.load(handle)
    assert data.get(key) is True
    assert all(isinstance(v, bool) for v in data.values())


# ---- the places that must agree -------------------------------------------------------------------------------------
def test_tauri_is_not_asked_to_copy_the_sidecar():
    """``bundle.resources`` follows symbolic links: it turned the 860 MB sidecar into 1,282 MB (every linked library
    twice). ``embed_sidecar.sh`` puts it in instead; and a config that names the folder would also make
    ``cargo test`` / ``tauri dev`` fail on a checkout that has never frozen anything."""
    assert "resources" not in json.loads((TAURI / "tauri.conf.json").read_text())["bundle"]


def test_the_rust_shell_looks_where_tauri_puts_the_sidecar():
    rust = (TAURI / "src" / "commands.rs").read_text()
    body = re.search(r"fn bundled_sidecar\b.*?\n\}", rust, re.S)
    assert body and 'join("Resources/sidecar/dumbo-sidecar")' in body.group(0)      # the function itself, not a comment
    spec = (PACKAGING / "dumbo_sidecar.spec").read_text()
    assert 'name="dumbo-sidecar"' in spec                       # the executable and the folder are both called this
    assert "dumbo-sidecar" in (PACKAGING / "build_sidecar.sh").read_text()
    assert 'DEST="$APP/Contents/Resources/sidecar"' in (PACKAGING / "embed_sidecar.sh").read_text()


def test_the_sidecar_is_never_bundled_as_an_external_binary_by_accident():
    """``externalBin`` would flatten the folder to one file and lose ``_internal/`` — the whole reason for onedir."""
    assert "externalBin" not in (TAURI / "tauri.conf.json").read_text()


# ---- the CI workflow (never run on GitHub; these checks are all it has had) -------------------------------------------
WORKFLOW = REPO / ".github" / "workflows" / "release.yml"


@pytest.fixture(scope="module")
def workflow():
    yaml = pytest.importorskip("yaml")
    return yaml.safe_load(WORKFLOW.read_text())


def test_the_workflow_is_well_formed(workflow):
    triggers = workflow.get("on") or workflow.get(True)                 # YAML 1.1 reads a bare `on` as the boolean True
    assert "workflow_dispatch" in triggers and triggers["push"]["tags"] == ["v*"]
    jobs = workflow["jobs"]
    assert {"test", "build", "draft-release"} <= set(jobs)
    for name, job in jobs.items():
        for need in ([job["needs"]] if isinstance(job.get("needs"), str) else job.get("needs", [])):
            assert need in jobs, f"{name} needs a job that does not exist: {need}"
        assert job["steps"], name
        for step in job["steps"]:
            assert ("uses" in step) != ("run" in step), f"{name}: a step must either use or run: {step}"


def test_the_workflow_calls_files_that_exist(workflow):
    text = WORKFLOW.read_text()
    for relative in ("packages/core/packaging/sign_and_notarize.sh", "packaging/build_sidecar.sh",
                     "packaging/smoke_sidecar.py", "packaging/embed_sidecar.sh"):
        assert relative in text, relative
    for path in (PACKAGING / "sign_and_notarize.sh", PACKAGING / "build_sidecar.sh", PACKAGING / "smoke_sidecar.py",
                 PACKAGING / "embed_sidecar.sh", REPO / "apps" / "desktop" / "package-lock.json"):
        assert path.is_file(), path


def test_nothing_is_published_without_a_person(workflow):
    """A release made by CI is a draft; only that one job may write to the repository; and only for a version tag."""
    assert workflow["permissions"] == {"contents": "read"}
    jobs = workflow["jobs"]
    assert jobs["draft-release"]["permissions"] == {"contents": "write"}
    assert "permissions" not in jobs["build"] and "permissions" not in jobs["test"]
    assert jobs["draft-release"]["if"] == "startsWith(github.ref, 'refs/tags/v')"
    release = next(s["run"] for s in jobs["draft-release"]["steps"] if "gh release" in s.get("run", ""))
    assert "--draft" in release and "--latest" not in release and "release edit" not in release


def test_signing_only_runs_when_its_secrets_exist_and_never_prints_them(workflow):
    steps = workflow["jobs"]["build"]["steps"]
    for step in steps:
        if step.get("name", "").startswith(("Import the signing", "Sign, notarize")):
            assert step["if"] == "env.HAS_SIGNING == 'true'", step["name"]
    assert "secrets.APPLE_CERTIFICATE" in workflow["jobs"]["build"]["env"]["HAS_SIGNING"]
    for job in workflow["jobs"].values():
        for step in job["steps"]:
            assert "secrets." not in step.get("run", ""), "pass secrets through env:, never into the script text"


# ---- putting the sidecar into the app ---------------------------------------------------------------------------------
@pytest.fixture
def frozen_dist(tmp_path):
    """A stand-in for packaging/dist/dumbo-sidecar, with the kind of symbolic link PyInstaller makes."""
    dist = tmp_path / "dist" / "dumbo-sidecar"
    (dist / "_internal" / "torch" / "lib").mkdir(parents=True)
    exe = dist / "dumbo-sidecar"
    exe.write_bytes(b"#!/bin/sh\n")
    exe.chmod(0o755)
    (dist / "_internal" / "torch" / "lib" / "libtorch.dylib").write_bytes(b"x" * 4096)
    os.symlink("torch/lib/libtorch.dylib", dist / "_internal" / "libtorch.dylib")
    return dist


def run_embed(app, dist, *extra, path_prefix=""):
    env = {"PATH": f"{path_prefix}/usr/bin:/bin:/usr/sbin", "DUMBO_SIDECAR_DIST": str(dist)}
    return subprocess.run(["/bin/bash", str(PACKAGING / "embed_sidecar.sh"), "--app", str(app), *extra],
                          capture_output=True, text=True, env=env, timeout=60)


@needs_macos
def test_embedding_keeps_symbolic_links_as_links(tmp_path, frozen_dist):
    app = tmp_path / "Dumbo.app"
    (app / "Contents" / "MacOS").mkdir(parents=True)
    done = run_embed(app, frozen_dist)
    assert done.returncode == 0, done.stderr
    dest = app / "Contents" / "Resources" / "sidecar"
    assert os.access(dest / "dumbo-sidecar", os.X_OK)
    link = dest / "_internal" / "libtorch.dylib"
    assert link.is_symlink() and os.readlink(link) == "torch/lib/libtorch.dylib"   # not written out a second time
    assert "1 links" in done.stdout


@needs_macos
def test_embedding_twice_replaces_rather_than_merges(tmp_path, frozen_dist):
    app = tmp_path / "Dumbo.app"
    (app / "Contents" / "MacOS").mkdir(parents=True)
    stale = app / "Contents" / "Resources" / "sidecar" / "left-over-from-an-older-build"
    stale.parent.mkdir(parents=True)
    stale.write_text("old")
    assert run_embed(app, frozen_dist).returncode == 0
    assert not stale.exists()


@needs_macos
def test_embedding_refuses_what_it_cannot_do_safely(tmp_path, frozen_dist):
    not_an_app = tmp_path / "Plain"
    not_an_app.mkdir()
    assert run_embed(not_an_app, frozen_dist).returncode == 1
    app = tmp_path / "Dumbo.app"
    (app / "Contents" / "MacOS").mkdir(parents=True)
    done = run_embed(app, tmp_path / "no-such-dist")
    assert done.returncode == 1 and "build_sidecar.sh" in done.stderr
    assert not (app / "Contents" / "Resources" / "sidecar").exists()


@needs_macos
def test_embedding_notices_when_a_copy_flattens_the_links(tmp_path, frozen_dist):
    """The check after the copy is the safety net for exactly the Tauri-resources failure: a copier that follows
    links. A stand-in ``ditto`` that does so must make the script fail rather than ship a doubled sidecar."""
    flattening = tmp_path / "flat-bin"
    flattening.mkdir()
    (flattening / "ditto").write_text('#!/bin/bash\ncp -RL "$1" "$2"\n')
    (flattening / "ditto").chmod(0o755)
    app = tmp_path / "Dumbo.app"
    (app / "Contents" / "MacOS").mkdir(parents=True)
    done = run_embed(app, frozen_dist, path_prefix=f"{flattening}:")
    assert done.returncode == 1 and "differs from the original" in done.stderr
