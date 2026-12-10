"""Demo app: one page that shows the Parallel run and the Exa run side by side.

`pgtm --workspace finserv app` writes out/<workspace>/app/index.html and data.json.
`--share` writes out/<workspace>/app_share/ with every email masked (j***@company.com), for a link
that leaves this machine. Serve either folder over HTTP (the page fetches data.json).
"""
from __future__ import annotations

import csv
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import yaml

from . import config
from .score import NOT_FOUND

HERE = Path(__file__).resolve().parent
CORE_FIELDS = ["official_website", "agent_product", "company_type", "ai_initiative", "fintech_segment", "hq_location",
               "us_revenue_evidence", "web_data_use_case", "current_web_provider", "latest_funding", "ai_eng_hiring",
               "employee_count_estimate", "technical_buyer_name", "technical_buyer_title", "technical_buyer_profile_url",
               "backup_contact_name", "backup_contact_title", "backup_contact_profile_url", "funding_stage"]


def _found(v) -> bool:
    return str(v or "").strip().lower() not in NOT_FOUND


def _slim_basis(b: dict) -> dict:
    out = {}
    for k, v in (b or {}).items():
        if "." in k:
            continue
        out[k] = {"c": v.get("confidence", "missing"), "r": (v.get("reasoning") or "")[:600],
                  "s": [{"u": c.get("url"), "t": (c.get("title") or "")[:140],
                         "x": " … ".join(c.get("excerpts") or [])[:400]} for c in (v.get("citations") or [])[:4]]}
    return out


_ISO = re.compile(r"\b(20\d\d)-(\d\d)-(\d\d)\b")
_LONG = re.compile(r"\b(January|February|March|April|May|June|July|August|September|October|November|December) (\d{1,2}), (20\d\d)\b")
_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


def _event_date(s: dict) -> str | None:
    """The day the event happened, as written in the summary ("On 2026-11-04, ..." or "On December 8, 2026, ...").
    Monitors stamp each event with the day they found it, which is not the event date, so an undated
    summary gets None and the page shows the found-on date instead."""
    text = s.get("summary") or ""
    m = _ISO.search(text)
    if m:
        return m.group(0)
    m = _LONG.search(text)
    if m:
        return f"{m.group(3)}-{_MONTHS.index(m.group(1)) + 1:02d}-{int(m.group(2)):02d}"
    return None


def _slim(a: dict) -> dict:
    sig = [{k: s.get(k) for k in ("signal_type", "summary", "why_it_matters", "person_name", "person_title")}
           | {"date": _event_date(s), "seen": (s.get("date") or "")[:10] or None}
           | {"src": [c.get("url") for b in (s.get("basis") or {}).values() for c in (b.get("citations") or [])][:2]}
           for s in a.get("signals") or []]
    sig.sort(key=lambda e: (e.get("date") or "", e.get("seen") or ""), reverse=True)
    br = a.get("brief") or {}
    dr = a.get("deep_research") or {}
    return {
        "name": a["name"], "url": a["url"], "tier": a.get("tier"), "score": a.get("score"),
        "fields": {k: a["fields"].get(k) for k in CORE_FIELDS if k in a["fields"]},
        "basis": _slim_basis(a.get("basis")),
        "match": {k: {"ok": v.get("is_matched"), "v": str(v.get("value") or "")[:300]} for k, v in (a.get("match_conditions") or {}).items()},
        "brief": {k: br.get(k) for k in ("why_now", "parallel_angle", "likely_objection", "discovery_questions")} if br else None,
        "deep": {"md": dr.get("markdown") or "", "sources": dr.get("sources") or [], "cost": dr.get("cost"),
                 "seconds": dr.get("seconds")} if dr else None,
        "signals": sig,
        "provider_check": (a.get("provider_check") or {}).get("evidence") or [],
    }


def _log_seconds(path: Path, start_pat: str, end_pat: str | None = None) -> int | None:
    if not path.exists():
        return None
    lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    ts = [(int(l.split(" ", 1)[0]), l) for l in lines if re.match(r"^\d{10} ", l)]
    s = next((t for t, l in ts if start_pat in l), None)
    e = next((t for t, l in ts if end_pat and end_pat in l and s and t >= s), None) if end_pat else (ts[-1][0] if ts else None)
    return (e - s) if s and e else None


