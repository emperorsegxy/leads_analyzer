from pathlib import Path

import yaml

from leads_analyzer.flows.leads_flow import LeadsAnalyzerFlow
from leads_analyzer.main import SAMPLE_LEAD
from leads_analyzer.pipeline_logic import research_inputs


QUALIFICATION_CONFIG = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "leads_analyzer"
    / "crews"
    / "qualification_crew"
    / "config"
)


def _qualification_yaml(filename: str) -> dict:
    return yaml.safe_load((QUALIFICATION_CONFIG / filename).read_text(encoding="utf-8"))


def _qualification_prompt_text() -> str:
    agents = _qualification_yaml("agents.yaml")
    tasks = _qualification_yaml("tasks.yaml")
    return yaml.safe_dump({"agents": agents, "tasks": tasks}).lower()


def test_qualification_prompts_treat_startups_smes_and_growth_potential_as_in_profile():
    text = _qualification_prompt_text()
    for phrase in (
        "startups",
        "small companies",
        "mid-sized companies",
        "growth potential",
        "smes",
    ):
        assert phrase in text, f"missing in-profile language: {phrase}"
    assert "typically about 20–500 employees" not in text
    assert "growth-stage or scaling smes, typically about 20" not in text


def test_qualification_prompts_do_not_penalise_small_scale_or_undisclosed_funding_alone():
    text = _qualification_prompt_text()
    assert "small scale" in text
    assert "undisclosed funding" in text
    assert "not, by itself, a reason" in text
    assert "premium engagement" not in text
    assert "gbp 500" in text


def test_qualification_prompts_keep_a_fail_path_for_no_commercial_motion():
    text = _qualification_prompt_text()
    assert "no commercial motion" in text
    assert "clearly cannot use any 3gs service" in text
    assert "still fail" in text or "can still fail" in text or "still able to fail" in text


def test_qualification_icp_is_not_limited_to_fintech_psp_saas():
    icp_task = _qualification_yaml("tasks.yaml")["icp_and_growth_task"]["description"].lower()
    assert "fintech/psp/saas is one buyer group, not the whole icp" in icp_task
    assert "16–20: tight fit (fintech/psp/saas/b2b services" not in icp_task
    assert "{service_catalogue}" in icp_task


def test_qualification_keeps_threshold_gate_and_twelve_month_window():
    tasks = _qualification_yaml("tasks.yaml")
    combined = " ".join(task["description"] for task in tasks.values()).lower()
    assert "within 12 months of {today}" in combined
    assert "total_score >= {threshold}" in combined

    flow = LeadsAnalyzerFlow()
    assert flow.state.threshold == 60
    assert SAMPLE_LEAD["threshold"] == 60

    inputs = research_inputs(flow.state)
    assert "service_catalogue" in inputs
    assert "threshold" in inputs
