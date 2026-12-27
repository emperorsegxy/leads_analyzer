from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import yaml

from leads_analyzer.catalogue import (
    collect_pain_descriptions,
    dedupe_service_metadata,
    format_catalogue_for_prompt,
    lookup_matching_services,
    stringify_service_metadata,
)
from leads_analyzer.crews.email_validator_crew.email_validator_crew import (
    CriteriaCheck,
    ValidationResult,
)
from leads_analyzer.crews.pain_points_crew.pain_points_crew import PainPoint
from leads_analyzer.crews.qualification_crew.qualification_crew import (
    CriterionScore,
    LeadScore,
)
from leads_analyzer.flows.leads_flow import LeadsAnalyzerFlow
from leads_analyzer.pipeline_logic import (
    MAX_EMAIL_ITERATIONS,
    email_body_word_count,
    email_passes,
    email_quality_key,
    extract_research_report,
    format_cost_summary,
    format_pain_lines,
    is_deepseek_peak,
    is_qualified,
    qualification_total,
)
from pinecone_setup import get_pinecone_api_key


def _criterion(score: int) -> CriterionScore:
    return CriterionScore(score=score, rationale="evidence")


def _lead_score(**overrides) -> LeadScore:
    payload = dict(
        icp_fit=_criterion(12),
        budget_signal=_criterion(12),
        timing_signal=_criterion(12),
        decision_maker_access=_criterion(12),
        growth_indicators=_criterion(12),
        total_score=40,
        threshold=60,
        qualified=True,
        reasoning="model claimed a pass",
    )
    payload.update(overrides)
    return LeadScore(**payload)


def test_lead_score_ignores_model_qualified_flag_when_total_is_below_threshold():
    score = _lead_score()
    assert score.total_score == 60
    # 12*5 = 60, so this one actually qualifies after recompute.
    assert score.qualified is True

    failing = _lead_score(
        icp_fit=_criterion(8),
        budget_signal=_criterion(8),
        timing_signal=_criterion(8),
        decision_maker_access=_criterion(8),
        growth_indicators=_criterion(8),
        total_score=40,
        qualified=True,
        threshold=60,
    )
    assert failing.total_score == 40
    assert failing.qualified is False
    assert qualification_total(failing) == 40
    assert is_qualified(failing, 60) is False


def test_qualification_uses_threshold_from_flow_not_model_flag():
    score = SimpleNamespace(
        icp_fit=SimpleNamespace(score=10),
        budget_signal=SimpleNamespace(score=10),
        timing_signal=SimpleNamespace(score=10),
        decision_maker_access=SimpleNamespace(score=10),
        growth_indicators=SimpleNamespace(score=10),
        total_score=90,
        qualified=True,
    )
    assert qualification_total(score) == 50
    assert is_qualified(score, 60) is False
    assert is_qualified(score, 50) is True


def test_collect_pain_descriptions_uses_structured_objects_not_formatted_strings():
    operational = [
        SimpleNamespace(description="Settlement files arrive a day late"),
        {"description": "Support tickets bounce between Lagos and Accra"},
    ]
    strategic = [SimpleNamespace(description="Cross-border licensing is slowing launch")]
    descriptions = collect_pain_descriptions(operational, strategic)
    assert descriptions == [
        "Settlement files arrive a day late",
        "Support tickets bounce between Lagos and Accra",
        "Cross-border licensing is slowing launch",
    ]


def test_stringify_service_metadata_omits_index_bookkeeping_fields():
    text = stringify_service_metadata({
        "product_name": "Revenue Engine™",
        "business_line": "Commercial Growth Partnership",
        "target_buyer": "B2B Companies",
        "core_value": "High-performance sales pipeline generation",
        "product_json": "{\"secret\": true}",
        "content_hash": "abc123",
        "source_pages": [14, 16],
        "deliverables": ["Pipeline generation"],
        "billing_type": "monthly",
    })
    assert "Revenue Engine™" in text
    assert "Commercial Growth Partnership" in text
    assert "product_json" not in text
    assert "content_hash" not in text
    assert "source_pages" not in text
    assert "abc123" not in text


