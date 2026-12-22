"""Build-time workaround for PyInstaller on CPython 3.12.0 (``dumbo_sidecar.spec`` calls ``install()``).

The bug (found the hard way — it cost a day of "NameError: name 'name' is not defined" deep in torch and scipy):

* PyInstaller anonymises the build path in every module it ships by calling ``code.replace(co_filename=...)``.
* On CPython **3.12.0**, ``code.replace()`` drops the "hidden" flag of the variables of an inlined list
  comprehension (PEP 709). At module level that is fatal: a name that is *both* a comprehension variable and an
  ordinary global — ``[name for name in dir(x)]`` and, later, ``for name in names:`` — is then wiped from the module
  every time the module calls ``vars()``, ``dir()``, ``locals()`` or ``exec()``. torch's ``_numpy/_ufuncs.py``
  and scipy's ``stats/_distn_infrastructure.py`` both do exactly that, so a frozen app dies importing them while the
  same code runs fine from source.

The fix: for a module whose source file is readable, compile it *again with the final filename* instead of
rewriting the filename of the compiled code. Nothing else changes. On a Python that has not got the bug (a later
3.12.x), ``install()`` detects it with a probe and does nothing.
"""

import os
import sys
import types

_PROBE = """
_names = [obj for obj in range(2)]
obj = "kept"
dir()
assert obj == "kept"
"""


def replace_is_lossy() -> bool:
    """True when this interpreter's ``code.replace()`` breaks inlined-comprehension variables (3.12.0)."""
    code = compile(_PROBE, "probe.py", "exec", dont_inherit=True)
    try:
        exec(code.replace(co_filename="renamed.py"), {})
    except NameError:
        return True
    return False


def make_replacement(original):
    """A drop-in for ``PyInstaller.building.utils.replace_filename_in_code_object`` that recompiles from source."""

    def replace_filename_in_code_object(code_object: types.CodeType, filename: str) -> types.CodeType:
        # Only a whole module is recompiled (its nested functions come with it); everything else — a binary-only
        # .pyc, a code object whose source is gone — takes PyInstaller's own path.
        if code_object.co_name == "<module>" and os.path.isfile(code_object.co_filename):
            try:
                with open(code_object.co_filename, "rb") as handle:
                    source = handle.read()
                return compile(source, filename, "exec", dont_inherit=True)
            except (OSError, SyntaxError, ValueError):
                pass
        return original(code_object, filename)

    return replace_filename_in_code_object


def install() -> bool:
    """Patch PyInstaller in this process if (and only if) the interpreter has the bug. Returns whether it did."""
    import PyInstaller.building.utils as pyi_utils

    if getattr(pyi_utils, "_dumbo_recompiles_from_source", False) or not replace_is_lossy():
        return False
    original = pyi_utils.replace_filename_in_code_object
    replacement = make_replacement(original)
    # PyInstaller modules import the function by name (``from ...utils import replace_filename_in_code_object``),
    # so every one of those references has to be swapped, not just the definition.
    for name, module in list(sys.modules.items()):
        if name.startswith("PyInstaller") and getattr(module, "replace_filename_in_code_object", None) is original:
            module.replace_filename_in_code_object = replacement
            _PATCHED.append((module, original))
    pyi_utils._dumbo_recompiles_from_source = True
    return True


_PATCHED: list = []


def uninstall() -> None:
    """Undo ``install()`` (the tests use it so they leave PyInstaller as they found it)."""
    for module, original in _PATCHED:
        module.replace_filename_in_code_object = original
    _PATCHED.clear()
    import PyInstaller.building.utils as pyi_utils
    pyi_utils.__dict__.pop("_dumbo_recompiles_from_source", None)
