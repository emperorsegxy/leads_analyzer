from pydantic import BaseModel, model_validator
from crewai import Agent, Crew, Process, Task
from crewai.agents.agent_builder.base_agent import BaseAgent
from crewai.project import CrewBase, agent, crew, task

from leads_analyzer.paths import crew_output_file


class CriterionScore(BaseModel):
    score: int
    rationale: str


class LeadScore(BaseModel):
    icp_fit: CriterionScore
    budget_signal: CriterionScore
    timing_signal: CriterionScore
    decision_maker_access: CriterionScore
    growth_indicators: CriterionScore
    total_score: int
    threshold: int
    qualified: bool
    reasoning: str

    @model_validator(mode="after")
    def enforce_score_and_threshold(self):
        total = (
            self.icp_fit.score
            + self.budget_signal.score
            + self.timing_signal.score
            + self.decision_maker_access.score
            + self.growth_indicators.score
        )
        self.total_score = total
        self.qualified = total >= self.threshold
        return self


@CrewBase
class QualificationCrew:
    """Lead Qualification Crew"""

    agents: list[BaseAgent]
    tasks: list[Task]

    agents_config = "config/agents.yaml"
    tasks_config = "config/tasks.yaml"

    @agent
    def icp_analyst(self) -> Agent:
        return Agent(
            config=self.agents_config["icp_analyst"],  # type: ignore[index]
            verbose=True,
            inject_date=True,
        )

    @agent
    def signals_analyst(self) -> Agent:
        return Agent(
            config=self.agents_config["signals_analyst"],  # type: ignore[index]
            verbose=True,
            inject_date=True,
        )

    @agent
    def lead_qualifier(self) -> Agent:
        return Agent(
            config=self.agents_config["lead_qualifier"],  # type: ignore[index]
            verbose=True,
            inject_date=True,
        )

    @task
    def icp_and_growth_task(self) -> Task:
        return Task(
            config=self.tasks_config["icp_and_growth_task"],  # type: ignore[index]
        )

    @task
    def signals_analysis_task(self) -> Task:
        return Task(
            config=self.tasks_config["signals_analysis_task"],  # type: ignore[index]
        )

    @task
    def qualification_score_task(self) -> Task:
        return Task(
            config=self.tasks_config["qualification_score_task"],  # type: ignore[index]
            output_pydantic=LeadScore,
            output_file=crew_output_file("qualification_report.md"),
        )

    @crew
    def crew(self) -> Crew:
        """Creates the Qualification Crew"""
        return Crew(
            agents=self.agents,
            tasks=self.tasks,
            process=Process.sequential,
            verbose=True,
        )
