"""Running a lead from another program: progress, separate folders and the sender."""

import json
import re
from types import SimpleNamespace

import pytest
from crewai import LLM, Agent, BaseLLM, Crew, Task

from leads_analyzer import paths
from leads_analyzer.crews.email_drafter_crew.email_drafter_crew import EmailDrafterCrew, OutreachEmail
from leads_analyzer.crews.email_tracer_crew.email_tracer_crew import EmailTrace
from leads_analyzer.crews.email_validator_crew.email_validator_crew import EmailValidatorCrew, ValidationResult
from leads_analyzer.crews.pain_points_crew.pain_points_crew import BuyerPainProfile
from leads_analyzer.crews.pain_rating_crew.pain_rating_crew import PainScores
from leads_analyzer.crews.qualification_crew.qualification_crew import LeadScore
from leads_analyzer.crews.researcher_crew.research_crew import RecentSignals, ResearchCrew
from leads_analyzer.crews.service_matching_crew.service_matching_crew import ServiceRecommendation
from leads_analyzer.env import resolve_sender
from leads_analyzer.events import STEPS
from leads_analyzer.flows.leads_flow import CONNECTION_RETRIES, LeadsAnalyzerFlow, _normalise_dashes
from leads_analyzer.runner import Rewrite, run_lead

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


def _pain(name, *services, urgency=8):
    return {
        "pain": name,
        "category": "operational",
        **dict.fromkeys(("severity", "cost_of_inaction"), 8),
        "urgency": urgency,
        **dict.fromkeys(("service_fit", "addressability", "competitive_advantage"), 7),
        "matching_services": list(services),
        "opening_case": f"{name} hurts.",
        "worth_opening_with": True,
        "defer_reason": "",
        "conversation_note": "",
    }


