"""The same GTM pipeline built on Exa, for a like-for-like comparison with the Parallel run.

Every step gets the same inputs as the Parallel step it mirrors, and is called the way Exa
recommends for that job:

| Step                 | Parallel                         | Exa                                         |
|----------------------|----------------------------------|---------------------------------------------|
| Build the list       | FindAll (core, 100 matches)      | Websets search (count 100, same criteria)   |
| Enrich               | FindAll enrich (Task core)       | Websets enrichments (same field prompts)    |
| Briefs               | Task API core ($0.025/run)       | Exa Agent effort=low ($0.025/run)           |
| Deep research        | Task API pro ($0.10/run)         | Exa Agent effort=medium ($0.10/run)         |
| Trigger events       | Monitor (event_stream, daily)    | Monitors API (daily), run once by hand      |

Results are written to out/<workspace>/exa_state.json in the same account shape the Parallel
state uses (fields + basis with citations), so the same scoring and UI read both. Exa does not
return a confidence rating, so Exa fields are marked "unrated" and scored at full weight.
"""
from __future__ import annotations

import json
import re
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

from . import config
from .brief import BRIEF_SCHEMA
from .research import PROMPT as RESEARCH_PROMPT
from .signals import SIGNAL_SCHEMA

API = "https://api.exa.ai"
OPTION_FIELDS = {
    "web_data_use_case": ["search_grounding", "enrichment", "deep_research", "monitoring", "entity_discovery", "other", "unknown"],
    "company_type": ["ai_native_fintech", "incumbent_financial_institution", "other"],
    "fintech_segment": ["payments", "banking_infra", "lending_credit", "wealth_investing", "capital_markets_research",
                        "accounting_finops", "treasury_cfo", "fraud_compliance", "insurance", "other"],
}
URL_FIELDS = {"official_website", "technical_buyer_profile_url", "backup_contact_profile_url"}


def state_file() -> Path:
    return config.OUT_DIR / "exa_state.json"


def load() -> dict:
    f = state_file()
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


def save(st: dict) -> None:
    config.OUT_DIR.mkdir(parents=True, exist_ok=True)
    state_file().write_text(json.dumps(st, indent=2, default=str), encoding="utf-8")


def _h() -> dict:
    from dotenv import load_dotenv
    load_dotenv(override=True)
    if not os.environ.get("EXA_API_KEY"):
        raise SystemExit("Set EXA_API_KEY in .env")
    return {"x-api-key": os.environ["EXA_API_KEY"], "Content-Type": "application/json"}


def _req(method: str, path: str, **kw) -> dict:
    for attempt in range(6):
        r = httpx.request(method, API + path, headers=_h(), timeout=120, **kw)
        if r.status_code in (429, 502, 503, 504):
            time.sleep(2 ** attempt)
            continue
        if r.status_code >= 400:
            raise SystemExit(f"Exa {method} {path} -> {r.status_code}: {r.text[:500]}")
        return r.json() if r.content else {}
    r.raise_for_status()
    return {}


# ---------------------------------------------------------------- 1-2. Websets: list + enrich
def _enrichments(cfg: dict) -> list[dict]:
    out = []
    for k, v in config.enrichment_fields(cfg).items():
        e = {"description": " ".join(v["description"].split())[:5000], "metadata": {"field": k}}
        if k in OPTION_FIELDS:
            e.update(format="options", options=[{"label": o} for o in OPTION_FIELDS[k]])
        elif k == "industry":
            e.update(format="options", options=[{"label": o} for o in list(cfg["targeting"]["industry_options"]) + ["other"]])
        elif k in URL_FIELDS:
            e["format"] = "url"
        else:
            e["format"] = "text"
        out.append(e)
    return out


def _query(cfg: dict) -> str:
    from .tam import _objective
    obj = _objective(cfg, cfg["targeting"]["industries"]).replace("FindAll ", "", 1)
    ex = ", ".join(x["name"] for x in cfg["findall"].get("exclude_list") or [])
    return f"{obj[0].upper()}{obj[1:]} Exclude these companies: {ex}."


