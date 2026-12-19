"""M1: settings, defaults and the data folder override."""

from studypilot.config import load_settings


def test_defaults_match_the_guide(monkeypatch):
    for name in ("AGENT_TEMPERATURE", "GRADER_TEMPERATURE", "STUDYPILOT_DATA_DIR"):
        monkeypatch.delenv(name, raising=False)
    loaded = load_settings()
    assert (loaded.AGENT_TEMPERATURE, loaded.GRADER_TEMPERATURE) == (0.5, 0)
    assert (loaded.CHUNK_SIZE, loaded.CHUNK_OVERLAP, loaded.TOP_K) == (800, 150, 4)
    assert loaded.DATA_DIR == loaded.ROOT / "data"


def test_data_dir_override_moves_every_path(monkeypatch, tmp_path):
    monkeypatch.setenv("STUDYPILOT_DATA_DIR", str(tmp_path / "other"))
    loaded = load_settings()
    loaded.ensure_dirs()
    for path in (loaded.DB_PATH, loaded.SESSIONS_DB, loaded.CHROMA_DIR, loaded.QUIZ_DIR):
        assert path.parent == (tmp_path / "other").resolve()
    assert loaded.QUIZ_DIR.is_dir()


def test_repr_hides_the_key(monkeypatch):
    monkeypatch.setenv("LEHMUS_API_KEY", "top-secret")
    assert "top-secret" not in repr(load_settings())


def test_wikipedia_contact_needs_no_setup(monkeypatch):
    for value in ("", "  "):
        monkeypatch.setenv("WIKIPEDIA_CONTACT", value)
        assert load_settings().WIKIPEDIA_CONTACT.startswith("https://github.com/")
    monkeypatch.setenv("WIKIPEDIA_CONTACT", "https://example.org/me")
    assert load_settings().WIKIPEDIA_CONTACT == "https://example.org/me"