def _results(score, passes_on):
    """What each crew returns, keyed by the output its last task produces."""
    criterion = {"score": score // 5, "rationale": "Sourced."}
    match = {
        "service_name": "Revenue Engine™",
        "pain_addressed": "Slow intake",
        "fit_score": 8,
        "impact_score": 8,
        "rationale": "Direct fit.",
    }

    other = {
        "service_name": "Investor Readiness Program™",
        "pain_addressed": "No growth story.",
        "fit_score": 9,
        "impact_score": 9,
        "rationale": "They are raising.",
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
        "pain_priority_task": lambda n: PainScores(
            pains=[
                _pain("No growth story", "Investor Readiness Program™", urgency=7),
                _pain("Slow intake", "Revenue Engine™"),
            ],
            strategic_note="",
        ),
        "service_recommendation_task": lambda n: ServiceRecommendation(
            headline_service=match,
            shortlist=[match, other],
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
        "email_trace_task": lambda n: EmailTrace(lines=[{"line": 1, "evidence": 1, "pain": 99}]),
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
            for task in self.tasks if self.task_callback else []:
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


def test_the_code_fails_a_wrong_date_the_checker_passed(fake_crews, tmp_path, monkeypatch):
    monkeypatch.setattr("leads_analyzer.flows.leads_flow.read_by_code", lambda lead, seen: ["A search didn’t work."])
    monkeypatch.setattr(
        "leads_analyzer.flows.leads_flow.clean_body",
        lambda body: "Hi Priya,\n\nYour advert of 4 December 2020 for a nurse caught my eye.\n\nBest,\nTobi Ade",
    )
    fake_crews()
    events = []
    state = run_lead(LEAD, workspace=tmp_path, on_event=events.append)
    check = next(e.data for e in events if e.step == "check" and e.state == "finished")
    assert not check["passed"] and check["grounded"]["verdict"] == "fail" and check["grounded"]["score"] == 3
    assert "4 december 2020" in check["rewrite_direction"] and not state.email_passed
    # What the checker itself said is kept, so its mistakes can be told from the code's.
    assert check["as_judged"]["grounded"] == {"verdict": "pass", "score": 8, "evidence": "e", "feedback": ""}
    assert check["as_judged"]["brief"] == check["brief"] and len(check["as_judged"]) == 9

    research = next(e.data for e in events if e.step == "research" and e.state == "finished")
    assert research["search_problems"] == ["A search didn’t work."]
    assert "## What Their Website Shows" in research["report"]


def _outline(events):
    return [(e.step, e.state, e.attempt) for e in events if e.state not in ("agent_done", "traced")]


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
    assert [done["check", n]["verdict"] for n in (1, 2)] == ["failed", "passed"]
    # Every place that gives the word count gives the same one.
    count = done["write", 2]["word_count"]
    assert count > 0 and state.email_word_count == count
    out = tmp_path / "output"
    assert f'"word_count": {count}' in (out / "email_draft_review.md").read_text(encoding="utf-8")
    assert f"**Word count:** {count}" in (out / "outreach_email.md").read_text(encoding="utf-8")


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


def _finished(events):
    """What each step found, after a trip through a database. The first draft is kept."""
    data = {}
    for event in events:
        if event.state == "finished":
            data.setdefault(event.step, json.loads(json.dumps(event.data)))
    return data


@pytest.mark.parametrize("start", STEPS[1:])
def test_a_run_can_start_from_any_step(fake_crews, tmp_path, start):
    seen = fake_crews()
    events = []
    full = run_lead(LEAD, workspace=tmp_path / "full", on_event=events.append)
    asked = {name: dict(inputs) for name, inputs in seen.items()}
    found = _finished(events)
    before = STEPS[: STEPS.index(start)]

    seen = fake_crews()
    again = []
    state = run_lead(
        LEAD,
        workspace=tmp_path / "again",
        on_event=again.append,
        earlier={step: found[step] for step in before},
    )
    # Only the later steps ran, and they were given exactly what a full run gives them.
    assert {event.step for event in again} == set(STEPS[STEPS.index(start) :])
    # A saved draft has its dashes tidied, which also changes its word count.
    for checked in (seen["validation_verdict_task"], asked["validation_verdict_task"]):
        checked["email_body"] = _normalise_dashes(checked["email_body"])
        del checked["word_count"]
    assert seen == {name: asked[name] for name in seen}
    assert len(seen) == len(STEPS) - len(before) + 1  # The tracer always runs.
    # Everything but the token counts and which run it was is the same.
    ignore = {"id", "email_word_count", *(f"total_{x}" for x in ("prompt_tokens", "completion_tokens", "tokens", "requests"))}
    assert state.model_dump(exclude=ignore) == full.model_dump(exclude=ignore)


def test_an_earlier_draft_that_fails_is_rewritten(fake_crews, tmp_path):
    fake_crews(passes_on=2)
    events = []
    run_lead(LEAD, workspace=tmp_path / "full", on_event=events.append)
    found = _finished(events)
    del found["check"]

    fake_crews(passes_on=2)
    again = []
    run_lead(LEAD, workspace=tmp_path / "again", on_event=again.append, earlier=found)
    assert [e for e in _outline(again) if e[1] == "finished"] == [
        ("check", "finished", 1),
        ("write", "finished", 2),
        ("check", "finished", 2),
    ]


@pytest.mark.parametrize(("mark", "qualified"), [(45, True), (60, False)])
def test_an_earlier_score_is_held_to_the_new_pass_mark(fake_crews, tmp_path, mark, qualified):
    fake_crews(score=50)
    events = []
    run_lead({**LEAD, "threshold": 60}, workspace=tmp_path / "first", on_event=events.append)
    state = run_lead(
        {**LEAD, "threshold": mark}, workspace=tmp_path / "again", earlier=_finished(events)
    )
    assert (state.qualified, bool(state.email_body)) == (qualified, qualified)


@pytest.mark.parametrize("earlier", [{"qualify": {}}, {"research": {}, "pains": {}}, dict.fromkeys(STEPS, {})])
def test_earlier_steps_must_have_no_gaps(tmp_path, earlier):
    with pytest.raises(ValueError, match="every step before"):
        run_lead(LEAD, workspace=tmp_path, earlier=earlier)


@pytest.mark.parametrize("model", ["gpt-4o-mini", "deepseek/deepseek-flash"])
def test_agents_keep_trying_while_the_connection_is_away(monkeypatch, model):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    agent = Agent(role="Reader", goal="g", backstory="b", llm=LLM(model=model))
    task = Task(name="t", description="d", expected_output="o", agent=agent)
    monkeypatch.setattr(Crew, "kickoff", lambda self, inputs=None: SimpleNamespace(token_usage=None))
    LeadsAnalyzerFlow()._run_crew("research", Crew(agents=[agent], tasks=[task]), {})
    # The connection CrewAI really uses, not just the setting.
    assert agent.llm._get_sync_client().max_retries == CONNECTION_RETRIES


# ── A person changes the email ───────────────────────────────────────


@pytest.fixture
def found(fake_crews, tmp_path):
    """What a finished run left behind."""
    fake_crews()
    events = []
    run_lead(LEAD, workspace=tmp_path / "first", on_event=events.append)
    data = _finished(events)
    del data["check"]
    return data


def test_check_only_never_rewords_the_email(fake_crews, tmp_path, found):
    seen = fake_crews(passes_on=5)
    mine = "Hi Priya,\n\nMy own words—kept as typed.\n\nBest,\nTobi Ade"
    found["write"]["body"] = mine
    events = []
    state = run_lead(
        LEAD, workspace=tmp_path, earlier=found, check_only=True, on_event=events.append
    )
    assert _outline(events) == [("check", "started", 1), ("check", "finished", 1)]
    assert (state.email_body, state.email_passed) == (mine, False)
    assert seen["validation_verdict_task"]["email_body"] == mine
    assert seen["validation_verdict_task"]["min_words"] == 80


def test_a_rewrite_follows_the_note_and_stops_after_three_drafts(fake_crews, tmp_path, found):
    seen = fake_crews(passes_on=9)
    del found["write"]
    events = []
    ask = Rewrite(note="Make it shorter", subject="Old subject", body="Old body.")
    run_lead(LEAD, workspace=tmp_path, earlier=found, rewrite=ask, on_event=events.append)
    assert [e.attempt for e in events if (e.step, e.state) == ("write", "finished")] == [1, 2, 3]
    feedback = seen["email_review_task"]["rewrite_feedback"]
    # The last draft still knows what was asked, as well as why the one before it was rejected.
    for part in ("Make it shorter", "Old subject", "Old body.", "Shorten it."):
        assert part in feedback
    assert seen["email_review_task"]["min_words"] == 80


def test_the_engines_own_drafts_keep_their_length(fake_crews, tmp_path):
    seen = fake_crews()
    run_lead(LEAD, workspace=tmp_path)
    for task in ("email_review_task", "validation_verdict_task"):
        assert (seen[task]["min_words"], seen[task]["max_words"]) == (150, 200)


@pytest.mark.parametrize(
    "options", [{"check_only": True}, {"rewrite": Rewrite("n", "s", "b")}, {"service": "Any"}]
)
def test_they_need_the_steps_before_them(tmp_path, options):
    with pytest.raises(ValueError, match="starts from"):
        run_lead(LEAD, workspace=tmp_path, earlier={"research": {}}, **options)


def test_each_line_is_traced_once_the_email_is_settled(fake_crews, tmp_path, monkeypatch):
    seen = fake_crews(passes_on=2)
    events = []
    run_lead(LEAD, workspace=tmp_path, on_event=events.append)
    [traced] = [e for e in events if e.state == "traced"]
    assert (traced.step, traced.attempt) == ("check", 2)
    assert events[-1] is traced
    [line] = traced.data["lines"]
    assert line["text"] == "Your clinics — all of them — need faster intake."
    assert line["evidence"] == {
        "kind": "fact",
        "text": "Northwind Clinics runs outpatient sites",
        "source": "https://northwindclinics.example/about",
    }
    assert line["pain"] is None  # There is no pain 99.
    assert seen["email_trace_task"]["lines"] == "1. " + line["text"]


def test_a_failed_trace_doesnt_fail_the_run(fake_crews, tmp_path, monkeypatch, caplog):
    fake_crews()
    monkeypatch.setattr("leads_analyzer.flows.leads_flow.resolve", lambda *_: 1 / 0)
    assert run_lead(LEAD, workspace=tmp_path).email_passed
    assert "Couldn't trace" in caplog.text


def test_leading_with_another_service_rewrites_the_email_around_it(fake_crews, tmp_path, found):
    seen = fake_crews(passes_on=9)
    del found["write"]
    events = []
    name = "Investor Readiness Program™"
    state = run_lead(LEAD, workspace=tmp_path, earlier=found, service=name, on_event=events.append)

    assert _outline(events)[:3] == [
        ("rank", "finished", None), ("match", "finished", None), ("write", "started", 1),
    ]
    rank, match = events[0].data, events[1].data
    assert rank["chosen"] and match["chosen"]
    assert rank["lead_pain"]["pain"] == "No growth story"
    assert match["headline_service"]["service_name"] == state.headline_service == name
    assert [s["service_name"] for s in match["shortlist"]] == ["Revenue Engine™"]
    asked = seen["email_review_task"]
    assert asked["headline_service"] == name and "No growth story" in asked["lead_pain"]
    assert "They are raising." in asked["lead_with_pitch"]
    # A new email, so the usual length holds, and it doesn't try forever.
    assert asked["min_words"] == 150
    assert [e.attempt for e in events if (e.step, e.state) == ("write", "finished")] == [1, 2, 3]
    # What the earlier run found isn't changed.
    assert found["match"]["headline_service"]["service_name"] == "Revenue Engine™"


@pytest.mark.parametrize("name", ["Revenue Engine™", "Market Mapper™"])
def test_only_another_shortlisted_service_can_lead(tmp_path, fake_crews, found, name):
    del found["write"]
    with pytest.raises(ValueError, match="already leads|isn't on the shortlist"):
        run_lead(LEAD, workspace=tmp_path, earlier=found, service=name)


def test_the_email_is_about_the_pain_its_service_treats(fake_crews, tmp_path, monkeypatch):
    seen = fake_crews()
    real = Crew.kickoff

    def kickoff(self, inputs=None, **more):
        result = real(self, inputs=inputs, **more)
        if self.tasks[-1].name == "service_recommendation_task":
            # Recommends the service for the other pain, and shortlists nothing for the lead one.
            other = result.pydantic.shortlist[1]
            result.pydantic.headline_service, result.pydantic.shortlist = other, [other]
        return result

    monkeypatch.setattr(Crew, "kickoff", kickoff)
    events = []
    run_lead(LEAD, workspace=tmp_path, on_event=events.append)
    asked = seen["email_review_task"]
    assert asked["headline_service"] == "Investor Readiness Program™"
    assert "No growth story" in asked["lead_pain"]
    ranks = [e.data for e in events if (e.step, e.state) == ("rank", "finished")]
    assert [r["lead_pain"]["pain"] for r in ranks] == ["Slow intake", "No growth story"]


def test_researchers_share_the_pages_they_read(monkeypatch):
    """CrewAI 1.15 stopped saving tool results unless a crew asks for it."""
    for key in ("OPENAI_API_KEY", "DEEPSEEK_API_KEY", "SERPER_API_KEY"):
        monkeypatch.setenv(key, "test-key")
    assert ResearchCrew().crew().cache


def test_an_email_with_no_dated_reason_is_kept_and_marked(fake_crews, tmp_path):
    seen = fake_crews()
    events = []
    state = run_lead(LEAD, workspace=tmp_path, on_event=events.append)

    checked = next(e.data for e in events if e.step == "check" and e.state == "finished")
    assert (checked["urgent"]["verdict"], checked["urgent"]["evidence"]) == ("none", "No dated reason found.")
    assert checked["as_judged"]["urgent"]["verdict"] == "pass"
    assert checked["passed"] and state.email_passed and state.email_iteration == 1
    assert state.recent_signals == ""  # "No recent signals found." isn't one.
    for task in ("email_review_task", "validation_verdict_task"):
        assert seen[task]["timing_rule"].startswith("NO DATED REASON")


@pytest.mark.parametrize("crew, task", [(EmailDrafterCrew, "email_review_task"), (EmailValidatorCrew, "validation_verdict_task")])
def test_the_writer_and_checker_get_everything_their_instructions_ask_for(crew, task, fake_crews, tmp_path):
    seen = fake_crews()
    run_lead(LEAD, workspace=tmp_path)
    text = "\n".join(f"{t.description}\n{t.expected_output}" for t in crew().crew().tasks)
    assert "{timing_rule}" in text
    assert set(re.findall(r"\{([a-z_]+)\}", text)) <= set(seen[task])