def build_list(cfg: dict) -> dict:
    conds = config.match_conditions(cfg, cfg["targeting"]["industries"])
    body = {
        "title": f"pgtm {config.WORKSPACE or 'run'}: AI-driven financial services",
        "search": {"query": _query(cfg), "count": cfg["exa"]["count"], "entity": {"type": "company"},
                   "criteria": [{"description": c["description"][:1000]} for c in conds][:5]},
        "enrichments": _enrichments(cfg),
        "metadata": {"source": "parallel-gtm-engine"},
    }
    t0 = time.time()
    ws = _req("POST", "/websets/v0/websets", json=body)
    print(f"  webset {ws['id']}: {len(body['search']['criteria'])} criteria, {len(body['enrichments'])} enrichments")
    while True:
        ws = _req("GET", f"/websets/v0/websets/{ws['id']}")
        srch = (ws.get("searches") or [{}])[0]
        prog = srch.get("progress") or {}
        running = [e for e in ws.get("enrichments") or [] if e.get("status") not in ("completed", "canceled")]
        print(f"  [exa] webset {ws['status']:<8} search {srch.get('status')} found={prog.get('found')} "
              f"analyzed={prog.get('analyzed')} enrichments pending={len(running)}")
        if ws["status"] == "idle" and srch.get("status") in ("completed", "canceled"):
            break
        time.sleep(15)
    return {"webset": ws, "seconds": round(time.time() - t0)}


def _items(webset_id: str) -> list[dict]:
    items, cursor = [], None
    while True:
        q = {"limit": 100, **({"cursor": cursor} if cursor else {})}
        page = _req("GET", f"/websets/v0/websets/{webset_id}/items", params=q)
        items += page.get("data") or []
        cursor = page.get("nextCursor")
        if not page.get("hasMore") or not cursor:
            return items


def _cite(refs: list[dict] | None) -> list[dict]:
    return [{"url": r.get("url"), "title": r.get("title") or r.get("url"), "excerpts": [r["snippet"]] if r.get("snippet") else []}
            for r in refs or [] if r.get("url")]


def _to_account(item: dict, field_by_enrichment: dict[str, str]) -> dict:
    p = item.get("properties") or {}
    comp = p.get("company") or {}
    fields, basis = {}, {}
    for en in item.get("enrichments") or []:
        k = field_by_enrichment.get(en.get("enrichmentId"))
        if not k:
            continue
        res = en.get("result")
        val = ", ".join(str(x) for x in res) if isinstance(res, list) else (res if res is not None else "Not Found")
        fields[k] = val or "Not Found"
        basis[k] = {"confidence": "unrated", "reasoning": en.get("reasoning") or "", "citations": _cite(en.get("references"))}
    crit = {}
    for i, ev in enumerate(item.get("evaluations") or []):
        crit[f"criterion_{i + 1}"] = {"value": ev.get("criterion"), "is_matched": ev.get("satisfied") == "yes",
                                      "reasoning": ev.get("reasoning") or "", "citations": _cite(ev.get("references"))}
    url = p.get("url") or comp.get("url") or ""
    return {"candidate_id": item["id"], "name": comp.get("name") or p.get("description") or url, "url": url,
            "description": p.get("description") or comp.get("about") or "", "match_conditions": crit,
            "fields": fields, "basis": basis, "engine": "exa"}


def collect(cfg: dict, ws: dict) -> list[dict]:
    from .tam import clean
    by_id = {e["id"]: (e.get("metadata") or {}).get("field") for e in ws.get("enrichments") or []}
    raw = _items(ws["id"])
    accounts = [_to_account(i, by_id) for i in raw]
    print(f"  {len(raw)} webset items")
    return clean(accounts, cfg, cfg["targeting"]["industries"])


# ---------------------------------------------------------------- 3-4. Exa Agent: briefs and deep research
def _agent(query: str, effort: str, schema: dict | None = None, label: str = "") -> dict:
    body = {"query": query, "effort": effort, "metadata": {"source": "parallel-gtm-engine", "account": label[:100]}}
    if schema:
        body["outputSchema"] = schema
    t0 = time.time()
    run = _req("POST", "/agent/runs", json=body)
    while run.get("status") not in ("completed", "failed", "cancelled"):
        time.sleep(5)
        run = _req("GET", f"/agent/runs/{run['id']}")
    run["_seconds"] = round(time.time() - t0)
    return run


