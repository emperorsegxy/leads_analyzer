from pydantic import BaseModel
from crewai import Agent, Crew, Process, Task
from crewai.agents.agent_builder.base_agent import BaseAgent
from crewai.project import CrewBase, agent, crew, task

from leads_analyzer.page_tool import GuardedScrapeTool
from leads_analyzer.paths import crew_output_file
from leads_analyzer.research_quality import research_report_citation_guardrail
from leads_analyzer.search_tool import GuardedSerperTool


class RecentSignals(BaseModel):
    recent_signals: str


@CrewBase
class ResearchCrew:
    """Company Research Crew"""

    agents: list[BaseAgent]
    tasks: list[Task]

    agents_config = "config/agents.yaml"
    tasks_config = "config/tasks.yaml"

    @agent
    def lead_researcher(self) -> Agent:
        return Agent(
            config=self.agents_config["lead_researcher"],  # type: ignore[index]
            tools=[GuardedSerperTool(), GuardedScrapeTool()],
            verbose=True,
            inject_date=True,
        )

    @agent
    def financial_analyst(self) -> Agent:
        return Agent(
            config=self.agents_config["financial_analyst"],  # type: ignore[index]
            tools=[GuardedSerperTool(), GuardedScrapeTool()],
            verbose=True,
            inject_date=True,
        )

    @agent
    def services_analyst(self) -> Agent:
        return Agent(
            config=self.agents_config["services_analyst"],  # type: ignore[index]
            tools=[GuardedSerperTool(), GuardedScrapeTool()],
            verbose=True,
            inject_date=True,
        )

    @task
    def company_profile_task(self) -> Task:
        return Task(
            config=self.tasks_config["company_profile_task"],  # type: ignore[index]
        )

    @task
    def financial_research_task(self) -> Task:
        return Task(
            config=self.tasks_config["financial_research_task"],  # type: ignore[index]
        )

    @task
    def services_research_task(self) -> Task:
        return Task(
            config=self.tasks_config["services_research_task"],  # type: ignore[index]
        )

    @task
    def research_report_task(self) -> Task:
        return Task(
            config=self.tasks_config["research_report_task"],  # type: ignore[index]
            output_file=crew_output_file("research_report.md"),
            guardrail=research_report_citation_guardrail,
        )

    @task
    def recent_signals_task(self) -> Task:
        return Task(
            config=self.tasks_config["recent_signals_task"],  # type: ignore[index]
            output_pydantic=RecentSignals,
            output_file=crew_output_file("recent_signals.md"),
        )

    @crew
    def crew(self) -> Crew:
        """Creates the Research Crew"""
        return Crew(
            agents=self.agents,
            tasks=self.tasks,
            process=Process.sequential,
            # Three agents read the same company pages. Without this, CrewAI fetches
            # a page again each time one of them asks for it.
            cache=True,
            verbose=True,
        )
