"""Eval plan: the work done before the buyer starts their eval.

The buyer's eval harness is the fourth party in the deal (after the seller, the buyer and the
competitor), and buyers keep it neutral: the seller does not touch it. What the seller can do is
the upstream work, before the buyer starts the run: agree the use case, the decision criteria
and what the harness must look like. This step drafts that for each top account, as a document
the champion takes into their own harness.

The draft has two parts:
  * Account-specific, from the Task API: the use case, the question the eval must answer,
    weighted decision criteria, draft gold questions, risks that could make the result
    misleading, and questions to settle with the champion before the run.
  * Fixed rules, from this file: how to keep the harness fair (Parallel's eval guide) and which
    setups to compare, chosen from the account's use case and current provider.

Gold questions are drafts. The buyer writes and checks every answer. The seller never supplies
gold answers, so the result cannot be steered.
"""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from . import config
from .basis import as_dict, basis_by_field

CRITERIA = ["accuracy", "citation_quality", "freshness", "latency", "cost", "coverage"]

PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "use_case": {
            "type": "string",
            "description": "Two sentences: the specific workflow in the company's product that depends on live web "
                           "data, and what a wrong, uncited or stale answer costs the company's own customer.",
        },
        "eval_question": {
            "type": "string",
            "description": "The single question the buyer's eval must answer, in one sentence, naming the workflow, "
                           "e.g. 'Which provider returns the most accurate, cited answers for <workflow> within <N> seconds?'",
        },
        "decision_criteria": {
            "type": "array",
            "description": "How this buyer will most likely choose, one entry per criterion, weights summing to 100. "
                           "Use each of these criteria exactly once: " + ", ".join(CRITERIA) + ".",
            "items": {
                "type": "object",
                "properties": {
                    "criterion": {"type": "string", "description": "One of: " + ", ".join(CRITERIA) + "."},
                    "weight": {"type": "integer", "description": "Share of the decision, 0-100."},
                    "why": {"type": "string", "description": "One sentence, specific to this company's product."},
                },
                "required": ["criterion", "weight", "why"],
                "additionalProperties": False,
            },
        },
        "gold_questions": {
            "type": "array",
            "description": "12 test questions the buyer's agent would really need answered in this workflow. Each asks "
                           "for ONE fact whose answer is at most 6 words (a name, date, number or citation) and can be "
                           "checked by hand on one public page: no 'list all', no multi-part questions, no 'if any'. "
                           "Each question names the exact case, rule, document, product or entity it is about, so it "
                           "has one unambiguous answer, and stays inside the company's own workflow and domain. "
                           "Avoid famous, textbook facts a language model already knows; prefer specific, less-known "
                           "ones. Exactly 6 must need information from the last 6 months, which model training data "
                           "will not contain; the other 6 must be stable facts (unchanged for over a year) that are "
                           "still obscure, so the buyer can tell weak freshness apart from weak retrieval overall. "
                           "Write the questions only; do not answer them.",
            "items": {
                "type": "object",
                "properties": {
                    "question": {"type": "string", "description": "The question, as the buyer's agent would ask it."},
                    "tests": {"type": "string", "description": "What part of the workflow this question tests."},
                    "needs_recent_data": {"type": "boolean", "description": "True if the answer changed or appeared in the last 6 months."},
                    "search_queries": {"type": "string", "description": "Two keyword queries of 3-6 words, separated by ' | '. Never include the answer (no docket numbers, dates or figures you expect to find)."},
                },
                "required": ["question", "tests", "needs_recent_data", "search_queries"],
                "additionalProperties": False,
            },
        },
        "risks": {
            "type": "string",
            "description": "Three ways an eval for this company could give a misleading result (e.g. questions the "
                           "model already knows, sources behind logins, a single run), separated by ' | '.",
        },
        "pre_go_questions": {
            "type": "string",
            "description": "Four questions the seller should settle with the champion before the eval starts: who decides, "
                           "what accuracy and latency count as a pass, and what the current setup scores. Separated by ' | '.",
        },
    },
    "required": ["use_case", "eval_question", "decision_criteria", "gold_questions", "risks", "pre_go_questions"],
    "additionalProperties": False,
}

