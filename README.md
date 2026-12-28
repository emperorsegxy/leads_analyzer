# Leads Analyzer

CrewAI flow that researches a company, qualifies the lead, analyses buyer pain, matches a 3GS Network service, and drafts a cold email for human review. The pipeline does not send email.

## Pipeline

1. Load the full 3GS catalogue (or the one supplied with the lead), then research the company and compile a report plus recent signals. Agents are given today's date. Each recent trigger and other time-sensitive claim needs a date or as-of period and a source link. Key claims keep a URL; named sources without a URL are flagged; unsourced claims are marked unverified; a sourced claim is not left tagged unverified. Scraped leadership names and titles are kept in the compiled report. Undated signals are treated as not confirmed recent. A signal takes the date the research noted beside the page it links to, so an old page can't borrow a newer article's date. After the agents finish, code runs the same three job searches every time, opens the adverts that name the company, reads each one's real posting date, and adds recent ones to the signals. It also opens the company's homepage and main pages and lists what they show. These reads use no model calls. Searches and pages that didn't work are reported in `search_problems`. Each own search is logged in full, and a short structured summary is saved as `own_search.json`. A page that returns `This page couldn't be opened` is recorded as an open failure, not as page text. On a rerun, pass `recheck_links` (or set `RECHECK_LINKS`) to reopen earlier news pages live; kept items get the date on the page now, and gone items are saved in `recheck_links.json` with the reason `expired`, `page wouldn't open`, `not about them`, `not found`, `not supported`, or `date unclear`. A kept item is used only when the page supports the claim and the story's own date is clear. A company size, place, founding year or revenue only keeps its link when that page says it. Lead-input conflicts — including founding year, website, employee count, location, and a contact title that disagrees with sourced leadership research — are detected in code and flagged before later stages run. The lead contact is not overwritten. Someone else holding the contact's own top title is flagged, and the report repeating the lead's contact doesn't count as confirming it. Sources and signals must be about the lead company: look-alikes that share a ticker, acronym, or similar name, and sector news standing in for company news, do not count as company facts or recent signals, and later stages cannot reuse claims tagged `[not this company]`. Missing company facts, including revenue with no company-specific financial evidence, are recorded as not found rather than estimated from generic data. Conflicts keep both values and are not settled with a guessed middle figure. Only a value the lead has can be the lead's side of a conflict. When two sources disagree and the lead gave nothing, both sources are named. A job's exact day only stands when the advert's own page was opened and gives it; otherwise, and on sites that change the date when a job is renewed, only the month is kept. Inferences, the compile date, and background facts such as year founded are not classified as recent signals.
2. Qualify the lead against a 60-point default threshold. Scoring treats startups, small companies, SMEs, and mid-sized companies with a commercial motion and growth potential as in profile, matching the 3GS catalogue. Small scale or undisclosed funding alone is not a reason to fail. Companies with no commercial motion, or that clearly cannot use any 3GS service, can still fail. The flow recomputes the total from the five criterion scores.
3. Analyse operational and strategic pain points from the checked research report and the catalogue. Pain analysis does not run independent web searches. A pain is observed only when a sourced research line with a supporting URL backs it; inferences are never labelled observed.
4. Rate and prioritise pains against the catalogue. The agents score each pain, and code does the sums and picks the pain to lead with: the highest priority one with a service in the catalogue, an urgency of at least 7, and enough meaning to open a conversation. Higher priority pains that were passed over are kept with the reason.
5. Match a headline service. It has to treat the lead pain. If the agents pick one that doesn't, code swaps in the best shortlisted service that does, and only changes the lead pain when nothing on the shortlist treats it. A pain leads when a service fixes it (5 or more out of 10). One our service only partly fixes (4) can take the lead when it has the higher priority and its impact is at least 3 points higher, and then every later step is told not to promise a full fix.
6. Draft and validate an outreach email (up to 10 attempts), keeping the strongest draft. Before drafting and during validation, the lead contact title is checked against researched leadership. Validation records a non-blocking reviewer warning when the configured sender name matches a person at the lead company. The validator rejects emails that present old or undated news as current, judged against today's date and dated facts in the recent signals, the full research report, and the other dated context the email stage receives. Code also fails Grounded, whatever score the model gave, when the email has a date that no research line about the same thing gives, or says something is missing from the company's website, which reading some pages can't prove. Problems built on such a claim are dropped before ranking. Every price, count and percentage is compared with the page's own words, which are kept with the research in `page_passages`. A figure no page gives fails, and so does one that lost what it covers, such as "luxury", "from" or "up to". The email pass rule is unchanged.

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

