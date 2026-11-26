"""Offline stand-in for the Parallel client, used with --demo.

Every company here is fictional and every URL is on the reserved .example domain.
Responses are built with the SDK's own Pydantic models, so the rest of the code
sees exactly the shapes the live API returns.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import date
from pathlib import Path
from types import SimpleNamespace

from parallel.types import ExtractResponse, MonitorEventStreamEvent, SearchResult, TaskRun, TaskRunResult
from parallel.types.beta import FindAllRun, FindAllRunResult, FindAllSchema

ROOT = Path(__file__).resolve().parent.parent

# name, slug, product, use_case, provider, funding, hiring, buyer, size, (conf overrides)
_COMPANIES = [
    ("Ledgerline AI", "ledgerline", "AI analyst agents that write credit memos for mid-market lenders", "deep_research",
     "Exa (cited in an engineering blog post)", "Series B | $48M | 2026-07 | Fictional Capital", "6 open roles incl. Search Infrastructure Engineer", "Head of AI", "120-200", {}),
    ("Cartograph Labs", "cartograph", "Account-research agents for enterprise sales teams", "enrichment",
     "In-house crawler", "Series A | $22M | 2025-06 | Example Ventures", "4 open ML engineer roles", "CTO", "40-80", {}),
    ("Quillwright", "quillwright", "Agentic due-diligence workspace for M&A lawyers", "deep_research",
     "Not Found", "Series B | $60M | 2026-09 | Placeholder Partners", "Agent Engineer, Retrieval Engineer", "VP Engineering", "150-250", {"latest_funding": "low"}),
    ("Northbeam Agents", "northbeam", "Procurement agents that monitor supplier risk and pricing", "monitoring",
     "Tavily (listed in public docs as a tool option)", "Series A | $18M | 2025-12 | Demo Growth", "2 open AI roles", "Head of Platform", "30-60", {"ai_eng_hiring": "low"}),
    ("Fathom Atlas", "fathomatlas", "Insurance underwriting copilot that researches commercial applicants", "deep_research",
     "SerpAPI", "Series C | $95M | 2026-05 | Sample Ventures", "8 open roles in applied AI", "Chief Data Officer", "300-500", {}),
    ("Brightpath Recruit", "brightpath", "Sourcing agents that find and qualify candidates", "entity_discovery",
     "Not Found", "Series A | $15M | 2025-06 | Example Seed Fund", "Not Found", "CTO", "25-50", {"latest_funding": "medium"}),
    ("Meridian Health Ops", "meridian", "Agents that verify provider credentials against public registries", "search_grounding",
     "Bing Web Search API (retiring)", "Series B | $40M | 2026-02 | Fictional Health Fund", "3 open roles", "VP Engineering", "100-150", {}),
    ("Tessellate", "tessellate", "Competitive-intelligence agents for product marketers", "monitoring",
     "In-house crawler + Brave Search", "Seed+ | $9M | 2026-08 | Angel syndicate", "1 open AI engineer role", "Founder & CTO", "15-30", {"current_web_provider": "low"}),
    ("Harborview Compliance", "harborview", "KYC agents that screen counterparties using news and filings", "search_grounding",
     "Not Found", "Series A | $25M | 2026-10 | Example Ventures", "5 open ML roles", "Head of AI", "60-100", {}),
    ("Lattice Freight AI", "latticefreight", "Freight-brokerage agents that research shippers", "enrichment",
     "Not Found", "Series A | $12M | 2024-11 | Demo Logistics Fund", "Not Found", "CTO", "20-40", {"agent_product": "medium"}),
    ("Signalmint", "signalmint", "Investor-relations agents that track peer company disclosures", "monitoring",
     "Perplexity API", "Series B | $35M | 2026-06 | Placeholder Partners", "Search Relevance Engineer", "Head of Engineering", "80-120", {"web_data_use_case": "low", "current_web_provider": "medium"}),
    ("Orrery Code", "orrery", "Coding agent that reads live library docs before writing code", "search_grounding",
     "Exa + in-house docs index", "Series B | $70M | 2026-08 | Sample Ventures", "10 open agent engineering roles", "Head of AI", "150-250", {}),
]
# Fictional people and industries, keyed by slug: industry, (buyer name, title, conf), (backup name, title)
_EXTRA = {
    "ledgerline": ("financial_services", ("Priya Raman", "Head of AI", "high"), ("Tom Okafor", "CTO")),
    "cartograph": ("sales_gtm", ("Marcus Lee", "CTO & Co-founder", "high"), ("Ana Ruiz", "Staff Engineer, Agents")),
    "quillwright": ("legal", ("Helena Brandt", "VP Engineering", "medium"), ("Sam Whitfield", "Co-founder & CEO")),
    "northbeam": ("supply_chain", ("Jun Park", "Head of Platform", "low"), ("Carla Mendes", "CTO")),
    "fathomatlas": ("insurance", ("Dev Malhotra", "Chief Data Officer", "high"), ("Leah Stone", "VP Applied AI")),
    "brightpath": ("recruiting_hr", ("Nora Quinn", "CTO", "medium"), ("Eli Brooks", "Head of Product")),
    "meridian": ("healthcare", ("Grace Adeyemi", "VP Engineering", "high"), ("Owen Hart", "Head of Data")),
    "tessellate": ("sales_gtm", ("Ravi Shah", "Founder & CTO", "high"), ("Mia Chen", "Founding Engineer")),
    "harborview": ("compliance_risk", ("Elena Vargas", "Head of AI", "high"), ("Ben Cho", "CTO")),
    "latticefreight": ("supply_chain", ("Not Found", "Not Found", "low"), ("Kai Duarte", "Co-founder & CEO")),
    "signalmint": ("financial_services", ("Julia Novak", "Head of Engineering", "medium"), ("Arjun Iyer", "Search Relevance Lead")),
    "orrery": ("developer_tools", ("Theo Laurent", "Head of AI", "high"), ("Sofia Petrov", "VP Engineering")),
}
_FIELDS = ["agent_product", "web_data_use_case", "current_web_provider", "latest_funding", "ai_eng_hiring",
           "technical_buyer_title", "employee_count_estimate"]
_MC = ["ai_native_agent_product", "us_presence", "not_a_model_lab_or_search_vendor"]


def _h(*parts) -> float:
    """Deterministic pseudo-random number in [0, 1)."""
    return int(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:8], 16) / 0xFFFFFFFF


def _cite(slug: str, page: str, excerpt: str) -> dict:
    return {"url": f"https://{slug}.example/{page}", "title": f"{slug}.example/{page}", "excerpts": [excerpt]}


class _FindAll:
    def __init__(self):
        self._runs: dict[str, dict] = {}

    def ingest(self, objective: str, **_):
        return FindAllSchema.model_validate({"objective": objective, "entity_type": "companies",
                                             "match_conditions": [{"name": n, "description": n} for n in _MC]})

    def create(self, *, objective, entity_type, match_conditions, generator, match_limit, **_):
        fid = "findall_demo_" + uuid.uuid4().hex[:12]
        self._runs[fid] = {"generator": generator, "limit": match_limit, "conds": list(match_conditions)}
        return self.retrieve(fid)

    def enrich(self, findall_id, **_):
        return self.ingest("demo")

    def retrieve(self, findall_id, **_):
        return FindAllRun.model_validate({
            "findall_id": findall_id, "generator": self._runs.get(findall_id, {}).get("generator", "core"),
            "status": {"is_active": False, "status": "completed", "termination_reason": "candidates_exhausted",
                       "metrics": {"generated_candidates_count": len(_COMPANIES) + 6,
                                   "matched_candidates_count": sum(self._passes(findall_id, c[1], c[5]) for c in _COMPANIES)}},
        })

    def _passes(self, findall_id: str, slug: str, fund: str) -> bool:
        """Apply the industry match condition the way FindAll would."""
        from .config import icp
        opts = icp()["targeting"]["industry_options"]
        for c in self._runs.get(findall_id, {}).get("conds", []):
            if c["name"] == "industry_check" and opts[_EXTRA[slug][0]] not in c["description"]:
                return False
        return True

    def result(self, findall_id, **_):
        mcs = [c["name"] for c in self._runs.get(findall_id, {}).get("conds", [])] or _MC
        cands = []
        for (name, slug, prod, use, prov, fund, hire, buyer, size, conf) in _COMPANIES:
            if not self._passes(findall_id, slug, fund):
                continue
            ind, (bn, bt, bc), (xn, xt) = _EXTRA[slug]
            def url(n):
                return "Not Found" if n == "Not Found" else f"https://{slug}.example/team/{n.lower().replace(' ', '-')}"
            vals = dict(zip(_FIELDS, [prod, use, prov, fund, hire, bt, size]))
            vals.update({"official_website": f"https://{slug}.example", "industry": ind, "funding_stage": fund.split(" | ")[0], "technical_buyer_name": bn,
                         "technical_buyer_profile_url": url(bn), "backup_contact_name": xn,
                         "backup_contact_title": xt, "backup_contact_profile_url": url(xn)})
            conf = {**conf, "technical_buyer_name": bc, "technical_buyer_title": bc, "technical_buyer_profile_url": bc}
            output = {mc: {"value": "yes", "type": "match_condition", "is_matched": True} for mc in mcs}
            output.update({k: {"value": v, "type": "enrichment"} for k, v in vals.items()})
            basis = [{"field": mc, "reasoning": f"Public pages describe {name} as meeting '{mc}'.",
                      "confidence": "high", "citations": [_cite(slug, "about", f"{name}: {prod}.")]} for mc in mcs]
            basis += [{"field": k, "reasoning": f"Found on {slug}.example.", "confidence": conf.get(k, "high"),
                       "citations": [_cite(slug, "careers" if k == "ai_eng_hiring" else "news" if k in ("latest_funding", "funding_stage")
                                           else "team" if "contact" in k or "buyer" in k else "blog", v)]}
                      for k, v in vals.items()]
            cands.append({"candidate_id": f"cand_{slug}", "name": name, "url": f"https://{slug}.example",
                          "description": prod, "match_status": "matched", "output": output, "basis": basis})
        cands.append({"candidate_id": "cand_unmatched", "name": "Generic Chatbot Co", "url": "https://generic.example",
                      "description": "Rule-based chatbot", "match_status": "unmatched", "output": {}, "basis": []})
        return FindAllRunResult.model_validate({"run": self.retrieve(findall_id).model_dump(), "candidates": cands})


class _Monitor:
    def __init__(self):
        self._by_id: dict[str, str] = {}

    def create(self, *, type, frequency, settings, processor="lite", metadata=None, **_):
        name = (metadata or {}).get("account", "")
        slug = next((c[1] for c in _COMPANIES if c[0] == name), "unknown")
        mid = f"monitor_demo_{slug}_{uuid.uuid4().hex[:6]}"  # slug in the id so later runs can map it back
        return SimpleNamespace(monitor_id=mid)

    def cancel(self, monitor_id, **_):
        return SimpleNamespace(monitor_id=monitor_id, status="cancelled")

    def events(self, monitor_id, **_):
        slug = monitor_id.split("_")[2] if monitor_id.count("_") >= 3 else "unknown"
        name = next((c[0] for c in _COMPANIES if c[1] == slug), "")
        n = int(_h(name, "signals") * 4)  # 0-3 events
        kinds = [("funding", "closed a new round led by a fictional fund", "New capital usually funds agent features that need fresh web data."),
                 ("hiring", "posted a Search Infrastructure Engineer role", "Hiring to build search in-house is the moment to pitch buy vs build."),
                 ("product_launch", "launched a research agent for customers", "A research agent in production needs reliable, cited web retrieval."),
                 ("competitor_mention", "engineering blog compares web search APIs", "They are actively evaluating providers."),
                 ("leadership_change", "hired a new VP of AI from a large search company", "New technical leaders re-evaluate vendors in their first 90 days."),
                 ("new_team_member", "welcomed a new Head of Search Infrastructure", "The person who owns retrieval quality just arrived: a natural first contact.")]
        events = []
        for i in range(n):
            k, what, why = kinds[(i + int(_h(name) * 6)) % 6]
            events.append(MonitorEventStreamEvent.model_validate({
                "event_id": f"evt_{slug}_{i}", "event_group_id": f"grp_{slug}", "event_type": "event_stream",
                "event_date": f"2026-11-{20 - i * 4:02d}",
                "output": {"type": "json", "content": {"signal_type": k, "summary": f"{name} {what} (2026-11-{20 - i * 4:02d}).", "why_it_matters": why,
                                                       "person_name": "Jordan Example" if k in ("leadership_change", "new_team_member") else "",
                                                       "person_title": ("VP of AI" if k == "leadership_change" else "Head of Search Infrastructure") if k in ("leadership_change", "new_team_member") else ""},
                           "basis": [{"field": "summary", "reasoning": "Reported on the company site.", "confidence": "high",
                                      "citations": [_cite(slug, "news", what)]}]},
            }))
        return SimpleNamespace(model_dump=lambda: {"events": [e.model_dump() for e in events], "next_cursor": None})


class _TaskRun:
    """Serves both account briefs and the scorecard's enrichment track."""

    ACC = {"lite": 0.70, "base": 0.80, "core": 0.90, "pro": 0.93}

    def __init__(self):
        self._runs: dict[str, dict] = {}
        gold = ROOT / "scorecard" / "gold_enrichment.example.jsonl"
        self._gold = {}
        if gold.exists():
            for line in gold.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    row = json.loads(line)
                    self._gold[row["input"]["company_name"]] = row["expected"]

    def create(self, *, input, processor, task_spec=None, **_):
        rid = "trun_demo_" + uuid.uuid4().hex[:12]
        self._runs[rid] = {"input": input, "processor": processor, "spec": task_spec or {}}
        return TaskRun.model_validate({"run_id": rid, "interaction_id": rid, "status": "queued",
                                       "is_active": True, "processor": processor})

    def result(self, run_id, **_):
        r = self._runs[run_id]
        inp, proc = r["input"], r["processor"]
        props = (r["spec"].get("output_schema") or {}).get("json_schema", {}).get("properties", {})
        if isinstance(inp, str):  # Deep Research: text output schema
            name = inp.split(" (")[0]
            slug = next((c[1] for c in _COMPANIES if c[0] == name), "company")
            return TaskRunResult.model_validate({
                "run": {"run_id": run_id, "interaction_id": run_id, "status": "completed", "is_active": False, "processor": proc},
                "output": {"type": "text", "content": _deep_report(name, slug), "basis": [
                    {"field": "output", "reasoning": "demo", "confidence": "high",
                     "citations": [_cite(slug, p, "demo") for p in ("about", "blog/search-stack", "news/funding", "careers", "docs/integrations")]}]},
            })
        name = inp.get("company_name", "")
        slug = name.lower().replace(" ", "")[:12] or "company"
        if "gold_questions" in props:
            content, basis = _demo_evalplan(inp), [
                {"field": k, "reasoning": "Synthesized from public pages.", "confidence": "medium",
                 "citations": [_cite(slug, "docs", "demo excerpt"), _cite(slug, "blog/search-stack", "demo excerpt")]}
                for k in ("use_case", "decision_criteria", "gold_questions")]
        elif "why_now" in props:
            content = {
                "why_now": f"{name} shipped new agent features this quarter and is hiring retrieval engineers.",
                "parallel_angle": f"{inp.get('web_data_use_case', 'research')}: cited web research inside their core agent workflow.",
                "likely_objection": "They already have a provider or an in-house crawler and see switching cost.",
                "discovery_questions": "How do you measure answer accuracy today? | What breaks when a source changes? | What does a wrong citation cost you?",
            }
            basis = [{"field": k, "reasoning": "Synthesized from public pages.", "confidence": "medium",
                      "citations": [_cite(slug, "news", "demo excerpt")]} for k in content]
        else:
            expected = self._gold.get(name, {})
            acc = self.ACC.get(proc, 0.8)
            content, basis = {}, []
            for k in props:
                right = _h(name, k) < acc  # same draw across processors, so better tiers never do worse
                content[k] = expected.get(k, "Not Found") if right else "Not Found" if _h(k, proc) < 0.5 else "Unverified value"
                # confidence is informative: right answers skew high, wrong answers skew low
                roll = _h(name, k, proc, "conf")
                if right:
                    conf = "high" if roll < 0.70 else "medium" if roll < 0.95 else "low"
                else:
                    conf = "high" if roll < 0.15 else "medium" if roll < 0.50 else "low"
                basis.append({"field": k, "reasoning": "demo", "confidence": conf,
                              "citations": [_cite(slug, "about", str(content[k]))]})
        return TaskRunResult.model_validate({
            "run": {"run_id": run_id, "interaction_id": run_id, "status": "completed", "is_active": False, "processor": proc},
            "output": {"type": "json", "content": content, "basis": basis},
        })


