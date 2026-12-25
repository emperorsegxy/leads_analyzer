"""Running a lead from another program: progress, separate folders and the sender."""

from types import SimpleNamespace

import pytest
from crewai import Agent, BaseLLM, Crew, Task

from leads_analyzer import paths
from leads_analyzer.crews.email_drafter_crew.email_drafter_crew import OutreachEmail
from leads_analyzer.crews.email_validator_crew.email_validator_crew import ValidationResult
from leads_analyzer.crews.pain_points_crew.pain_points_crew import BuyerPainProfile
from leads_analyzer.crews.pain_rating_crew.pain_rating_crew import PainPriorityMap
from leads_analyzer.crews.qualification_crew.qualification_crew import LeadScore
from leads_analyzer.crews.researcher_crew.research_crew import RecentSignals
from leads_analyzer.crews.service_matching_crew.service_matching_crew import ServiceRecommendation
from leads_analyzer.env import resolve_sender
from leads_analyzer.flows.leads_flow import LeadsAnalyzerFlow
from leads_analyzer.runner import run_lead

LEAD = {
    "company_name": "Northwind Clinics",
    "company_website": "https://northwindclinics.example",
    "contact_name": "Priya Shah",
    "contact_title": "Managing Director",
    "contact_email": "priya@northwindclinics.example",
    "industry": "Healthcare",
    "location": "Nairobi, Kenya",
    "sender_name": "Tobi Ade",
    "sender_title": "Partnerships Lead",
    "sender_company": "3GS Network",
}

REPORT = """## Company Overview
Northwind Clinics runs outpatient sites. [source: https://northwindclinics.example/about]
"""


def _pain(name):
    return {
        "pain": name,
        "category": "operational",
        "buyer_impact_score": 8,
        "service_opportunity_score": 7,
        "priority_score": 7.5,
        "matching_services": ["Clinic operations design"],
    }