def _sources(run: dict) -> list[str]:
    urls = set()
    for g in (run.get("output") or {}).get("grounding") or []:
        for c in g.get("citations") or g.get("sources") or []:
            if isinstance(c, dict) and c.get("url"):
                urls.add(c["url"])
    return sorted(urls)


def brief(acct: dict, effort: str) -> dict:
    f = acct["fields"]
    q = (f"Account brief for {acct['name']} ({acct['url']}). Their AI product: {f.get('agent_product', '')}. "
         f"Where web data fits: {f.get('web_data_use_case', '')}. Fill every field; cite sources.")
    run = _agent(q, effort, schema=BRIEF_SCHEMA, label=acct["name"])
    out = (run.get("output") or {}).get("structured") or {}
    return {"run_id": run["id"], **{k: out.get(k) or "" for k in BRIEF_SCHEMA["properties"]},
            "sources": _sources(run), "cost": (run.get("costDollars") or {}).get("total"), "seconds": run["_seconds"],
            "status": run.get("status")}


def deep(acct: dict, effort: str) -> dict:
    run = _agent(f"{acct['name']} ({acct['url']}). {RESEARCH_PROMPT} Write a markdown report with section headings "
                 "and inline citations.", effort, label=acct["name"])
    out = run.get("output") or {}
    return {"run_id": run["id"], "effort": effort, "markdown": out.get("text") or "", "sources": _sources(run),
            "cost": (run.get("costDollars") or {}).get("total"), "seconds": run["_seconds"], "status": run.get("status")}


# ---------------------------------------------------------------- 5. Monitors: trigger events
def monitor(acct: dict, cfg: dict) -> dict:
    q = cfg["monitors"]["query_template"].format(name=acct["name"], url=acct["url"])
    m = _req("POST", "/monitors", json={
        "name": f"pgtm {acct['name']}"[:100],
        "search": {"query": " ".join(q.split()), "numResults": 10},
        "trigger": {"type": "interval", "period": cfg["exa"]["monitor_period"]},
        "outputSchema": {"type": "object", "description": "Trigger events for this company in the results",
                         "properties": {"events": {"type": "array", "items": SIGNAL_SCHEMA}}, "required": ["events"]},
        "metadata": {"account": acct["name"][:200]},
        "webhook": {"url": cfg["exa"]["monitor_webhook"], "events": ["monitor.run.completed"]},
    })
    return {"monitor_id": m["id"], "account": acct["name"]}


def pull_monitor(mon: dict) -> list[dict]:
    """Trigger one run now (the first scheduled run is a day away) and read its output back."""
    try:
        _req("POST", f"/monitors/{mon['monitor_id']}/trigger", json={})
    except SystemExit as ex:
        print(f"  trigger {mon['account']}: {ex}")
    for _ in range(60):
        runs = (_req("GET", f"/monitors/{mon['monitor_id']}/runs", params={"limit": 5}).get("data") or [])
        done = [r for r in runs if r.get("status") in ("completed", "failed")]
        if done:
            run = _req("GET", f"/monitors/{mon['monitor_id']}/runs/{done[0]['id']}")
            mon["run"] = {k: run.get(k) for k in ("id", "status", "createdAt", "completedAt")}
            out = run.get("output") or {}
            content = out.get("content") if isinstance(out, dict) else None
            if isinstance(content, str):
                try:
                    content = json.loads(content)
                except ValueError:
                    content = {}
            events = (content or {}).get("events") if isinstance(content, dict) else None
            ground = out.get("grounding") or []
            refs = out.get("results") or []
            mon["raw_keys"] = sorted(out.keys()) if isinstance(out, dict) else []

            def basis(i: int) -> dict:
                g = [x for x in ground if re.match(rf"^events[\[.]{i}\b", str(x.get("field") or ""))]
                cites = [c for x in g for c in x.get("citations") or []] or refs[:2]
                conf = next((x.get("confidence") for x in g if x.get("confidence")), "unrated")
                return {"summary": {"confidence": conf, "reasoning": "", "citations": _cite(cites)[:3]}}
            return [{"event_id": f"{run['id']}:{i}", "date": (run.get("completedAt") or "")[:10], **e, "basis": basis(i)}
                    for i, e in enumerate(events or [])]
        time.sleep(5)
    return []