def test_dedupe_service_metadata_keeps_first_product():
    items = [
        {"product_name": "Market Mapper™", "core_value": "one"},
        {"product_name": "market mapper™", "core_value": "two"},
        {"product_name": "Partner Finder™", "core_value": "three"},
    ]
    unique = dedupe_service_metadata(items)
    assert [item["product_name"] for item in unique] == ["Market Mapper™", "Partner Finder™"]


def test_local_catalogue_fallback_lists_3gs_products_not_generic_consulting():
    text = format_catalogue_for_prompt()
    assert "Google My Name™" in text
    assert "Fintech Market Access™" in text
    assert "Growth Strategy Consulting" not in text
    assert "product_json" not in text


class _Match:
    def __init__(self, score, metadata):
        self.score = score
        self.metadata = metadata


class _Query:
    def __init__(self, matches):
        self.matches = matches


class _Index:
    def __init__(self, matches):
        self._matches = matches
        self.queries = []

    def query(self, vector, top_k, include_metadata):
        self.queries.append(vector)
        return _Query(self._matches)


def test_lookup_searches_each_pain_and_falls_back_when_scores_are_low():
    index = _Index([
        _Match(0.11, {"product_name": "Revenue Engine™"}),
    ])
    matches, source = lookup_matching_services(
        ["late settlement files", "weak partner coverage"],
        embed_fn=lambda docs: [0.1, 0.2],
        index=index,
    )
    assert len(index.queries) == 2
    assert matches == []
    assert source == "local_fallback"


def test_lookup_dedupes_hits_across_pains():
    index = _Index([
        _Match(0.91, {"product_name": "Revenue Engine™", "business_line": "Growth"}),
        _Match(0.88, {"product_name": "Revenue Engine™", "business_line": "Growth"}),
    ])
    matches, source = lookup_matching_services(
        ["pipeline is unpredictable"],
        embed_fn=lambda docs: [0.1],
        index=index,
    )
    assert source == "pinecone"
    assert len(matches) == 1


def _check(verdict: str, score: int = 8) -> CriteriaCheck:
    return CriteriaCheck(verdict=verdict, score=score, evidence="line", feedback="")


def _validation(**overrides) -> ValidationResult:
    payload = dict(
        iteration=1,
        verdict="failed",
        grounded=_check("pass"),
        warm=_check("pass"),
        genuinely_human=_check("pass"),
        kind=_check("pass"),
        brief=_check("pass"),
        on_business=_check("pass"),
        specific=_check("pass"),
        urgent=_check("pass"),
        style=_check("pass"),
        positive_notes=["specific hook"],
        blocking_issues=[],
        rewrite_direction="",
        residual_issues=[],
    )
    payload.update(overrides)
    return ValidationResult(**payload)


def test_email_passes_when_blocking_criteria_pass_and_two_tone_criteria_pass():
    validation = _validation(warm=_check("fail", 4), verdict="failed")
    assert email_passes(validation) is True
    assert validation.passed is True
    assert validation.should_retry is False


def test_email_fails_when_a_blocking_criterion_fails():
    validation = _validation(grounded=_check("fail", 3), verdict="passed")
    assert email_passes(validation) is False
    assert validation.should_retry is True


def test_best_draft_prefers_higher_quality_over_later_iteration():
    weaker_later = _validation(
        grounded=_check("fail", 2),
        specific=_check("fail", 3),
        iteration=5,
    )
    stronger_earlier = _validation(
        warm=_check("fail", 5),
        iteration=2,
    )
    assert email_quality_key(stronger_earlier) > email_quality_key(weaker_later)


def test_extract_research_report_uses_named_task_output_not_final_raw():
    result = SimpleNamespace(
        raw='{"recent_signals": "short summary"}',
        tasks_output=[
            SimpleNamespace(name="research_report_task", raw="# Company Overview\nPaystack..."),
            SimpleNamespace(name="recent_signals_task", raw='{"recent_signals": "short summary"}'),
        ],
    )
    assert "Company Overview" in extract_research_report(result)
    assert "short summary" not in extract_research_report(result)


