from pydantic import BaseModel
from crewai import Agent, Crew, Process, Task
from crewai.agents.agent_builder.base_agent import BaseAgent
from crewai.project import CrewBase, agent, crew, task

from leads_analyzer.paths import crew_output_file


class OutreachEmail(BaseModel):
    subject_line: str
    body: str
    word_count: int
    hook_used: str       # the specific observation that opened the email
    hook_source: str     # what signal the hook was drawn from
    verdict: str         # Approved or Revised
    revision_notes: str  # empty string if approved without changes


@CrewBase
class EmailDrafterCrew:
    """Outreach Email Drafter Crew"""

    agents: list[BaseAgent]
    tasks: list[Task]

    agents_config = "config/agents.yaml"
    tasks_config = "config/tasks.yaml"

    @agent
    def hook_finder(self) -> Agent:
        return Agent(
            config=self.agents_config["hook_finder"],  # type: ignore[index]
            verbose=True,
            inject_date=True,
        )

    @agent
    def email_writer(self) -> Agent:
        return Agent(
            config=self.agents_config["email_writer"],  # type: ignore[index]
            verbose=True,
            inject_date=True,
        )

    @agent
    def email_critic(self) -> Agent:
        return Agent(
            config=self.agents_config["email_critic"],  # type: ignore[index]
            verbose=True,
            inject_date=True,
        )

    @task
    def hook_research_task(self) -> Task:
        return Task(
            config=self.tasks_config["hook_research_task"],  # type: ignore[index]
        )

    @task
    def email_draft_task(self) -> Task:
        return Task(
            config=self.tasks_config["email_draft_task"],  # type: ignore[index]
        )

    @task
    def email_review_task(self) -> Task:
        return Task(
            config=self.tasks_config["email_review_task"],  # type: ignore[index]
            output_pydantic=OutreachEmail,
            output_file=crew_output_file("email_draft_review.md"),
        )

    @crew
    def crew(self) -> Crew:
        """Creates the Email Drafter Crew"""
        return Crew(
            agents=self.agents,
            tasks=self.tasks,
            process=Process.sequential,
            verbose=True,
        )
