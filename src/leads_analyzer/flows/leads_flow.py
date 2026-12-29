import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field
from crewai.flow import Flow, listen, start

from leads_analyzer.catalogue import format_catalogue_for_prompt
from leads_analyzer.company_identity import website_host
from leads_analyzer.crews.email_drafter_crew.email_drafter_crew import EmailDrafterCrew, OutreachEmail
from leads_analyzer.crews.email_tracer_crew.email_tracer_crew import EmailTracerCrew
from leads_analyzer.crews.email_validator_crew.email_validator_crew import EmailValidatorCrew
from leads_analyzer.crews.pain_points_crew.pain_points_crew import BuyerPainProfile, PainPointsCrew
from leads_analyzer.crews.pain_rating_crew.pain_rating_crew import PainPriorityMap, PainRatingCrew
from leads_analyzer.crews.qualification_crew.qualification_crew import LeadScore, QualificationCrew
from leads_analyzer.crews.researcher_crew.research_crew import ResearchCrew
from leads_analyzer.crews.service_matching_crew.service_matching_crew import (
    ServiceMatchingCrew,
    ServiceRecommendation,
)
from leads_analyzer.email_dates import ClaimMemory, email_date_issues
from leads_analyzer.event_details import event_detail_issues, strip_event_details
from leads_analyzer.email_trace import collect_evidence, email_line_texts, numbered, resolve
from leads_analyzer.env import load_env, missing_runtime_keys, resolve_sender
from leads_analyzer.events import EventHandler, Step, StepEvent
from leads_analyzer.evidence import (
    report_for_downstream,
    sanitize_pain_profile,
    sanitize_recommendation_text,
    sender_matches_company_person,
    text_reuses_excluded_claim,
)
from leads_analyzer.figures import count_issues, figure_issues, page_passages, passages_note
from leads_analyzer.lead_pain import (
    align,
    assign_pain_ids,
    carry_pain_ids,
    merge_repeated_pains,
    promise_limit,
    rank_pains,
)
from leads_analyzer.own_reading import (
    merge_rechecked_signals,
    own_search_summary,
    parse_recheck_links,
    read_by_code,
    recheck_earlier_links,
)
from leads_analyzer.steady import (
    STEADY_STEPS,
    basis,
    carry_facts,
    compare,
    drop_disproved,
    pains_note,
    score_note,
    settle_pains,
    settle_score,
    settle_scores,
    still_known,
    usable,
)
from leads_analyzer.paths import (
    archive_run_outputs,
    build_run_meta,
    clear_run_outputs,
    ensure_project_cwd,
    git_commit_sha,
    lead_payload_from_mapping,
    output_dir,
)
from leads_analyzer.pipeline_logic import (
    MAX_EMAIL_ITERATIONS,
    TIMING_RULES,
    checks_as_judged,
    clean_body,
    strip_inline_signature,
    clean_subject,
    email_passes,
    email_body_word_count,
    email_quality_key,
    extract_research_corpus,
    extract_research_report,
    fail_grounded,
    format_cost_summary,
    format_pain_lines,
    is_qualified,
    limit_disputed_contact,
    qualification_total,
    research_inputs,
    settle_timing,
    settle_verdict,
    task_text,
    use_checkers_verdicts,
)
from leads_analyzer.pages_read import pages
from leads_analyzer.research_quality import contact_title_check_notes, review_research
from leads_analyzer.rewrite_loop import next_rewrite_step, quoted_rejections, rejection_reason, timing_problem
from leads_analyzer.site_facts import absence_issues, add_site_section, drop_missing_claims, drop_missing_pains
from leads_analyzer.unreadable import drop_unreadable_claims, drop_unreadable_pains
from leads_analyzer.signal_recency import (
    apply_email_recency_gate,
    email_recency_issues,
    has_dated_reason,
    parse_iso_date,
    today_iso,
)

logger = logging.getLogger(__name__)

# Tries before an AI call fails. The waits between them grow to eight seconds, so
# this rides out about a minute without internet. The usual two last a second.
CONNECTION_RETRIES = 12


@dataclass(frozen=True)
class DraftLimits:
    """How long an email may be, and how many drafts to write before settling."""

    min_words: int = 150
    max_words: int = 200
    drafts: int = MAX_EMAIL_ITERATIONS


@dataclass(frozen=True)
class Rewrite:
    """What a person asked to change, and the email they were reading."""

    note: str
    subject: str
    body: str

    def feedback(self, rejected: str = "") -> str:
        parts = [
            f'The person sending this email read the draft below and asked for this change: "{self.note}"',
            "Make that change, and keep whatever else works. Their wish on length or tone comes before"
            " the style rules above. The sourcing rules still hold: leave out anything the research"
            " doesn't support, even if they asked for it.",
            f"THEIR DRAFT\nSubject: {self.subject}\n\n{self.body}",
        ]
        if rejected:
            parts.append(f"A new draft was then rejected: {rejected}")
        return "\n\n".join(parts)


class LeadsFlowState(BaseModel):
    # ── Input ────────────────────────────────────────────────────────
    company_name: str = ""
    company_website: str = ""
    contact_name: str = ""
    contact_title: str = ""
    contact_email: str = ""
    industry: str = ""
    employee_count: str = ""
    annual_revenue: str = ""
    location: str = ""
    funding_stage: str = ""
    recent_signals: str = ""
    notes: str = ""
    today: str = ""
    threshold: int = 60
    service_catalogue: str = ""
    sender_name: str = ""
    sender_title: str = ""
    sender_company: str = ""
    recheck_links: list = Field(default_factory=list)

    # ── Research ─────────────────────────────────────────────────────
    research_report: str = ""
    citation_notes: str = ""
    fact_conflicts: str = ""
    recency_notes: str = ""
    # Searches or pages that didn't work, for a person to know what may be missing.
    search_problems: list[str] = Field(default_factory=list)
    own_search: dict = Field(default_factory=dict)
    recheck: dict = Field(default_factory=dict)
    # The pages' own words around each figure. None for research from before they were kept.
    page_passages: list[dict[str, str]] | None = None
    contact_title_check: str = ""
    reviewer_warnings: list[str] = Field(default_factory=list)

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
    discovery_questions: list[str] = Field(default_factory=list)

    # ── Pain rating ───────────────────────────────────────────────────
    lead_pain: str = ""
    lead_pain_reasoning: str = ""
    pains_to_defer: str = ""
    pain_strategic_note: str = ""

    # ── Service matching ──────────────────────────────────────────────
    headline_service: str = ""
    lead_with_pitch: str = ""
    service_shortlist: str = ""
    services_to_avoid: str = ""
    recommendation_reasoning: str = ""
    catalogue_source: str = ""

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

    # Snapshot of the inbound lead, kept after research overwrites recent_signals.
    lead_input_payload: dict = Field(default_factory=dict)


