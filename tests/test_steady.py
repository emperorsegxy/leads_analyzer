"""A rerun gives the same score, pains, ranking and offer until something they rest on changes."""

import copy
import json
from types import SimpleNamespace

import pytest
from crewai import LLM, Crew
from test_runner import LEAD as NORTHWIND
from test_runner import REPORT, _finished, _pain, _results

from leads_analyzer import steady
from leads_analyzer.crews.pain_points_crew.pain_points_crew import BuyerPainProfile
from leads_analyzer.crews.pain_rating_crew.pain_rating_crew import PainScores
from leads_analyzer.crews.qualification_crew.qualification_crew import LeadScore
from leads_analyzer.crews.researcher_crew.research_crew import RecentSignals
from leads_analyzer.flows.leads_flow import _least_random
from leads_analyzer.runner import run_lead

LEAD = {**NORTHWIND, "today": "2026-12-28"}
SITE = "https://northwindclinics.example"
OPENED = f"- Northwind Clinics opened a dental clinic in Karen [date: 2026-11-10] [source: {SITE}/news/karen]"
HIRING = f"- Northwind Clinics advertised for a patient billing manager [date: 2026-12-04] [source: {SITE}/jobs/billing]"
SCORING = {
    "qualify": "qualification_score_task",
    "pains": "pain_points_synthesis_task",
    "rank": "pain_priority_task",
    "match": "service_recommendation_task",
}
INTAKE = "Patient intake forms are retyped at every outpatient branch before appointments start"
GROWTH = "Investors cannot follow the growth story behind another clinic opening"
BILLING = "Patient billing queries wait because the billing manager role is still being advertised"


def _found(text, source="inferred"):
    return {
        "description": text, "urgency": "high", "consequence": "It costs time.", "evidence_type": "inferred",
        "source_signal": source, "catalogue_relevance": "maps to Revenue Engine",
    }


@pytest.fixture
def run(monkeypatch, tmp_path):
    """Runs a lead with prepared answers. Returns the results, the events and what each crew was asked."""
    for key in ("OPENAI_API_KEY", "DEEPSEEK_API_KEY", "SERPER_API_KEY"):
        monkeypatch.setenv(key, "test-key")
    monkeypatch.setattr("leads_analyzer.flows.leads_flow.read_by_code", lambda lead, seen: [])
    count = iter(range(100))

    def go(signals="", report=REPORT, score=16, pains=(INTAKE, GROWTH), urgency=8, recheck=None, lead=LEAD, previous=None, **options):
        answers, asked = _results(80, 1), {}
        criterion = {"score": score, "rationale": f"Worth {score}."}
        answers |= {
            "recent_signals_task": lambda n: RecentSignals(recent_signals=signals or "No recent signals found."),
            "qualification_score_task": lambda n: LeadScore(
                **dict.fromkeys(
                    ("icp_fit", "budget_signal", "timing_signal", "decision_maker_access", "growth_indicators"), criterion
                ),
                total_score=0, threshold=60, qualified=True, reasoning="Because.",
            ),
            "pain_points_synthesis_task": lambda n: BuyerPainProfile(
                buyer_context="Runs clinics.", operational_pain_points=[_found(text) for text in pains],
                strategic_pain_points=[], primary_trigger="Growth", messaging_angle="Intake", discovery_questions=[],
            ),
            "pain_priority_task": lambda n: PainScores(
                pains=[_pain(text, "Revenue Engine™", urgency=urgency) for text in pains], strategic_note="",
            ),
        }

        def kickoff(self, inputs=None, **_):
            last = self.tasks[-1].name
            asked[last] = inputs
            return SimpleNamespace(
                pydantic=answers[last](1), raw=report, token_usage=None,
                tasks_output=[SimpleNamespace(name="research_report_task", raw=report)],
            )

        monkeypatch.setattr(Crew, "kickoff", kickoff)
        monkeypatch.setattr(
            "leads_analyzer.flows.leads_flow.recheck_earlier_links", lambda *a, **k: recheck or {"kept": [], "gone": []}
        )
        events = []
        run_lead(lead, workspace=tmp_path / str(next(count)), on_event=events.append, previous=previous, **options)
        return SimpleNamespace(data=_finished(events), events=events, asked=asked)

    return go


