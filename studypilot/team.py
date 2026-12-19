"""The five agents. `root_agent` is the coordinator, the agent that `adk web` starts."""

from collections.abc import Callable, Sequence
from typing import Any

from google.adk.agents import Agent
from google.adk.tools import BaseTool, FunctionTool
from google.adk.tools.agent_tool import AgentTool

from studypilot import prompts
from studypilot.config import settings
from studypilot.guardrails import input_guard, tool_guard
from studypilot.llm import agent_model, gen_config
from studypilot.tools.learner import days_until_exam, get_plan, get_progress, save_plan
from studypilot.tools.materials import list_topics, search_course_material, sync_materials
from studypilot.tools.quiz import (
    get_answer_key,
    get_quiz_history,
    record_result,
    revise_result,
    save_quiz,
    set_quiz_status,
    submit_answer,
)
from studypilot.tools.web import search_wikipedia


def make_agent(
    name: str,
    description: str,
    tools: Sequence[Callable | BaseTool] = (),
    sub_agents: Sequence[Agent] = (),
    temperature: float = settings.AGENT_TEMPERATURE,
    **kwargs: Any,
) -> Agent:
    """Build an agent: shared rules plus its own prompt, the chat model and both guardrails."""
    return Agent(
        name=name,
        description=description,
        model=agent_model(),
        instruction=prompts.load("_shared", name),
        tools=list(tools),
        sub_agents=list(sub_agents),
        generate_content_config=gen_config(temperature),
        before_model_callback=input_guard,
        before_tool_callback=tool_guard,
        **kwargs,
    )


grader = make_agent(
    "grader",
    "Grades one short answer, or reviews one disputed grade, against the saved answer key.",
    tools=[get_answer_key],
    temperature=settings.GRADER_TEMPERATURE,
    disallow_transfer_to_parent=True,
    disallow_transfer_to_peers=True,
)

tutor = make_agent(
    "tutor",
    "Explains, defines and compares course concepts from the student's lecture materials, with citations.",
    tools=[search_course_material, search_wikipedia],
    disallow_transfer_to_peers=True,
)

quizmaster = make_agent(
    "quizmaster",
    "Creates and runs quizzes, resumes unfinished ones, retries past mistakes and handles disputed grades.",
    tools=[
        get_progress, get_quiz_history, search_course_material, save_quiz, submit_answer,
        record_result, revise_result, set_quiz_status, AgentTool(agent=grader),
    ],
    disallow_transfer_to_peers=True,
)

planner = make_agent(
    "planner",
    "Makes or changes a day-by-day study plan up to the student's exam date.",
    tools=[
        days_until_exam, get_progress, list_topics, FunctionTool(save_plan, require_confirmation=True), get_plan,
    ],
    disallow_transfer_to_peers=True,
)

root_agent = make_agent(
    "coordinator",
    "Welcomes the student, answers overview questions and routes every other request to the right specialist.",
    tools=[sync_materials, list_topics, get_progress, get_quiz_history, get_plan],
    sub_agents=[tutor, quizmaster, planner],
)