class LeadsAnalyzerFlow(Flow[LeadsFlowState]):
    """
    End-to-end leads analysis and cold outreach flow.

    Pipeline:
      research → qualify (gate) → pain points → pain rating
        → service matching → draft email ↔ validate (loop ≤10) → save
    """

    on_event: EventHandler | None = None
    # Results of steps an earlier run finished. Those steps are used, not run.
    earlier: Mapping[Step, Mapping[str, Any]] = {}
    # The last finished run's results. They're used again when research finds nothing new.
    previous: Mapping[Step, Mapping[str, Any]] = {}
    limits: DraftLimits = DraftLimits()
    rewrite: Rewrite | None = None
    compared: Mapping[str, Any] = {}
    kept_steps: frozenset[Step] = frozenset()
    settled_pains: set[str] = set()
    pain_names: list[str] = []
    pain_profile: BuyerPainProfile | None = None
    ranking: PainPriorityMap | None = None

    def _emit(self, step: Step, state: str, attempt: int | None = None, **data: Any) -> None:
        """Report progress. A handler that fails is logged and never stops the run."""
        if self.on_event is None:
            return
        try:
            self.on_event(StepEvent(step, state, attempt, data))
        except Exception:
            logger.exception("Progress handler failed at %s %s", step, state)

    def _run_crew(self, step: Step, crew: Any, inputs: dict, attempt: int | None = None) -> Any:
        """Run one crew, reporting its start and each agent task it finishes."""
        tasks = [
            {"task": task.name, "agent": task.agent.role.strip()} for task in crew.tasks
        ]
        done = 0

        def task_done(_output: Any) -> None:
            nonlocal done
            if done < len(tasks):
                self._emit(step, "agent_done", attempt, **tasks[done])
            done += 1

        for agent in crew.agents:
            _wait_through_drops(agent.llm)
            if step in STEADY_STEPS:
                _least_random(agent.llm)
        crew.task_callback = task_done
        self._emit(step, "started", attempt, tasks=tasks)
        result = crew.kickoff(inputs=inputs)
        self._add_usage(result.token_usage)
        return result

    def _add_usage(self, usage) -> None:
        if usage is None:
            return
        self.state.total_prompt_tokens += getattr(usage, "prompt_tokens", 0) or 0
        self.state.total_completion_tokens += getattr(usage, "completion_tokens", 0) or 0
        self.state.total_tokens += getattr(usage, "total_tokens", 0) or 0
        self.state.total_requests += getattr(usage, "successful_requests", 0) or 0

    def _ensure_sender(self) -> None:
        sender = resolve_sender(self.state.model_dump())
        self.state.sender_name = sender["sender_name"]
        self.state.sender_title = sender["sender_title"]
        self.state.sender_company = sender["sender_company"]

    def _lead_payload(self) -> dict:
        return lead_payload_from_mapping(
            {
                "company_name": self.state.company_name,
                "company_website": self.state.company_website,
                "contact_name": self.state.contact_name,
                "contact_title": self.state.contact_title,
                "contact_email": self.state.contact_email,
                "industry": self.state.industry,
                "employee_count": self.state.employee_count,
                "annual_revenue": self.state.annual_revenue,
                "location": self.state.location,
                "funding_stage": self.state.funding_stage,
                "recent_signals": self.state.recent_signals,
                "notes": self.state.notes,
                "threshold": self.state.threshold,
            }
        )

    def _archive_current_run(self) -> Path:
        email_reached = bool(self.state.qualified and self.state.email_iteration)
        meta = build_run_meta(
            lead=self.state.lead_input_payload or self._lead_payload(),
            qualified=self.state.qualified,
            qualification_score=self.state.qualification_total_score,
            qualification_threshold=self.state.threshold,
            recommended_service=self.state.headline_service if self.state.qualified else "",
            email_passed=self.state.email_passed if email_reached else None,
            email_iteration=self.state.email_iteration if email_reached else None,
            commit_sha=git_commit_sha(),
        )
        archive = archive_run_outputs(
            company_name=self.state.company_name,
            meta=meta,
        )
        print(f"      Archived run to {archive}")
        return archive

    def _load_service_catalogue(self) -> None:
        """Use the caller's catalogue when supplied, otherwise the full 3GS catalogue."""
        if self.state.service_catalogue.strip():
            self.state.catalogue_source = "provided"
        else:
            self.state.service_catalogue = format_catalogue_for_prompt()
            self.state.catalogue_source = "3gs_catalogue"

    @start()
    def research_lead(self):
        load_env()
        ensure_project_cwd()
        clear_run_outputs()
        missing = missing_runtime_keys()
        if missing:
            raise RuntimeError(
                "Missing required API keys: "
                + ", ".join(missing)
                + ". Copy .env.example to .env and fill in the values."
            )

        self._ensure_sender()
        if not self.state.sender_name:
            raise RuntimeError(
                "SENDER_NAME is required to sign the outreach email. "
                "Set it in .env or pass sender_name in the lead payload."
            )

        self._load_service_catalogue()
        print(f"\n      Service catalogue source: {self.state.catalogue_source}")
        self.state.lead_input_payload = self._lead_payload()

        if not self.state.today:
            self.state.today = today_iso()
        print(f"      As-of date: {self.state.today}")

        if research := self.earlier.get("research"):
            print("\n[1/7] Using the research from an earlier run.")
            self._use_research(research)
            return

        print(f"\n[1/7] Researching {self.state.company_name}...")
        pages.clear()
        result = self._run_crew("research", ResearchCrew().crew(), {
            "company_name": self.state.company_name,
            "company_website": self.state.company_website,
            "service_catalogue": self.state.service_catalogue,
            "contact_name": self.state.contact_name,
            "contact_title": self.state.contact_title,
            "employee_count": self.state.employee_count,
            "annual_revenue": self.state.annual_revenue,
            "location": self.state.location,
            "industry": self.state.industry,
            "funding_stage": self.state.funding_stage,
            "notes": self.state.notes,
            "today": self.state.today,
        })
        report = extract_research_report(result)
        if not report.strip():
            raise RuntimeError("Research crew did not return a research report.")
        corpus = extract_research_corpus(result)

        signals = ""
        if result.pydantic is not None:
            signals = getattr(result.pydantic, "recent_signals", "") or ""
        else:  # An empty answer means there's no news, so only a missing one is read as text.
            signals = result.raw or ""

        lead = {
            "company_name": self.state.company_name,
            "company_website": self.state.company_website,
            "contact_name": self.state.contact_name,
            "contact_title": self.state.contact_title,
            "employee_count": self.state.employee_count,
            "annual_revenue": self.state.annual_revenue,
            "location": self.state.location,
            "industry": self.state.industry,
            "notes": self.state.notes,
        }
        print("      Reading job adverts and their website...")
        problems = read_by_code(lead, pages)
        for problem in problems:
            print(f"      {problem}")
        quality = review_research(
            report=report,
            recent_signals=signals,
            lead=lead,
            today=self.state.today,
            research_corpus=corpus,
            pages=pages,
        )
        quality.report = add_site_section(drop_unreadable_claims(drop_missing_claims(quality.report), pages), lead, pages)
        quality.recent_signals = drop_unreadable_claims(drop_missing_claims(quality.recent_signals), pages)
        recheck = recheck_earlier_links(
            parse_recheck_links(self.state.model_dump()),
            lead,
            self.state.today,
            pages=pages,
        )
        if recheck.get("kept"):
            quality.recent_signals = merge_rechecked_signals(quality.recent_signals, recheck["kept"])
            quality = review_research(
                report=quality.report,
                recent_signals=quality.recent_signals,
                lead=lead,
                today=self.state.today,
                research_corpus=corpus,
                pages=pages,
            )
        quality.report = drop_disproved(quality.report, recheck, lead)
        quality.recent_signals = drop_disproved(quality.recent_signals, recheck, lead)
        search_summary = own_search_summary(pages)
        (output_dir() / "own_search.json").write_text(json.dumps(search_summary, indent=2) + "\n", encoding="utf-8")
        (output_dir() / "recheck_links.json").write_text(json.dumps(recheck, indent=2) + "\n", encoding="utf-8")
        self._use_research(
            {
                "report": quality.report,
                "search_problems": problems,
                "own_search": search_summary,
                "recheck": recheck,
                "page_passages": page_passages(quality.report, quality.recent_signals, lead, pages),
                "recent_signals": quality.recent_signals,
                "citation_notes": quality.citation_notes,
                "fact_conflicts": quality.fact_conflicts,
                "recency_notes": quality.recency_notes,
                "contact_title_check": contact_title_check_notes(
                    lead, quality.report, quality.recent_signals
                ),
            }
        )
        self.state.today = quality.today or self.state.today
        found = self._compare_with_last_run(lead)
        print("      Research complete. Recent signals discovered.")
        print(f"      Signals: {self.state.recent_signals[:120]}...")
        if quality.conflicts or quality.contradictions:
            print("      Research quality flags:")
            print(f"      {self.state.fact_conflicts}")
        self._emit(
            "research",
            "finished",
            report=self.state.research_report,
            recent_signals=self.state.recent_signals,
            citation_notes=self.state.citation_notes,
            fact_conflicts=self.state.fact_conflicts,
            recency_notes=self.state.recency_notes,
            contact_title_check=self.state.contact_title_check,
            search_problems=self.state.search_problems,
            own_search=self.state.own_search,
            recheck=self.state.recheck,
            page_passages=self.state.page_passages,
            basis=found,
            compared=dict(self.compared),
        )

    def _compare_with_last_run(self, lead: Mapping[str, Any]) -> dict[str, Any]:
        """Uses the last run's results again when nothing they rest on has changed. Returns what this run rests on."""
        lead = {**lead, "funding_stage": self.state.funding_stage}
        now = basis(self.state.research_report, self.state.recent_signals, lead, self.state.service_catalogue)
        self.previous = usable(self.previous)
        last = self.previous.get("research", {})
        before = last.get("basis")
        self.compared = compare(before, now, self.state.recheck, self.state.company_name)
        print(f"      Compared with the last run: {self.compared['state']}.")
        if self.compared["state"] != "same":
            if self.compared["state"] != "changed":
                self.previous = {}
                return still_known(before, now, self.state.recheck, self.state.company_name)
            return carry_facts(before, still_known(before, now, self.state.recheck, self.state.company_name))
        # The same facts in the words the pains were written from. What was opened today is still today's.
        self._use_research(
            {
                **last,
                "search_problems": self.state.search_problems,
                "own_search": self.state.own_search,
                "recheck": self.state.recheck,
            }
        )
        self.earlier = {step: data for step, data in self.previous.items() if step in STEADY_STEPS}
        self.kept_steps = frozenset(self.earlier)
        return dict(before)

    def _report(self, step: Step, data: Mapping[str, Any]) -> None:
        """Sends a step's results. Ones kept from the last run say so. Ones the run started from aren't sent."""
        if step in self.kept_steps:
            marks = {"chosen": True} if self.previous[step].get("chosen") else {}
            self._emit(step, "finished", **data, **marks, kept=True)
        elif step not in self.earlier:
            self._emit(step, "finished", **data)

    def _use_research(self, data: Mapping[str, Any]) -> None:
        self.state.research_report = data["report"]
        self.state.recent_signals = data["recent_signals"]
        self.state.citation_notes = data["citation_notes"]
        self.state.fact_conflicts = data["fact_conflicts"]
        self.state.recency_notes = data["recency_notes"]
        self.state.contact_title_check = data["contact_title_check"]
        self.state.search_problems = list(data.get("search_problems") or [])  # Older runs don't have it.
        self.state.own_search = dict(data.get("own_search") or {})
        self.state.recheck = dict(data.get("recheck") or {})
        self.state.page_passages = data.get("page_passages")
        (output_dir() / "research_report.md").write_text(data["report"], encoding="utf-8")

    @listen(research_lead)
    def qualify_lead(self):
        print(f"\n[2/7] Qualifying {self.state.company_name} (threshold: {self.state.threshold})...")
        earlier = self.earlier.get("qualify")
        if earlier:
            print("      Using the results from an earlier run.")
            score = LeadScore.model_validate(earlier)
        else:
            inputs = research_inputs(self.state)
            inputs["research_report"] = report_for_downstream(self.state.research_report)
            if last := self.previous.get("qualify"):
                inputs["earlier_result"] = score_note(last, self.compared)
            result = self._run_crew("qualify", QualificationCrew().crew(), inputs)
            score = result.pydantic
            if score is None:
                raise RuntimeError("Qualification crew did not return a structured LeadScore.")
            score = limit_disputed_contact(score, self.state.contact_title_check)
            if last:
                same_contact = self.previous["research"].get("contact_title_check") == self.state.contact_title_check
                score = settle_score(score, last, self.compared, same_contact)

        total = qualification_total(score)
        qualified = is_qualified(score, self.state.threshold)
        self.state.qualified = qualified
        self.state.qualification_total_score = total
        self.state.qualification_reasoning = score.reasoning

        if self.state.qualified:
            print(f"      Qualified — score {total}/100.")
        else:
            print(f"      Did not qualify — score {total}/100. Pipeline stops here.")
        # The recomputed total and the lead's own threshold, not the model's copies.
        self._report(
            "qualify",
            {
                **score.model_dump(),
                "total_score": total,
                "threshold": self.state.threshold,
                "qualified": qualified,
            },
        )

    @listen(qualify_lead)
    def analyze_pain_points(self):
        if not self.state.qualified:
            return

        print(f"\n[3/7] Analyzing pain points for {self.state.company_name}...")
        earlier = self.earlier.get("pains")
        if earlier:
            print("      Using the results from an earlier run.")
            profile = BuyerPainProfile.model_validate(earlier)
            assign_pain_ids(profile, keep_existing=True)
        else:
            inputs = research_inputs(self.state)
            inputs["research_report"] = report_for_downstream(self.state.research_report)
            if last := self.previous.get("pains"):
                inputs["earlier_result"] = pains_note(last, self.compared)
            result = self._run_crew("pains", PainPointsCrew().crew(), inputs)
            profile = result.pydantic
            if profile is None:
                raise RuntimeError("Pain points crew did not return a structured BuyerPainProfile.")
            profile = sanitize_pain_profile(
                profile,
                self.state.research_report,
                self.state.recent_signals,
                lead={
                    "contact_name": self.state.contact_name,
                    "contact_title": self.state.contact_title,
                },
                title_check=self.state.contact_title_check,
            )
            merge_repeated_pains(profile)
            drop_missing_pains(profile)
            drop_unreadable_pains(profile, pages)
            strip_event_details(
                profile,
                self.state.research_report,
                self.state.recent_signals,
                pages,
                today=parse_iso_date(self.state.today) if self.state.today else None,
                company_name=self.state.company_name,
            )
            if last:
                self.settled_pains = settle_pains(profile, last, self.compared, self.state.company_name)
            else:
                assign_pain_ids(profile)

        self.pain_profile = profile
        self.pain_names = [
            pain.description
            for pain in [*profile.operational_pain_points, *profile.strategic_pain_points]
        ]
        self.state.buyer_context = profile.buyer_context
        self.state.primary_trigger = profile.primary_trigger
        self.state.messaging_angle = profile.messaging_angle
        self.state.discovery_questions = list(profile.discovery_questions or [])
        self.state.operational_pain_points = format_pain_lines(
            profile.operational_pain_points, "consequence"
        )
        self.state.strategic_pain_points = format_pain_lines(
            profile.strategic_pain_points, "driver"
        )
        print("      Pain point analysis complete.")
        self._report("pains", profile.model_dump())

    @listen(analyze_pain_points)
    def rate_pain_points(self):
        if not self.state.qualified:
            return

        print("\n[4/7] Rating and prioritising pain points...")
        earlier = self.earlier.get("rank")
        if earlier:
            print("      Using the results from an earlier run.")
            priority_map = PainPriorityMap.model_validate(earlier)
            if self.pain_profile:
                carry_pain_ids(priority_map, self.pain_profile)
        else:
            inputs = research_inputs(self.state)
            inputs["research_report"] = report_for_downstream(self.state.research_report)
            inputs.update({
                "buyer_context": self.state.buyer_context,
                "primary_trigger": self.state.primary_trigger,
                "operational_pain_points": self.state.operational_pain_points,
                "strategic_pain_points": self.state.strategic_pain_points,
            })
            result = self._run_crew("rank", PainRatingCrew().crew(), inputs)
            scores = result.pydantic
            if scores is None:
                raise RuntimeError("Pain rating crew did not return structured PainScores.")
            if self.pain_profile:
                carry_pain_ids(scores, self.pain_profile)
            if self.settled_pains:
                scores = settle_scores(scores, self.previous.get("rank", {}), self.settled_pains)
            priority_map = rank_pains(scores, self.state.service_catalogue)
            if self.pain_profile:
                carry_pain_ids(priority_map, self.pain_profile)
            (output_dir() / "pain_priority_map.md").write_text(
                priority_map.model_dump_json(indent=2), encoding="utf-8"
            )

        self._use_ranking(priority_map)
        print(f"      Lead pain identified: {priority_map.lead_pain.pain[:60]}...")
        self._report("rank", priority_map.model_dump())

    def _use_ranking(self, priority_map: PainPriorityMap) -> None:
        self.ranking = priority_map
        lead = priority_map.lead_pain
        # Every later step reads this, so none of them promises more than the service does.
        limit = f", {promise}" if (promise := promise_limit(lead)) else ""
        self.state.lead_pain = (
            f"{lead.pain} "
            f"[priority: {lead.priority_score:.1f}, "
            f"services: {', '.join(lead.matching_services)}{limit}]"
        )
        self.state.lead_pain_reasoning = priority_map.lead_pain_reasoning
        self.state.pain_strategic_note = priority_map.strategic_note
        self.state.pains_to_defer = "\n".join(
            f"- {item.pain}: {item.reason} ({item.conversation_note})"
            for item in (priority_map.pains_to_defer or [])
        )

    @listen(rate_pain_points)
    def match_services(self):
        if not self.state.qualified:
            return

        print("\n[5/7] Matching services to lead pain...")
        earlier = self.earlier.get("match")
        if not earlier and self._same_lead_pain():
            # The pain that leads is exactly as it was, so the service that treats it is too.
            earlier = self.previous["match"]
            self.kept_steps |= {"match"}
        if earlier:
            print("      Using the results from an earlier run.")
            recommendation = ServiceRecommendation.model_validate(earlier)
            if self.ranking:
                carry_pain_ids(recommendation, self.ranking)
        else:
            inputs = research_inputs(self.state)
            inputs["research_report"] = report_for_downstream(self.state.research_report)
            inputs.update({
                "primary_trigger": self.state.primary_trigger,
                "operational_pain_points": self.state.operational_pain_points,
                "strategic_pain_points": self.state.strategic_pain_points,
                "buyer_context": self.state.buyer_context,
                "messaging_angle": self.state.messaging_angle,
                "lead_pain": self.state.lead_pain,
                "lead_pain_reasoning": self.state.lead_pain_reasoning,
            })
            result = self._run_crew("match", ServiceMatchingCrew().crew(), inputs)
            recommendation = result.pydantic
            if recommendation is None:
                raise RuntimeError("Service matching crew did not return a structured ServiceRecommendation.")
            if self.ranking:
                carry_pain_ids(recommendation, self.ranking)

            if align(self.ranking, recommendation):
                self._use_ranking(self.ranking)
                self._emit("rank", "finished", **self.ranking.model_dump())

            report = self.state.research_report
            recommendation.lead_with_pitch = sanitize_recommendation_text(
                recommendation.lead_with_pitch, report
            )
            recommendation.recommendation_reasoning = sanitize_recommendation_text(
                recommendation.recommendation_reasoning, report
            )
            if text_reuses_excluded_claim(recommendation.headline_service.rationale, report):
                recommendation.headline_service.rationale = sanitize_recommendation_text(
                    recommendation.headline_service.rationale, report
                )
            if text_reuses_excluded_claim(recommendation.headline_service.pain_addressed, report):
                recommendation.headline_service.pain_addressed = sanitize_recommendation_text(
                    recommendation.headline_service.pain_addressed, report
                )

        self.state.headline_service = recommendation.headline_service.service_name
        self.state.lead_with_pitch = recommendation.lead_with_pitch
        self.state.recommendation_reasoning = recommendation.recommendation_reasoning
        self.state.service_shortlist = "\n".join(
            f"- {item.service_name} (fit {item.fit_score}/10, impact {item.impact_score}/10): "
            f"{item.pain_addressed} — {item.rationale}"
            for item in (recommendation.shortlist or [])
        )
        self.state.services_to_avoid = "\n".join(
            f"- {item}" for item in (recommendation.services_to_avoid or [])
        )
        print(f"      Headline service: {self.state.headline_service}")
        self._report("match", recommendation.model_dump())

    def _same_lead_pain(self) -> bool:
        if not self.ranking or "match" not in self.previous:
            return False
        lead = self.ranking.lead_pain.id
        return lead in self.settled_pains and lead == self.previous["rank"]["lead_pain"].get("id")

    def _own_words(self) -> str:
        """What the pages on the company's own site say, as far as research kept it."""
        home = website_host(self.state.company_website or "")
        return "\n".join(
            item["text"] for item in self.state.page_passages or [] if home and website_host(item["source"]) == home
        )

    def _known_figures(self) -> str:
        """Figures we supplied ourselves, so no page has to give them."""
        state = self.state
        return "\n".join((state.service_catalogue, state.notes, state.employee_count, state.annual_revenue))

    def _facts_quality(self) -> str:
        return "\n\n".join(filter(None, (self.state.citation_notes, passages_note(self.state.page_passages))))

    def _dated_reason(self) -> bool:
        if getattr(self, "_drop_timing", False):
            return False
        lead = {"company_name": self.state.company_name, "company_website": self.state.company_website}
        return has_dated_reason(
            self.state.recent_signals, self.state.research_report, self.state.today or None, lead
        )

    def _email_drafter_inputs(
        self,
        rewrite_feedback: str,
        blocking_issues: list[str],
        positive_notes: list[str],
    ) -> dict:
        """Lead context for the drafter, including tagged operational and strategic pains."""
        return {
            "company_name": self.state.company_name,
            "contact_name": self.state.contact_name,
            "contact_title": self.state.contact_title,
            "industry": self.state.industry,
            "recent_signals": self.state.recent_signals,
            "research_report": report_for_downstream(self.state.research_report),
            "citation_notes": self._facts_quality(),
            "fact_conflicts": self.state.fact_conflicts,
            "contact_title_check": self.state.contact_title_check,
            "today": self.state.today,
            "recency_notes": self.state.recency_notes,
            "buyer_context": self.state.buyer_context,
            "primary_trigger": self.state.primary_trigger,
            "lead_pain": self.state.lead_pain,
            "operational_pain_points": self.state.operational_pain_points,
            "strategic_pain_points": self.state.strategic_pain_points,
            "headline_service": self.state.headline_service,
            "lead_with_pitch": self.state.lead_with_pitch,
            "messaging_angle": self.state.messaging_angle,
            "pains_to_defer": self.state.pains_to_defer or "None.",
            "services_to_avoid": self.state.services_to_avoid or "None.",
            "notes": self.state.notes,
            "sender_name": self.state.sender_name,
            "sender_title": self.state.sender_title,
            "sender_company": self.state.sender_company,
            "timing_rule": TIMING_RULES[self._dated_reason()],
            "min_words": self.limits.min_words,
            "max_words": self.limits.max_words,
            "rewrite_feedback": rewrite_feedback,
            "blocking_issues": "\n".join(f"- {i}" for i in blocking_issues),
            "positive_notes": "\n".join(f"- {n}" for n in positive_notes),
        }

    def _email_validator_inputs(self, email, iteration: int) -> dict:
        """Lead context for the validator, including tagged operational and strategic pains."""
        return {
            "company_name": self.state.company_name,
            "contact_name": self.state.contact_name,
            "contact_title": self.state.contact_title,
            "email_subject": email.subject_line,
            "email_body": email.body,
            "word_count": email.word_count,
            "timing_rule": TIMING_RULES[self._dated_reason()],
            "min_words": self.limits.min_words,
            "max_words": self.limits.max_words,
            "iteration": iteration,
            "research_report": report_for_downstream(self.state.research_report),
            "recent_signals": self.state.recent_signals,
            "citation_notes": self._facts_quality(),
            "fact_conflicts": self.state.fact_conflicts,
            "contact_title_check": self.state.contact_title_check,
            "today": self.state.today,
            "recency_notes": self.state.recency_notes,
            "sender_name": self.state.sender_name,
            "sender_title": self.state.sender_title,
            "sender_company": self.state.sender_company,
            "buyer_context": self.state.buyer_context,
            "primary_trigger": self.state.primary_trigger,
            "lead_pain": self.state.lead_pain,
            "operational_pain_points": self.state.operational_pain_points,
            "strategic_pain_points": self.state.strategic_pain_points,
            "headline_service": self.state.headline_service,
            "lead_with_pitch": self.state.lead_with_pitch,
            "pains_to_defer": self.state.pains_to_defer or "None.",
            "services_to_avoid": self.state.services_to_avoid or "None.",
        }

    def _apply_draft(self, email, validation, iteration: int, passed: bool) -> None:
        self.state.email_subject = email.subject_line
        self.state.email_body = email.body
        self.state.email_word_count = email.word_count
        self.state.email_hook_source = email.hook_source
        self.state.email_iteration = iteration
        self.state.validation_verdict = "passed" if passed else validation.verdict
        self.state.email_passed = passed
        self.state.rewrite_direction = validation.rewrite_direction
        self.state.blocking_issues = list(validation.blocking_issues or [])
        self.state.positive_notes = list(validation.positive_notes or [])

    @listen(match_services)
    def draft_and_validate_email(self):
        if not self.state.qualified:
            return

        print("\n[6-7/7] Drafting and validating outreach email...")

        self.state.contact_title_check = contact_title_check_notes(
            {
                "company_name": self.state.company_name,
                "contact_name": self.state.contact_name,
                "contact_title": self.state.contact_title,
            },
            self.state.research_report,
            self.state.recent_signals,
        )
        if "disagrees with the lead input" in self.state.contact_title_check:
            print("      Contact title check:")
            print(f"      {self.state.contact_title_check}")

        iteration = 1
        claims = ClaimMemory()
        rewrite_feedback = self.rewrite.feedback() if self.rewrite else ""
        blocking_issues: list[str] = []
        positive_notes: list[str] = []
        best_key: tuple[int, int, int] | None = None
        best_snapshot: dict | None = None
        rewrite_history: list = []
        drop_timing = False
        out = output_dir()

        while True:
            # An earlier draft goes straight to the checks, as the first attempt.
            earlier = self.earlier.get("write") if iteration == 1 else None
            if earlier:
                print("         Checking the draft from an earlier run.")
                email = OutreachEmail.model_validate(earlier)
                email.body = strip_inline_signature(
                    email.body,
                    self.state.sender_name,
                    self.state.sender_company,
                    self.state.sender_title,
                )
            else:
                print(f"         Iteration {iteration}/{self.limits.drafts} — drafting...")
                draft_result = self._run_crew(
                    "write",
                    EmailDrafterCrew().crew(),
                    self._email_drafter_inputs(rewrite_feedback, blocking_issues, positive_notes),
                    iteration,
                )
                email = draft_result.pydantic
                if email is None:
                    raise RuntimeError("Email drafter crew did not return a structured OutreachEmail.")
                email.subject_line = clean_subject(email.subject_line)
                email.body = strip_inline_signature(
                    clean_body(_normalise_dashes(email.body)),
                    self.state.sender_name,
                    self.state.sender_company,
                    self.state.sender_title,
                )
            email.word_count = email_body_word_count(
                email.body,
                (self.state.sender_name, self.state.sender_title, self.state.sender_company),
            )
            if not earlier:
                # The crew saved the model's own word count, which is often wrong.
                _write(output_dir() / "email_draft_review.md", email.model_dump_json(indent=2))
                self._emit("write", "finished", iteration, **email.model_dump())

            print(f"         Iteration {iteration}/{self.limits.drafts} — validating...")
            validation_result = self._run_crew(
                "check",
                EmailValidatorCrew().crew(),
                self._email_validator_inputs(email, iteration),
                iteration,
            )
            validation = validation_result.pydantic
            if validation is None:
                raise RuntimeError("Email validator crew did not return a structured ValidationResult.")
            validation = use_checkers_verdicts(
                validation, task_text(validation_result, "criteria_check_task")
            )
            as_judged = checks_as_judged(validation)
            validation = settle_timing(validation, False if drop_timing else self._dated_reason())

            recency_issues = email_recency_issues(
                email.body,
                recent_signals=self.state.recent_signals,
                report=self.state.research_report,
                today=self.state.today,
                extra_context="\n".join(
                    part
                    for part in (
                        self.state.recency_notes,
                        self.state.citation_notes,
                        self.state.fact_conflicts,
                        self.state.buyer_context,
                        self.state.primary_trigger,
                        self.state.lead_pain,
                        self.state.operational_pain_points,
                        self.state.strategic_pain_points,
                    )
                    if part
                ),
                company_name=self.state.company_name,
                contact_name=self.state.contact_name,
                sender_name=self.state.sender_name,
                sender_company=self.state.sender_company,
                headline_service=self.state.headline_service,
                company_website=self.state.company_website,
                own_pages=self._own_words(),
            )
            if recency_issues:
                validation = apply_email_recency_gate(validation, recency_issues)
                print("         Recency check failed: old or undated news presented as current.")

            whole = f"{email.subject_line}\n{email.body}"
            today = parse_iso_date(self.state.today)
            extra = event_detail_issues(
                whole, self.state.recent_signals, self.state.research_report, pages, today, self.state.company_name,
            )
            extra += absence_issues(whole)
            extra += figure_issues(whole, self.state.page_passages, self.state.research_report, self._known_figures())
            extra += count_issues(whole, self.state.page_passages)
            wrong = claims.check(
                whole, self.state.recent_signals, self.state.research_report,
                today, self.state.company_name, extra=extra,
            )
            quoted = quoted_rejections(list(wrong) + list(validation.blocking_issues or []), whole)
            if wrong:
                validation = fail_grounded(validation, quoted or wrong)
                print("         The code found a date, a figure or a claim about their website that isn't right.")
            elif validation.blocking_issues:
                kept_issues = quoted_rejections(list(validation.blocking_issues), whole)
                if kept_issues != list(validation.blocking_issues):
                    validation = validation.model_copy(update={"blocking_issues": kept_issues})

            title_notes = contact_title_check_notes(
                {
                    "company_name": self.state.company_name,
                    "contact_name": self.state.contact_name,
                    "contact_title": self.state.contact_title,
                },
                self.state.research_report,
                self.state.recent_signals,
            )
            self.state.contact_title_check = title_notes
            warnings: list[str] = []
            if "disagrees with the lead input" in title_notes:
                warnings.append(title_notes)
            overlap = sender_matches_company_person(
                self.state.sender_name,
                self.state.research_report,
            )
            if overlap:
                warnings.append(
                    "Reviewer warning: the configured sender name matches "
                    f"{overlap} at the lead company. Confirm the sign-off is "
                    "the intended sender before sending."
                )
            self.state.reviewer_warnings = warnings

            passed = email_passes(validation)
            validation = settle_verdict(validation, passed)
            self._emit(
                "check",
                "finished",
                iteration,
                **validation.model_dump(),
                passed=passed,
                reviewer_warnings=warnings,
                as_judged=as_judged,
            )
            quality = email_quality_key(validation, passed=passed)
            snapshot = {
                "email": email,
                "validation": validation,
                "iteration": iteration,
                "passed": passed,
            }
            if best_key is None or quality > best_key:
                best_key = quality
                best_snapshot = snapshot

            validation_text = _format_validation_markdown(
                iteration,
                email,
                validation,
                passed,
                warnings=self.state.reviewer_warnings,
                contact_title_check=self.state.contact_title_check,
            )
            (out / f"email_validation_iter_{iteration}.md").write_text(validation_text, encoding="utf-8")

            if passed:
                self._apply_draft(email, validation, iteration, True)
                print(f"         Passed on iteration {iteration}.")
                break

            if iteration >= self.limits.drafts:
                assert best_snapshot is not None
                self._apply_draft(
                    best_snapshot["email"],
                    best_snapshot["validation"],
                    best_snapshot["iteration"],
                    best_snapshot["passed"],
                )
                print(
                    f"         Max iterations reached. Best draft kept "
                    f"(iteration {best_snapshot['iteration']})."
                )
                break

            issues = quoted_rejections(list(validation.blocking_issues or []), whole)
            if issues:
                validation = validation.model_copy(update={"blocking_issues": issues})
            reason = rejection_reason(validation, issues)
            claim = issues[0] if issues else reason
            step = next_rewrite_step(
                rewrite_history,
                reason,
                timing=timing_problem(reason, validation) and not drop_timing,
                claim=claim,
                company_name=self.state.company_name,
                sender_company=self.state.sender_company,
            )
            rewrite_history.append(step)
            if step.action == "stop":
                assert best_snapshot is not None
                self._apply_draft(
                    best_snapshot["email"],
                    best_snapshot["validation"],
                    best_snapshot["iteration"],
                    False,
                )
                print(
                    f"         Stopped after a repeated rejection. Best draft kept "
                    f"(iteration {best_snapshot['iteration']})."
                )
                break
            rewrite_feedback = validation.rewrite_direction
            if step.instruction:
                rewrite_feedback = "\n".join(part for part in (rewrite_feedback, step.instruction) if part)
            if step.action == "drop_timing":
                drop_timing = True
                self._drop_timing = True
            if self.rewrite:
                rewrite_feedback = self.rewrite.feedback(rejected=rewrite_feedback)
            blocking_issues = validation.blocking_issues
            positive_notes = validation.positive_notes
            iteration += 1

        if best_snapshot is not None:
            best_validation = best_snapshot["validation"]
            best_email = best_snapshot["email"]
            (out / "email_validation.md").write_text(
                _format_validation_markdown(
                    best_snapshot["iteration"],
                    best_email,
                    best_validation,
                    best_snapshot["passed"],
                    warnings=self.state.reviewer_warnings,
                    contact_title_check=self.state.contact_title_check,
                ),
                encoding="utf-8",
            )

        self._trace_email()

    def _trace_email(self) -> None:
        """Finds the research behind each line. A help to the reader, so a failure is only logged."""
        lines = email_line_texts(self.state.email_body, self.state.sender_name)
        evidence = collect_evidence(
            self.state.recent_signals,
            self.state.research_report,
            pages=pages,
            website=self.state.company_website,
        )
        try:
            crew = EmailTracerCrew().crew()
            for agent in crew.agents:
                _wait_through_drops(agent.llm)
            result = crew.kickoff(
                inputs={
                    "company_name": self.state.company_name,
                    "contact_name": self.state.contact_name,
                    "lines": numbered(lines),
                    "pains": numbered(self.pain_names),
                    "evidence": numbered([f"{item.text} ({item.source})" for item in evidence]),
                }
            )
            self._add_usage(result.token_usage)
            traced = resolve(
                result.pydantic,
                lines,
                self.pain_names,
                evidence,
                pages=pages,
                website=self.state.company_website,
            )
        except Exception:
            logger.exception("Couldn't trace the email's lines")
            return
        self._emit("check", "traced", self.state.email_iteration, lines=traced)

    @listen(draft_and_validate_email)
    def save_outputs(self):
        out = output_dir()

        if not self.state.qualified:
            _write(
                out / "disqualified.md",
                f"# Disqualified Lead — {self.state.company_name}\n\n"
                f"**Score:** {self.state.qualification_total_score}/100  \n"
                f"**Threshold:** {self.state.threshold}  \n\n"
                f"**Reasoning:** {self.state.qualification_reasoning}\n",
            )
            cost_summary = format_cost_summary(
                self.state.total_prompt_tokens,
                self.state.total_completion_tokens,
                self.state.total_tokens,
                self.state.total_requests,
            )
            print("\nLead disqualified. Report saved to output/disqualified.md")
            print(cost_summary)
            self._archive_current_run()
            return

        validation_note = (
            "Passed all criteria"
            if self.state.email_passed
            else f"Max iterations reached — review before sending ({self.state.validation_verdict})"
        )
        to_line = f"**To:** {self.state.contact_email}  \n" if self.state.contact_email else ""
        _write(
            out / "outreach_email.md",
            f"# Outreach Email — {self.state.contact_name} @ {self.state.company_name}\n\n"
            f"{to_line}"
            f"**Validation:** {validation_note}  \n"
            f"**Iteration:** {self.state.email_iteration}/{self.limits.drafts}  \n"
            f"**Hook source:** {self.state.email_hook_source}  \n"
            f"**Word count:** {self.state.email_word_count}\n\n"
            f"---\n\n"
            f"Subject: {self.state.email_subject}\n\n"
            f"{self.state.email_body}\n",
        )

        discovery = "\n".join(f"- {q}" for q in self.state.discovery_questions) or "_None recorded._"
        defer = self.state.pains_to_defer or "_None recorded._"
        shortlist = self.state.service_shortlist or "_None recorded._"
        avoid = self.state.services_to_avoid or "_None recorded._"

        _write(
            out / "lead_summary.md",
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
            f"## Discovery Questions\n{discovery}\n\n"
            f"## Pains to Defer\n{defer}\n\n"
            f"## Pain Strategic Note\n{self.state.pain_strategic_note}\n\n"
            f"## Headline Service\n{self.state.headline_service}\n\n"
            f"## Service Shortlist\n{shortlist}\n\n"
            f"## Services to Avoid\n{avoid}\n\n"
            f"## Lead-With Pitch\n{self.state.lead_with_pitch}\n\n"
            f"## Recommendation Reasoning\n{self.state.recommendation_reasoning}\n\n"
            f"## Catalogue Source\n{self.state.catalogue_source}\n\n"
            f"## Research Citation Notes\n{self.state.citation_notes}\n\n"
            f"## Signal Recency\n{self.state.recency_notes}\n\n"
            f"## Lead vs Research Conflicts\n{self.state.fact_conflicts}\n",
        )

        cost_summary = format_cost_summary(
            self.state.total_prompt_tokens,
            self.state.total_completion_tokens,
            self.state.total_tokens,
            self.state.total_requests,
        )

        print(f"\n{'='*60}")
        print("  OUTREACH DRAFT READY FOR REVIEW")
        print(f"  {self.state.contact_name} @ {self.state.company_name}")
        print(f"  Subject: {self.state.email_subject}")
        print(f"  Validation: {validation_note}")
        print(f"{'='*60}")
        print(cost_summary)
        print(f"{'='*60}\n")
        print("  Saved: output/outreach_email.md")
        print("  Saved: output/lead_summary.md")
        self._archive_current_run()
        print()