def _names(found):
    return [pain["description"] for pain in found["pains"]["operational_pain_points"]]


def _different():
    """The same facts, from agents that word and score everything another way."""
    return {"score": 13, "pains": ("Booking reminders go out late", "Suppliers wait for payment"), "urgency": 9}


def test_nothing_new_keeps_the_score_pains_ranking_and_offer(run):
    first = run(OPENED)
    assert first.data["research"]["compared"]["state"] == "first"
    again = run(OPENED.replace("opened a dental clinic", "has now opened its dental clinic"), previous=first.data, **_different())
    assert again.data["research"]["compared"]["state"] == "same"
    for step, task in SCORING.items():
        assert task not in again.asked, step
        assert again.data[step].pop("kept") is True
        assert again.data[step] == first.data[step]
    # The agents that write still run, from the research those pains were written from.
    assert "email_review_task" in again.asked
    assert again.data["research"]["recent_signals"] == first.data["research"]["recent_signals"]


def test_it_stays_the_same_run_after_run(run):
    first = run(OPENED)
    last = first
    for _ in range(3):
        last = run(OPENED, previous=json.loads(json.dumps(last.data)), **_different())
    assert last.data["match"]["headline_service"] == first.data["match"]["headline_service"]
    assert _names(last.data) == _names(first.data)


def test_a_fresh_start_judges_everything_again(run):
    run(OPENED)
    fresh = run(OPENED, **_different())
    assert set(SCORING.values()) <= set(fresh.asked)
    assert fresh.data["qualify"]["total_score"] == 65
    assert "kept" not in fresh.data["qualify"]


def test_new_news_adds_to_the_pains_and_leaves_the_others_alone(run):
    first = run(OPENED)
    reworded = "Patient intake forms get retyped at each outpatient branch before appointments can start"
    again = run(
        f"{OPENED}\n{HIRING}", previous=first.data, score=13, urgency=4,
        pains=(BILLING, reworded, "Suppliers wait for payment"),
    )
    compared = again.data["research"]["compared"]
    assert compared["state"] == "changed"
    assert [item["url"] for item in compared["new"]] == [f"{SITE}/jobs/billing"]
    # Word for word as before, the new one added, and the one that came from nowhere left out.
    assert _names(again.data) == [INTAKE, GROWTH, BILLING]
    assert [p["id"] for p in again.data["pains"]["operational_pain_points"]] == ["pain_1", "pain_2", "pain_3"]
    before = {p["id"]: p["priority_score"] for p in first.data["rank"]["ranked_pain_points"]}
    after = {p["id"]: p["priority_score"] for p in again.data["rank"]["ranked_pain_points"]}
    assert {id: after[id] for id in before} == before and "pain_3" in after
    # The same pain leads, so the same service does.
    assert "service_recommendation_task" not in again.asked
    assert again.data["match"]["headline_service"] == first.data["match"]["headline_service"]
    # News doesn't change who the contact is or what kind of company it is.
    assert again.data["qualify"]["decision_maker_access"]["score"] == again.data["qualify"]["icp_fit"]["score"] == 16
    assert again.data["qualify"]["timing_signal"]["score"] == 13
    for task in ("qualification_score_task", "pain_points_synthesis_task"):
        assert "patient billing manager" in again.asked[task]["earlier_result"]
    assert INTAKE in again.asked["pain_points_synthesis_task"]["earlier_result"]


def test_a_new_pain_can_take_the_lead_and_bring_its_own_service(run):
    first = run(OPENED, urgency=7)
    again = run(f"{OPENED}\n{HIRING}", previous=first.data, urgency=10, pains=(BILLING, INTAKE, GROWTH))
    assert again.data["rank"]["lead_pain"]["pain"] == BILLING
    assert "service_recommendation_task" in again.asked


