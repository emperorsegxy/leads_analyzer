#!/usr/bin/env python
import json
import sys

from leads_analyzer.flows.leads_flow import LeadsAnalyzerFlow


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

    flow = LeadsAnalyzerFlow()
    flow.kickoff(inputs=lead)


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

    payload.setdefault("threshold", 60)

    flow = LeadsAnalyzerFlow()
    flow.kickoff(inputs=payload)


def plot():
    """Render the flow graph (saves an HTML file in the working directory)."""
    LeadsAnalyzerFlow().plot()


if __name__ == "__main__":
    kickoff()