def _least_random(llm: Any) -> None:
    """The same question gets closer to the same answer. Models that have no such setting ignore it."""
    if getattr(llm, "temperature", 0) is None:
        llm.temperature = 0


def _wait_through_drops(llm: Any) -> None:
    """Makes an agent's model keep trying while the connection is away."""
    if not hasattr(llm, "max_retries"):
        return
    llm.max_retries = CONNECTION_RETRIES
    # CrewAI makes the connection with the agent, before this can change it.
    client = getattr(llm, "_client", None)
    if hasattr(client, "max_retries"):
        client.max_retries = CONNECTION_RETRIES


def _format_validation_markdown(
    iteration,
    email,
    validation,
    passed: bool,
    warnings: list[str] | None = None,
    contact_title_check: str = "",
) -> str:
    lines = [
        f"# Email validation — iteration {iteration}",
        "",
        f"**Computed pass:** {passed}",
        f"**Verdict:** {validation.verdict}",
        "",
        f"Subject: {email.subject_line}",
        "",
        email.body,
        "",
        "## Criteria",
    ]
    for name in (
        "grounded",
        "warm",
        "genuinely_human",
        "kind",
        "brief",
        "on_business",
        "specific",
        "urgent",
        "style",
    ):
        criterion = getattr(validation, name, None)
        if criterion is None:
            continue
        lines.append(
            f"- {name}: {criterion.verdict} ({criterion.score}/10) — {criterion.evidence}"
        )
    if validation.blocking_issues:
        lines.extend(["", "## Blocking issues"])
        lines.extend(f"- {issue}" for issue in validation.blocking_issues)
    if contact_title_check:
        lines.extend(["", "## Contact title check", contact_title_check])
    if warnings:
        lines.extend(["", "## Reviewer warnings"])
        lines.extend(f"- {warning}" for warning in warnings)
    return "\n".join(lines) + "\n"


def _normalise_dashes(text: str) -> str:
    """Collapse all em-dash spacing variants to a single spaced form: ' — '."""
    import re
    return re.sub(r"\s*—\s*", " — ", text)


def _write(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