def test_a_pain_goes_when_the_news_behind_it_cannot_be_confirmed(run):
    first = run(f"{OPENED}\n{HIRING}", pains=(INTAKE, BILLING))
    gone = {"url": f"{SITE}/jobs/billing", "claim": "Advertised for a patient billing manager", "reason": "not found"}
    again = run(OPENED, previous=first.data, pains=(INTAKE, BILLING), recheck={"kept": [], "gone": [gone]})
    assert again.data["research"]["compared"]["gone"][0]["url"] == gone["url"]
    assert _names(again.data) == [INTAKE]


BLOCKED = {"url": f"{SITE}/jobs/billing", "claim": "Northwind Clinics advertised for a patient billing manager", "reason": "page wouldn't open"}


def test_news_that_comes_back_after_its_page_was_blocked_is_not_called_new(run):
    """A real page showed a robot check on one run and opened on the next, and its old news came back as new."""
    first = run(OPENED, recheck={"kept": [], "gone": [BLOCKED]})
    again = run(f"{OPENED}\n{HIRING}", previous=first.data)
    compared = again.data["research"]["compared"]
    # The last results were judged without it, so what it touches is still worked out again.
    assert compared["state"] == "changed"
    assert [item["url"] for item in compared["back"]] == [BLOCKED["url"]]
    assert compared["back"] == compared["new"]
    # Once it's in, the next run has nothing to do.
    assert run(f"{OPENED}\n{HIRING}", previous=again.data).data["research"]["compared"]["state"] == "same"


def test_news_one_run_missed_is_still_known_two_runs_later(run):
    first = run(OPENED)
    second = run(HIRING, previous=first.data)  # Changed, and it didn't find the first news.
    third = run(f"{OPENED}\n{HIRING}", previous=second.data)
    assert [item["url"] for item in third.data["research"]["compared"]["back"]] == [f"{SITE}/news/karen"]


def test_other_news_on_a_page_that_was_blocked_is_still_new(run):
    other = f"- Northwind Clinics closed its Nakuru pharmacy branch [date: 2026-12-10] [source: {BLOCKED['url']}]"
    first = run(OPENED, recheck={"kept": [], "gone": [BLOCKED]})
    compared = run(f"{OPENED}\n{other}", previous=first.data).data["research"]["compared"]
    assert (len(compared["new"]), compared["back"]) == (1, [])


def test_news_that_was_wrong_is_forgotten(run):
    first = run(OPENED, recheck={"kept": [], "gone": [{**BLOCKED, "reason": "not supported"}]})
    assert first.data["research"]["basis"]["known"] == []


def test_news_a_search_missed_is_not_a_change(run):
    first = run(f"{OPENED}\n{HIRING}")
    again = run(OPENED, previous=first.data, **_different())
    assert again.data["research"]["compared"]["state"] == "same"
    assert _names(again.data) == _names(first.data)


@pytest.mark.parametrize("change", ["rules", "lead", "catalogue"])
def test_new_rules_details_or_services_start_again(run, monkeypatch, change):
    first = run(OPENED)
    lead = LEAD
    if change == "rules":
        monkeypatch.setattr("leads_analyzer.steady.rules_version", lambda: "newer")
    elif change == "lead":
        lead = {**LEAD, "notes": "They want help with insurers."}
    else:
        lead = {**LEAD, "service_catalogue": "product_name: Revenue Engine™"}
    again = run(OPENED, previous=first.data, lead=lead, **_different())
    assert again.data["research"]["compared"]["state"] == "rules"
    assert set(SCORING.values()) <= set(again.asked)


def test_a_run_from_before_this_was_kept_is_not_reused(run):
    old = copy.deepcopy(run(OPENED).data)
    del old["research"]["basis"]
    again = run(OPENED, previous=old, **_different())
    assert again.data["research"]["compared"]["state"] == "first"
    assert again.data["qualify"]["total_score"] == 65


def test_a_lower_pass_mark_carries_on_from_the_kept_score(run):
    first = run(OPENED, score=11, lead={**LEAD, "threshold": 60})
    assert not first.data["qualify"]["qualified"] and "pains" not in first.data
    again = run(OPENED, previous=first.data, score=19, lead={**LEAD, "threshold": 50})
    assert again.data["qualify"]["total_score"] == 55 and again.data["qualify"]["qualified"]
    assert "qualification_score_task" not in again.asked
    assert "pain_points_synthesis_task" in again.asked


