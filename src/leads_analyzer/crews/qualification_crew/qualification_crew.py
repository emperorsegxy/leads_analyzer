from pydantic import BaseModel
from crewai import Agent, Crew, Process, Task
from crewai.agents.agent_builder.base_agent import BaseAgent
from crewai.project import CrewBase, agent, crew, task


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
        )

    @agent
    def signals_analyst(self) -> Agent:
        return Agent(
            config=self.agents_config["signals_analyst"],  # type: ignore[index]
            verbose=True,
        )

    @agent
    def lead_qualifier(self) -> Agent:
        return Agent(
            config=self.agents_config["lead_qualifier"],  # type: ignore[index]
            verbose=True,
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
