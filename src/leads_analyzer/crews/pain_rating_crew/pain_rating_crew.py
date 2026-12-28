from pydantic import BaseModel
from crewai import Agent, Crew, Process, Task
from crewai.agents.agent_builder.base_agent import BaseAgent
from crewai.project import CrewBase, agent, crew, task


class ScoredPain(BaseModel):
    """One pain with the agents' own scores, before any sums."""

    id: str = ""
    pain: str
    category: str                   # operational or strategic
    severity: int                   # these six are 1-10
    urgency: int
    cost_of_inaction: int
    service_fit: int
    addressability: int
    competitive_advantage: int
    matching_services: list[str]
    opening_case: str               # why naming this pain would start a conversation
    worth_opening_with: bool
    defer_reason: str               # empty unless we can't credibly address it
    conversation_note: str          # how to handle it if raised, empty unless deferred


class PainScores(BaseModel):
    pains: list[ScoredPain]
    strategic_note: str


class RatedPain(BaseModel):
    id: str = ""
    pain: str
    category: str                   # operational or strategic
    buyer_impact_score: float       # 1-10, average of severity/urgency/cost_of_inaction
    service_opportunity_score: float  # 1-10, average of service_fit/addressability/competitive_advantage
    priority_score: float           # weighted: (buyer * 0.55) + (opportunity * 0.45)
    matching_services: list[str]
    urgency: int | None = None      # missing from runs made before it was kept
    service_fit: int | None = None  # the same


class PassedOverPain(BaseModel):
    id: str = ""
    pain: str
    reason: str                     # which rule kept it from leading


class DeferredPain(BaseModel):
    id: str = ""
    pain: str
    reason: str                     # why we cannot credibly address it
    conversation_note: str          # how to handle it if raised by the buyer


class PainPriorityMap(BaseModel):
    """The step's result. `lead_pain.rank_pains` works it out from the agents' scores."""

    ranked_pain_points: list[RatedPain]
    lead_pain: RatedPain
    lead_pain_reasoning: str
    pains_to_defer: list[DeferredPain]
    # Pains with a higher priority than the lead pain.
    passed_over: list[PassedOverPain] = []
    strategic_note: str
    # The agents' own scores, so a rerun can keep them. Empty on older runs.
    scores: list[ScoredPain] = []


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
            output_pydantic=PainScores,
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
