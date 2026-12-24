from pydantic import BaseModel
from crewai import Agent, Crew, Process, Task
from crewai.agents.agent_builder.base_agent import BaseAgent
from crewai.project import CrewBase, agent, crew, task
from crewai_tools import SerperDevTool, ScrapeWebsiteTool

from leads_analyzer.paths import output_dir


class PainPoint(BaseModel):
    description: str
    urgency: str          # high / medium / low
    consequence: str
    evidence_type: str    # "observed" | "inferred"
    source_signal: str    # named public signal, or "inferred from [X]"
    catalogue_relevance: str  # "maps to [service name]" | "outside catalogue"


class StrategicPainPoint(BaseModel):
    description: str
    urgency: str          # high / medium / low
    driver: str
    evidence_type: str    # "observed" | "inferred"
    source_signal: str    # named public signal, or "inferred from [X]"
    catalogue_relevance: str  # "maps to [service name]" | "outside catalogue"


class BuyerPainProfile(BaseModel):
    buyer_context: str
    operational_pain_points: list[PainPoint]
    strategic_pain_points: list[StrategicPainPoint]
    primary_trigger: str
    messaging_angle: str
    discovery_questions: list[str]


@CrewBase
class PainPointsCrew:
    """B2B Buyer Pain Points Crew"""

    agents: list[BaseAgent]
    tasks: list[Task]

    agents_config = "config/agents.yaml"
    tasks_config = "config/tasks.yaml"

    @agent
    def buyer_persona_analyst(self) -> Agent:
        return Agent(
            config=self.agents_config["buyer_persona_analyst"],  # type: ignore[index]
            tools=[SerperDevTool(), ScrapeWebsiteTool()],
            verbose=True,
            inject_date=True,
        )

    @agent
    def operational_pain_analyst(self) -> Agent:
        return Agent(
            config=self.agents_config["operational_pain_analyst"],  # type: ignore[index]
            tools=[SerperDevTool(), ScrapeWebsiteTool()],
            verbose=True,
            inject_date=True,
        )

    @agent
    def strategic_pain_analyst(self) -> Agent:
        return Agent(
            config=self.agents_config["strategic_pain_analyst"],  # type: ignore[index]
            tools=[SerperDevTool(), ScrapeWebsiteTool()],
            verbose=True,
            inject_date=True,
        )

    @task
    def buyer_context_task(self) -> Task:
        return Task(
            config=self.tasks_config["buyer_context_task"],  # type: ignore[index]
        )

    @task
    def operational_pain_task(self) -> Task:
        return Task(
            config=self.tasks_config["operational_pain_task"],  # type: ignore[index]
        )

    @task
    def strategic_pain_task(self) -> Task:
        return Task(
            config=self.tasks_config["strategic_pain_task"],  # type: ignore[index]
        )

    @task
    def pain_points_synthesis_task(self) -> Task:
        return Task(
            config=self.tasks_config["pain_points_synthesis_task"],  # type: ignore[index]
            output_pydantic=BuyerPainProfile,
            output_file=str(output_dir() / "pain_points_report.md"),
        )

    @crew
    def crew(self) -> Crew:
        """Creates the Pain Points Crew"""
        return Crew(
            agents=self.agents,
            tasks=self.tasks,
            process=Process.sequential,
            verbose=True,
        )
