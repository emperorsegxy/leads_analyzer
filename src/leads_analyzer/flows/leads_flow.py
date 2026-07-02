import re
from pathlib import Path

from pydantic import BaseModel, Field
from crewai.flow import Flow, listen, start

from embedding import embed
from leads_analyzer.crews.researcher_crew.research_crew import ResearchCrew
from leads_analyzer.crews.qualification_crew.qualification_crew import QualificationCrew
from leads_analyzer.crews.pain_points_crew.pain_points_crew import PainPointsCrew
from leads_analyzer.crews.pain_rating_crew.pain_rating_crew import PainRatingCrew
from leads_analyzer.crews.service_matching_crew.service_matching_crew import ServiceMatchingCrew
from leads_analyzer.crews.email_drafter_crew.email_drafter_crew import EmailDrafterCrew
from leads_analyzer.crews.email_validator_crew.email_validator_crew import EmailValidatorCrew
from pinecone_setup import _create_index


class LeadsFlowState(BaseModel):
    # ── Input ────────────────────────────────────────────────────────
    company_name: str = ""
    company_website: str = ""
    contact_name: str = ""
    contact_title: str = ""
    industry: str = ""
    employee_count: str = ""
    annual_revenue: str = ""
    location: str = ""
    funding_stage: str = ""
    recent_signals: str = ""
    notes: str = ""
    threshold: int = 60
    service_catalogue: str = ""

    # ── Research ─────────────────────────────────────────────────────
    research_report: str = ""

    # ── Qualification ─────────────────────────────────────────────────
    qualified: bool = False
    qualification_total_score: int = 0
    qualification_reasoning: str = ""

    # ── Pain points ───────────────────────────────────────────────────
    buyer_context: str = ""
    operational_pain_points: str = ""
    strategic_pain_points: str = ""
    primary_trigger: str = ""
    messaging_angle: str = ""

    # ── Pain rating ───────────────────────────────────────────────────
    lead_pain: str = ""
    lead_pain_reasoning: str = ""

    # ── Service matching ──────────────────────────────────────────────
    headline_service: str = ""
    lead_with_pitch: str = ""

    # ── Email loop ────────────────────────────────────────────────────
    email_subject: str = ""
    email_body: str = ""
    email_word_count: int = 0
    email_hook_source: str = ""
    email_iteration: int = 0
    email_passed: bool = False
    rewrite_direction: str = ""
    blocking_issues: list[str] = Field(default_factory=list)
    positive_notes: list[str] = Field(default_factory=list)
    validation_verdict: str = ""

    # ── Token / cost tracking ─────────────────────────────────────────
    total_prompt_tokens: int = 0
    total_completion_tokens: int = 0
    total_tokens: int = 0
    total_requests: int = 0


def extract_description(log_string: str) -> str:
    # Matches starting with '- ', captures everything up to ' [urgency:'
    match = re.search(r"^-\s+(.*?)\s+\[urgency:", log_string)
    if match:
        return match.group(1)
    return ""