# Harder questions, for when a first gold set hits the ceiling (every strong vendor scores ~100%).
HARD_RULES = (
    " HARD MODE: an earlier set of direct lookups (the document's name and the answer both in one page header) "
    "scored 100% for every strong vendor, so it could not tell them apart. Make each question harder in exactly one "
    "of these ways, three questions per way: "
    "(a) DESCRIBE, don't name: identify the document by court or agency, month and subject instead of its title or "
    "case name, so the search must first work out which document it is; "
    "(b) BURIED: ask for a fact from deep in the body of a long document (a vote count, a footnote, a figure on an inner "
    "page, the authority it relies on), never its title, header, caption or summary; "
    "(c) TWO HOPS: the answer sits in a second document that the first one cites or leads to; "
    "(d) MULTI-SOURCE: the fact appears only in a primary source (opinion PDF, docket, Federal Register), not in news coverage. "
    "Keep everything else: one fact, an answer of at most 6 words, checkable by hand on free public pages (no Westlaw "
    "or Lexis), and exactly 6 recent and 6 stable. The question text must never contain the answer. "
    "Start each question's 'tests' field with the letter of its way, e.g. '(b) buried: ...'."
)


def _schema(hard: bool) -> dict:
    if not hard:
        return PLAN_SCHEMA
    import copy
    sc = copy.deepcopy(PLAN_SCHEMA)
    sc["properties"]["gold_questions"]["description"] += HARD_RULES
    return sc


# Parallel's guide "How to Eval Parallel Search", reduced to rules the buyer can check.
HARNESS_RULES = [
    "Change one thing at a time: the same questions, prompts, result count and timeout for every setup.",
    "The buyer writes and checks every gold answer. The vendor never sees the answers before the run.",
    "Include recent facts that model training data cannot contain, or the test measures the model, not retrieval.",
    "Grade failures and timeouts as wrong. Count 'Not Found' separately: abstaining beats a confident wrong answer.",
    "Run every setup at least 3 times and report the spread, not one number.",
    "Read results as accuracy against cost and latency, and choose a point on that curve. There is rarely a single winner.",
    "Write down the settings (setups, result count, timeout, repeats) before the run, so neither side can change them afterwards.",
]

# Which Parallel product and which scorecard track fit each use case.
ARMS = {
    "search_grounding": ("Search API", "search", ["fast", "basic", "advanced"]),
    "enrichment": ("Task API", "enrichment", ["base", "core"]),
    "deep_research": ("Task API (Deep Research)", None, ["pro", "ultra"]),
    "monitoring": ("Monitor API", None, ["lite", "base"]),
    "entity_discovery": ("FindAll API", None, ["base", "core"]),
}
HARNESS_COMPETITORS = {"exa": "exa", "tavily": "tavily"}  # adapters in pgtm/scorecard/run.py


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "account"


def _split(s) -> list[str]:
    return [x.strip() for x in str(s or "").split("|") if x.strip()]


def _weights(rows: list[dict]) -> list[dict]:
    """Keep known criteria only, add any missing at 0, and rescale weights to sum to 100."""
    by = {}
    for r in rows or []:
        c = str(r.get("criterion", "")).strip().lower().replace(" ", "_")
        if c in CRITERIA and c not in by:
            by[c] = {"criterion": c, "weight": max(0, int(r.get("weight") or 0)), "why": r.get("why", "")}
    for c in CRITERIA:
        by.setdefault(c, {"criterion": c, "weight": 0, "why": "Not named as a factor."})
    out = sorted(by.values(), key=lambda r: -r["weight"])
    total = sum(r["weight"] for r in out)
    if total:
        for r in out:
            r["weight"] = round(100 * r["weight"] / total)
        out[0]["weight"] += 100 - sum(r["weight"] for r in out)  # fix rounding on the largest
    return out


