"""Build every crew for real, so config CrewAI rejects fails here and not mid-run."""

import pytest

from leads_analyzer.crews.email_drafter_crew.email_drafter_crew import EmailDrafterCrew
from leads_analyzer.crews.email_tracer_crew.email_tracer_crew import EmailTracerCrew
from leads_analyzer.crews.email_validator_crew.email_validator_crew import EmailValidatorCrew
from leads_analyzer.crews.pain_points_crew.pain_points_crew import PainPointsCrew
from leads_analyzer.crews.pain_rating_crew.pain_rating_crew import PainRatingCrew
from leads_analyzer.crews.qualification_crew.qualification_crew import QualificationCrew
from leads_analyzer.crews.researcher_crew.research_crew import ResearchCrew
from leads_analyzer.crews.service_matching_crew.service_matching_crew import ServiceMatchingCrew


@pytest.mark.parametrize(
    "crew_class",
    [
        ResearchCrew,
        QualificationCrew,
        PainPointsCrew,
        PainRatingCrew,
        ServiceMatchingCrew,
        EmailDrafterCrew,
        EmailValidatorCrew,
        EmailTracerCrew,
    ],
)
def test_crew_builds(crew_class, monkeypatch):
    for key in ("OPENAI_API_KEY", "DEEPSEEK_API_KEY", "SERPER_API_KEY"):
        monkeypatch.setenv(key, "test-key")

    crew = crew_class().crew()

    assert crew.agents
    assert crew.tasks
