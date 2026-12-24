# Leads Analyzer

CrewAI flow that researches a company, qualifies the lead, analyses buyer pain, matches a 3GS Network service, and drafts a cold email for human review. The pipeline does not send email.

## Pipeline

1. Research the company and compile a report plus recent signals.
2. Qualify the lead against a 60-point default threshold. The flow recomputes the total from the five criterion scores.
3. Analyse operational and strategic pain points, using the full research report.
4. Search the 3GS catalogue (Pinecone when the index is populated, otherwise the local JSON catalogue) and rate pains.
5. Match a headline service.
6. Draft and validate an outreach email, keeping the strongest draft.

## Installation

Python >= 3.10 and < 3.14. This project uses [uv](https://docs.astral.sh/uv/).

```bash
pip install uv
uv sync
```

Copy the example environment file and fill in keys:

```bash
cp .env.example .env
```

Required keys:

- `OPENAI_API_KEY` — embeddings and gpt-4o-mini agents
- `DEEPSEEK_API_KEY` — DeepSeek agents
- `SERPER_API_KEY` — web search during research and pain analysis

Recommended:

- `PINECONE_API_KEY` (or the legacy `PINE_CONE_API_KEY`) — catalogue similarity search
- `SENDER_NAME`, `SENDER_TITLE`, `SENDER_COMPANY` — email signature

## Populate the Pinecone catalogue

The flow can run from `src/assets/3gs-catalogue.json` when Pinecone is missing or empty. For similarity search, upsert the catalogue once:

```bash
PYTHONPATH=src uv run python src/utils/save_product_catalogue.py
```

This repository cannot confirm whether an existing Pinecone index is already populated. Check the index `3gs-knowledge-base` in your Pinecone project before relying on search hits.

## Running

From the repo root:

```bash
uv run kickoff
```

Or pass a JSON lead:

```bash
uv run run_with_trigger '{"company_name": "Acme", "company_website": "https://example.com", "contact_name": "Ada", "contact_title": "CEO", "industry": "Fintech", "employee_count": "50-100", "annual_revenue": "$5M-$10M", "location": "Lagos", "funding_stage": "Series A", "notes": ""}'
```

Outputs are written to `output/` at the repo root, including the research report, lead summary, outreach draft, and per-iteration validation notes.

## Tests

```bash
uv run pytest
```

Tests cover scoring gates, catalogue formatting, pain extraction, draft selection, cost estimates, and imports without API keys. They do not call live LLM, search, or Pinecone APIs.

## Configuration

Crew agents and tasks live under `src/leads_analyzer/crews/*/config/`. The flow is `src/leads_analyzer/flows/leads_flow.py`. The sample lead is in `src/leads_analyzer/main.py`.