def test_cost_summary_uses_blended_deepseek_and_gpt_rates():
    offpeak = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)  # Thursday, not peak
    peak = datetime(2026, 12, 24, 7, 0, tzinfo=timezone.utc)
    assert is_deepseek_peak(offpeak) is False
    assert is_deepseek_peak(peak) is True
    offpeak_text = format_cost_summary(1_000_000, 1_000_000, 2_000_000, 3, now=offpeak)
    peak_text = format_cost_summary(1_000_000, 1_000_000, 2_000_000, 3, now=peak)
    assert "DeepSeek" in offpeak_text
    assert "gpt-4o-mini" in offpeak_text
    assert "estimate" in offpeak_text
    assert offpeak_text != peak_text


def test_pinecone_api_key_accepts_both_env_names(monkeypatch):
    monkeypatch.delenv("PINECONE_API_KEY", raising=False)
    monkeypatch.delenv("PINE_CONE_API_KEY", raising=False)
    assert get_pinecone_api_key() is None
    monkeypatch.setenv("PINE_CONE_API_KEY", "legacy-key")
    assert get_pinecone_api_key() == "legacy-key"
    monkeypatch.setenv("PINECONE_API_KEY", "canonical-key")
    assert get_pinecone_api_key() == "canonical-key"


def test_pain_lines_keep_evidence_and_catalogue_tags():
    pain = PainPoint(
        description="Leads go cold",
        urgency="high",
        consequence="lost revenue",
        evidence_type="observed",
        source_signal="SDR job posting",
        catalogue_relevance="outside catalogue",
    )
    assert format_pain_lines([pain], "consequence") == (
        "- Leads go cold [urgency: high] [evidence: observed — SDR job posting] "
        "[catalogue: outside catalogue] — consequence: lost revenue"
    )


def test_flow_loads_full_catalogue_unless_one_is_provided():
    flow = LeadsAnalyzerFlow()
    flow._load_service_catalogue()
    assert flow.state.service_catalogue == format_catalogue_for_prompt()
    assert flow.state.catalogue_source == "3gs_catalogue"

    custom = LeadsAnalyzerFlow()
    custom.state.service_catalogue = "Custom service"
    custom._load_service_catalogue()
    assert custom.state.service_catalogue == "Custom service"
    assert custom.state.catalogue_source == "provided"


def _crew_yaml(crew_name: str, filename: str) -> dict:
    path = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "leads_analyzer"
        / "crews"
        / crew_name
        / "config"
        / filename
    )
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_validator_prompts_state_the_iteration_limit():
    prompts = _crew_yaml("email_validator_crew", "tasks.yaml")
    text = str(prompts["criteria_check_task"]) + str(prompts["validation_verdict_task"])
    assert f"of {MAX_EMAIL_ITERATIONS})" in text
    assert f"{{iteration}} / {MAX_EMAIL_ITERATIONS}" in text
    assert "of 5)" not in text
    assert "{iteration} / 5" not in text


def test_drafter_and_validator_see_tagged_pain_lists():
    tagged_operational = (
        "- Leads go cold [urgency: high] [evidence: observed — SDR job posting] "
        "[catalogue: outside catalogue] — consequence: lost revenue"
    )
    tagged_strategic = (
        "- Cross-border licensing is slowing launch [urgency: high] "
        "[evidence: inferred — inferred from expansion notes] "
        "[catalogue: maps to Fintech Market Access™] — driver: growth"
    )
    flow = LeadsAnalyzerFlow()
    flow.state.operational_pain_points = tagged_operational
    flow.state.strategic_pain_points = tagged_strategic
    flow.state.lead_pain = "Leads go cold"
    email = SimpleNamespace(subject_line="Subject", body="Body", word_count=160)

    drafter_inputs = flow._email_drafter_inputs("", [], [])
    validator_inputs = flow._email_validator_inputs(email, 1)
    for inputs in (drafter_inputs, validator_inputs):
        assert inputs["operational_pain_points"] == tagged_operational
        assert inputs["strategic_pain_points"] == tagged_strategic
        assert "[evidence: observed — SDR job posting]" in inputs["operational_pain_points"]
        assert "[catalogue: outside catalogue]" in inputs["operational_pain_points"]
        assert "[evidence: inferred — inferred from expansion notes]" in inputs["strategic_pain_points"]
        assert "[catalogue: maps to Fintech Market Access™]" in inputs["strategic_pain_points"]

    drafter_tasks = str(_crew_yaml("email_drafter_crew", "tasks.yaml"))
    validator_tasks = str(_crew_yaml("email_validator_crew", "tasks.yaml"))
    for text in (drafter_tasks, validator_tasks):
        assert "{operational_pain_points}" in text
        assert "{strategic_pain_points}" in text
        assert "{citation_notes}" in text
        assert "{fact_conflicts}" in text
        assert "{today}" in text
        assert "{recency_notes}" in text
        assert "[unverified]" in text
        assert "[source:" in text

    drafter_placeholders = set()
    for section in _crew_yaml("email_drafter_crew", "tasks.yaml").values():
        drafter_placeholders.update(_placeholders(section))
    for section in _crew_yaml("email_drafter_crew", "agents.yaml").values():
        drafter_placeholders.update(_placeholders(section))
    missing_drafter = drafter_placeholders - set(drafter_inputs)
    assert missing_drafter == set()

    validator_placeholders = set()
    for section in _crew_yaml("email_validator_crew", "tasks.yaml").values():
        validator_placeholders.update(_placeholders(section))
    for section in _crew_yaml("email_validator_crew", "agents.yaml").values():
        validator_placeholders.update(_placeholders(section))
    missing_validator = validator_placeholders - set(validator_inputs)
    assert missing_validator == set()