def setups(acct: dict) -> dict:
    """The setups to compare, chosen by rule from the account's use case and current provider."""
    f = acct.get("fields", {})
    use = str(f.get("web_data_use_case", "")).strip().lower()
    product, track, tiers = ARMS.get(use, ("Search API", "search", ["fast", "basic", "advanced"]))
    prov = str(f.get("current_web_provider", "")).strip()
    pl = prov.lower()
    if not prov or pl in ("not found", "unknown", "n/a", "none"):
        baseline = "Their current setup (no public provider found; ask the champion)"
    elif any(c in pl for c in config.icp()["scoring"]["competitors"]):
        baseline = f"Incumbent: {prov}"
    elif "in-house" in pl or "inhouse" in pl or "own crawler" in pl:
        baseline = f"Their in-house stack ({prov})"
    else:
        baseline = f"Incumbent: {prov}"
    runnable = [v for k, v in HARNESS_COMPETITORS.items() if k in pl]
    return {"use_case_key": use or "unknown", "product": product, "track": track, "tiers": tiers,
            "baseline": baseline, "harness_competitors": runnable}


def _one(client, acct: dict, processor: str, hard: bool = False) -> dict:
    f = acct.get("fields", {})
    br = acct.get("brief") or {}
    run = client.task_run.create(
        input={
            "company_name": acct["name"],
            "company_url": acct["url"],
            "agent_product": str(f.get("agent_product", "")),
            "web_data_use_case": str(f.get("web_data_use_case", "")),
            "current_web_provider": str(f.get("current_web_provider", "")),
            "industry": str(f.get("industry", "")),
            "likely_objection": str(br.get("likely_objection", "")),
            "task": "Draft the evaluation plan this company would use to choose a web search or research API "
                    "for the workflow above. Base it on the company's own product, docs and public statements.",
        },
        processor=processor,
        task_spec={"output_schema": {"type": "json", "json_schema": _schema(hard)}},
        metadata={"account": acct["name"][:100], "kind": "evalplan"},
    )
    res = as_dict(client.task_run.result(run.run_id, api_timeout=900))
    c = res["output"]["content"]
    return {
        "run_id": run.run_id, "processor": processor, "created": date.today().isoformat(), "hard": hard,
        "use_case": c.get("use_case", ""), "eval_question": c.get("eval_question", ""),
        "decision_criteria": _weights(c.get("decision_criteria")),
        "gold_questions": c.get("gold_questions") or [],
        "risks": _split(c.get("risks")), "pre_go_questions": _split(c.get("pre_go_questions")),
        "setups": setups(acct),
        "basis": basis_by_field(res["output"].get("basis")),
    }


def gold_template(acct: dict, plan: dict) -> str:
    """Draft questions in the scorecard's gold_search format, answers left blank for the buyer."""
    rows = []
    for i, q in enumerate(plan["gold_questions"], 1):
        rows.append({"id": f"{slug(acct['name'])[:12]}-{i:02d}", "problem": q.get("question", ""), "answer": "",
                     "search_queries": _split(q.get("search_queries"))[:3], "needs_recent_data": bool(q.get("needs_recent_data"))})
    return "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n"


