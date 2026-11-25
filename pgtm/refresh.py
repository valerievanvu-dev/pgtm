"""Keep lead data current: when a trigger event arrives, re-run the Task API on the fields it affects.

A leadership change or new team member re-checks the buyer and backup contact, funding news
re-checks funding and headcount, a product launch re-checks the product. Only values the Task
API actually finds replace old ones; 'Not Found' never overwrites a known value.
"""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from difflib import SequenceMatcher

from . import config
from .basis import as_dict, basis_by_field

NOT_FOUND = {"", "not found", "unknown", "n/a", "none"}
LABEL = {"technical_buyer_name": "Buyer", "technical_buyer_title": "Buyer title",
         "technical_buyer_profile_url": "Buyer profile", "backup_contact_name": "Backup contact",
         "backup_contact_title": "Backup title", "backup_contact_profile_url": "Backup profile",
         "latest_funding": "Latest funding", "funding_stage": "Stage", "employee_count_estimate": "Headcount",
         "agent_product": "Product", "web_data_use_case": "Use case", "ai_eng_hiring": "AI hiring"}

# Only these count as a person's profile. Company, About and team pages do not.
PERSON_URL = re.compile(r"^https?://([a-z]{2,3}\.)?linkedin\.com/in/[^/?#\s]+", re.I)
# Free-text fields: a reworded sentence is not a change. Update only when the text differs a lot.
TEXT_SIMILARITY = {"agent_product": 0.6, "ai_eng_hiring": 0.4}
HEADCOUNT_TOLERANCE = 0.15


def _midpoint(s: str) -> float | None:
    nums = [float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*", s)]
    return sum(nums[:2]) / len(nums[:2]) if nums else None


def meaningful(field: str, old: str, new: str) -> bool:
    """False when `new` only rewords or slightly adjusts `old`, or is not a usable value for the field."""
    if field.endswith("_profile_url"):
        return bool(PERSON_URL.match(new))
    if field in TEXT_SIMILARITY and old.lower() not in NOT_FOUND:
        return SequenceMatcher(None, old.lower(), new.lower()).ratio() < TEXT_SIMILARITY[field]
    if field == "employee_count_estimate":
        a, b = _midpoint(old), _midpoint(new)
        if a and b:
            return abs(a - b) / a > HEADCOUNT_TOLERANCE
    return True


def fields_for(kinds: set[str], cfg: dict) -> list[str]:
    rules = cfg.get("refresh_fields") or {}
    out: list[str] = []
    for k in kinds:
        out += [f for f in rules.get(k, []) if f not in out]
    return out


def _one(client, acct: dict, fields: list[str], events: list[dict], processor: str) -> list[dict]:
    defs = config.enrichment_fields(config.icp())
    spec = {f: defs[f] for f in fields if f in defs}
    if not spec:
        return []
    news = " | ".join(f"{e.get('date') or ''} {e.get('summary') or ''}".strip() for e in events)[:1500]
    run = client.task_run.create(
        input={"company_name": acct["name"], "company_website": acct["url"],
               "recent_events": news, "as_of": date.today().isoformat(),
               "current_values": {f: str(acct["fields"].get(f) or "Not Found") for f in spec},
               "instructions": "Return each field's current value unchanged unless the recent events or current "
                               "public sources show a real change. Do not reword. Profile URLs must be a person's "
                               "LinkedIn profile (linkedin.com/in/...), otherwise return 'Not Found'."},
        processor=processor,
        task_spec={"output_schema": {"type": "json", "json_schema": config.enrichment_json_schema(spec)}},
        metadata={"account": acct["name"][:100], "source": "signal_refresh"},
    )
    res = as_dict(client.task_run.result(run.run_id, api_timeout=900))
    content = res["output"].get("content") if isinstance(res["output"].get("content"), dict) else {}
    basis = basis_by_field(res["output"].get("basis"))
    changes = []
    for f in spec:
        new = str(content.get(f) or "").strip()
        old = str(acct["fields"].get(f) or "").strip()
        if new.lower() in NOT_FOUND or new == old or not meaningful(f, old, new):
            continue
        acct["fields"][f] = new
        if f in basis:
            acct["basis"][f] = basis[f]
        changes.append({"field": f, "label": LABEL.get(f, f), "old": old or "Not Found", "new": new,
                        "date": date.today().isoformat(), "run_id": run.run_id})
    # A new person must not inherit the previous person's profile link.
    changed = {c["field"] for c in changes}
    for p in ("technical_buyer", "backup_contact"):
        url_f = f"{p}_profile_url"
        if f"{p}_name" in changed and url_f not in changed and str(acct["fields"].get(url_f) or "").lower() not in NOT_FOUND:
            changes.append({"field": url_f, "label": LABEL[url_f], "old": acct["fields"][url_f], "new": "Not Found",
                            "date": date.today().isoformat(), "run_id": run.run_id})
            acct["fields"][url_f] = "Not Found"
            acct["basis"].pop(url_f, None)
    acct.setdefault("field_history", []).extend(changes)
    return changes


def refresh_accounts(client, todo: list[tuple[dict, list[str], list[dict]]], processor: str = "core") -> dict[str, list[dict]]:
    """todo: (account, fields, events). Returns {account name: changes}. Errors are reported, not raised."""
    def safe(item):
        acct, fields, events = item
        try:
            return acct["name"], _one(client, acct, fields, events, processor)
        except Exception as exc:
            print(f"  could not refresh {acct['name']}: {exc}")
            return acct["name"], []
    if not todo:
        return {}
    with ThreadPoolExecutor(max_workers=5) as pool:
        out = dict(pool.map(safe, todo))
    for name, ch in out.items():
        print(f"  refreshed {name}: " + (", ".join(f"{c['label']} -> {c['new']}" for c in ch) or "no changes"))
    return out
