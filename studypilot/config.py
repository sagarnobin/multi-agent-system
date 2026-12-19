"""All settings and paths. Nothing else in the project reads the environment."""

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


@dataclass(frozen=True)
class Settings:
    """Project settings; the runtime paths all follow from `DATA_DIR`."""

    # Lehmus. The custom __repr__ below keeps the key out of logs.
    LEHMUS_API_KEY: str
    LEHMUS_BASE_URL: str
    CHAT_MODEL: str
    EMBED_MODEL: str
    AGENT_TEMPERATURE: float
    GRADER_TEMPERATURE: float
    LOG_LEVEL: str
    WIKIPEDIA_CONTACT: str  # sent with every Wikipedia request, which its bot policy requires
    DATA_DIR: Path

    ROOT: Path = ROOT
    MATERIALS_DIR: Path = ROOT / "lecture_materials"

    CHUNK_SIZE: int = 800
    CHUNK_OVERLAP: int = 150
    TOP_K: int = 4
    LOW_COVERAGE: float = 0.785  # tuned on the six sample lectures
    QUERY_PREFIX: str = "query: "  # the embedding model separates topics better with these
    PASSAGE_PREFIX: str = "passage: "
    EMBED_BATCH: int = 32
    TOPIC_MAX: int = 8
    TOPIC_TEXT_CHARS: int = 40_000
    QUIZ_DEFAULT: int = 10
    QUIZ_MAX: int = 20
    MASTERY_WINDOW: int = 5
    WEAK_THRESHOLD: float = 0.6
    WIKI_MAX_CHARS: int = 1500
    MAX_INPUT_CHARS: int = 4000
    MAX_TOOL_ARG_CHARS: int = 2000
    MODEL_TIMEOUT: int = 120
    USER_ID: str = "student"

    def __repr__(self) -> str:
        return f"Settings(DATA_DIR={self.DATA_DIR}, key={'set' if self.LEHMUS_API_KEY else 'missing'})"

    @property
    def DB_PATH(self) -> Path:
        """The app database."""
        return self.DATA_DIR / "studypilot.db"

    @property
    def SESSIONS_DB(self) -> Path:
        """The chat sessions of ADK."""
        return self.DATA_DIR / "sessions.db"

    @property
    def CHROMA_DIR(self) -> Path:
        """The vector index."""
        return self.DATA_DIR / "chroma"

    @property
    def QUIZ_DIR(self) -> Path:
        """The quiz files."""
        return self.DATA_DIR / "quizzes"

    def ensure_dirs(self) -> None:
        """Create the data folder and its subfolders if they do not exist."""
        for folder in (self.CHROMA_DIR, self.QUIZ_DIR):
            folder.mkdir(parents=True, exist_ok=True)


def load_settings() -> Settings:
    """Build the settings from the environment, with the defaults of `.env.example`."""
    env = os.environ.get
    return Settings(
        LEHMUS_API_KEY=env("LEHMUS_API_KEY", "").strip(),
        LEHMUS_BASE_URL=env("LEHMUS_BASE_URL", "https://api.lehmus-ai.oulu.fi/v1"),
        CHAT_MODEL=env("CHAT_MODEL", "jwwqblcgkizlhxjjbkcp"),
        EMBED_MODEL=env("EMBED_MODEL", "sxnzyzvwqxurdogkfxoe"),
        AGENT_TEMPERATURE=float(env("AGENT_TEMPERATURE", "0.5")),
        GRADER_TEMPERATURE=float(env("GRADER_TEMPERATURE", "0")),
        LOG_LEVEL=env("LOG_LEVEL", "INFO").upper(),
        WIKIPEDIA_CONTACT=env("WIKIPEDIA_CONTACT", "").strip() or "https://github.com/sagarnobin",
        DATA_DIR=Path(env("STUDYPILOT_DATA_DIR") or ROOT / "data").resolve(),
    )


settings = load_settings()
