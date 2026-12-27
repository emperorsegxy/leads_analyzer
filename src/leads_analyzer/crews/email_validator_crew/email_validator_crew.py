from pydantic import BaseModel
from crewai import Agent, Crew, Process, Task
from crewai.agents.agent_builder.base_agent import BaseAgent
from crewai.project import CrewBase, agent, crew, task

from leads_analyzer.pipeline_logic import MAX_EMAIL_ITERATIONS, email_passes


class CriteriaCheck(BaseModel):
    verdict: str   # "pass" or "fail". The flow sets "none" on urgent when there was no dated news
    score: int     # 1-10
    evidence: str
    feedback: str  # empty string if passed


class ValidationResult(BaseModel):
    iteration: int                     # 1 to MAX_EMAIL_ITERATIONS, tracked by the flow
    verdict: str                       # "passed" | "failed" | "max_iterations_reached"
    grounded: CriteriaCheck
    warm: CriteriaCheck
    genuinely_human: CriteriaCheck
    kind: CriteriaCheck
    brief: CriteriaCheck
    on_business: CriteriaCheck
    specific: CriteriaCheck
    urgent: CriteriaCheck
    style: CriteriaCheck
    positive_notes: list[str]
    blocking_issues: list[str]         # empty if passed
    rewrite_direction: str             # empty if passed or max iterations reached
    residual_issues: list[str]         # populated only when max_iterations_reached

    @property
    def passed(self) -> bool:
        return email_passes(self)

    @property
    def should_retry(self) -> bool:
        """True when the email failed the computed gate and iterations remain."""
        return (not self.passed) and self.iteration < MAX_EMAIL_ITERATIONS


@CrewBase
class EmailValidatorCrew:
    """Outreach Email Validator Crew"""

    agents: list[BaseAgent]
    tasks: list[Task]

    agents_config = "config/agents.yaml"
    tasks_config = "config/tasks.yaml"

    @agent
    def criteria_checker(self) -> Agent:
        return Agent(
            config=self.agents_config["criteria_checker"],  # type: ignore[index]
            verbose=True,
            inject_date=True,
        )

    @agent
    def validation_judge(self) -> Agent:
        return Agent(
            config=self.agents_config["validation_judge"],  # type: ignore[index]
            verbose=True,
            inject_date=True,
        )

    @task
    def criteria_check_task(self) -> Task:
        return Task(
            config=self.tasks_config["criteria_check_task"],  # type: ignore[index]
        )

    @task
    def validation_verdict_task(self) -> Task:
        return Task(
            config=self.tasks_config["validation_verdict_task"],  # type: ignore[index]
            output_pydantic=ValidationResult,
        )

    @crew
    def crew(self) -> Crew:
        """Creates the Email Validator Crew"""
        return Crew(
            agents=self.agents,
            tasks=self.tasks,
            process=Process.sequential,
            verbose=True,
        )
