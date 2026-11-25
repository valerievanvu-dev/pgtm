# parallel-gtm-engine

An AI-native prospecting engine and a proof-of-concept (PoC) scorecard, both built on
[Parallel](https://parallel.ai)'s web APIs. It finds companies that need live web data,
enriches and ranks them with cited evidence, watches them for buying signals, and writes
a brief for each top account. The scorecard is the evaluation I'd run with a customer
before they commit spend.

Try it without an API key: `pgtm --demo run` uses fictional companies on the reserved
`.example` domain.

**What it does for a seller**
- **Targets by industry, any stage.** `pgtm run --industry legal,insurance`. Any funding stage qualifies, as long as the company is AI-native.
  Industry becomes a FindAll match condition, so filtering happens at the source, with citations.
  Each industry gets its own FindAll run, and an account is kept only if its enriched industry is
  targeted. Every account links to its official website (never Crunchbase or LinkedIn); competitors
  and model labs on `findall.exclude_list` are removed; `targeting.seed_accounts` names companies
  that are always researched for an industry, even if FindAll does not return them.
  The report has industry and stage filter buttons too.
- **Alerts you in Slack.** A daily digest of new trigger events (funding, leadership changes,
  competitor mentions, hiring, launches, partnerships), grouped by account, priority events first,
  each with the contact to reach and a source link. Events are never sent twice.
- **Names the right person.** A technical buyer and a backup contact for each account: name,
  title and public profile link, each with a citation and confidence rating.

## How each Parallel API is used

The pipeline uses all five of Parallel's core APIs (FindAll, Task, Search, Extract, Monitor)
plus Task API Deep Research.

| Step | Parallel API | Call | What comes back |
|---|---|---|---|
| 1. Build the total addressable market (TAM) | **FindAll** | `client.beta.findall.create(objective, match_conditions, generator="core", exclude_list=…)` | Companies matching every condition, each condition backed by citations |
| 2. Enrich + rank | **Task API** (via FindAll `enrich`) | `client.beta.findall.enrich(findall_id, processor="core", output_schema=…)` | 14 fields per account (product, use case, provider, funding, industry, stage, hiring, buyer and backup contact), each with **Basis**: citations, reasoning, `high/medium/low` confidence; scored locally |
| 3. Verify | **Search + Extract** | `client.search(objective, search_queries, mode="advanced")` then `client.extract(urls, objective, session_id=…)` | Pages naming each account's current web provider, read in full; exact quotes confirm or correct the field |
| 4. Buying signals | **Monitor** | `client.monitor.create(type="event_stream", frequency="1d", settings={query, output_schema, include_backfill})` | Structured events (`signal_type`, `summary`, `why_it_matters`), sent to Slack by `pgtm alerts` |
| 5. Brief | **Task API** | `client.task_run.create(input={…}, processor="core", task_spec={output_schema: json})` | Cited why-now, product angle, likely objection, discovery questions |
| 6. Pre-meeting read | **Task API Deep Research** | `client.task_run.create(input="…", processor="pro", task_spec={output_schema: {"type": "text"}})` | Long markdown report with inline citations for the top 3 accounts |

Design choices worth noting:
- **Verify what decides the pitch.** The current web provider decides whether the pitch is
  displacement, build vs. buy, or greenfield. Search finds the pages and Extract reads them in
  full; one `session_id` ties both calls into a single research task. A confirmed quote lifts the
  field to high confidence; no quote leaves the enrichment value as it was.
- **Confidence-weighted scoring.** A claim Basis rates "low" counts for 40% of its points and
  gets flagged for a human check. That turns Parallel's calibration into a sales-process control.
- **Existing customers excluded** via `exclude_list`, so new-logo prospecting doesn't
  re-find accounts that belong to an expansion motion.
- **Structured monitor output.** Signals come back as typed JSON, so they can drive
  routing (for example, a `competitor_mention` goes to the account executive the same day).

## PoC scorecard

Follows Parallel's own guide, [How to Eval Parallel Search](https://docs.parallel.ai/search/evaluating-search.md):
hold the harness constant, change one variable, grade against a hand-verified gold set,
count failures, repeat at least three times, and read results as a Pareto frontier
(accuracy against cost and latency) rather than one winner.

- **Track A: enrichment by processor.** The same schema runs on `lite`, `base` and `core`.
  Measures field accuracy, wrong vs. abstain ("Not Found"; the guide rewards abstaining
  over a confident wrong answer), **calibration** (accuracy of high- vs. low-confidence
  fields), latency at the median (p50) and slow end (p95), and dollars per 1,000 runs.
- **Track B: search by mode and provider.** `turbo`, `fast`, `basic` and `advanced`, plus
  optional Exa and Tavily adapters. Grades recall@5 (does a returned excerpt contain
  the gold answer?). That's a retrieval proxy. Next step: add a fixed LLM answerer and
  judge for end-to-end accuracy, as the guide recommends.

### Your gold sets

The `.example.jsonl` files are fictional and only exist for demo mode. For a real run,
create `scorecard/gold_enrichment.jsonl` and `scorecard/gold_search.jsonl` (same format,
these take priority) from questions you have actually answered and verified by hand,
for example from your equity research. Include fresh facts that model weights can't know.

```jsonl
{"id": "e01", "input": {"company_name": "…", "company_url": "https://…"}, "expected": {"founded_year": "…", "hq_city": "…"}}
{"id": "s01", "problem": "…question…", "answer": "…short gold answer…", "search_queries": ["3-6 word query"]}
```

## Run it

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e .
cp .env.example .env              # add PARALLEL_API_KEY

pgtm --demo run                   # offline, fictional data -> out/demo/
pgtm run                          # live: tam → score → verify → monitors → signals → briefs → deep research → report
pgtm run --industry legal,insurance   # targeted run (any stage)
pgtm alerts                       # daily: new events -> Slack (also refreshes scores and report)
pgtm scorecard all --repeats 3 --competitors exa,tavily
```

Live outputs land in `out/` (demo outputs in `out/demo/`, so the two never mix). Every command prints `Mode: LIVE` or `Mode: DEMO` first. Outputs: `report.html`, `accounts.csv`, `slack_preview.html`, `scorecard.html`, `scorecard.json`,
and `state.json` (FindAll run ID, monitor IDs, alerted event IDs).

**If accounts show empty fields**, enrichment was still running when results were fetched.
`pgtm tam --refresh` re-downloads the same run's results (no new search, no FindAll cost),
then `pgtm score && pgtm report`.

**Use `core` for real lists.** `preview` evaluates only 5-10 candidates in total; it exists
to check the setup, so a preview run with several conditions often returns 0-2 matches.

**Cost control.** FindAll `core` has a fixed fee per run plus a fee per match, and Deep
Research on `pro` costs $100 per 1,000 runs (3 runs per pipeline by default; see `config/pricing.yaml`). Set `generator: preview` and `match_limit: 10` for a cheap
first pass, and check the pricing page before quoting numbers.

## Slack alerts

1. In Slack, create an app with an [Incoming Webhook](https://api.slack.com/messaging/webhooks)
   for the channel you want, and put the URL in `.env` as `SLACK_WEBHOOK_URL`.
2. `pgtm alerts --dry-run` builds the message without posting; open `out/slack_preview.html` to see it.
3. `pgtm alerts` pulls new Monitor events, re-scores, and posts one digest:
   - one block per account, priority events first (`alerts.priority_signals` in `config/icp.yaml`);
   - each event with a summary, why it matters, and a source link;
   - the contact to reach, and any account that moved up a tier;
   - accounts below `alerts.min_tier` are skipped; event IDs are stored so nothing is sent twice.
   - trigger events tracked: funding, leadership change, new team member (with name and title),
     product launch, competitor mention, hiring, partnership;
   - **lead data refresh**: each event re-runs the Task API on the fields it affects
     (`alerts.refresh_fields`), e.g. a leadership change re-checks the buyer and backup contact.
     The digest shows every change (old → new). `--no-refresh` skips it.
4. Run it daily. Either:
   - **GitHub Actions** (included, `.github/workflows/daily-alerts.yml`): add repo secrets
     `PARALLEL_API_KEY` and `SLACK_WEBHOOK_URL`, run the workflow once by hand with `run`,
     then it posts every weekday morning. State is kept in the Actions cache.
   - **cron on your own machine**: `7 7 * * 1-5 cd ~/parallel-gtm-engine && .venv/bin/pgtm alerts`.

## Contacts

The Task API fills a technical buyer and a backup contact for each account from public
business sources (company sites, press, public professional profiles), each with a citation
and confidence. It does not guess email addresses. For verified emails, import
`out/accounts.csv` into a data provider such as Clay (name, company domain and profile URL
are all in the file). Low-confidence or missing contacts are flagged in the report.

## Edit the ideal customer profile

Everything Parallel receives lives in `config/icp.yaml`: the FindAll objective and match
conditions, target industries, enrichment fields, scoring weights, monitor query,
alert rules and briefs. Add an industry by adding a key and plain-English description under
`targeting.industry_options`. Change the
segment (say, legal AI or insurance underwriting) by editing that file, not the code.

## Layout

```
config/icp.yaml          ICP, enrichment schema, scoring, monitors
config/pricing.yaml      $ per 1K calls (Parallel pricing page, checked 2026-11-24)
pgtm/tam.py              FindAll + enrich
pgtm/score.py            confidence-weighted scoring, CSV
pgtm/verify.py           Search + Extract provider check
pgtm/research.py         Task API Deep Research reports
pgtm/alerts.py           Slack digest of new trigger events
.github/workflows/       daily alerts schedule
pgtm/signals.py          Monitor create / pull
pgtm/brief.py            Task API account briefs
pgtm/report.py           HTML report
pgtm/scorecard/          PoC harness + HTML
pgtm/demo.py             offline client built from the SDK's own response models
```

Built with `parallel-web` 1.5. The live request paths were checked against a mock
transport: `/v1beta/findall/runs` (+ `/enrich`, `/result`), `/v1/monitors`,
`/v1/tasks/runs` (JSON and text outputs), `/v1/search`, `/v1/extract`.