## Running from another app

Install this repo as a package and call `run_lead`. It returns the final flow state, and raises if the run fails.

```python
from leads_analyzer.runner import run_lead

state = run_lead(
    {
        "company_name": "Acme",
        "company_website": "https://example.com",
        "contact_name": "Ada",
        "contact_title": "CEO",
        "contact_email": "ada@example.com",
        "sender_name": "Tobi Ade",
        "sender_title": "Partnerships Lead",
        "threshold": 60,
    },
    workspace="/var/lib/leads/runs/42",
    on_event=lambda event: print(event.step, event.state, event.attempt),
)
```

- **Progress:** each step (`research`, `qualify`, `pains`, `rank`, `match`, `write`, `check`) sends `started`, one `agent_done` per agent task, then `finished` with its results in `event.data`. Write and check repeat for each draft, numbered by `event.attempt`; `state.email_iteration` is the draft that was kept. If your handler raises, the error is logged and the run carries on.
- **Starting part of the way through:** pass `earlier={"research": data, "qualify": data}` with the `event.data` of each finished step from a previous run, and the flow carries on from the next one. To start from the checks, include the draft to check.
- **Checking an email someone edited:** pass their draft in `earlier["write"]` and `check_only=True`. The nine checks run once on their exact words, and nothing is reworded.
- **No dated reason:** when research finds no recent, dated news, the `check` event has `urgent.verdict` set to `"none"` and the email can still pass. The writer is told to leave timing out, and an email that invents a reason still fails.
- **What the checker said:** the code overrules the checker for a wrong date, figure or claim. The `check` event has the final checks, and `as_judged` has the nine as the checker left them.
- **Rewriting from a note:** pass every step before the draft in `earlier`, and `rewrite=Rewrite(note, subject, body)` with the draft they were reading. It writes and checks up to three drafts. Both of these accept emails from 80 words, so "make it shorter" can work; the engine's own drafts keep the 150–200 rule.
- **Leading with another service:** pass every step before the draft in `earlier`, and `service` with a name from the shortlist. The pain it treats becomes the lead pain, the new ranking and match are sent as `finished` events marked `chosen`, and a new email is written around them in up to three drafts.
- **Where each line came from:** after the last check, a `traced` event lists the kept email's lines with the pain and the sourced finding each one rests on, if any. A small extra model call does this. If it fails, the run carries on without it.
- **Connection drops:** an AI call that can't connect is tried for about a minute, and the agent repeats that twice, before the run fails.
- **Files:** everything the run writes stays inside `workspace`. Give each run its own.
- **Several runs at once:** start one process per run. CrewAI saves files relative to the process's working directory, so a second `run_lead` in the same process is refused.
- **Sender:** a `sender_name` in the lead replaces the whole `.env` signature, so a missing title stays blank rather than borrowing someone else's. `sender_company` still falls back to `.env`.
- **Contact email:** saved with the run and shown on the draft. It isn't sent to the agents.
- **Keeping a rerun steady:** pass `previous`, the same kind of data as `earlier`, from the last run that finished. Research always runs. Then code compares its recent news and its sourced size, revenue and funding with what the last run rested on, saved as `basis` on the research event. With nothing new, that run's score, pains, ranking and offer are used again, and those events carry `kept`. With something new, only what it touches is worked out again: other pains keep their wording, ids and scores, and the offer stays while the same unchanged pain leads. New lead details, a new catalogue or a change to our own scoring rules starts everything again. `compared` on the research event says which happened. Leave `previous` out to judge the lead from scratch.
- **Rechecking earlier news:** pass `recheck_links` on the lead, as `run_lead(..., recheck_links=[...])`, or as `RECHECK_LINKS` JSON. Each item is a URL or `{"url", "claim", "saved_date"}`. The saved date is never reused. The research `finished` event includes `own_search` and `recheck`.
- **Keys:** set the API keys as environment variables. An installed copy doesn't read this repo's `.env`.

## Tests

```bash
uv run pytest
```

Tests cover scoring gates, catalogue formatting, pain extraction, draft selection, cost estimates, research citation, conflict, recency, evidence labels, leadership preservation, source URLs, output-path hygiene, run archiving, and guarded search queries, plus imports without API keys. They do not call live LLM, search, or Pinecone APIs.

## Configuration

Crew agents and tasks live under `src/leads_analyzer/crews/*/config/`. The flow is `src/leads_analyzer/flows/leads_flow.py`. The sample lead is in `src/leads_analyzer/main.py`.
