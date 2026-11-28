# parallel-gtm-engine

A go-to-market engine built on [Parallel](https://parallel.ai)'s web APIs, and the eval harness a
buyer would use to judge it. Point it at an ideal customer profile and it finds the companies,
researches them with cited evidence, ranks them, watches them for buying signals, names the
buyer, drafts the first email, and sets up a fair, buyer-run comparison against a competitor.

Everything a vendor receives lives in one YAML file, so a seller can retarget it at a new
segment without touching code. Try it with no API key: `pgtm --demo run` uses fictional companies
on the reserved `.example` domain.

## What it does

```mermaid
flowchart LR
  ICP[config/icp.yaml] --> L[Build the list<br/>FindAll]
  L --> E[Enrich 19 fields<br/>Task API + Basis]
  E --> V[Verify the provider<br/>Search + Extract]
  V --> S[Score<br/>confidence-weighted]
  S --> M[Trigger events<br/>Monitor]
  S --> B[Briefs + deep research<br/>Task API]
  S --> C[Buyer emails<br/>Apollo]
  B --> O[Outreach drafts<br/>Task API → Gmail]
  S --> K[Buyer-run eval kit<br/>Parallel vs Exa]
```

- **Finds and qualifies accounts at the source.** Industry, geography and "AI-native or deploying
  AI agents" are FindAll match conditions, each backed by citations. Existing customers,
  competitors and model labs are excluded.
- **Researches every account with evidence.** 19 fields per account (product, AI initiative,
  segment, current web provider, funding, hiring, technical buyer). Each field carries its sources,
  reasoning and a high/medium/low confidence rating, and a low-confidence claim counts for less
  in the score and gets flagged for a human.
- **Watches for buying signals.** One daily monitor per account returns typed events (funding,
  launches, leadership changes, hiring, partnerships), posted to Slack as a digest.
- **Names the buyer and drafts the email.** A technical buyer per account from public sources,
  verified work emails from Apollo, and a first email per top account that opens with a dated,
  cited fact. Drafts only; nothing is sent.
- **Lets the buyer run the eval.** The seller drafts the questions; the buyer writes the answers
  and locks the kit, and a fingerprint proves nothing changed afterwards. The report shows where
  Parallel loses as well as where it wins.

## Results from a live run: Parallel vs Exa

One ICP (AI-driven financial services: AI-native fintechs plus banks, trading firms, insurers and
payments companies that have deployed AI agents or agentic search, US-headquartered or with
significant US revenue), 100 matches requested, the same pipeline run on both vendors with the
same prompt, criteria, field descriptions, clean-up and scoring. Run on 2026-11-27.

| | Parallel | Exa |
|---|---|---|
| List + enrich | FindAll + Task API | Websets + enrichments |
| Accounts kept (of 100) | 89 | 100 |
| Established institutions in the list | 18 | 0 |
| Research fields filled | 90% | 68% |
| Answers with a confidence rating | 100% | 0% (Websets returns none) |
| Technical buyer named | 100% | 72% |
| Accounts with trigger events, first pull | 42 | 16 |
| Time to an enriched list | 12 min | 8 min |
| Search eval recall@5, 12 buyer-locked questions | 92% (fast, basic, advanced) | 83% |
| Search cost per correct answer | $0.001 (fast) | $0.008 |

The two lists overlapped on only 10 companies. The search eval gap is **too close to call** on 12
questions (95% range of the gap: −17 to +33 points): Parallel found two answers Exa missed in every
repeat, and Exa found one that Parallel missed. Exa was faster per search call (0.17s vs 0.66s).
Exa's run cost is not compared here because Exa does not report Websets enrichment cost per run.

Reproduce it with the commands in [Demo: Parallel vs Exa on one ICP](#demo-parallel-vs-exa-on-one-icp).

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pgtm --demo run        # offline, fictional data -> out/demo/report.html
pytest -q              # unit tests for the hard rules
```

For live runs, `cp .env.example .env` and add `PARALLEL_API_KEY` (plus `EXA_API_KEY` for the
comparison). See [Run it](#run-it) for every command.

## How each Parallel API is used

The pipeline uses all five of Parallel's core APIs (FindAll, Task, Search, Extract, Monitor)
plus Task API Deep Research.

| Step | Parallel API | Call | What comes back |
|---|---|---|---|
| 1. Build the total addressable market (TAM) | **FindAll** | `client.beta.findall.create(objective, match_conditions, generator="core", exclude_list=…)` | Companies matching every condition, each condition backed by citations |
| 2. Enrich + rank | **Task API** (via FindAll `enrich`) | `client.beta.findall.enrich(findall_id, processor="core", output_schema=…)` | 14 fields per account in `icp.yaml`, 19 in `icp.finserv.yaml` (product, use case, provider, funding, industry, stage, hiring, buyer and backup contact), each with **Basis**: citations, reasoning, `high/medium/low` confidence; scored locally |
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

## Eval plan: set up the buyer's eval before it starts

The buyer's eval harness is now a fourth party in the deal, alongside the seller, the buyer
and the competitor. Buyers keep it neutral: the seller doesn't touch it. The seller can still
do the work before the run: agree the use case, the decision criteria and what the harness
must look like. `pgtm evalplan` drafts that for each top account, for the champion to take
into their own harness.

Each plan (`out/evalplans/<account>/eval_plan.md`) has:
- **Use case and the eval question**, from the Task API, grounded in the company's product and docs.
- **Weighted decision criteria** (accuracy, citation quality, freshness, latency, cost, coverage),
  rescaled to 100%, with a blank pass mark for the buyer to set.
- **What to compare**, chosen by rule, not by the model: the incumbent from the verified
  `current_web_provider` as the baseline, the Parallel product and tiers that fit the use case,
  and any competitor the scorecard has an adapter for, plus the exact `pgtm scorecard` command.
- **12 draft gold questions**, at least half needing information from the last 6 months. They
  are questions only: **the buyer writes and checks every answer**, so the seller cannot steer
  the result. The same questions are in `gold_search.template.jsonl` with blank answers. The
  scorecard skips rows without an answer, so a half-filled file never inflates recall.
- **Harness rules** from Parallel's eval guide, **ways this eval could mislead**, and a checklist
  to agree before the eval starts.

```bash
pgtm evalplan                     # top 5 accounts (evalplan.top_n)
pgtm evalplan --account "Acme"    # one account in an active deal
```

It is not part of `pgtm run`: run it for accounts in an active deal. The report links each plan.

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
for example from your equity research. Include fresh facts that model weights can't know. When sources disagree, either leave the
fact out or list every acceptable answer: `"hq_city": ["New York", "Tel Aviv"]`.

```jsonl
{"id": "e01", "input": {"company_name": "…", "company_url": "https://…"}, "expected": {"founded_year": "…", "hq_city": "…"}}
{"id": "s01", "problem": "…question…", "answer": "…short gold answer…", "search_queries": ["3-6 word query"]}
```

## Harness kit: an eval the buyer runs

The buyer keeps their eval harness neutral and doesn't let the vendor touch it. The kit makes
that easy to check: the buyer runs it, the settings and answers are frozen before the run, and
the report shows where Parallel loses as well as where it wins.

```bash
pgtm kit init --plan out/evalplans/legora-ab   # harness.yaml + gold.jsonl (answers blank) in out/kits/legora-ab
# the buyer writes every answer in gold.jsonl and agrees harness.yaml with the vendor
pgtm kit lock out/kits/legora-ab               # freezes both; prints a fingerprint to share
pgtm kit run out/kits/legora-ab                # stops if anything changed since the lock; writes report.html
```

- **Same test for every vendor:** Parallel modes, Exa and Tavily all get the same questions and
  the same number of results (`results_per_query`), with 3 repeats.
- **Locked:** the lock stores SHA-256 hashes of `harness.yaml` and `gold.jsonl`. `run` refuses
  if either changed, so nobody can tune the test after seeing results. The hash proves the
  answers didn't change without revealing them.
- **Report:** results, recall against cost (the frontier), and question by question, the best
  Parallel setup against the best other vendor, **listing every question where Parallel is behind**.
- Setups without an API key, and competitors in demo mode, are listed as "not run" rather than
  silently dropped.
- **No hints:** with `queries: question_only` (the default), every vendor gets only the question
  text. `lock` stops if any written search query contains the answer, which would make the
  answer easy to find.
- **Fair calls:** each vendor is called the way it returns passages that match the question (Exa
  `highlights`, Tavily `advanced`), and these `vendor_settings` are part of the lock. Rate limits
  are retried with a wait and a cap on requests per vendor. If any setup's failed calls go above
  `max_error_rate` (5%), the report says **Invalid run** and the command fails, because failed
  calls count as misses. The report also shows how much text each vendor returns.
- **Decision view:** each score comes with a 95% range (bootstrap over questions, fixed seed), and
  the report says whether the best Parallel setup is clearly ahead of the best other vendor or
  **too close to call**. It also shows cost per correct answer (list price ÷ share answered) and
  about how many tokens the buyer's model reads per question. Competitor list prices are in
  `config/pricing.yaml`, with sources.
- **Grading:** an answer must appear as whole words ("7" doesn't match "2017"), "%" reads as
  "percent", and a bare number is ignored when the buyer also gave a worded form.
- **Too easy?** If every strong vendor scores about 100%, the test can't tell them apart. Run
  `pgtm evalplan --account <name> --hard` to write harder questions in four types: described
  rather than named, buried deep in a long document, two hops, and primary source only. The
  questions go to `out/evalplans/<slug>-hard/`.

## Eval regression gate

A prompt or config change can make the output worse without breaking any code, so ordinary
tests miss it. The gate runs the evals on every pull request and fails it (red X) if quality
drops below the baseline saved in `scorecard/baseline.json`.

| Layer | What it checks | When | Pass rule |
|---|---|---|---|
| Unit tests (`tests/`) | Rules: blank gold answers skipped, weights sum to 100, incumbent detection, confidence discount | every PR | exact |
| Demo gate (`pgtm gate --tier demo`) | Scorecard metrics on the offline client, and eval plan structure (12 questions, 6 recent and 6 stable, answers blank) | every PR | **exact match** to baseline: the demo is deterministic, so any change means the code changed behaviour |
| Live gate (`pgtm gate --tier live`) | Real Task API accuracy, wrong-answer rate, error rate, p95 latency and calibration on your private gold set | every PR (1 repeat), nightly (3 repeats) | **tolerance band**: accuracy may drop at most 5 points, wrong rate may rise at most 5 points, p95 at most 1.5x. Live results vary, so an exact match would fail at random |

- **Baselines change on purpose.** `pgtm gate --tier demo --update-baseline` rewrites the numbers;
  committing that file in a PR is the reviewable decision that the new level is acceptable.
- **Calibration is gated.** High-confidence fields must be at least as accurate as low-confidence
  ones, because the scoring trusts Basis confidence.
- **The gold set stays private.** In CI it comes from the `GOLD_ENRICHMENT_JSONL` secret, never the
  repo, which is the same rule the eval plan asks buyers to follow. Without the secret (or on a
  fork PR) the live job is skipped.
- Workflow: `.github/workflows/eval-gate.yml`. To block merges, require the `checks` status in
  branch protection.

## Account-fit model on Trajectory

Train a small open model to tier accounts A, B or C from research already paid for, using
[Trajectory](https://docs.trajectory.ai)'s decision training (RLCD). The model returns a probability for
each tier and is trained against the label with Brier loss, so the output is a calibrated fit score.
No Parallel or Exa credits: `pgtm fit` reads only `state.json`, and the Trajectory sandbox has no network.

```bash
pgtm --workspace finserv fit labels     # out/finserv/fit_labels.csv: rule tier filled in, label blank
# correct the 'label' column where the rules are wrong: A, B, C, or SKIP to drop a row
pgtm --workspace finserv fit export     # out/finserv/trajectory/fit/: tasks.jsonl, spec/, trajectory_fit.py
cd out/finserv/trajectory/fit
pip install trajectory-sdk              # then set TRAJECTORY_API_KEY and TRAJECTORY_AGENT_ID
python trajectory_fit.py upload --smoke # 4 tasks: check the harness records a grade first
python trajectory_fit.py upload         # the full spec
python trajectory_fit.py baseline       # untrained model on the test split
python trajectory_fit.py train --steps 20
python trajectory_fit.py eval --checkpoint <id>
pgtm --workspace finserv fit demo       # local page: pick an account, ask the deployed model live
```

- **What the model sees:** each research field with its value, confidence and a short cited excerpt,
  the match conditions, the provider evidence and recent signals. Never the score, the tier, or a
  contact's name or profile URL.
- **Labels:** without a correction, the rule tier from `score.py` as a soft label (0.8, then 0.1 and
  0.1; `--rule-weight`). With one, your tier as a hard label. Rule labels alone only teach the model
  the rules; your corrections are what can make it better than them.
- **Rewards:** `accuracy` (reported) and `brier` (1 minus Brier loss, for calibration) per task.
- **Split:** about 20% held out (`--test-share`), assigned by a hash of the domain, so a re-export
  keeps each account on the same side.
- **Cost:** billed by Trajectory per token and sandbox second; see its
  [pricing](https://docs.trajectory.ai/pricing.md). The default model is the cheapest trainable one,
  Nemotron 3.5 Lightning. `python trajectory_fit.py options` lists what a model supports.

## Run it

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e .
cp .env.example .env              # add PARALLEL_API_KEY

pgtm --demo run                   # offline, fictional data -> out/demo/
pgtm run                          # live: tam → score → verify → monitors → signals → briefs → deep research → report
pgtm run --industry legal,insurance   # targeted run (any stage)
pgtm evalplan --account "Acme"   # eval plan to agree with the champion before their eval starts
pgtm gate --tier demo             # eval regression gate (CI runs this on every PR)
pytest -q                         # unit tests (pip install -e ".[dev]")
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

## Demo: Parallel vs Exa on one ICP

A named workspace keeps a demo apart from earlier runs: `--workspace finserv` reads
`config/icp.finserv.yaml` and writes to `out/finserv/`.

```bash
pgtm --workspace finserv run                 # Parallel: FindAll (100) → enrich → verify → monitors → briefs → deep research
pgtm --workspace finserv exa                 # the same steps on Exa: Websets → enrichments → Agent briefs/research → Monitors
pgtm --workspace finserv outreach --top 25   # Task API drafts a first email per top account (drafts only, never sent)
pgtm --workspace finserv evalplan --top 1 && pgtm --workspace finserv kit init --plan out/finserv/evalplans/<slug>
pgtm --workspace finserv app                 # out/finserv/app/: one page, both vendors side by side (serve over HTTP)
pgtm --workspace finserv app --share         # same page with every email masked, for a link that leaves your machine
```

- **Same inputs for both vendors:** the same prompt, criteria, 19 field descriptions, clean-up and scoring
  rules. Briefs and deep research run at the same list price per call (Task `core` = Exa Agent `low`,
  Task `pro` = Exa Agent `medium`). Exa returns no confidence on Websets fields, so they score at full weight.
- **Exa Monitors** only deliver to a public HTTPS webhook; the run is triggered once and read back through
  the API (`exa.monitor_webhook` in the config is a no-store endpoint).
- **Contacts:** buyer names come from each vendor; work emails come from Apollo (verified only, emails only)
  and are saved to `out/finserv/contacts_emails.csv`.
- **Private by default:** everything under `out/` (accounts, contacts, gold answers, drafts) is gitignored.
  Use `app --share` for any copy that leaves your machine.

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
and confidence. It never guesses email addresses. Verified work emails come from a data provider:
the finserv demo uses Apollo (verified emails only, no phone numbers) on each named buyer.
Low-confidence or missing contacts are flagged in the report.

## Edit the ideal customer profile

Everything Parallel receives lives in `config/icp.yaml`: the FindAll objective and match
conditions, target industries, enrichment fields, scoring weights, monitor query,
alert rules and briefs. Add an industry by adding a key and plain-English description under
`targeting.industry_options`. Change the
segment (say, legal AI or insurance underwriting) by editing that file, not the code.

## Layout

```
config/icp.yaml          ICP, enrichment schema, scoring, monitors
config/icp.finserv.yaml  the financial-services demo workspace (+ Exa settings)
config/pricing.yaml      $ per 1K calls, Parallel and competitors, with sources
pgtm/tam.py              FindAll + enrich
pgtm/score.py            confidence-weighted scoring, CSV
pgtm/verify.py           Search + Extract provider check
pgtm/signals.py          Monitor create / pull
pgtm/alerts.py           Slack digest of new trigger events
pgtm/brief.py            Task API account briefs
pgtm/research.py         Task API Deep Research reports
pgtm/outreach.py         Task API first-email drafts (never sent)
pgtm/exa_engine.py       the same pipeline on Exa: Websets, Agent, Monitors
pgtm/evalplan.py         Task API eval plan + gold-question template per account
pgtm/kit.py              harness kit: init, lock (fingerprint), run, report
pgtm/gate.py             eval regression gate (demo: exact; live: tolerance bands)
pgtm/app.py              demo app: both vendors side by side (+ app_template.html)
pgtm/report.py           HTML report
pgtm/fit.py              account-fit decision spec for Trajectory (+ fit_spec/: harness, Dockerfile, launcher)
pgtm/fit_demo.py         live demo page for the deployed fit model (+ fit_demo.html)
pgtm/scorecard/          PoC harness + HTML
pgtm/demo.py             offline client built from the SDK's own response models
tests/                   unit tests for the hard rules
scorecard/baseline.json  saved metrics the gate compares against
.github/workflows/       eval gate on every PR, daily alerts schedule
```

Built with `parallel-web` 1.5. The live request paths were checked against a mock
transport: `/v1beta/findall/runs` (+ `/enrich`, `/result`), `/v1/monitors`,
`/v1/tasks/runs` (JSON and text outputs), `/v1/search`, `/v1/extract`.
