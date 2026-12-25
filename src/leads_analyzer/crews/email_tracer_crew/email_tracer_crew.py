from pydantic import BaseModel
from crewai import Agent, Crew, Process, Task
from crewai.agents.agent_builder.base_agent import BaseAgent
from crewai.project import CrewBase, agent, crew, task


class LineTrace(BaseModel):
    line: int
    evidence: int  # 0 when no evidence fits
    pain: int      # 0 when the line is about none of the pains


class EmailTrace(BaseModel):
    lines: list[LineTrace]


@CrewBase
class EmailTracerCrew:
    """Matches each line of a finished email to the research behind it."""

    agents: list[BaseAgent]
    tasks: list[Task]

    agents_config = "config/agents.yaml"
    tasks_config = "config/tasks.yaml"

    @agent
    def email_tracer(self) -> Agent:
        return Agent(
            config=self.agents_config["email_tracer"],  # type: ignore[index]
            verbose=True,
        )

    @task
    def email_trace_task(self) -> Task:
        return Task(
            config=self.tasks_config["email_trace_task"],  # type: ignore[index]
            output_pydantic=EmailTrace,
        )

    @crew
    def crew(self) -> Crew:
        """Creates the Email Tracer Crew"""
        return Crew(
            agents=self.agents,
            tasks=self.tasks,
            process=Process.sequential,
            verbose=True,
        )
