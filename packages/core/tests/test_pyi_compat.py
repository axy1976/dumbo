"""The PyInstaller workaround for CPython 3.12.0's lossy ``code.replace()`` (packaging/pyi_compat.py)."""

import importlib.util
import sys
from pathlib import Path

import pytest

PACKAGING = Path(__file__).resolve().parents[1] / "packaging"


@pytest.fixture(scope="module")
def compat():
    spec = importlib.util.spec_from_file_location("pyi_compat", PACKAGING / "pyi_compat.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# The two shapes that broke torch and scipy when frozen: a comprehension variable that is later reused as a
# module-level loop variable, followed by something that reads the module's namespace (vars/dir/exec).
VARS_SHAPE = '''
_names = [name for name in ("a", "b")]
for name in _names:
    vars()[name] = name.upper()
'''
EXEC_SHAPE = '''
_doc_one = 1
_x = [obj for obj in range(3)]
for obj in [s for s in dir() if s.startswith("_doc_")]:
    exec("del " + obj)
del obj
'''


def _identity(code, filename):                      # PyInstaller's behaviour, minus the PyInstaller
    return code.replace(co_filename=filename)


@pytest.mark.parametrize("source", [VARS_SHAPE, EXEC_SHAPE], ids=["vars", "exec"])
def test_recompiling_keeps_module_level_names(compat, tmp_path, source):
    path = tmp_path / "mod.py"
    path.write_text(source)
    code = compile(path.read_bytes(), str(path), "exec")
    fixed = compat.make_replacement(_identity)(code, "pkg/mod.py")
    assert fixed.co_filename == "pkg/mod.py"
    assert {c.co_filename for c in fixed.co_consts if hasattr(c, "co_filename")} <= {"pkg/mod.py"}
    namespace: dict = {}
    exec(fixed, namespace)                          # must not raise NameError
    if source is VARS_SHAPE:
        assert namespace["a"] == "A" and namespace["b"] == "B"


def test_a_missing_source_falls_back_to_the_original_replacement(compat, tmp_path):
    code = compile("x = 1", str(tmp_path / "gone.py"), "exec")        # the file does not exist
    calls = []

    def original(code_object, filename):
        calls.append(filename)
        return code_object.replace(co_filename=filename)

    assert compat.make_replacement(original)(code, "gone.py").co_filename == "gone.py"
    assert calls == ["gone.py"]


def test_nested_code_objects_go_to_the_original(compat, tmp_path):
    path = tmp_path / "mod.py"
    path.write_text("def f():\n    return 1\n")
    module = compile(path.read_bytes(), str(path), "exec")
    nested = next(c for c in module.co_consts if hasattr(c, "co_name") and c.co_name == "f")
    seen = []

    def original(code_object, filename):
        seen.append(code_object.co_name)
        return code_object.replace(co_filename=filename)

    assert compat.make_replacement(original)(nested, "pkg/mod.py").co_filename == "pkg/mod.py"
    assert seen == ["f"]                            # not recompiled from source: only a whole module is


def test_the_probe_agrees_with_the_interpreter(compat):
    """``replace_is_lossy`` must say True exactly when ``code.replace()`` really breaks a module (3.12.0 here)."""
    broken = False
    code = compile(EXEC_SHAPE, "p.py", "exec")
    try:
        exec(code.replace(co_filename="q.py"), {})
    except NameError:
        broken = True
    assert compat.replace_is_lossy() is broken, sys.version


def test_install_patches_every_reference_to_the_function_and_only_when_needed(compat):
    pytest.importorskip("PyInstaller.building.utils")
    import PyInstaller.archive.writers as writers          # imports the function by name, so it holds its own reference
    import PyInstaller.building.utils as pyi_utils

    before = (pyi_utils.replace_filename_in_code_object, writers.replace_filename_in_code_object)
    assert before[0] is before[1]
    try:
        patched = compat.install()
        assert patched == compat.replace_is_lossy()
        after = (pyi_utils.replace_filename_in_code_object, writers.replace_filename_in_code_object)
        assert (after[0] is not before[0]) == patched and (after[1] is not before[1]) == patched
        assert compat.install() is False                    # a second call never wraps it twice
    finally:
        compat.uninstall()
    assert (pyi_utils.replace_filename_in_code_object, writers.replace_filename_in_code_object) == before
