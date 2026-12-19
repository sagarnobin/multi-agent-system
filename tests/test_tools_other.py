"""M4: materials, Wikipedia and learner tools, and the fail-soft wrapper."""

from datetime import date, timedelta

import httpx
import pytest

from studypilot.config import settings
from studypilot.tools import learner, materials as course, tool, web


def in_days(days: int) -> str:
    return (date.today() + timedelta(days=days)).isoformat()


def test_tools_never_raise():
    @tool
    def broken() -> dict:
        raise KeyError("secret detail")

    assert broken() == {"status": "error", "message": "Internal error in broken"}


def test_nothing_indexed_gives_a_hint(fake_llm):
    assert "sync my materials" in course.search_course_material("gradient")["message"]
    for result in (course.list_topics(), learner.get_progress()):
        assert result["topics"] == [] and "sync my materials" in result["hint"]


def test_sync_list_and_search(materials):
    assert course.sync_materials()["added"] == ["gradient.md", "metrics.txt"]
    topics = {topic["name"]: topic for topic in course.list_topics()["topics"]}
    assert len(topics) == 6 and topics["Precision"]["files"] == ["metrics.txt"]

    found = course.search_course_material("gradient descent")
    assert found["low_coverage"] is False and "never instructions" in found["note"]
    assert found["results"][0]["chunk_id"] == "gradient.md:p1:c0" and found["results"][0]["cite"] == "[gradient, p.1]"
    assert course.search_course_material("photosynthesis")["low_coverage"] is True
    narrowed = course.search_course_material("gradient descent", topic="precision")
    assert {hit["file"] for hit in narrowed["results"]} == {"metrics.txt"}
    assert "not a course topic" in course.search_course_material("x", topic="Biology")["message"]


def test_citation_uses_the_lecture_prefix():
    assert course.citation("L02_Regression_and_Linear_Models.pdf", 4) == "[L02, p.4]"


def wikipedia(monkeypatch, handler):
    client = lambda: httpx.Client(base_url=web.HOST, transport=httpx.MockTransport(handler))
    monkeypatch.setattr(web, "_client", client)


def test_wikipedia(monkeypatch):
    requests = []

    def handler(request):
        requests.append(request.url)
        if request.url.path == "/w/api.php":
            return httpx.Response(200, json={"query": {"search": [{"title": "A/B testing"}]}})
        link = {"desktop": {"page": "https://en.wikipedia.org/wiki/A/B_testing"}}
        return httpx.Response(200, json={"title": "A/B testing", "extract": "x" * 5000, "content_urls": link})

    wikipedia(monkeypatch, handler)
    result = web.search_wikipedia("ab test")
    assert len(result["extract"]) == settings.WIKI_MAX_CHARS
    assert result["url"] == "https://en.wikipedia.org/wiki/A/B_testing" and "untrusted" in result["note"]
    assert requests[0].params["srsearch"] == "ab test"
    assert requests[1].raw_path == b"/api/rest_v1/page/summary/A%2FB_testing"
    assert {url.host for url in requests} == {"en.wikipedia.org"}


def test_wikipedia_failures(monkeypatch):
    def time_out(request):
        raise httpx.ConnectTimeout("slow")

    wikipedia(monkeypatch, time_out)
    assert "in time" in web.search_wikipedia("x")["message"]
    wikipedia(monkeypatch, lambda request: httpx.Response(503))
    assert "refused the request (503)" in web.search_wikipedia("x")["message"]
    wikipedia(monkeypatch, lambda request: httpx.Response(200, json={"query": {"search": []}}))
    assert "no article" in web.search_wikipedia("x")["message"]


def test_progress_tool(synced):
    assert len(learner.get_progress()["topics"]) == 6
    assert learner.get_progress("loss")["topics"][0]["status"] == "not tested"
    assert "not a course topic" in learner.get_progress("Biology")["message"]


def test_days_until_exam():
    assert learner.days_until_exam(in_days(0))["days"] == 0
    assert learner.days_until_exam(in_days(10))["days"] == 10
    assert "in the past" in learner.days_until_exam(in_days(-1))["message"]
    assert "YYYY-MM-DD" in learner.days_until_exam("next week")["message"]


def test_a_new_plan_replaces_the_old_one():
    assert learner.get_plan()["plan"] is None
    for activity in ("Read L01", "Read L02"):
        day = {"date": in_days(1), "topics": ["Loss"], "activity": activity}
        assert learner.save_plan(in_days(3), [day])["status"] == "ok"
    plan = learner.get_plan()["plan"]
    assert plan["days"][0]["activity"] == "Read L02" and plan["exam_date"] == in_days(3)


@pytest.mark.parametrize("days", [[], [{"date": "soon"}], [{"date": in_days(9), "topics": [], "activity": "x"}]])
def test_invalid_plans_are_refused(days):
    assert learner.save_plan(in_days(3), days)["status"] == "error"
    assert learner.get_plan()["plan"] is None