class FakeParallel:
    # Seconds per call, taken from Parallel's documented latencies, so the demo scorecard has realistic numbers.
    simulated_latency = {"task:lite": 45, "task:base": 50, "task:core": 90, "task:pro": 210,
                         "search:turbo": 0.2, "search:fast": 0.7, "search:basic": 1.0, "search:advanced": 3.0}
    is_demo = True
    _calls = 0

    def latency(self, key: str) -> float:
        """Documented median latency with deterministic jitter (0.6x to 1.9x), so p95 > p50."""
        self._calls += 1
        return self.simulated_latency.get(key, 1.0) * (0.6 + 1.3 * _h(key, self._calls) ** 2)

    def __init__(self):
        self.beta = SimpleNamespace(findall=_FindAll())
        self.monitor = _Monitor()
        self.task_run = _TaskRun()

    def extract(self, *, urls, objective=None, **_):
        results = []
        for u in urls:
            slug = u.split("//")[1].split(".")[0]
            prov = next((c[4] for c in _COMPANIES if c[1] == slug), "")
            body = f"Engineering notes from {slug}.example. Our agents retrieve live web pages for every task."
            if "/blog/" in u and prov and prov != "Not Found" and _h(slug, "ext") < 0.8:
                body += f" In production we currently call {prov.split(' (')[0]} for web search, and we are benchmarking alternatives on citation accuracy."
            results.append({"url": u, "title": u, "excerpts": [body], "full_content": body})
        return ExtractResponse.model_validate({"results": results, "errors": [], "extract_id": "extract_demo", "session_id": "s_demo"})

    def search(self, *, search_queries, objective=None, mode="advanced", **_):
        if not getattr(self, "_demo_answer", None):  # pipeline use (verify step), not the scorecard
            name = next((c for c in _COMPANIES if c[0] in (objective or "")), None)
            slug = name[1] if name else "unknown"
            pages = ["blog/search-stack", "docs/integrations", "careers", "about", "news"]
            return SearchResult.model_validate({"search_id": "search_demo", "session_id": f"s_{slug}", "results": [
                {"url": f"https://{slug}.example/{p}", "title": p, "excerpts": [f"{slug} {p}"]} for p in pages]})
        recall = {"turbo": 0.62, "fast": 0.72, "basic": 0.80, "advanced": 0.88}.get(mode, 0.8)
        hit = _h(objective) < recall  # same draw across modes
        answer = getattr(self, "_demo_answer", "")
        results = [{"url": f"https://source{i}.example/page", "title": f"Result {i}",
                    "excerpts": [f"Background text {i}." + (f" {answer}." if hit and i == 0 else "")]} for i in range(5)]
        return SearchResult.model_validate({"results": results, "search_id": "search_demo", "session_id": "s_demo"})


