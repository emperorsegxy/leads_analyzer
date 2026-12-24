#!/usr/bin/env python
import json
import sys

from leads_analyzer.catalogue import format_catalogue_for_prompt
from leads_analyzer.env import load_env, missing_runtime_keys, sender_identity
from leads_analyzer.flows.leads_flow import LeadsAnalyzerFlow

# Full 3GS catalogue. The flow uses this unless the lead supplies its own.
DEFAULT_SERVICE_CATALOGUE = format_catalogue_for_prompt()


def _lead_with_defaults(lead: dict) -> dict:
    load_env()
    identity = sender_identity()
    payload = dict(lead)
    payload.setdefault("threshold", 60)
    payload.setdefault("service_catalogue", "")
    payload.setdefault("sender_name", identity["sender_name"])
    payload.setdefault("sender_title", identity["sender_title"])
    payload.setdefault("sender_company", identity["sender_company"])
    return payload


def _run_flow(lead: dict) -> None:
    missing = missing_runtime_keys()
    if missing:
        raise SystemExit(
            "Missing required API keys: "
            + ", ".join(missing)
            + ". Copy .env.example to .env and fill in the values."
        )
    flow = LeadsAnalyzerFlow()
    try:
        flow.kickoff(inputs=_lead_with_defaults(lead))
    except Exception as exc:
        raise SystemExit(f"Pipeline failed: {exc}") from exc


def kickoff():
    """Run the full leads analysis and outreach pipeline with a sample lead."""
    lead = {
        "company_name": "Wakanow",
        "company_website": "https://www.wakanow.com",
        "contact_name": "Adebayo Adedeji",
        "contact_title": "CEO",
        "industry": "Travels",
        "employee_count": "200-500",
        "annual_revenue": "$10M-$50M",
        "location": "Lagos, Nigeria",
        "funding_stage": "",
        "notes": "",
        "threshold": 60,
    }
    _run_flow(lead)


def run_with_trigger():
    """
    Accept a JSON lead payload from the command line and run the pipeline.

    Usage:
        python -m leads_analyzer.main '{"company_name": "Acme", ...}'
    """
    if len(sys.argv) < 2:
        raise SystemExit("Provide a JSON lead payload as the first argument.")

    try:
        payload = json.loads(sys.argv[1])
    except json.JSONDecodeError as exc:
        raise SystemExit(f"Invalid JSON payload: {exc}") from exc

    _run_flow(payload)


def plot():
    """Render the flow graph (saves an HTML file in the working directory)."""
    LeadsAnalyzerFlow().plot()


if __name__ == "__main__":
    kickoff()