def test_drafter_and_validator_see_topics_to_leave_out():
    flow = LeadsAnalyzerFlow()
    flow.state.pains_to_defer = "- CBN card concentration cap: no matching service"
    flow.state.services_to_avoid = "- Competitor Radar™"
    email = SimpleNamespace(subject_line="Subject", body="Body", word_count=160)

    for inputs in (
        flow._email_drafter_inputs("", [], []),
        flow._email_validator_inputs(email, 1),
    ):
        assert inputs["pains_to_defer"] == flow.state.pains_to_defer
        assert inputs["services_to_avoid"] == flow.state.services_to_avoid

    drafter_tasks = _crew_yaml("email_drafter_crew", "tasks.yaml")
    validator_tasks = _crew_yaml("email_validator_crew", "tasks.yaml")
    for task in drafter_tasks.values():
        assert "{pains_to_defer}" in task["description"]
    for task in validator_tasks.values():
        assert "{pains_to_defer}" in task["description"]
    assert "{services_to_avoid}" in drafter_tasks["email_draft_task"]["description"]
    assert "{services_to_avoid}" in validator_tasks["criteria_check_task"]["description"]


def test_word_count_excludes_greeting_and_sign_off():
    body = (
        "Hi Shola,\n\n"
        "One two three four five.\n\n"
        "Six seven — eight nine ten?\n\n"
        "Hakeem Sadiku\n"
        "3GS Network"
    )
    assert email_body_word_count(body, ("Hakeem Sadiku", "", "3GS Network")) == 10


def test_word_count_drops_closer_and_combined_signature_line():
    body = "Dear Adebayo,\n\nOne two three.\n\nBest,\nHakeem Sadiku, Founder, 3GS Network"
    assert email_body_word_count(body, ("Hakeem Sadiku", "Founder", "3GS Network")) == 3


def test_word_count_keeps_body_lines_that_mention_the_sender_company():
    body = "Hi Shola,\n\nAt 3GS Network we map handoffs.\n\nHakeem Sadiku"
    assert email_body_word_count(body, ("Hakeem Sadiku", "", "3GS Network")) == 6


def test_drafter_urgency_rule_is_not_tied_to_a_previous_lead():
    text = str(_crew_yaml("email_drafter_crew", "tasks.yaml")["email_draft_task"])
    assert "three markets simultaneously" not in text
    assert "lending products in Ghana" not in text


def _placeholders(value) -> set[str]:
    import re

    found: set[str] = set()
    if isinstance(value, dict):
        for item in value.values():
            found.update(_placeholders(item))
    elif isinstance(value, list):
        for item in value:
            found.update(_placeholders(item))
    elif isinstance(value, str):
        found.update(re.findall(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}", value))
    return found


def test_no_agent_uses_a_retired_model():
    from importlib.resources import files

    configs = [crew / "config" / "agents.yaml" for crew in (files("leads_analyzer") / "crews").iterdir()]
    texts = [config.read_text(encoding="utf-8") for config in configs if config.is_file()]
    assert any("deepseek/deepseek-flash" in text for text in texts)
    assert not [text for text in texts if "deepseek-v4-flash" in text]
