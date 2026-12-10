"""Export the account list as a CRM-ready CSV (out/crm.csv) for HubSpot, Notion, Airtable or Google Sheets.

Existing Parallel customers (icp.yaml: parallel_customers) are left out. Tracking columns (Status, Owner,
Next step) start empty so the CRM owns them. Contact emails and phone numbers are not collected.
"""
from __future__ import annotations

import csv

from . import config

NOT_FOUND = {"", "not found", "unknown", "n/a", "none"}
COLUMNS = ["Company", "Website", "Tier", "Score", "Industry", "What they sell", "Web data use case",
           "Funding stage", "Latest funding", "Headcount", "AI hiring", "Buyer", "Buyer title", "Buyer profile",
           "Backup contact", "Backup title", "Backup profile", "Latest signal", "Signal date",
           "Status", "Owner", "Next step", "Next step date", "Notes", "Source"]


def _v(f: dict, key: str, limit: int = 0) -> str:
    s = " ".join(str(f.get(key) or "").split())
    s = "" if s.lower() in NOT_FOUND else s
    return s[: limit - 1].rstrip() + "…" if limit and len(s) > limit else s


def rows() -> list[dict]:
    cfg, state = config.icp(), config.load_state()
    out = []
    for a in sorted(state.get("accounts", []), key=lambda a: -a.get("score", 0)):
        if config.excluded(a["name"], a["url"], cfg):
            continue
        f = a["fields"]
        sig = max(a.get("signals") or [{}], key=lambda s: s.get("date") or "")
        out.append({
            "Company": a["name"], "Website": a["url"], "Tier": a.get("tier", ""), "Score": f"{a.get('score', 0):g}",
            "Industry": _v(f, "industry").replace("_", " ").title(), "What they sell": _v(f, "agent_product", 300),
            "Web data use case": _v(f, "web_data_use_case"), "Funding stage": _v(f, "funding_stage"),
            "Latest funding": _v(f, "latest_funding", 200), "Headcount": _v(f, "employee_count_estimate"),
            "AI hiring": _v(f, "ai_eng_hiring", 200), "Buyer": _v(f, "technical_buyer_name"),
            "Buyer title": _v(f, "technical_buyer_title"), "Buyer profile": _v(f, "technical_buyer_profile_url"),
            "Backup contact": _v(f, "backup_contact_name"), "Backup title": _v(f, "backup_contact_title"),
            "Backup profile": _v(f, "backup_contact_profile_url"),
            "Latest signal": _v(sig, "summary", 300), "Signal date": (sig.get("date") or "")[:10],
            "Status": "Not started", "Owner": "", "Next step": "", "Next step date": "", "Notes": "",
            "Source": "pgtm"})
    return out


def write() -> str:
    data = rows()
    config.OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = config.OUT_DIR / "crm.csv"
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(data)
    print(f"{len(data)} accounts -> {path}")
    return str(path)