TODAY = date(2026, 11, 24)


def _demo_evalplan(inp: dict) -> dict:
    name, prod = inp.get("company_name", "The company"), inp.get("agent_product", "its agent")
    use = (inp.get("web_data_use_case") or "research").replace("_", " ")
    w = {"accuracy": 35, "citation_quality": 25, "freshness": 15, "latency": 10, "cost": 10, "coverage": 5}
    topics = ["latest funding round and lead investor", "current CEO", "newest product launched",
              "most recent acquisition", "headquarters city", "number of open engineering roles",
              "latest regulatory filing date", "largest customer announced this year", "current pricing tier names",
              "founding year", "most recent partnership", "newest executive hire"]
    return {
        "use_case": f"{name} sells {prod[0].lower() + prod[1:]}; each customer task starts with {use} on public web sources. "
                    "A wrong or uncited fact reaches the end user directly and erodes trust in the agent.",
        "eval_question": f"Which provider gives the most accurate, cited answers for {name}'s {use} step within 5 seconds per query?",
        "decision_criteria": [{"criterion": k, "weight": v, "why": f"Demo rationale for {k.replace('_', ' ')}."} for k, v in w.items()],
        "gold_questions": [{"question": f"For a company that {name}'s users look up, what is its {t}?",
                            "tests": f"{use} on a single entity fact", "needs_recent_data": i % 2 == 0,
                            "search_queries": f"company {t.split()[0]} {t.split()[-1]} | {t} 2026"} for i, t in enumerate(topics)],
        "risks": "Questions the model already knows from training | Sources behind logins that no vendor can read | One run per setup hides variance",
        "pre_go_questions": "Who signs off on the result? | What accuracy counts as a pass? | What p95 latency is acceptable in production? | How does the current setup score on the same questions?",
    }