class LeadsAnalyzerFlow(Flow[LeadsFlowState]):
    """
    End-to-end leads analysis and cold outreach flow.

    Pipeline:
      research → qualify (gate) → pain points → pain rating
        → service matching → draft email ↔ validate (loop ≤5) → save
    """

    def _add_usage(self, usage) -> None:
        self.state.total_prompt_tokens += usage.prompt_tokens
        self.state.total_completion_tokens += usage.completion_tokens
        self.state.total_tokens += usage.total_tokens
        self.state.total_requests += usage.successful_requests

    @start()
    def research_lead(self):
        print(f"\n[1/7] Researching {self.state.company_name}...")
        result = ResearchCrew().crew().kickoff(inputs={
            "company_name": self.state.company_name,
            "company_website": self.state.company_website,
        })
        self._add_usage(result.token_usage)
        # Research report is written to file by research_report_task
        report_path = Path("output/research_report.md")
        self.state.research_report = report_path.read_text(encoding="utf-8") if report_path.exists() else result.raw
        self.state.recent_signals = result.pydantic.recent_signals
        print(f"      Research complete. Recent signals discovered.")
        print(f"      Signals: {self.state.recent_signals[:120]}...")

    @listen(research_lead)
    def qualify_lead(self):
        print(f"\n[2/7] Qualifying {self.state.company_name} (threshold: {self.state.threshold})...")
        result = QualificationCrew().crew().kickoff(inputs={
            "company_name": self.state.company_name,
            "contact_name": self.state.contact_name,
            "contact_title": self.state.contact_title,
            "industry": self.state.industry,
            "website": self.state.company_website,
            "employee_count": self.state.employee_count,
            "annual_revenue": self.state.annual_revenue,
            "location": self.state.location,
            "funding_stage": self.state.funding_stage,
            "recent_signals": self.state.recent_signals,
            "notes": self.state.notes,
            "threshold": self.state.threshold,
        })
        self._add_usage(result.token_usage)
        score = result.pydantic
        self.state.qualified = score.qualified
        self.state.qualification_total_score = score.total_score
        self.state.qualification_reasoning = score.reasoning

        if self.state.qualified:
            print(f"      Qualified — score {score.total_score}/100.")
        else:
            print(f"      Did not qualify — score {score.total_score}/100. Pipeline stops here.")

    @listen(qualify_lead)
    def analyze_pain_points(self):
        if not self.state.qualified:
            return

        print(f"\n[3/7] Analyzing pain points for {self.state.company_name}...")
        result = PainPointsCrew().crew().kickoff(inputs={
            "company_name": self.state.company_name,
            "contact_name": self.state.contact_name,
            "contact_title": self.state.contact_title,
            "industry": self.state.industry,
            "employee_count": self.state.employee_count,
            "annual_revenue": self.state.annual_revenue,
            "location": self.state.location,
            "funding_stage": self.state.funding_stage,
            "recent_signals": self.state.recent_signals,
            "notes": self.state.notes,
        })
        self._add_usage(result.token_usage)
        profile = result.pydantic

        self.state.buyer_context = profile.buyer_context
        self.state.primary_trigger = profile.primary_trigger
        self.state.messaging_angle = profile.messaging_angle
        self.state.operational_pain_points = "\n".join(
            f"- {p.description} [urgency: {p.urgency}] [evidence: {p.evidence_type} — {p.source_signal}] — consequence: {p.consequence}"
            for p in profile.operational_pain_points
        )
        self.state.strategic_pain_points = "\n".join(
            f"- {p.description} [urgency: {p.urgency}] [evidence: {p.evidence_type} — {p.source_signal}] — driver: {p.driver}"
            for p in profile.strategic_pain_points
        )
        print("      Pain point analysis complete.")

    @listen(analyze_pain_points)
    def rate_pain_points(self):
        if not self.state.qualified:
            return

        print(f"\n[4/7] Rating and prioritising pain points...")
        """
            generate service catalogue using pain points(strategic and operational) to run
            a similarity search on pinecone(vectordb)
        """

        operational_pain_points = [
            extract_description(p)
            for p in self.state.operational_pain_points.split("\n")
        ]

        print(operational_pain_points)

        embedded_operational_pain_points = [
            embed([p])
            for p in operational_pain_points
        ]

        print(embedded_operational_pain_points)

        possibly_matching_services = []

        pinecone_index = _create_index()

        score_floor = 0.30

        for pain in embedded_operational_pain_points:
            query_response = pinecone_index.query(vector=pain, top_k=5, include_metadata=True)
            matches = query_response.matches
            hits = [m for m in matches if m.score >= score_floor]
            possibly_matching_services.extend([h.metadata for h in hits])


        def stringify_dict(d):
            stringified_d = ""
            for key, value in d.items():
                stringified_d += f"{key}: {value}\n"
            return stringified_d

        service_catalogue = "\n\n".join([stringify_dict(service) for service in possibly_matching_services])

        print(f"\n  Service catalogue analysis complete.")
        print(service_catalogue)

        self.state.service_catalogue = service_catalogue

        result = PainRatingCrew().crew().kickoff(inputs={
            "company_name": self.state.company_name,
            "contact_title": self.state.contact_title,
            "industry": self.state.industry,
            "employee_count": self.state.employee_count,
            "annual_revenue": self.state.annual_revenue,
            "funding_stage": self.state.funding_stage,
            "buyer_context": self.state.buyer_context,
            "primary_trigger": self.state.primary_trigger,
            "operational_pain_points": self.state.operational_pain_points,
            "strategic_pain_points": self.state.strategic_pain_points,
            "service_catalogue": self.state.service_catalogue,
        })
        self._add_usage(result.token_usage)
        priority_map = result.pydantic
        lead = priority_map.lead_pain

        self.state.lead_pain = (
            f"{lead.pain} "
            f"[priority: {lead.priority_score:.1f}, "
            f"services: {', '.join(lead.matching_services)}]"
        )
        self.state.lead_pain_reasoning = priority_map.lead_pain_reasoning
        print(f"      Lead pain identified: {lead.pain[:60]}...")

    @listen(rate_pain_points)
    def match_services(self):
        if not self.state.qualified:
            return

        print(f"\n[5/7] Matching services to lead pain...")

        print(f"\nFrom Service Matching Flow. here's the service catalogue {self.state.service_catalogue}")
        result = ServiceMatchingCrew().crew().kickoff(inputs={
            "company_name": self.state.company_name,
            "contact_name": self.state.contact_name,
            "contact_title": self.state.contact_title,
            "industry": self.state.industry,
            "annual_revenue": self.state.annual_revenue,
            "funding_stage": self.state.funding_stage,
            "employee_count": self.state.employee_count,
            "primary_trigger": self.state.primary_trigger,
            "operational_pain_points": self.state.operational_pain_points,
            "strategic_pain_points": self.state.strategic_pain_points,
            "buyer_context": self.state.buyer_context,
            "messaging_angle": self.state.messaging_angle,
            "service_catalogue": self.state.service_catalogue,
        })



        self._add_usage(result.token_usage)
        recommendation = result.pydantic

        self.state.headline_service = recommendation.headline_service.service_name
        self.state.lead_with_pitch = recommendation.lead_with_pitch
        print(f"      Headline service: {self.state.headline_service}")

    @listen(match_services)
    def draft_and_validate_email(self):
        if not self.state.qualified:
            return

        print(f"\n[6-7/7] Drafting and validating outreach email...")

        iteration = 1
        rewrite_feedback = ""
        blocking_issues: list[str] = []
        positive_notes: list[str] = []

        while True:
            print(f"         Iteration {iteration}/10 — drafting...")
            draft_result = EmailDrafterCrew().crew().kickoff(inputs={
                "company_name": self.state.company_name,
                "contact_name": self.state.contact_name,
                "contact_title": self.state.contact_title,
                "industry": self.state.industry,
                "recent_signals": self.state.recent_signals,
                "research_report": self.state.research_report,
                "buyer_context": self.state.buyer_context,
                "primary_trigger": self.state.primary_trigger,
                "lead_pain": self.state.lead_pain,
                "headline_service": self.state.headline_service,
                "lead_with_pitch": self.state.lead_with_pitch,
                "messaging_angle": self.state.messaging_angle,
                "notes": self.state.notes,
                # validator feedback — empty strings on first pass
                "rewrite_feedback": rewrite_feedback,
                "blocking_issues": "\n".join(f"- {i}" for i in blocking_issues),
                "positive_notes": "\n".join(f"- {n}" for n in positive_notes),
            })
            self._add_usage(draft_result.token_usage)
            email = draft_result.pydantic

            print(f"         Iteration {iteration}/10 — validating...")
            validation_result = EmailValidatorCrew().crew().kickoff(inputs={
                "company_name": self.state.company_name,
                "contact_name": self.state.contact_name,
                "contact_title": self.state.contact_title,
                "email_subject": email.subject_line,
                "email_body": email.body,
                "word_count": email.word_count,
                "iteration": iteration,
                "research_report": self.state.research_report,
                "recent_signals": self.state.recent_signals,
                "buyer_context": self.state.buyer_context,
                "primary_trigger": self.state.primary_trigger,
                "lead_pain": self.state.lead_pain,
            })
            self._add_usage(validation_result.token_usage)
            validation = validation_result.pydantic

            # Always keep the latest draft in state
            self.state.email_subject = email.subject_line
            self.state.email_body = _normalise_dashes(email.body)
            self.state.email_word_count = email.word_count
            self.state.email_hook_source = email.hook_source
            self.state.email_iteration = iteration
            self.state.validation_verdict = validation.verdict

            if validation.passed:
                self.state.email_passed = True
                print(f"         Passed on iteration {iteration}.")
                break

            if iteration >= 10:
                self.state.email_passed = False
                print(f"         Max iterations reached. Best draft kept.")
                break

            # Feed the validator's notes back into the next draft
            rewrite_feedback = validation.rewrite_direction
            blocking_issues = validation.blocking_issues
            positive_notes = validation.positive_notes
            iteration += 1

    @listen(draft_and_validate_email)
    def save_outputs(self):
        output_dir = Path("output")
        output_dir.mkdir(exist_ok=True)

        if not self.state.qualified:
            _write(
                output_dir / "disqualified.md",
                f"# Disqualified Lead — {self.state.company_name}\n\n"
                f"**Score:** {self.state.qualification_total_score}/100  \n"
                f"**Threshold:** {self.state.threshold}  \n\n"
                f"**Reasoning:** {self.state.qualification_reasoning}\n",
            )
            cost_summary = _format_cost_summary(
                self.state.total_prompt_tokens,
                self.state.total_completion_tokens,
                self.state.total_tokens,
                self.state.total_requests,
            )
            print(f"\nLead disqualified. Report saved to output/disqualified.md")
            print(cost_summary)
            return

        # ── Outreach email ───────────────────────────────────────────
        validation_note = (
            "Passed all criteria"
            if self.state.email_passed
            else f"Max iterations reached — review before sending ({self.state.validation_verdict})"
        )
        _write(
            output_dir / "outreach_email.md",
            f"# Outreach Email — {self.state.contact_name} @ {self.state.company_name}\n\n"
            f"**Validation:** {validation_note}  \n"
            f"**Iteration:** {self.state.email_iteration}/10  \n"
            f"**Hook source:** {self.state.email_hook_source}  \n"
            f"**Word count:** {self.state.email_word_count}\n\n"
            f"---\n\n"
            f"Subject: {self.state.email_subject}\n\n"
            f"{self.state.email_body}\n",
        )

        # ── Lead intelligence summary ────────────────────────────────
        _write(
            output_dir / "lead_summary.md",
            f"# Lead Intelligence Summary — {self.state.company_name}\n\n"
            f"## Qualification\n"
            f"**Score:** {self.state.qualification_total_score}/100 (threshold {self.state.threshold})  \n"
            f"**Reasoning:** {self.state.qualification_reasoning}\n\n"
            f"## Buyer Context\n{self.state.buyer_context}\n\n"
            f"## Primary Trigger\n{self.state.primary_trigger}\n\n"
            f"## Lead Pain\n{self.state.lead_pain}\n\n"
            f"{self.state.lead_pain_reasoning}\n\n"
            f"## Operational Pain Points\n{self.state.operational_pain_points}\n\n"
            f"## Strategic Pain Points\n{self.state.strategic_pain_points}\n\n"
            f"## Headline Service\n{self.state.headline_service}\n\n"
            f"## Lead-With Pitch\n{self.state.lead_with_pitch}\n",
        )

        cost_summary = _format_cost_summary(
            self.state.total_prompt_tokens,
            self.state.total_completion_tokens,
            self.state.total_tokens,
            self.state.total_requests,
        )

        print(f"\n{'='*60}")
        print(f"  OUTREACH READY")
        print(f"  {self.state.contact_name} @ {self.state.company_name}")
        print(f"  Subject: {self.state.email_subject}")
        print(f"  Validation: {validation_note}")
        print(f"{'='*60}")
        print(cost_summary)
        print(f"{'='*60}\n")
        print("  Saved: output/outreach_email.md")
        print("  Saved: output/lead_summary.md\n")


# gpt-4o-mini pricing (USD per 1M tokens)
_PRICE_INPUT_PER_M = 0.150
_PRICE_OUTPUT_PER_M = 0.600


def _format_cost_summary(
    prompt_tokens: int,
    completion_tokens: int,
    total_tokens: int,
    requests: int,
) -> str:
    input_cost = (prompt_tokens / 1_000_000) * _PRICE_INPUT_PER_M
    output_cost = (completion_tokens / 1_000_000) * _PRICE_OUTPUT_PER_M
    total_cost = input_cost + output_cost
    return (
        f"\n  FLOW COST SUMMARY\n"
        f"  Requests      : {requests}\n"
        f"  Prompt tokens : {prompt_tokens:,}\n"
        f"  Output tokens : {completion_tokens:,}\n"
        f"  Total tokens  : {total_tokens:,}\n"
        f"  Cost          : ${total_cost:.4f}  "
        f"(input ${input_cost:.4f} + output ${output_cost:.4f})"
    )


def _normalise_dashes(text: str) -> str:
    """Collapse all em-dash spacing variants to a single spaced form: ' — '."""
    import re
    return re.sub(r"\s*—\s*", " — ", text)


def _write(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
