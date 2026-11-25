"""Step 3: score accounts. Each field's points are discounted by its Basis confidence."""
from __future__ import annotations

import csv
import re
from datetime import date

from . import config

NOT_FOUND = {"", "not found", "unknown", "n/a", "none"}


def _found(v) -> bool:
    return str(v or "").strip().lower() not in NOT_FOUND


def _months_ago(funding: str, today: date) -> int | None:
    m = re.search(r"(20\d\d)-(\d\d)", funding or "")
    if not m:
        return None
    y, mo = int(m.group(1)), int(m.group(2))
    return (today.year - y) * 12 + (today.month - mo)


def score_account(acct: dict, s: dict, today: date | None = None) -> dict:
    today = today or date.today()
    f, basis = acct["fields"], acct["basis"]
    pts, cf = s["points"], s["confidence_factor"]
    parts, flags = {}, []

    def conf(field: str) -> tuple[str, float]:
        c = basis.get(field, {}).get("confidence", "missing")
        return c, cf.get(c, cf["missing"])

    def add(field: str, raw: float, why: str):
        c, k = conf(field)
        parts[field] = {"points": round(raw * k, 1), "max": pts[field], "confidence": c, "why": why}
        if raw and c == "low":
            flags.append(f"{field}: low confidence, verify before outreach")

    use = str(f.get("web_data_use_case", "")).strip().lower()
    add("web_data_use_case", pts["web_data_use_case"] if use in s["core_use_cases"] else 0, use or "unknown")

    prov = str(f.get("current_web_provider", ""))
    pl = prov.lower()
    if any(c in pl for c in s["competitors"]):
        add("current_web_provider", pts["current_web_provider"], "competitor in place: displacement")
    elif "in-house" in pl or "inhouse" in pl or "own crawler" in pl:
        add("current_web_provider", 15, "in-house stack: build vs buy")
    else:
        add("current_web_provider", 10, "no public provider: greenfield")

    ago = _months_ago(str(f.get("latest_funding", "")), today)
    fresh = ago is not None and 0 <= ago <= s["funding_window_months"]
    add("latest_funding", pts["latest_funding"] if fresh else 0, f"{ago} months ago" if ago is not None else "no date")

    add("ai_eng_hiring", pts["ai_eng_hiring"] if _found(f.get("ai_eng_hiring")) else 0, "hiring" if _found(f.get("ai_eng_hiring")) else "none listed")
    add("agent_product", pts["agent_product"] if _found(f.get("agent_product")) else 0, "described")

    # Contacts are not scored, but a missing or shaky contact is flagged before outreach.
    bn = f.get("technical_buyer_name")
    if not _found(bn):
        flags.append("technical buyer: not found publicly; use the backup contact or a data provider")
    elif basis.get("technical_buyer_name", {}).get("confidence") == "low":
        flags.append("technical buyer: low confidence, confirm the person is still in the role")

    n_signals = len(acct.get("signals") or [])
    bonus = min(n_signals * s["signal_bonus_per_event"], s["signal_bonus_cap"])
    total = round(sum(p["points"] for p in parts.values()) + bonus, 1)
    tier = "A" if total >= s["tiers"]["A"] else "B" if total >= s["tiers"]["B"] else "C"
    return {**acct, "score": total, "tier": tier, "score_parts": parts, "signal_bonus": bonus, "flags": flags}


def score_all() -> list[dict]:
    cfg, state = config.icp(), config.load_state()
    if not state.get("accounts"):
        raise SystemExit("No accounts yet. Run `pgtm tam` first.")
    scored = sorted((score_account(a, cfg["scoring"]) for a in state["accounts"]), key=lambda a: -a["score"])
    state["accounts"] = scored
    config.save_state(state)
    write_csv(scored)
    return scored


def write_csv(accounts: list[dict]) -> None:
    config.OUT_DIR.mkdir(parents=True, exist_ok=True)
    cols = ["rank", "tier", "score", "name", "url", "industry", "funding_stage", "web_data_use_case",
            "current_web_provider", "latest_funding", "ai_eng_hiring",
            "technical_buyer_name", "technical_buyer_title", "technical_buyer_profile_url",
            "backup_contact_name", "backup_contact_title", "backup_contact_profile_url",
            "signals", "latest_signal", "flags", "top_citation"]
    with open(config.OUT_DIR / "accounts.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        for i, a in enumerate(accounts, 1):
            f = a["fields"]
            cites = [c["url"] for b in a["basis"].values() for c in b["citations"]]
            w.writerow({
                "rank": i, "tier": a["tier"], "score": a["score"], "name": a["name"], "url": a["url"],
                **{k: f.get(k, "") for k in cols[5:17]},
                "signals": len(a.get("signals") or []),
                "latest_signal": (lambda s: f"{s[0].get('signal_type')}: {s[0].get('summary')}" if s else "")(a.get("signals") or []),
                "flags": "; ".join(a["flags"]),
                "top_citation": cites[0] if cites else "",
            })
