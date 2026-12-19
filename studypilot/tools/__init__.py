"""Agent tools: thin wrappers over the core modules. They always return a dict and never raise."""

import functools
import logging
from collections.abc import Callable

from pydantic import ValidationError

from studypilot.llm import LLMError
from studypilot.progress import active_topics
from studypilot.quiz_store import QuizNotFound

log = logging.getLogger(__name__)

SYNC_HINT = "No materials indexed yet. Ask the student to add files to lecture_materials and say 'sync my materials'."


class ToolError(Exception):
    """An expected failure, with a message the model can act on."""


def ok(**data) -> dict:
    """Return a successful tool result."""
    return {"status": "ok", **data}


def err(message: str) -> dict:
    """Return a failed tool result."""
    return {"status": "error", "message": message}


def explain(error: ValidationError) -> str:
    """Return the validation problems in one line, without repeating the input."""
    return "; ".join(
        ": ".join(filter(None, [".".join(map(str, item["loc"])), item["msg"].removeprefix("Value error, ")]))
        for item in error.errors()
    )


def tool(function: Callable[..., dict]) -> Callable[..., dict]:
    """Make a function fail soft: every exception becomes an `err` result."""

    @functools.wraps(function)
    def wrapper(*args, **kwargs) -> dict:
        try:
            return function(*args, **kwargs)
        except ValidationError as error:
            return err(explain(error))
        except (ToolError, LLMError, QuizNotFound) as error:
            return err(str(error))
        except Exception:
            log.exception("Unexpected error in %s", function.__name__)
            return err(f"Internal error in {function.__name__}")

    return wrapper


def find_topic(name: str) -> dict:
    """Return the active course topic with this name, ignoring case."""
    topics = active_topics()
    if not topics:
        raise ToolError(SYNC_HINT)
    for topic in topics:
        if topic["name"].casefold() == name.strip().casefold():
            return topic
    raise ToolError(f"'{name}' is not a course topic. Use one of: {', '.join(topic['name'] for topic in topics)}.")
