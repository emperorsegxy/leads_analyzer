# Leads Analyzer

CrewAI flow that researches a company, qualifies the lead, analyses buyer pain, matches a 3GS Network service, and drafts a cold email for human review. The pipeline does not send email.

## Pipeline

1. Load the full 3GS catalogue (or the one supplied with the lead), then research the company and compile a report plus recent signals. Agents are given today's date. Each recent trigger and other time-sensitive claim needs a date or as-of period and a source link. Key claims keep a URL; named sources without a URL are flagged; unsourced claims are marked unverified; a sourced claim is not left tagged unverified. Scraped leadership names and titles are kept in the compiled report. Undated signals are treated as not confirmed recent. Lead-input conflicts — including founding year, website, employee count, location, and a contact title that disagrees with sourced leadership research — are detected in code and flagged before later stages run. The lead contact is not overwritten. Sources and signals must be about the lead company: look-alikes that share a ticker, acronym, or similar name, and sector news standing in for company news, do not count as company facts or recent signals, and later stages cannot reuse claims tagged `[not this company]`. Missing company facts, including revenue with no company-specific financial evidence, are recorded as not found rather than estimated from generic data. Conflicts keep both values and are not settled with a guessed middle figure. Inferences, the compile date, and background facts such as year founded are not classified as recent signals.
2. Qualify the lead against a 60-point default threshold. Scoring treats startups, small companies, SMEs, and mid-sized companies with a commercial motion and growth potential as in profile, matching the 3GS catalogue. Small scale or undisclosed funding alone is not a reason to fail. Companies with no commercial motion, or that clearly cannot use any 3GS service, can still fail. The flow recomputes the total from the five criterion scores.
3. Analyse operational and strategic pain points from the checked research report and the catalogue. Pain analysis does not run independent web searches. A pain is observed only when a sourced research line with a supporting URL backs it; inferences are never labelled observed.
4. Rate and prioritise pains against the catalogue.
5. Match a headline service.
6. Draft and validate an outreach email (up to 10 attempts), keeping the strongest draft. Before drafting and during validation, the lead contact title is checked against researched leadership. Validation records a non-blocking reviewer warning when the configured sender name matches a person at the lead company. The validator rejects emails that present old or undated news as current, judged against today's date and dated facts in the recent signals, the full research report, and the other dated context the email stage receives. The email pass rule is unchanged.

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

- `OPENAI_API_KEY` — gpt-4o-mini agents, the gpt-6.2-sol email writer, and embeddings
- `DEEPSEEK_API_KEY` — DeepSeek agents
- `SERPER_API_KEY` — web search during research and pain analysis

Recommended:

- `SENDER_NAME`, `SENDER_TITLE`, `SENDER_COMPANY` — email signature

## Service catalogue

Every run uses the full catalogue in `src/assets/3gs-catalogue.json`. To use a different one, pass its text as `service_catalogue` in the lead payload.

The flow does not use Pinecone. `src/utils/save_product_catalogue.py` can still index the catalogue for separate experiments, and needs `PINECONE_API_KEY` (or the legacy `PINE_CONE_API_KEY`).

## Running

From the repo root:

```bash
uv run kickoff
```

Or pass a JSON lead:

```bash
uv run run_with_trigger '{"company_name": "Acme", "company_website": "https://example.com", "contact_name": "Ada", "contact_title": "CEO", "industry": "Fintech", "employee_count": "50-100", "annual_revenue": "$5M-$10M", "location": "Lagos", "funding_stage": "Series A", "notes": ""}'
```

Outputs are written to `output/` at the repo root, including the research report, lead summary, outreach draft, and per-iteration validation notes. Each run clears the previous run's files first, including a leftover `disqualified.md`. After a qualified or disqualified run finishes, the same artifacts are copied into `runs/<YYYYMMDD_HHMMSS>_<company_slug>/` with a `run_meta.json` summary so later bulk analysis can compare runs. `runs/` is gitignored. Crew task files use a relative `output/` path so they do not create nested copies of an absolute filesystem path.

## Tests

```bash
uv run pytest
```

Tests cover scoring gates, catalogue formatting, pain extraction, draft selection, cost estimates, research citation, conflict, recency, evidence labels, leadership preservation, source URLs, output-path hygiene, run archiving, and guarded search queries, plus imports without API keys. They do not call live LLM, search, or Pinecone APIs.

## Configuration

Crew agents and tasks live under `src/leads_analyzer/crews/*/config/`. The flow is `src/leads_analyzer/flows/leads_flow.py`. The sample lead is in `src/leads_analyzer/main.py`.
