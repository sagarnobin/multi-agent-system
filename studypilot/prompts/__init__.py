"""Prompt files and the one function that reads them."""

from importlib.resources import files


def load(*names: str) -> str:
    """Return the named prompt files (without `.md`), joined by blank lines."""
    return "\n\n".join((files(__name__) / f"{name}.md").read_text(encoding="utf-8").strip() for name in names)