def _deep_report(name: str, slug: str) -> str:
    c = next(x for x in _COMPANIES if x[0] == name)
    return f"""## Summary
{name} sells {c[2][0].lower() + c[2][1:]}. Its product depends on live web data for {c[3].replace('_', ' ')}, \
and its most recent round was {c[5].split(' | ')[0]} ({c[5].split(' | ')[2]}) [1][3].

## Where the product depends on web data
- Agents pull public sources at the start of every customer task, so freshness and citation quality drive answer quality [1][5].
- Failures show up to end users as unsupported claims, which is the main accuracy complaint in public reviews [2].

## Current search and retrieval stack
Public material points to **{c[4]}** [2]. A recent engineering post describes benchmarking alternatives on citation accuracy and cost per task [2].

## Last 12 months
| Date | Event | Source |
|---|---|---|
| {c[5].split(' | ')[2]} | {c[5].split(' | ')[0]}, {c[5].split(' | ')[1]} | [3] |
| 2026-10 | Launched a customer-facing research agent | [1] |
| 2026-11 | Opened {c[6].split(' ')[0] if c[6] != 'Not Found' else 'new'} AI engineering roles | [4] |

## People to know
The likely technical buyer is the **{c[7]}**, who has spoken publicly about accuracy and evaluation [1].

## Why they would buy now / why not
- **Buy:** accuracy is customer-visible, and they are already running a provider bake-off [2].
- **Not:** switching cost and an existing contract; an in-house index may be good enough for narrow sources [2][5].

*Could not verify: contract terms with the current provider.*
"""