def to_markdown(acct: dict, plan: dict) -> str:
    s = plan["setups"]
    recent = sum(bool(q.get("needs_recent_data")) for q in plan["gold_questions"])
    sources = sorted({c["url"] for b in plan["basis"].values() for c in b.get("citations", []) if c.get("url")})
    L = [f"# Eval plan: {acct['name']}", "",
         f"Draft for the champion at {acct['name']} ({acct['url']}). Created {plan['created']} with the Parallel "
         f"Task API ({plan['processor']}). Everything below is a proposal to agree **before** the eval starts. "
         "The eval itself is yours to run: we do not see your gold answers or touch the harness.", "",
         "## 1. Use case", "", plan["use_case"], "",
         f"**The question this eval must answer:** {plan['eval_question']}", "",
         "## 2. Decision criteria", "",
         "| Criterion | Weight | Why it matters here | Pass mark (you set it) |", "|---|---:|---|---|"]
    L += [f"| {r['criterion'].replace('_', ' ')} | {r['weight']}% | {r['why']} | |" for r in plan["decision_criteria"]]
    L += ["", "## 3. What to compare", "",
          f"- **Baseline:** {s['baseline']}",
          f"- **Parallel:** {s['product']}, tiers {', '.join(s['tiers'])} (cheapest to most thorough)"]
    if s["harness_competitors"]:
        L.append(f"- **Same harness, other vendors:** {', '.join(s['harness_competitors'])} (adapters included)")
    if s["track"]:
        flags = f"--modes {','.join(s['tiers'])}" if s["track"] == "search" else f"--processors {','.join(s['tiers'])}"
        comp = f" --competitors {','.join(s['harness_competitors'])}" if s["harness_competitors"] else ""
        L += ["", "Run it yourself with the open-source scorecard, after you fill in the answers:", "", "```bash",
              f"pgtm scorecard {s['track']} {flags}{comp} --repeats 3", "```"]
    else:
        L += ["", f"The open-source scorecard covers Search and Task enrichment today. For {s['use_case_key'].replace('_', ' ')}, "
                  "score the same gold questions by hand or in your own harness, using the rules in section 5."]
    L += ["", "## 4. Draft gold questions", "",
          f"{len(plan['gold_questions'])} questions: {recent} need information from the last 6 months, {len(plan['gold_questions']) - recent} are stable facts (a control, so weak freshness shows up separately from weak retrieval). "
          "**You write and check every answer.** Edit, drop or replace any question. Your own production queries are better than these.", "",
          "| # | Question | Tests | Recent? |", "|---:|---|---|:---:|"]
    L += [f"| {i} | {q.get('question', '')} | {q.get('tests', '')} | {'yes' if q.get('needs_recent_data') else ''} |"
          for i, q in enumerate(plan["gold_questions"], 1)]
    L += ["", f"The same questions are in `gold_search.template.jsonl` with blank answers. Fill in `answer`, "
              "save the file as `scorecard/gold_search.jsonl`, and rows without an answer are skipped.", "",
          "## 5. Harness rules", ""]
    L += [f"{i}. {r}" for i, r in enumerate(HARNESS_RULES, 1)]
    L += ["", "## 6. Ways this eval could mislead", ""] + [f"- {r}" for r in plan["risks"]]
    L += ["", "## 7. To agree before the eval starts", ""] + [f"- [ ] {q}" for q in plan["pre_go_questions"]]
    L += ["- [ ] Gold set and settings frozen", "- [ ] Date to read results together", ""]
    if sources:
        L += ["## Sources", ""] + [f"- {u}" for u in sources[:15]] + [""]
    return "\n".join(L)


def write_plans(client, account: str | None = None, top_n: int | None = None, hard: bool = False) -> int:
    """hard=True writes to <slug>-hard/ and leaves the first plan untouched."""
    cfg, state = config.icp().get("evalplan", {}), config.load_state()
    accts = state.get("accounts") or []
    if not accts:
        raise SystemExit("No accounts yet. Run `pgtm run` (or `pgtm tam && pgtm score`) first.")
    if account:
        chosen = [a for a in accts if account.lower() in a["name"].lower()]
        if not chosen:
            raise SystemExit(f"No account matches {account!r}.")
    else:
        chosen = accts[: top_n or cfg.get("top_n", 5)]
    with ThreadPoolExecutor(max_workers=5) as pool:
        plans = list(pool.map(lambda a: _one(client, a, cfg.get("processor", "core"), hard), chosen))
    root = config.OUT_DIR / "evalplans"
    for a, p in zip(chosen, plans):
        d = root / (slug(a["name"]) + ("-hard" if hard else ""))
        d.mkdir(parents=True, exist_ok=True)
        (d / "eval_plan.md").write_text(to_markdown(a, p), encoding="utf-8")
        (d / "gold_search.template.jsonl").write_text(gold_template(a, p), encoding="utf-8")
        a["evalplan_hard" if hard else "evalplan"] = {**p, "path": str(d / "eval_plan.md")}
        qs = p["gold_questions"]
        recent = sum(bool(q.get("needs_recent_data")) for q in qs)
        print(f"  eval plan {p['run_id']} -> {a['name']}: {len(qs)} questions ({recent} recent, {len(qs) - recent} stable) -> {d / 'eval_plan.md'}")
        if len(qs) != 12 or recent != 6:
            print(f"    warning: asked for 12 questions, 6 recent and 6 stable; got {len(qs)}, {recent} recent. Edit before sending.")
    config.save_state(state)
    return len(plans)
