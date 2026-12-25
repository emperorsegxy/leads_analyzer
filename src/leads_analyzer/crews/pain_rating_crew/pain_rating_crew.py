from pydantic import BaseModel
from crewai import Agent, Crew, Process, Task
from crewai.agents.agent_builder.base_agent import BaseAgent
from crewai.project import CrewBase, agent, crew, task

from leads_analyzer.paths import crew_output_file


class RatedPain(BaseModel):
    pain: str
    category: str                   # operational or strategic
    buyer_impact_score: float       # 1-10, average of severity/urgency/cost_of_inaction
    service_opportunity_score: float  # 1-10, average of service_fit/addressability/competitive_advantage
    priority_score: float           # weighted: (buyer * 0.55) + (opportunity * 0.45)
    matching_services: list[str]


class DeferredPain(BaseModel):
    pain: str
    reason: str                     # why we cannot credibly address it
    conversation_note: str          # how to handle it if raised by the buyer


class PainPriorityMap(BaseModel):
    ranked_pain_points: list[RatedPain]
    lead_pain: RatedPain
    lead_pain_reasoning: str
    pains_to_defer: list[DeferredPain]
    strategic_note: str


@CrewBase
class PainRatingCrew:
    """Pain Rating & Prioritisation Crew"""

    agents: list[BaseAgent]
    tasks: list[Task]

    agents_config = "config/agents.yaml"
    tasks_config = "config/tasks.yaml"

    @agent
    def pain_severity_analyst(self) -> Agent:
        return Agent(
            config=self.agents_config["pain_severity_analyst"],  # type: ignore[index]
            verbose=True,
            inject_date=True,
        )

    @agent
    def service_opportunity_analyst(self) -> Agent:
        return Agent(
            config=self.agents_config["service_opportunity_analyst"],  # type: ignore[index]
            verbose=True,
            inject_date=True,
        )

    @agent
    def priority_strategist(self) -> Agent:
        return Agent(
            config=self.agents_config["priority_strategist"],  # type: ignore[index]
            verbose=True,
            inject_date=True,
        )

    @task
    def pain_severity_task(self) -> Task:
        return Task(
            config=self.tasks_config["pain_severity_task"],  # type: ignore[index]
        )

    @task
    def service_opportunity_task(self) -> Task:
        return Task(
            config=self.tasks_config["service_opportunity_task"],  # type: ignore[index]
        )

    @task
    def pain_priority_task(self) -> Task:
        return Task(
            config=self.tasks_config["pain_priority_task"],  # type: ignore[index]
            output_pydantic=PainPriorityMap,
            output_file=crew_output_file("pain_priority_map.md"),
        )

    @crew
    def crew(self) -> Crew:
        """Creates the Pain Rating Crew"""
        return Crew(
            agents=self.agents,
            tasks=self.tasks,
            process=Process.sequential,
            verbose=True,
        )