def test_a_service_someone_chose_stays_chosen(run):
    first = run(OPENED)
    chosen = copy.deepcopy(first.data)
    for step in ("rank", "match"):
        chosen[step]["chosen"] = True
    again = run(OPENED, previous=chosen, **_different())
    assert again.data["rank"]["chosen"] and again.data["match"]["chosen"]


# ── What counts as the same ──────────────────────────────────────────


def _news(claim, day="2026-11-10", url="https://news.example/a"):
    return {"claim": claim, "date": day, "url": url}


@pytest.mark.parametrize(
    ("other", "same"),
    [
        (_news("Kora Foods wrote about its new depot"), True),  # The same page and month.
        (_news("Kora Foods has opened a bakery depot in Yaba", "2026-11-28", "https://other.example/b"), True),
        (_news("Kora Foods opened a bakery depot in Ikoyi", url="https://other.example/b"), False),
        (_news("Kora Foods opened a bakery depot in Yaba", "2026-03-01", "https://other.example/b"), False),
        (_news("Kora Foods won a national award", url="https://other.example/b"), False),
    ],
)
def test_the_same_news_is_known_on_another_site_and_in_other_words(other, same):
    assert steady.same_news(_news("Kora Foods opened a bakery depot in Yaba"), other, "Kora Foods") is same


def test_a_new_monthly_figure_on_the_same_page_is_news():
    one = _news("Kora Foods had 515 website visits", "2026-11-01")
    assert not steady.same_news(one, _news("Kora Foods had 940 website visits", "2026-12-01"), "Kora Foods")


@pytest.mark.parametrize(
    ("one", "other", "same"),
    [
        ("11-50 employees", "13", True),
        ("13", "120 people", False),
        ("$1.2 million", "$1,200,000 a year", True),
        ("Seed", "Seed round", True),
        ("Seed", "Series A", False),
    ],
)
def test_facts_are_compared_by_what_they_mean(one, other, same):
    assert steady._same_fact(one, other) is same


def test_a_fact_that_comes_and_goes_is_not_a_change():
    base = {"rules": "r", "lead": "l", "catalogue": "c", "news": []}
    known, missed = {**base, "facts": {"Employees": "13"}}, {**base, "facts": {}}
    assert steady.compare(known, missed, {}, "Kora Foods")["state"] == "same"
    assert steady.carry_facts(known, missed)["facts"] == {"Employees": "13"}
    assert steady.compare(missed, known, {}, "Kora Foods")["facts"] == ["Employees: 13"]


def test_only_sourced_facts_count():
    report = f"- Company size: 13 [source: {SITE}]\n- Annual revenue: $2m [unverified]\n- Funding: Unknown [source: {SITE}]"
    assert steady._known_facts(report) == {"Employees": "13"}


def test_disproved_news_the_agents_found_again_is_left_out():
    lead = {"company_name": "Kora Foods", "company_website": "https://korafoods.example"}
    wrong = {"gone": [
        {"url": "https://other.example/post", "claim": "Kora Foods held a grand opening", "reason": "not about them"},
        {"url": "https://korafoods.example/about", "claim": "Kora Foods runs a managed export programme", "reason": "not supported"},
    ]}
    kept = "- Kora Foods bakes bread [source: https://korafoods.example/about]"
    text = "\n".join([
        "## News",
        "- Celebrated its opening [source: https://other.example/post]",
        "- Runs a managed export programme [source: https://korafoods.example/about]",
        kept,
    ])
    assert steady.drop_disproved(text, wrong, lead) == f"## News\n{kept}"
    blocked = {"gone": [{**wrong["gone"][0], "reason": "page wouldn't open"}]}
    assert steady.drop_disproved(text, blocked, lead) == text


def test_the_scoring_agents_are_as_steady_as_their_model_allows():
    for model in ("gpt-4o-mini", "deepseek/deepseek-flash"):
        llm = LLM(model=model, api_key="test")
        _least_random(llm)
        assert llm.temperature == 0
    _least_random(object())
    fixed = LLM(model="gpt-4o-mini", api_key="test", temperature=0.4)
    _least_random(fixed)
    assert fixed.temperature == 0.4