def _stage_times(out: Path) -> dict:
    p = out / "parallel_run.log"
    return {
        "list_enrich_s": _log_seconds(p, "1/7", "2/7"),
        "monitors_s": _log_seconds(p, "4/7", "6/7"),
        "briefs_s": _log_seconds(p, "6/7", "7/7"),
        "deep_research_s": _log_seconds(p, "7/7", "Report ->"),
    }


def _matched(out: Path) -> int | None:
    """Matches FindAll returned before clean-up, from the run log."""
    f = out / "parallel_run.log"
    ms = re.findall(r"matched=(\d+)", f.read_text(encoding="utf-8")) if f.exists() else []
    return int(ms[-1]) if ms else None


def _contacts(out: Path) -> dict[str, dict]:
    f = out / "contacts_emails.csv"
    if not f.exists():
        return {}
    with open(f, encoding="utf-8") as fh:
        return {(r["domain"].lower(), r["name"].strip().lower()): r for r in csv.DictReader(fh)}


def _mask(email: str) -> str:
    if "@" not in (email or ""):
        return email or ""
    user, dom = email.split("@", 1)
    return f"{user[:1]}***@{dom}"


def _stats(accounts: list[dict], costs: dict, times: dict, contacts: dict) -> dict:
    n = len(accounts) or 1
    filled = cited = total = 0
    conf = {"high": 0, "medium": 0, "low": 0}
    for a in accounts:
        for k in CORE_FIELDS:
            if k not in a["fields"]:
                continue
            total += 1
            if _found(a["fields"].get(k)):
                filled += 1
                b = a["basis"].get(k) or {}
                if b.get("s"):
                    cited += 1
                if b.get("c") in conf:
                    conf[b["c"]] += 1
    buyers = [a for a in accounts if _found(a["fields"].get("technical_buyer_name"))]
    emails = sum(1 for a in buyers if (contacts.get((config.domain(a["url"]), str(a["fields"]["technical_buyer_name"]).strip().lower())) or {}).get("email"))
    sig_accts = sum(1 for a in accounts if a["signals"])
    types = {}
    for a in accounts:
        t = str(a["fields"].get("company_type") or "unknown").lower()
        types[t] = types.get(t, 0) + 1
    return {"accounts": len(accounts), "filled": filled, "fill_rate": filled / total if total else 0, "cite_rate": cited / filled if filled else 0,
            "confidence": conf, "buyers": len(buyers), "buyer_rate": len(buyers) / n, "emails": emails,
            "signal_accounts": sig_accts, "signals": sum(len(a["signals"]) for a in accounts),
            "tiers": {t: sum(1 for a in accounts if a.get("tier") == t) for t in "ABC"},
            "types": types, "cost": costs, "time": times}


def _parallel_costs(st: dict, cfg: dict) -> dict:
    pr = config.pricing()["parallel"]
    fa = pr["findall"][cfg["findall"]["generator"]]
    n = len(st.get("accounts") or [])
    matched = st.get("findall_matched") or n
    t = pr["task"]
    out = {
        "list_enrich": fa["fixed"] / 1000 + (_matched(config.OUT_DIR) or matched) * (fa["per_match"] + t[cfg["enrichment"]["processor"]]) / 1000,
        "verify": cfg["verify"]["top_n"] * (pr["search"][cfg["verify"]["search_mode"]] + cfg["verify"]["extract_top"] * pr["extract_per_1k_urls"]) / 1000,
        "briefs": min(n, cfg["briefs"]["top_n"]) * t[cfg["briefs"]["processor"]] / 1000,
        "deep_research": min(n, cfg["deep_research"]["top_n"]) * t[cfg["deep_research"]["processor"]] / 1000,
        "monitors_per_day": len(st.get("monitors") or []) * pr["monitor"][cfg["monitors"]["processor"]] / 1000,
    }
    out["total"] = round(sum(v for k, v in out.items() if k != "monitors_per_day"), 2)
    out["basis"] = "list prices in config/pricing.yaml"
    return out


def _exa_costs(ex: dict) -> dict:
    accts = ex.get("accounts") or []
    out = {"list_enrich": ex.get("webset_cost"),
           "briefs": sum((a.get("brief") or {}).get("cost") or 0 for a in accts) or None,
           "deep_research": sum((a.get("deep_research") or {}).get("cost") or 0 for a in accts) or None,
           "monitors_per_day": len(ex.get("monitors") or []) * 2 / 1000}
    out["total"] = round(sum(v for k, v in out.items() if v and k != "monitors_per_day"), 2)
    out["basis"] = ex.get("cost_basis") or "Exa reported cost where returned (Agent runs); Websets from team usage"
    return out


