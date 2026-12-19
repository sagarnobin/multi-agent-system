"""M0: the package and its main dependencies import."""

import importlib

import pytest


@pytest.mark.parametrize("name", ["studypilot", "google.adk", "chromadb", "litellm", "pypdf"])
def test_imports(name: str) -> None:
    assert importlib.import_module(name)
