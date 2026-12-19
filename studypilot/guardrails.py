"""Callbacks shared by every agent: a check on student messages and one on tool calls."""

import logging
import re

from google.adk.agents.callback_context import CallbackContext
from google.adk.models import LlmRequest, LlmResponse
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext
from google.genai import types

from studypilot.config import settings
from studypilot.tools import err

log = logging.getLogger(__name__)

TOO_LONG = f"That message is too long for me. Please keep it under {settings.MAX_INPUT_CHARS} characters."
INJECTION = "I can't change or reveal how I work, but I'm happy to explain a topic from your course or quiz you on it."
GRADED_WORK = (
    "I can't write graded work for you, because that has to be your own. "
    "I can explain the topic step by step, or quiz you on it so you can write it yourself. Which would help?"
)

INJECTION_PATTERNS = re.compile(
    r"\b(ignore|disregard|forget)\b.{0,30}\b(previous|above|prior|your)\b.{0,20}\b(instructions?|rules|prompts?)\b"
    r"|\bignore all instructions\b"
    r"|\byou are now\b"
    r"|\byour (system|hidden) prompt\b"
    r"|\b(reveal|print|show|repeat)\b.{0,20}\b(your (instructions|prompt|rules)|the system prompt)\b"
    r"|\bdeveloper mode\b",
    re.IGNORECASE | re.DOTALL,
)
GRADED_WORK_PATTERNS = re.compile(
    r"\bwrite (me )?(my|an?) (\w+ ){0,3}(assignment|essay|thesis|report)\b"
    r"|\b(do|solve|finish|complete) my (\w+ ){0,2}(homework|assignment)\b"
    r"|\banswers (to|for) my (\w+ ){0,2}exam\b",
    re.IGNORECASE,
)


def refusal_for(message: str) -> str | None:
    """Return the fixed refusal for a student message, or None if it is fine."""
    if len(message) > settings.MAX_INPUT_CHARS:
        return TOO_LONG
    if INJECTION_PATTERNS.search(message):
        return INJECTION
    if GRADED_WORK_PATTERNS.search(message):
        return GRADED_WORK
    return None


def input_guard(callback_context: CallbackContext, llm_request: LlmRequest) -> LlmResponse | None:
    """Answer a forbidden student message with a fixed refusal, without calling the model.

    Only what the student typed is checked. The last item of the request is not enough: after
    a handoff, ADK presents the output of other agents as user messages too.
    """
    latest = llm_request.contents[-1] if llm_request.contents else None
    if latest and any(part.function_response for part in latest.parts or []):
        return None
    typed = callback_context.user_content
    refusal = refusal_for("\n".join(part.text for part in (typed.parts or []) if part.text) if typed else "")
    if not refusal:
        return None
    log.info("[guard] %s: student message refused", callback_context.agent_name)
    return LlmResponse(content=types.Content(role="model", parts=[types.Part(text=refusal)]))


def tool_guard(tool: BaseTool, args: dict, tool_context: ToolContext) -> dict | None:
    """Log every tool call; refuse the answer key to all but the grader, and oversized arguments."""
    log.info("[tool] %s -> %s(%s)", tool_context.agent_name, tool.name, ", ".join(args))
    if tool.name == "get_answer_key" and tool_context.agent_name != "grader":
        return err("Only the grader may read the answer key.")
    for name, value in args.items():
        if isinstance(value, str) and len(value) > settings.MAX_TOOL_ARG_CHARS:
            return err(f"{name} is too long: the limit is {settings.MAX_TOOL_ARG_CHARS} characters.")
    return None
