"""The packaged app carries its own embedder; nothing may change for a source checkout."""

from __future__ import annotations

import sys
import types

import pytest

from dumbo import memory
from dumbo.config import bundled_resource


@pytest.fixture(autouse=True)
def _not_frozen(monkeypatch):
    monkeypatch.delenv("DUMBO_RESOURCE_DIR", raising=False)
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)


def test_running_from_source_has_no_bundled_resources():
    assert bundled_resource("models", "all-MiniLM-L6-v2") is None


def test_a_frozen_app_finds_what_it_shipped(tmp_path, monkeypatch):
    (tmp_path / "models" / "all-MiniLM-L6-v2").mkdir(parents=True)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert bundled_resource("models", "all-MiniLM-L6-v2") == tmp_path / "models" / "all-MiniLM-L6-v2"


def test_a_resource_that_was_not_shipped_is_none_not_a_made_up_path(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert bundled_resource("models", "nothing-here") is None


def test_the_resource_dir_override_stands_in_for_the_bundle(tmp_path, monkeypatch):
    (tmp_path / "x").mkdir()
    monkeypatch.setenv("DUMBO_RESOURCE_DIR", str(tmp_path))
    assert bundled_resource("x") == tmp_path / "x"


class _FakeST:
    calls: list = []

    def __init__(self, source, **kwargs):
        _FakeST.calls.append((source, kwargs))

    def encode(self, texts, **kwargs):
        import numpy as np
        return np.zeros((len(texts), 4), dtype=np.float32)


@pytest.fixture
def fake_sentence_transformers(monkeypatch):
    _FakeST.calls = []
    mod = types.ModuleType("sentence_transformers")
    mod.SentenceTransformer = _FakeST
    monkeypatch.setitem(sys.modules, "sentence_transformers", mod)
    return _FakeST


def test_the_embedder_loads_the_shipped_copy_offline_and_keeps_its_name(tmp_path, monkeypatch, fake_sentence_transformers):
    shipped = tmp_path / "models" / "all-MiniLM-L6-v2"
    shipped.mkdir(parents=True)
    monkeypatch.setenv("DUMBO_RESOURCE_DIR", str(tmp_path))
    emb = memory._SentenceEmbedder("all-MiniLM-L6-v2")
    assert fake_sentence_transformers.calls == [(str(shipped), {"local_files_only": True})]   # never the network
    assert emb.name == "all-MiniLM-L6-v2"          # not the path: memories remember which embedder made them


def test_without_a_shipped_copy_the_embedder_loads_by_name_as_before(fake_sentence_transformers):
    memory._SentenceEmbedder("all-MiniLM-L6-v2")
    assert fake_sentence_transformers.calls == [("all-MiniLM-L6-v2", {"local_files_only": True})]


def test_a_shipped_copy_that_cannot_load_is_an_error_not_a_silent_download(tmp_path, monkeypatch):
    (tmp_path / "models" / "m").mkdir(parents=True)
    monkeypatch.setenv("DUMBO_RESOURCE_DIR", str(tmp_path))
    calls = []

    class Broken:
        def __init__(self, source, **kw):
            calls.append(source)
            raise OSError("corrupt")

    mod = types.ModuleType("sentence_transformers")
    mod.SentenceTransformer = Broken
    monkeypatch.setitem(sys.modules, "sentence_transformers", mod)
    with pytest.raises(OSError):
        memory._SentenceEmbedder("m")
    assert calls == [str(tmp_path / "models" / "m")]   # it did not go on to try the network by name
