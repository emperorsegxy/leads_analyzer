from pydantic import BaseModel
from crewai import Agent, Crew, Process, Task
from crewai.agents.agent_builder.base_agent import BaseAgent
from crewai.project import CrewBase, agent, crew, task

from leads_analyzer.paths import crew_output_file


class ServiceMatch(BaseModel):
    service_name: str
    pain_addressed: str
    # The same id the Pains step gave, such as pain_1. Empty on runs from before ids.
    pain_id: str = ""
    fit_score: int    # 1-10
    impact_score: int  # 1-10
    rationale: str


class ServiceRecommendation(BaseModel):
    headline_service: ServiceMatch
    shortlist: list[ServiceMatch]
    lead_with_pitch: str
    services_to_avoid: list[str]
    recommendation_reasoning: str


@CrewBase
class ServiceMatchingCrew:
    """Service Matching Crew"""

    agents: list[BaseAgent]
    tasks: list[Task]

    agents_config = "config/agents.yaml"
    tasks_config = "config/tasks.yaml"

    @agent
    def catalogue_analyst(self) -> Agent:
        return Agent(
            config=self.agents_config["catalogue_analyst"],  # type: ignore[index]
            verbose=True,
            inject_date=True,
        )

    @agent
    def fit_scorer(self) -> Agent:
        return Agent(
            config=self.agents_config["fit_scorer"],  # type: ignore[index]
            verbose=True,
            inject_date=True,
        )

    @agent
    def solutions_consultant(self) -> Agent:
        return Agent(
            config=self.agents_config["solutions_consultant"],  # type: ignore[index]
            verbose=True,
            inject_date=True,
        )

    @task
    def catalogue_mapping_task(self) -> Task:
        return Task(
            config=self.tasks_config["catalogue_mapping_task"],  # type: ignore[index]
        )

    @task
    def fit_scoring_task(self) -> Task:
        return Task(
            config=self.tasks_config["fit_scoring_task"],  # type: ignore[index]
        )

    @task
    def service_recommendation_task(self) -> Task:
        return Task(
            config=self.tasks_config["service_recommendation_task"],  # type: ignore[index]
            output_pydantic=ServiceRecommendation,
            output_file=crew_output_file("service_recommendation.md"),
        )

    @crew
    def crew(self) -> Crew:
        """Creates the Service Matching Crew"""
        return Crew(
            agents=self.agents,
            tasks=self.tasks,
            process=Process.sequential,
            verbose=True,
        )