def _results(score, passes_on):
    """What each crew returns, keyed by the output its last task produces."""
    criterion = {"score": score // 5, "rationale": "Sourced."}
    match = {
        "service_name": "Clinic operations design",
        "pain_addressed": "Slow intake",
        "fit_score": 8,
        "impact_score": 8,
        "rationale": "Direct fit.",
    }

    def validation(attempt):
        ok = attempt >= passes_on
        check = {"verdict": "pass" if ok else "fail", "score": 8, "evidence": "e", "feedback": ""}
        names = (
            "grounded", "warm", "genuinely_human", "kind", "brief",
            "on_business", "specific", "urgent", "style",
        )
        return ValidationResult(
            iteration=attempt,
            verdict="passed" if ok else "failed",
            **{name: check for name in names},
            positive_notes=[],
            blocking_issues=[] if ok else ["Too long"],
            rewrite_direction="" if ok else "Shorten it.",
            residual_issues=[],
        )

    return {
        "recent_signals_task": lambda n: RecentSignals(recent_signals="No recent signals found."),
        # The model's own total and threshold are wrong on purpose.
        "qualification_score_task": lambda n: LeadScore(
            icp_fit=criterion,
            budget_signal=criterion,
            timing_signal=criterion,
            decision_maker_access=criterion,
            growth_indicators=criterion,
            total_score=1,
            threshold=99,
            qualified=False,
            reasoning="Because.",
        ),
        "pain_points_synthesis_task": lambda n: BuyerPainProfile(
            buyer_context="Runs clinics.",
            operational_pain_points=[],
            strategic_pain_points=[],
            primary_trigger="Growth",
            messaging_angle="Intake",
            discovery_questions=[],
        ),
        "pain_priority_task": lambda n: PainPriorityMap(
            ranked_pain_points=[_pain("Slow intake")],
            lead_pain=_pain("Slow intake"),
            lead_pain_reasoning="Hurts most.",
            pains_to_defer=[],
            strategic_note="",
        ),
        "service_recommendation_task": lambda n: ServiceRecommendation(
            headline_service=match,
            shortlist=[],
            lead_with_pitch="Faster intake.",
            services_to_avoid=[],
            recommendation_reasoning="Fits.",
        ),
        "email_review_task": lambda n: OutreachEmail(
            subject_line=f"Draft {n}",
            body="Hi Priya,\n\nYour clinics—all of them—need faster intake.\n\nBest,\nTobi Ade",
            word_count=0,
            hook_used="",
            hook_source="",
            verdict="Approved",
            revision_notes="",
        ),
        "validation_verdict_task": validation,
    }


@pytest.fixture
def fake_crews(monkeypatch):
    """Build the real crews, but return prepared results instead of calling a model."""
    for key in ("OPENAI_API_KEY", "DEEPSEEK_API_KEY", "SERPER_API_KEY"):
        monkeypatch.setenv(key, "test-key")

    def install(score=80, passes_on=1):
        results = _results(score, passes_on)
        calls: dict[str, int] = {}
        seen: dict[str, dict] = {}

        def kickoff(self, inputs=None, **_):
            last = self.tasks[-1].name
            calls[last] = calls.get(last, 0) + 1
            seen[last] = inputs
            for task in self.tasks:
                self.task_callback(SimpleNamespace(name=task.name))
            return SimpleNamespace(
                pydantic=results[last](calls[last]),
                raw=REPORT,
                token_usage=None,
                tasks_output=[SimpleNamespace(name="research_report_task", raw=REPORT)],
            )

        monkeypatch.setattr(Crew, "kickoff", kickoff)
        return seen

    return install


def _outline(events):
    return [(e.step, e.state, e.attempt) for e in events if e.state != "agent_done"]


def test_every_step_reports_its_start_agents_and_results(fake_crews, tmp_path):
    fake_crews(passes_on=2)
    events = []
    state = run_lead(LEAD, workspace=tmp_path, on_event=events.append)

    single = [
        (step, moment, None)
        for step in ("research", "qualify", "pains", "rank", "match")
        for moment in ("started", "finished")
    ]
    drafts = [
        (step, moment, attempt)
        for attempt in (1, 2)
        for step in ("write", "check")
        for moment in ("started", "finished")
    ]
    assert _outline(events) == single + drafts
    assert state.email_passed and state.email_iteration == 2

    started = next(e for e in events if e.step == "research" and e.state == "started")
    agents = [e.data for e in events if e.step == "research" and e.state == "agent_done"]
    assert len(agents) == 5
    assert agents == started.data["tasks"]
    assert all(item["agent"] and item["task"] for item in agents)

    done = {(e.step, e.attempt): e.data for e in events if e.state == "finished"}
    assert "Northwind Clinics" in done["research", None]["report"]
    assert done["rank", None]["lead_pain"]["pain"] == "Slow intake"
    assert done["write", 1]["subject_line"] == "Draft 1"
    assert " — all of them — " in done["write", 2]["body"]
    assert [done["check", n]["passed"] for n in (1, 2)] == [False, True]


def test_a_lead_under_the_pass_mark_stops_after_qualify(fake_crews, tmp_path):
    fake_crews(score=50)
    events = []
    state = run_lead({**LEAD, "threshold": 60}, workspace=tmp_path, on_event=events.append)

    assert _outline(events)[-1] == ("qualify", "finished", None)
    data = events[-1].data
    assert (data["total_score"], data["threshold"], data["qualified"]) == (50, 60, False)
    assert not state.qualified
    assert (tmp_path / "output" / "disqualified.md").exists()


def test_each_run_keeps_its_own_files(fake_crews, tmp_path, monkeypatch):
    fake_crews()
    monkeypatch.chdir(tmp_path)
    before = paths.output_dir()
    run_lead({**LEAD, "company_name": "First"}, workspace=tmp_path / "one")
    run_lead({**LEAD, "company_name": "Second"}, workspace=tmp_path / "two")

    first = (tmp_path / "one" / "output" / "outreach_email.md").read_text(encoding="utf-8")
    second = (tmp_path / "two" / "output" / "outreach_email.md").read_text(encoding="utf-8")
    assert "@ First" in first and "@ Second" in second
    assert "**To:** priya@northwindclinics.example" in first
    assert len(list((tmp_path / "one" / "runs").iterdir())) == 1
    # Everything is back as it was, so terminal runs are unaffected.
    assert paths.output_dir() == before == paths.PROJECT_ROOT / "output"
    assert paths.Path.cwd() == tmp_path


def test_a_second_lead_in_the_same_process_is_refused(fake_crews, tmp_path):
    fake_crews()
    refused = []

    def start_another(event):
        if not refused:
            with pytest.raises(RuntimeError, match="already running") as error:
                run_lead(LEAD, workspace=tmp_path / "other")
            refused.append(error)

    run_lead(LEAD, workspace=tmp_path / "main", on_event=start_another)
    assert refused
    assert run_lead(LEAD, workspace=tmp_path / "later").email_passed


def test_a_broken_progress_handler_does_not_stop_the_run(fake_crews, tmp_path, caplog):
    fake_crews()

    def broken(_event):
        raise OSError("database is down")

    assert run_lead(LEAD, workspace=tmp_path, on_event=broken).email_passed
    assert "Progress handler failed at research started" in caplog.text


def test_a_failed_run_raises_and_frees_the_process(fake_crews, tmp_path, monkeypatch):
    fake_crews()
    working = Crew.kickoff
    monkeypatch.setattr(Crew, "kickoff", lambda self, inputs=None: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        run_lead(LEAD, workspace=tmp_path / "failed")
    monkeypatch.setattr(Crew, "kickoff", working)
    assert run_lead(LEAD, workspace=tmp_path / "next").email_passed


def test_the_email_is_signed_by_the_sender_given(fake_crews, tmp_path, monkeypatch):
    seen = fake_crews()
    monkeypatch.setenv("SENDER_NAME", "Someone Else")
    monkeypatch.setenv("SENDER_TITLE", "Chief Executive")
    monkeypatch.setenv("SENDER_COMPANY", "3GS Network")
    run_lead({**LEAD, "sender_title": "", "sender_company": ""}, workspace=tmp_path)
    drafter = seen["email_review_task"]
    assert (drafter["sender_name"], drafter["sender_title"], drafter["sender_company"]) == (
        "Tobi Ade", "", "3GS Network",
    )


def test_the_env_sender_is_used_when_none_is_given(monkeypatch):
    monkeypatch.setenv("SENDER_NAME", "Someone Else")
    monkeypatch.setenv("SENDER_TITLE", "Chief Executive")
    monkeypatch.setenv("SENDER_COMPANY", "")
    assert resolve_sender({}) == {
        "sender_name": "Someone Else",
        "sender_title": "Chief Executive",
        "sender_company": "3GS Network",
    }
    assert resolve_sender({"sender_title": "Advisor"})["sender_title"] == "Advisor"


def test_agent_progress_comes_from_crewai_itself():
    """Runs a real crew on a stand-in model, so a CrewAI change to callbacks fails here."""

    class StandIn(BaseLLM):
        def call(self, *args, **kwargs):
            return "Thought: I now can give a great answer\nFinal Answer: done"

    agents = [
        Agent(role=role, goal="g", backstory="b", llm=StandIn(model="stand-in"))
        for role in ("Reader", "Writer")
    ]
    tasks = [
        Task(name=f"task_{agent.role}", description="d", expected_output="o", agent=agent)
        for agent in agents
    ]
    events = []
    flow = LeadsAnalyzerFlow()
    flow.on_event = events.append
    flow._run_crew("write", Crew(agents=agents, tasks=tasks), {}, 3)

    assert [(e.state, e.attempt, e.data.get("agent")) for e in events] == [
        ("started", 3, None),
        ("agent_done", 3, "Reader"),
        ("agent_done", 3, "Writer"),
    ]