def merge_events(old: list[dict], new: list[dict], keep: int = 40) -> list[dict]:
    """Earlier events plus the new run's, with repeats dropped (same event id or same summary)."""
    seen, out = set(), []
    for e in new + old:
        key = (e.get("event_id"), " ".join(str(e.get("summary") or "").lower().split()))
        if key[0] in seen or key[1] in seen:
            continue
        seen.update(k for k in key if k)
        out.append(e)
    return out[:keep]


# ---------------------------------------------------------------- orchestration
def run(stage: str = "all") -> None:
    from .score import score_account
    cfg = config.icp()
    st = load()
    timings = st.setdefault("timings", {})
    if stage in ("all", "list"):
        print("1/4 Exa Websets: list + enrich")
        res = build_list(cfg)
        accounts = collect(cfg, res["webset"])
        st.update(webset_id=res["webset"]["id"], accounts=accounts)
        timings["list_enrich_s"] = res["seconds"]
        st["webset_raw"] = {k: res["webset"].get(k) for k in ("id", "status", "searches", "createdAt", "updatedAt")}
        srch = (res["webset"].get("searches") or [{}])[0]
        st["items_returned"] = (srch.get("progress") or {}).get("found")
        st["webset_cost"] = (srch.get("costDollars") or {}).get("total")
        st["cost_basis"] = ("Websets search cost as reported by Exa; enrichment columns are billed to the team "
                            "balance and not reported per webset, so they are not included")
        save(st)
    accounts = st.get("accounts") or []
    for a in accounts:  # same scoring rules; Exa has no confidence, so 'unrated' counts as full weight
        a.update(score_account(a, {**cfg["scoring"], "confidence_factor": {**cfg["scoring"]["confidence_factor"], "unrated": 1.0}}))
    accounts.sort(key=lambda a: -a["score"])
    st["accounts"] = accounts
    save(st)
    if stage in ("all", "brief"):
        print("2/4 Exa Agent: briefs")
        t0 = time.time()
        top = accounts[: cfg["briefs"]["top_n"]]
        with ThreadPoolExecutor(max_workers=5) as pool:
            for a, b in zip(top, pool.map(lambda a: brief(a, cfg["exa"]["brief_effort"]), top)):
                a["brief"] = b
                print(f"  brief {b['run_id']} -> {a['name']} ({b['status']}, ${b['cost']})")
        timings["briefs_s"] = round(time.time() - t0)
        save(st)
    if stage in ("all", "research"):
        print("3/4 Exa Agent: deep research")
        t0 = time.time()
        top = accounts[: cfg["deep_research"]["top_n"]]
        with ThreadPoolExecutor(max_workers=3) as pool:
            for a, r in zip(top, pool.map(lambda a: deep(a, cfg["exa"]["deep_research_effort"]), top)):
                a["deep_research"] = r
                print(f"  deep research {r['run_id']} -> {a['name']}: {len(r['markdown'])} chars, {len(r['sources'])} sources")
        timings["deep_research_s"] = round(time.time() - t0)
        save(st)
    if stage in ("all", "signals"):
        print("4/4 Exa Monitors: trigger events")
        t0 = time.time()
        mons = st.get("monitors") or []
        have = {m["account"] for m in mons}
        mons += [monitor(a, cfg) for a in accounts[: cfg["monitors"]["top_n"]] if a["name"] not in have]
        by = {a["name"]: a for a in accounts}
        with ThreadPoolExecutor(max_workers=5) as pool:
            for m, ev in zip(mons, pool.map(pull_monitor, mons)):
                if m["account"] in by:
                    # Each pull returns only the latest monitor run, so keep earlier events too.
                    by[m["account"]]["signals"] = merge_events(by[m["account"]].get("signals") or [], ev)
                print(f"  {m['account']}: {len(ev)} event(s)")
        st["monitors"] = mons
        timings["signals_s"] = round(time.time() - t0)
        save(st)
    sc = {**cfg["scoring"], "confidence_factor": {**cfg["scoring"]["confidence_factor"], "unrated": 1.0}}
    st["accounts"] = sorted((score_account(a, sc) for a in st.get("accounts") or []), key=lambda a: -a["score"])
    save(st)
    print(f"Exa state -> {state_file()}")