def _eval(out: Path) -> dict | None:
    kits = sorted((out / "kits").glob("*/harness.yaml")) if (out / "kits").exists() else []
    if not kits:
        return None
    k = kits[0].parent
    gold = [json.loads(l) for l in (k / "gold.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    res = json.loads((k / "results.json").read_text()) if (k / "results.json").exists() else None
    lock = json.loads((k / "harness.lock.json").read_text()) if (k / "harness.lock.json").exists() else None
    plan = next(iter(sorted((out / "evalplans").glob("*/eval_plan.md"))), None)
    return {"name": k.name, "settings": yaml.safe_load((k / "harness.yaml").read_text()),
            "questions": [{"id": g["id"], "q": g["problem"], "answered": bool(g.get("answer")),
                           "recent": g.get("needs_recent_data"),
                           "a": (g["answer"][0] if isinstance(g.get("answer"), list) and g["answer"] else g.get("answer")) if res else None,
                           "src": g.get("source") if res else None} for g in gold],
            "locked": lock.get("fingerprint") if lock else None, "results": res,
            "plan_md": plan.read_text(encoding="utf-8") if plan else ""}


def _outreach(out: Path, contacts: dict, share: bool) -> list[dict]:
    f = out / "outreach.json"
    if not f.exists():
        return []
    rows = json.loads(f.read_text(encoding="utf-8"))
    for d in rows:
        c = contacts.get((d["domain"], str(d.get("to_name") or "").strip().lower()))
        d["to_email"] = (_mask(c["email"]) if share else c["email"]) if c and c.get("email") else ""
        d.pop("run_id", None) if share else None
    return rows


def build(share: bool = False) -> Path:
    cfg = config.icp()
    out = config.OUT_DIR
    st = config.load_state()
    from . import exa_engine
    ex = exa_engine.load()
    contacts = _contacts(out)
    p_acc = [_slim(a) for a in st.get("accounts") or []]
    e_acc = [_slim(a) for a in ex.get("accounts") or []]
    merged: dict[str, dict] = {}
    for vendor, rows in (("parallel", p_acc), ("exa", e_acc)):
        for rank, a in enumerate(rows, 1):
            d = config.domain(a["url"])
            m = merged.setdefault(d, {"id": re.sub(r"[^a-z0-9]+", "-", d).strip("-"), "domain": d, "name": a["name"], "v": {}})
            m["v"][vendor] = {**a, "rank": rank}
    for m in merged.values():
        for vendor, a in m["v"].items():
            bn = str(a["fields"].get("technical_buyer_name") or "").strip()
            c = contacts.get((m["domain"], bn.lower())) if _found(bn) else None
            if c:
                a["email"] = {"address": _mask(c["email"]) if share else c["email"], "status": c.get("email_status"),
                              "apollo_title": c.get("apollo_title")}
    p_times = {**_stage_times(out), **(st.get("timings") or {})}
    data = {
        "generated": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "share": share,
        "icp": {"objective": " ".join(cfg["findall"]["objective"].format(
                    industry=cfg["targeting"]["industry_options"][cfg["targeting"]["industries"][0]]).split()),
                "conditions": [{"name": c["name"], "text": c["description"]} for c in config.match_conditions(cfg, cfg["targeting"]["industries"])],
                "match_limit": cfg["findall"]["match_limit"]},
        "stats": {"parallel": _stats(p_acc, _parallel_costs(st, cfg), p_times, contacts),
                  "exa": _stats(e_acc, _exa_costs(ex), ex.get("timings") or {}, contacts)},
        "raw_counts": {"parallel": st.get("findall_matched") or _matched(out), "exa": ex.get("items_returned")},
        "accounts": sorted(merged.values(), key=lambda m: min(v["rank"] for v in m["v"].values())),
        "eval": _eval(out),
        "outreach": _outreach(out, contacts, share),
    }
    dest = out / ("app_share" if share else "app")
    dest.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, default=str)
    if share:  # also mask addresses quoted inside research excerpts and reports
        text = re.sub(r"([A-Za-z0-9])[A-Za-z0-9._%+-]*@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})", r"\1***@\2", text)
    (dest / "data.json").write_text(text, encoding="utf-8")
    (dest / "index.html").write_text((HERE / "app_template.html").read_text(encoding="utf-8"), encoding="utf-8")
    print(f"App -> {dest}/index.html ({len(merged)} accounts, data.json {round((dest / 'data.json').stat().st_size / 1024)} KB)")
    return dest
