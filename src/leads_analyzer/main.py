#!/usr/bin/env python
import json
import sys

from leads_analyzer.flows.leads_flow import LeadsAnalyzerFlow

# ---------------------------------------------------------------------------
# Default service catalogue — replace or extend with your actual offerings
# ---------------------------------------------------------------------------
DEFAULT_SERVICE_CATALOGUE = """
- Growth Strategy Consulting: end-to-end go-to-market strategy for companies
  entering new markets or scaling an existing motion. Best for post-Series A
  companies and SMEs preparing for cross-border expansion.

- Revenue Operations Setup: building or rebuilding the CRM, pipeline, and
  reporting infrastructure that underpins a scalable sales team. Best for
  companies whose ops have not kept pace with headcount growth.

- Outbound Sales Programme: designing and running a structured outbound
  function — ICP definition, sequencing, playbooks, and SDR coaching.
  Best for companies that rely heavily on inbound and want to add a
  predictable outbound channel.

- Market Entry Advisory: research, partner identification, regulatory
  mapping, and go-to-market plan for companies expanding into a new geography.
  Best for fintechs and professional services firms entering Africa, the
  Middle East, or emerging markets. 

- Commercial Due Diligence: independent assessment of a target company's
  revenue quality, pipeline health, and go-to-market strategy. Best for
  PE/VC investors ahead of a transaction.
"""


def kickoff():
    """Run the full leads analysis and outreach pipeline with a sample lead."""
    lead = {
        "company_name": "Paystack",
        "company_website": "https://paystack.com",
        "contact_name": "Shola Akinlade",
        "contact_title": "CEO",
        "industry": "Fintech / Payments",
        "employee_count": "200-500",
        "annual_revenue": "$10M-$50M",
        "location": "Lagos, Nigeria",
        "funding_stage": "Acquired (Stripe, 2020)",
        "notes": "",
        "threshold": 60,
        "service_catalogue": "",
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
    payload.setdefault("service_catalogue", DEFAULT_SERVICE_CATALOGUE)

    flow = LeadsAnalyzerFlow()
    flow.kickoff(inputs=payload)


def plot():
    """Render the flow graph (saves an HTML file in the working directory)."""
    LeadsAnalyzerFlow().plot()


if __name__ == "__main__":
    kickoff()
